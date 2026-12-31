"""Deterministic Responses requests for two stages. No dispatch or routing policy."""

from dataclasses import asdict, dataclass
from typing import Literal

from powerforge_ai.models.configuration import ModelConfiguration
from powerforge_ai.serialization import canonical_json, identity_hash
from powerforge_ai.transport.providers import adapter
from powerforge_extraction.configuration.profile import (
    CONTEXT_HEADER,
    PROFILE,
    RESPONSE_NAMES,
    SHARED_HEADER,
    SUBJECT_HEADER,
    attribute_instructions,
    recognition_instructions,
    response_schema,
)
from powerforge_extraction.configuration.stage_models import baseline_stage
from powerforge_extraction.recognition.admission import (
    RecognitionAdmission,
    SourceDescription,
)
from powerforge_extraction.sources.document import (
    PreparedSource,
    digest,
    ordered_positions,
    renderer_versions,
)
from powerforge_extraction.validation.admission import meaningful


@dataclass(frozen=True, slots=True)
class TransportLimits:
    """Optional deployment/provider limits on complete material, never a page selection rule."""

    max_body_bytes: int | None = None
    max_images: int | None = None
    max_image_pixels: int | None = None
    max_context_tokens: int | None = None

    def __post_init__(self):
        if any(type(n) is not int or n < 1 for n in asdict(self).values() if n is not None):
            raise ValueError("Capacity limits must be positive integers")


NO_TRANSPORT_LIMITS = TransportLimits()


