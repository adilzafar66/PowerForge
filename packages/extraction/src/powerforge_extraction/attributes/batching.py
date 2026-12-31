"""Parent-aware Stage 2 planning and versioned batch admission."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from functools import cache
from heapq import heappop, heappush
from itertools import combinations

from powerforge_ai.serialization import canonical_json, identity_hash
from powerforge_ai.transport.errors import EnvelopeError
from powerforge_ai.transport.providers import adapter
from powerforge_extraction.attributes.admission import (
    AttributeAdmission,
    _admit_assertions,
)
from powerforge_extraction.attributes.routing import ExtractionPlan
from powerforge_extraction.configuration.profile import (
    INDIVIDUAL_SENTENCE,
    PROFILE,
    attribute_instructions,
    response_schema,
)
from powerforge_extraction.configuration.stage_models import (
    ATTRIBUTES,
    baseline_stage,
)
from powerforge_extraction.configuration.versions import BATCH_VERSION
from powerforge_extraction.orchestration.requests import (
    ExtractionRequest,
    RequestCapacityError,
    _build,
    _context,
    _page_material,
)
from powerforge_extraction.recognition.admission import RecognitionAdmission
from powerforge_extraction.sources.document import PreparedSource
from powerforge_extraction.validation.admission import (
    Status,
    _response_collections,
)

MAX_MEMBERS = 4
OUTPUT_ALLOWANCE_PER_MEMBER = 8192
# Planning sensitivity only. Terra's exact vision token count is provider-side.
IMAGE_TOKEN_ALLOWANCE = 4096
BATCH_SUBJECT = (
    "Extract all determinable registry attributes independently for each recognized equipment "
    "occurrence supplied in the user message."
)
BATCH_INTRO = "Recognized occurrences\n"
BATCH_OUTPUT = (
    "Return one result for every supplied equipment_id, in the supplied order, with its own "
    "structured assertions collection. Return an empty assertions collection when there are no "
    "reportable assertions for an occurrence. Never copy a value between occurrences without "
    "independently establishing applicability for each. Use only "
    "the occurrence's authorized_pages for every citation, including calculation inputs. "
    "Reported recognition context is unverified and does not replace the extraction subject."
)


BATCH_SCHEMA_NAME = "multi_page_equipment_batch"


def batch_response_schema(member_count: int) -> dict:
    schema = response_schema("attributes")
    schema["title"] = "EquipmentBatchResult"
    schema["properties"] = {
        "equipment": {
            "type": "array",
            "minItems": member_count,
            "maxItems": member_count,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["equipment_id", "assertions"],
                "properties": {
                    "equipment_id": {
                        "type": "string",
                        "enum": [f"E{index}" for index in range(1, member_count + 1)],
                    },
                    "assertions": schema["properties"]["assertions"],
                },
            },
        }
    }
    schema["required"] = ["equipment"]
    return schema


@dataclass(frozen=True, slots=True)
class BatchMember:
    equipment_id: str
    control: ExtractionRequest


@dataclass(frozen=True, slots=True)
class BatchRequest:
    request: ExtractionRequest
    members: tuple[BatchMember, ...]
    estimated_input: int

    @property
    def version(self) -> str:
        return BATCH_VERSION

    @property
    def identity(self) -> str:
        return identity_hash(
            [
                self.version,
                self.request.identity,
                [(member.equipment_id, member.control.identity) for member in self.members],
            ]
        )


@dataclass(frozen=True, slots=True)
class BatchPlan:
    requests: tuple[ExtractionRequest | BatchRequest, ...]
    capacity_fallbacks: tuple[tuple[tuple[str, ...], str], ...]


def estimate_input(request: ExtractionRequest) -> int:
    """Upper planning sensitivity: one token per UTF-8 non-image byte plus image allowance."""
    backend = adapter(request.model_config.provider)
    non_image_bytes, image_count = backend.non_image_bytes_and_count(request.count_wire)
    return non_image_bytes + image_count * IMAGE_TOKEN_ALLOWANCE


def _batch_subject(row, pages, equipment_id):
    return {
        "equipment_id": equipment_id,
        "equipment_type": row.equipment_type,
        "tag": row.tag,
        "model": None,
        "authorized_pages": pages,
        "reported_recognition_context": _context(row),
    }


def _batch_instructions(equipment_type):
    instructions = attribute_instructions(equipment_type)
    for original, replacement in (
        (INDIVIDUAL_SENTENCE, BATCH_SUBJECT),
        ("Review all\nsupplied pages together", "Review all authorized pages together"),
        ("Return only the structured assertions\ncollection.", BATCH_OUTPUT),
    ):
        if instructions.count(original) != 1:
            raise ValueError("Batch instructions no longer match the pinned individual prompt")
        instructions = instructions.replace(original, replacement, 1)
    return instructions


def _build_batch(
    source,
    recognition,
    rows,
    controls,
    limits,
    exact_counts,
    *,
    page_material=_page_material,
    planned_input=None,
):
    equipment_type = controls[0].unit.equipment_type
    owners = tuple(BatchMember(f"E{index}", control) for index, control in enumerate(controls, 1))
    subjects = [
        _batch_subject(rows[owner.control.unit.unit_id], owner.control.pages, owner.equipment_id)
        for owner in owners
    ]
    pages = tuple(sorted({page for control in controls for page in control.pages}))
    request = _build(
        source,
        pages,
        "attribute_batch",
        _batch_instructions(equipment_type),
        BATCH_INTRO + canonical_json(subjects),
        limits,
        output_schema=(BATCH_SCHEMA_NAME, batch_response_schema(len(owners))),
        configuration=controls[0].configuration,
        page_material=page_material,
    )
    actual_digests = dict(zip(request.pages, request.page_digests, strict=True))
    upstream = dict(zip(recognition.pages, recognition.page_digests, strict=True))
    if any(
        actual_digests[page] != upstream[page] or actual_digests[page] != page_hash
        for control in controls
        for page, page_hash in zip(control.pages, control.page_digests, strict=True)
    ):
        raise ValueError("Batch source blocks differ from the bound recognition and controls")
    estimate = estimate_input(request) if planned_input is None else planned_input
    count_key = request.count_sha256 if exact_counts else None
    tokens = exact_counts.get(count_key, estimate) if count_key is not None else estimate
    try:
        request.check_exact_input(tokens, limits)
    except ValueError as exc:
        code = (
            "batch_exact_input_capacity"
            if count_key is not None and count_key in exact_counts
            else "batch_estimated_input_capacity"
        )
        raise RequestCapacityError(code, str(exc)) from exc
    return BatchRequest(request, owners, estimate)


def _json_bytes(value):
    return len(canonical_json(value).encode("utf-8"))


def _page_capacity(block, backend):
    image, image_bytes = backend.image_capacity(len(block.webp), "image/webp", "original")
    # Each page adds two objects and two commas to content, which starts with the intro.
    framing = _json_bytes(backend.text_part(block.page_text())) + _json_bytes(image) + 2
    return framing + image_bytes, framing + IMAGE_TOKEN_ALLOWANCE


def _capacity_preflight(source, rows, limits, *, has_exact_counts, config):
    """Screen by the existing capacity rules without encoding image URLs or hashing bodies."""
    backend = adapter(config.provider)
    blocks = {block.number: block for block in source.pages}

    @cache
    def page_capacity(page):
        return _page_capacity(blocks[page], backend)

    @cache
    def subject_bytes(unit_id, pages):
        # The intro is itself a JSON string. Every production owner ID is two ASCII bytes.
        subject = _batch_subject(rows[unit_id], pages, "E1")
        return _json_bytes(canonical_json(subject)) - 2

    @cache
    def envelope_bytes(equipment_type, size):
        content = [backend.text_part(BATCH_INTRO + "[]")]
        body = backend.generation(
            config,
            _batch_instructions(equipment_type),
            content,
            BATCH_SCHEMA_NAME,
            batch_response_schema(size),
        )
        # The [] delimiters are already present in the skeleton. Add the member separators.
        return _json_bytes(body) + size - 1, _json_bytes(backend.count_body(body)) + size - 1

    context = min(
        config.definition.context_window,
        limits.max_context_tokens or config.definition.context_window,
    )
    maximum_input = min(config.input_limit, context - config.max_output_tokens)

    @cache
    def shared_capacity(pages, equipment_type, size):
        selected = source.select(pages)
        if limits.max_images is not None and len(pages) > limits.max_images:
            return "image_count_capacity", 0, 0
        if limits.max_image_pixels is not None and any(
            block.width * block.height > limits.max_image_pixels for block in selected
        ):
            return "image_pixel_capacity", 0, 0
        body, estimate = envelope_bytes(equipment_type, size)
        for page in pages:
            page_body, page_estimate = page_capacity(page)
            body += page_body
            estimate += page_estimate
        if limits.max_body_bytes is not None and body > limits.max_body_bytes:
            return "encoded_body_capacity", body, estimate
        # Do not cache an input rejection as shared when a count might override the estimate.
        return None, body, estimate

    @cache
    def material(page):
        return _page_material(blocks[page], backend)

    def build_input(controls):
        pages = tuple(sorted({page for control in controls for page in control.pages}))
        code, body, estimate = shared_capacity(
            pages, controls[0].unit.equipment_type, len(controls)
        )
        if code:
            raise RequestCapacityError(code, "Complete batch exceeds transport capacity")
        subjects = sum(subject_bytes(control.unit.unit_id, control.pages) for control in controls)
        if limits.max_body_bytes is not None and body + subjects > limits.max_body_bytes:
            raise RequestCapacityError(
                "encoded_body_capacity", "Complete batch exceeds byte capacity"
            )
        estimate += subjects
        # Only the exact count key can decide whether this candidate has an override.
        if not has_exact_counts and estimate > maximum_input:
            raise RequestCapacityError(
                "batch_estimated_input_capacity", "Batch exceeds input capacity"
            )
        return estimate

    return build_input, lambda block, _backend: material(block.number)


def rebuild_batch(source, recognition, controls, limits):
    """Rebuild the sealed member order without applying the current grouping preferences."""
    if not 2 <= len(controls) <= MAX_MEMBERS or any(
        not set(a.pages).intersection(b.pages) for a, b in combinations(controls, 2)
    ):
        raise ValueError("Invalid sealed batch version, membership or page overlap")
    identities = {control.unit.unit_id for control in controls}
    if len(identities) != len(controls) or any(
        control.unit.kind != "individual"
        or control.unit.equipment_type != controls[0].unit.equipment_type
        or control.model_config != controls[0].model_config
        or control.source_identity != source.identity
        or control.unit.recognition_result_identity != recognition.result_identity
        for control in controls
    ):
        raise ValueError(
            "Batch controls must be distinct, same-type individuals from this document"
        )
    rows = {row.occurrence_id: row for row in recognition.occurrences}
    return _build_batch(source, recognition, rows, controls, limits, {})


def _pack(controls, rows, build, fallbacks):
    """Rank compatible merges globally. A rejected merge leaves both partitions available."""
    parents = [(rows[control.unit.unit_id].parent_assembly or "").strip() for control in controls]
    pages = [frozenset(control.pages) for control in controls]
    limit = min(
        MAX_MEMBERS, controls[0].model_config.max_output_tokens // OUTPUT_ALLOWANCE_PER_MEMBER
    )
    active = {(index,): control for index, control in enumerate(controls)}
    candidates = []

    @cache
    def jaccard(a, b):
        return Fraction(len(a & b), len(a | b))

    def enqueue(left, right):
        group = tuple(sorted(left + right))
        if len(group) > limit:
            return
        overlap = min(jaccard(pages[i], pages[j]) for i, j in combinations(group, 2))
        if not overlap:
            return
        same_parent = bool(parents[group[0]]) and all(
            parents[i] == parents[group[0]] for i in group
        )
        identical_pages = all(pages[i] == pages[group[0]] for i in group)
        heappush(
            candidates,
            (-int(same_parent), -int(identical_pages), -overlap, -len(group), group, left, right),
        )

    for left, right in combinations(active, 2):
        enqueue(left, right)
    while candidates:
        *_, group, left, right = heappop(candidates)
        if left not in active or right not in active:
            continue
        members = tuple(controls[i] for i in group)
        try:
            batch = build(members)
        except RequestCapacityError as exc:
            fallbacks.append((tuple(member.unit.unit_id for member in members), exc.code))
            continue
        del active[left], active[right]
        for other in active:
            enqueue(other, group)
        active[group] = batch
    return active.values()


def plan_batches(
    source: PreparedSource,
    recognition: RecognitionAdmission,
    plan: ExtractionPlan,
    *,
    exact_counts: Mapping[str, int] | None = None,
) -> BatchPlan:
    """Apply the current parent-aware strategy to the sealed recognition inventory."""
    source_identity = source.identity
    if (
        source_identity != plan.source_identity
        or recognition.source_identity != source_identity
        or recognition.request_identity != plan.recognition_request_identity
        or recognition.result_identity != plan.recognition_result_identity
        or plan.profile_fingerprint != PROFILE.fingerprint
    ):
        raise ValueError("Batching requires the bound production extraction plan")
    rows = {row.occurrence_id: row for row in recognition.occurrences}
    exact_counts = {} if exact_counts is None else exact_counts
    config = plan.requests[0].model_config if plan.requests else baseline_stage(ATTRIBUTES)
    buckets = defaultdict(list)
    outputs, fallbacks = [], []
    for control in plan.requests:
        if control.model_config != config:
            raise ValueError("Batching requires one attribute stage configuration")
        if control.unit.kind != "individual":
            outputs.append(control)
            continue
        row = rows[control.unit.unit_id]
        if (
            control.source_identity != source_identity
            or control.unit.recognition_result_identity != recognition.result_identity
            or control.unit.member_ids != (row.occurrence_id,)
            or control.unit.equipment_type != row.equipment_type
            or row.kind != "individual"
            or row.scope != "supplied"
            or control.pages != tuple(sorted({loc.page for loc in row.sources}))
        ):
            raise ValueError("Individual control differs from the admitted occurrence")
        buckets[control.unit.equipment_type].append(control)

    def ordinal(control):
        return min(rows[member].ordinal for member in control.unit.member_ids)

    check_capacity, page_material = _capacity_preflight(
        source, rows, plan.limits, has_exact_counts=bool(exact_counts), config=config
    )

    def build(members):
        estimate = check_capacity(members)
        return _build_batch(
            source,
            recognition,
            rows,
            members,
            plan.limits,
            exact_counts,
            page_material=page_material,
            planned_input=estimate,
        )

    for equipment_type in sorted(buckets):
        controls = sorted(buckets[equipment_type], key=ordinal)
        outputs.extend(_pack(controls, rows, build, fallbacks))
    outputs.sort(
        key=lambda item: ordinal(
            item.members[0].control if isinstance(item, BatchRequest) else item
        )
    )
    return BatchPlan(tuple(outputs), tuple(dict.fromkeys(fallbacks)))


@dataclass(frozen=True, slots=True)
class BatchDiagnostic:
    code: str
    equipment_id: str | None = None
    ordinal: int | None = None


@dataclass(frozen=True, slots=True)
class BatchOwnerResult:
    equipment_id: str
    ordinal: int
    admission: AttributeAdmission


@dataclass(frozen=True, slots=True)
class BatchAdmission:
    request_identity: str
    status: Status
    results: tuple[BatchOwnerResult, ...]
    diagnostics: tuple[BatchDiagnostic, ...]
    raw_response: bytes = field(repr=False, compare=False)


def admit_batch(batch: BatchRequest, raw: bytes) -> BatchAdmission:
    """Admit only unambiguous owner rows; return raw bytes and original ordinals for audit."""
    if batch.request.stage != "attribute_batch":
        raise ValueError("Expected a bound batch request")
    binding = batch.identity
    try:
        payload = _response_collections(batch.request, raw, "equipment")
    except EnvelopeError as exc:
        return BatchAdmission(binding, "invalid", (), (BatchDiagnostic(str(exc)),), raw)

    owners = {member.equipment_id: member.control for member in batch.members}
    entries = payload["equipment"]
    ids = [entry.get("equipment_id") if isinstance(entry, dict) else None for entry in entries]
    counts = Counter(value for value in ids if isinstance(value, str))
    results, diagnostics = [], []
    for ordinal, (equipment_id, entry) in enumerate(zip(ids, entries, strict=True), 1):
        if not isinstance(equipment_id, str) or equipment_id not in owners:
            diagnostics.append(BatchDiagnostic("unknown_or_invalid_equipment_id", ordinal=ordinal))
            continue
        if counts[equipment_id] != 1:
            diagnostics.append(BatchDiagnostic("duplicate_equipment_id", equipment_id, ordinal))
            continue
        if set(entry) != {"equipment_id", "assertions"} or not isinstance(
            entry["assertions"], list
        ):
            diagnostics.append(BatchDiagnostic("invalid_equipment_result", equipment_id, ordinal))
            continue
        control = owners[equipment_id]
        unit = control.unit
        status, assertions, issues = _admit_assertions(
            entry["assertions"], unit.equipment_type, set(control.pages)
        )
        result = AttributeAdmission(
            binding, unit.unit_id, unit.member_ids, status, assertions, issues
        )
        results.append(BatchOwnerResult(equipment_id, ordinal, result))
    diagnostics.extend(
        BatchDiagnostic("missing_equipment_id", key) for key in owners if key not in counts
    )
    incomplete = bool(diagnostics) or any(item.admission.status != "completed" for item in results)
    usable = any(item.admission.status != "invalid" for item in results)
    status: Status = ("partial" if usable else "invalid") if incomplete else "completed"
    return BatchAdmission(binding, status, tuple(results), tuple(diagnostics), raw)