class RequestCapacityError(ValueError):
    """A complete request exceeds a transport limit without changing its scope."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ExtractionUnit:
    unit_id: str
    equipment_type: str
    kind: Literal["individual", "group", "common_configuration"]
    quantity: int
    member_ids: tuple[str, ...]
    recognition_result_identity: str


@dataclass(frozen=True, slots=True)
class ExtractionRequest:
    stage: Literal["recognition", "attributes", "attribute_batch"]
    source_identity: str
    pages: tuple[int, ...]
    page_digests: tuple[str, ...]
    document_page_count: int
    profile_fingerprint: str
    wire: bytes
    count_wire: bytes
    unit: ExtractionUnit | None = None
    configuration: ModelConfiguration | None = None

    @property
    def body_sha256(self) -> str:
        return digest(self.wire)

    @property
    def count_sha256(self) -> str:
        return digest(self.count_wire)

    @property
    def scope_digest(self) -> str:
        return identity_hash([self.source_identity, self.document_page_count, self.pages])

    @property
    def identity(self) -> str:
        config = self.model_config
        baseline = baseline_stage(self.stage)
        return identity_hash(
            {
                **(
                    {"configuration": config.fingerprint}
                    if config.model_copy(update={"timeout_seconds": baseline.timeout_seconds})
                    != baseline
                    else {}
                ),
                "stage": self.stage,
                "profile": self.profile_fingerprint,
                "scope": self.scope_digest,
                "blocks": self.page_digests,
                "generation": self.body_sha256,
                "count": self.count_sha256,
                "unit": asdict(self.unit) if self.unit else None,
            }
        )

    @property
    def partial_coverage(self) -> bool:
        return len(self.pages) != self.document_page_count

    @property
    def model_config(self) -> ModelConfiguration:
        return self.configuration or baseline_stage(self.stage)

    @property
    def input_limit(self) -> int:
        return self.model_config.input_limit

    def check_exact_input(self, tokens: int, limits: TransportLimits = NO_TRANSPORT_LIMITS) -> None:
        """Check a count supplied by a caller under its own authorization."""
        config = self.model_config
        if type(tokens) is not int or not 1 <= tokens <= config.input_limit:
            raise ValueError("Exact input exceeds the stage token limit or is invalid")
        context = min(
            config.definition.context_window,
            limits.max_context_tokens or config.definition.context_window,
        )
        if tokens + config.max_output_tokens > context:
            raise ValueError("Input and reserved output exceed the context limit")


def _page_material(block, backend):
    block.verify_digests()
    parts = (
        backend.text_part(block.page_text()),
        backend.image_part(block.webp, "image/webp", "original"),
    )
    return parts, identity_hash([block.page_id, block.width, block.height, block.rotation, parts])


def _build(
    source,
    pages,
    stage,
    instructions,
    intro,
    limits,
    unit=None,
    *,
    output_schema=None,
    configuration: ModelConfiguration | None = None,
    page_material=_page_material,
):
    if dict(source.versions) != renderer_versions():
        raise ValueError("Prepared source uses a different rendering profile")
    selected = source.select(pages)
    if limits.max_images is not None and len(selected) > limits.max_images:
        raise RequestCapacityError(
            "image_count_capacity", "Complete request exceeds image-count capacity"
        )
    if limits.max_image_pixels is not None and any(
        block.width * block.height > limits.max_image_pixels for block in selected
    ):
        raise RequestCapacityError("image_pixel_capacity", "A source image exceeds pixel capacity")
    config = configuration or baseline_stage(stage)
    backend = adapter(config.provider)
    content = [backend.text_part(intro)]
    page_digests = []
    for block in selected:
        parts, page_digest = page_material(block, backend)
        page_digests.append(page_digest)
        content.extend(parts)
    if output_schema is None:
        output_schema = RESPONSE_NAMES[stage], response_schema(stage)
    body = backend.generation(config, instructions, content, *output_schema)
    wire, count = backend.serialize(body)
    if limits.max_body_bytes is not None and len(wire) > limits.max_body_bytes:
        raise RequestCapacityError(
            "encoded_body_capacity", "Complete request exceeds encoded body capacity"
        )
    return ExtractionRequest(
        stage,
        source.identity,
        pages,
        tuple(page_digests),
        source.document_page_count,
        PROFILE.fingerprint,
        wire,
        count,
        unit,
        configuration,
    )


def build_recognition_request(
    source: PreparedSource,
    *,
    selection: tuple[int, ...] | None = None,
    limits: TransportLimits = NO_TRANSPORT_LIMITS,
    configuration: ModelConfiguration | None = None,
) -> ExtractionRequest:
    pages = ordered_positions(source.document_page_count, selection)
    instructions, intro = recognition_instructions(len(pages) != source.document_page_count)
    return _build(
        source, pages, "recognition", instructions, intro, limits, configuration=configuration
    )


def _context(row):
    return {
        "reported_position": row.position,
        "reported_parent_assembly": (
            {"description": row.parent_assembly, "status": "unverified"}
            if row.parent_assembly is not None
            else None
        ),
        "reported_uncertainties": row.uncertainties,
        "proposed_source_descriptions": [asdict(loc) for loc in row.sources],
    }


def build_attribute_request(
    source: PreparedSource,
    recognition: RecognitionAdmission,
    *,
    occurrence_ids: tuple[str, ...],
    common_selection: tuple[SourceDescription, ...] = (),
    limits: TransportLimits = NO_TRANSPORT_LIMITS,
    configuration: ModelConfiguration | None = None,
) -> ExtractionRequest:
    """Package externally established membership and derive source scope from admitted rows."""
    if source.identity != recognition.source_identity or recognition.status not in {
        "completed",
        "partial",
    }:
        raise ValueError("Attribute work requires admission from the same prepared source")
    ids = set(occurrence_ids)
    if not ids or len(ids) != len(occurrence_ids):
        raise ValueError("Expected distinct admitted occurrence IDs")
    rows = tuple(row for row in recognition.occurrences if row.occurrence_id in ids)
    if len(rows) != len(ids):
        raise ValueError("Unknown occurrence in the immutable inventory")
    equipment_type = rows[0].equipment_type
    if any(
        row.equipment_type != equipment_type
        or row.equipment_type == "OTHER"
        or row.scope != "supplied"
        or not row.sources
        or row.kind not in {"individual", "group"}
        for row in rows
    ):
        raise ValueError("Attribute unit is not a supplied same-type extraction subject")

    shared = len(rows) > 1
    group = rows[0].kind == "group"
    if shared and any(row.kind != "individual" for row in rows):
        raise ValueError("A common configuration requires distinguishable individuals")
    if group and rows[0].quantity is None:
        raise ValueError("A quantity group needs a stated count")
    pages = tuple(sorted({loc.page for row in rows for loc in row.sources}))
    if not set(pages) <= set(recognition.pages):
        raise ValueError("Attribute scope exceeds the recognition input")
    if shared or group:
        if not common_selection or any(
            type(loc.page) is not int or loc.page not in pages or not meaningful(loc.description)
            for loc in common_selection
        ):
            raise ValueError("Shared extraction requires explicit in-scope common selection")
    elif common_selection:
        raise ValueError("An individual request does not consume a common selection")

    members = tuple(row.occurrence_id for row in rows)
    kind = "common_configuration" if shared else "group" if group else "individual"
    selection = [asdict(loc) for loc in common_selection]
    unit_id = (
        identity_hash([recognition.result_identity, kind, members, selection])
        if shared or group
        else (members[0])
    )
    quantity = rows[0].quantity if group else len(rows)
    unit = ExtractionUnit(
        unit_id,
        equipment_type,
        kind,
        quantity,
        members,
        recognition.result_identity,
    )
    if shared or group:
        subject = {
            "unit_id": unit_id,
            "equipment_type": equipment_type,
            "kind": kind,
            "quantity": quantity,
            "common_selection_evidence": selection,
        }
        if group:
            subject["group_id"] = members[0]
            context = {"reported_group": {"tag": rows[0].tag, **_context(rows[0])}}
        else:
            context = {
                "members": [
                    {"occurrence_id": row.occurrence_id, "tag": row.tag, **_context(row)}
                    for row in rows
                ]
            }
        header = SHARED_HEADER
    else:
        subject = {
            "subject_id": unit_id,
            "equipment_type": equipment_type,
            "tag": rows[0].tag,
            "model": None,
        }
        header, context = SUBJECT_HEADER, _context(rows[0])

    request = _build(
        source,
        pages,
        "attributes",
        attribute_instructions(equipment_type, shared=shared or group),
        header + canonical_json(subject) + CONTEXT_HEADER + canonical_json(context),
        limits,
        unit,
        configuration=configuration,
    )
    upstream = dict(zip(recognition.pages, recognition.page_digests, strict=True))
    if request.page_digests != tuple(upstream[page] for page in pages):
        raise ValueError("Prepared blocks differ from the pages supplied to recognition")
    return request
