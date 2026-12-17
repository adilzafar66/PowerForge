"""Build requests from exact source artifacts and persist immutable stage results."""

from hashlib import sha256
from typing import Literal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from powerforge_ai.extraction import (
    AttributeOutput,
    ExecutionUsage,
    RecognitionOutput,
)
from powerforge_extraction.controls import UnitExecution
from powerforge_extraction.extraction_profile import (
    STAGES,
)
from powerforge_extraction.identities import canonical_json
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.performance import active_performance, measure, require_input_bytes
from powerforge_extraction.pinned_sources import bound_snapshot, load_bound
from powerforge_extraction.provider_body import (
    WorkerExtractionRequest,
    dispatch_hash,
    encode_request,
)
from powerforge_extraction.recognition import INPUT_VERSION as RECOGNITION_INPUT_VERSION
from powerforge_extraction.recognition import ImageRecognitionResult
from powerforge_extraction.run_planning import metadata
from powerforge_extraction.stage_contracts import (
    ATTRIBUTE_ASSERTIONS_VERSION,
    ATTRIBUTE_PAGE_INPUT_VERSION,
    MAX_REQUEST_BYTES,
    DispatchImage,
    ImageRecognitionRequest,
    NoEligibleAttributes,
    PageAttributeRequest,
    PinnedPageContext,
    ReadingText,
    attribute_catalog,
    consolidated_catalog,
    contract_hash,
    stage_schema_version,
    validate_request,
)
from powerforge_persistence.base import Base
from powerforge_provenance.spatial_sources import PageOwner


class StageResult(Base):
    __tablename__ = "extraction_stage_results"

    work_unit_id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID]
    document_page_id: Mapped[UUID]
    stage: Mapped[str]
    outcome: Mapped[Literal["RESULT", "NO_ELIGIBLE_ATTRIBUTES"]]
    page_context_hash: Mapped[str]
    upstream_work_unit_id: Mapped[UUID | None]
    upstream_hash: Mapped[str | None]
    request_hash: Mapped[str]
    result_hash: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSONB)
    diagnostics: Mapped[list[dict]] = mapped_column(JSONB)


def prerequisite_result(session, unit):
    if unit.stage == STAGES[0]:
        return None
    return session.scalar(
        select(StageResult)
        .join(ExtractionWorkUnit, ExtractionWorkUnit.id == StageResult.work_unit_id)
        .where(
            StageResult.run_id == unit.run_id,
            StageResult.document_page_id == UUID(unit.execution_metadata["source_page_id"]),
            StageResult.stage == STAGES[0],
            StageResult.outcome == "RESULT",
            ExtractionWorkUnit.unit_key == unit.execution_metadata["prerequisite_key"],
            ExtractionWorkUnit.status == "COMPLETED",
        )
    )


def recognition_result(row):
    result = ImageRecognitionResult.model_validate_json(canonical_json(row.payload))
    if row.stage != result.stage or row.outcome != "RESULT":
        raise ValueError("Stored recognition is not a successful recognition result")
    if (
        contract_hash(result) != row.result_hash
        or result.page_context_hash != row.page_context_hash
    ):
        raise ValueError("Stored prerequisite identity differs")
    return result


def require_extraction_schema(session):
    versions = session.scalars(text("SELECT version_num FROM alembic_version")).all()
    if versions != ["65_0017_classification_review"]:
        raise ValueError("Extraction requires the canonical Stage 2 publication database head")


def validate_plan(session, unit, profile):
    from powerforge_extraction.enrichment_models import RunSourceEnrichmentBinding

    require_extraction_schema(session)
    snapshot = bound_snapshot(session, unit)
    owner = snapshot.layout.owner
    binding = session.scalar(
        select(RunSourceEnrichmentBinding).where(
            RunSourceEnrichmentBinding.run_id == unit.run_id,
            RunSourceEnrichmentBinding.document_page_id == owner.document_page_id,
        )
    )
    if (
        binding is None
        or snapshot.layout.algorithm_sha256 != profile.source_rules
        or unit.stage not in STAGES
        or metadata(profile, unit.stage, owner.page_number, binding) != unit.execution_metadata
    ):
        raise ValueError("Unit differs from its pinned extraction plan")
    return snapshot


def project_page(source):
    from powerforge_provenance.spatial_layout import SourceSupport

    # The loader verifies the representation bodies against the exact pinned bytes.
    text = {
        SourceSupport(representation_ref=alias, kind="TOKEN", ref=token.ref): token.raw_text
        for alias, body in source.bodies.items()
        for token in body.tokens
    }
    snapshot = source.snapshot
    return PinnedPageContext(
        owner=source.layout.owner,
        source_sha256=source.prepared.original.sha256,
        page_image_id=snapshot.image.id,
        image_sha256=snapshot.image.sha256,
        image_bytes=snapshot.image.size_bytes,
        image_width=snapshot.image.width_px,
        image_height=snapshot.image.height_px,
        dispatch_image=(
            DispatchImage(sha256=sha256(source.image).hexdigest(), size_bytes=len(source.image))
            if len(source.image) != snapshot.image.size_bytes
            else None
        ),
        preparation_sha256=source.prepared.identity_hash,
        layout_sha256=source.layout.identity_hash,
        layout=source.layout,
        readings=tuple(
            ReadingText(
                reading_ref=reading.ref,
                text=text[reading.preferred],
                modality=source.bodies[reading.preferred.representation_ref].producer.kind,
                alternate_texts=tuple(
                    text[member] for member in reading.members if member != reading.preferred
                ),
            )
            for reading in source.layout.readings
        ),
    )


def provider_input(wire: PageAttributeRequest) -> dict:
    """Send occurrence and registry context; source content travels only as pixels."""
    upstream = {
        "equipment": [
            {
                "local_ref": occurrence.local_ref,
                "registry_type": occurrence.registry_type.value,
                "tag": occurrence.tag,
                "parent_ref": occurrence.parent_ref,
                "parent_tag": occurrence.parent_tag,
                "type_locations": [
                    item.model_dump(mode="json", exclude={"role"})
                    for item in occurrence.evidence
                    if item.role == "EQUIPMENT" and item.kind != "UNRESOLVED"
                ],
                "tag_locations": [
                    item.model_dump(mode="json", exclude={"role"})
                    for item in occurrence.evidence
                    if item.role == "TAG" and item.kind != "UNRESOLVED"
                ],
            }
            for occurrence in wire.upstream.equipment
        ]
    }
    return {"upstream": upstream, **consolidated_catalog(wire.attribute_catalog)}


def request_for(factory, storage, claim):
    profile = claim.profile
    performance = active_performance.get()
    if performance is not None:
        performance.profile_sha256 = profile.identity_hash
        if claim.unit_key.startswith("ATTRIBUTE_EXTRACTION:"):
            performance.output_version = ATTRIBUTE_ASSERTIONS_VERSION
            performance.input_configuration = ATTRIBUTE_PAGE_INPUT_VERSION
            performance.source_projection = "none"
        else:
            performance.source_projection = RECOGNITION_INPUT_VERSION
    with measure("source_load"):
        with factory() as session:
            unit = session.get(ExtractionWorkUnit, claim.unit_id)
            if performance is not None:
                identity = unit.execution_metadata["stage_identity"]
                performance.prompt_sha256 = identity["prompt_hash"]
                performance.schema_sha256 = identity["transport_schema_hash"]
            snapshot = validate_plan(session, unit, profile)
            parent = prerequisite_result(session, unit)
            owner = PageOwner(
                document_id=unit.document_id,
                document_page_id=UUID(unit.execution_metadata["source_page_id"]),
                processing_run_id=unit.processing_run_id,
                page_number=unit.page_numbers[0],
            )
        source = load_bound(snapshot, storage, unit, profile)
    if performance is not None:
        performance.available_readings = len(source.layout.readings)
        performance.ocr_selected = source.prepared.ocr_decision == "RUN"
    with measure("request_build"):
        return _build_request(unit, parent, owner, source, claim)


def _build_request(unit, parent, owner, source, claim):
    profile = claim.profile
    page = project_page(source)
    context_hash = contract_hash(page)
    if page.owner != owner:
        raise ValueError("Source page differs from the authorized binding")
    common = dict(
        version=stage_schema_version(unit.stage),
        stage=unit.stage,
        page=page,
        page_context_hash=context_hash,
        registry_version=profile.manifest["registry_version"],
    )
    if unit.stage == STAGES[0]:
        wire = ImageRecognitionRequest(**common)
    else:
        if parent is None or parent.page_context_hash != context_hash:
            raise ValueError("Attribute stage requires exact successful recognition")
        upstream = recognition_result(parent)
        definitions = attribute_catalog(upstream)
        if not definitions:
            skip = NoEligibleAttributes(
                version=ATTRIBUTE_ASSERTIONS_VERSION,
                stage=unit.stage,
                outcome="NO_ELIGIBLE_ATTRIBUTES",
                page_context_hash=context_hash,
                upstream_hash=parent.result_hash,
                provider_calls=0,
            )
            return skip, None, source
        wire = PageAttributeRequest(
            **common,
            upstream=upstream,
            upstream_hash=parent.result_hash,
            attribute_catalog=definitions,
        )
    validate_request(wire, expected_owner=owner)
    recognition = isinstance(wire, ImageRecognitionRequest)
    version = RECOGNITION_INPUT_VERSION if recognition else ATTRIBUTE_PAGE_INPUT_VERSION
    payload = None if recognition else canonical_json(provider_input(wire))
    if payload is not None and len(payload.encode()) > MAX_REQUEST_BYTES:
        raise ValueError("Stage 2 context exceeds its text budget")
    request = WorkerExtractionRequest(
        work_unit_id=claim.unit_id,
        unit_key=claim.unit_key,
        attempt_number=claim.attempt_number,
        model=profile.model,
        instructions=profile.instructions_for(unit.stage),
        schema_version=wire.version,
        timeout_seconds=profile.timeout_seconds,
        max_output_tokens=profile.max_output_tokens,
        text=payload,
        input_version=version,
        request_digest_version=profile.request_digest_for(unit.stage),
        image=source.image,
        image_mime_type="image/png",
        image_detail="high",
        stage=unit.stage,
        response_model=profile.response_model_for(unit.stage),
        reasoning_effort=profile.reasoning_effort_for(unit.stage),
    )

    validate_dispatch_binding(unit, wire, request)
    require_input_bytes(
        "encoded_request", len(encode_request(request).content), profile.max_transport_bytes
    )
    return wire, request, source


def validate_dispatch_binding(unit, wire, request):
    page = wire.page
    selected = page.dispatch_image
    if (
        request is None
        or request.work_unit_id != unit.id
        or request.unit_key != unit.unit_key
        or request.attempt_number != unit.attempt_number
        or request.stage != unit.stage
        or request.stage != wire.stage
        or request.schema_version != wire.version
        or request.text
        != (
            canonical_json(provider_input(wire)) if isinstance(wire, PageAttributeRequest) else None
        )
        or request.image is None
        or len(request.image) != (selected.size_bytes if selected else page.image_bytes)
        or sha256(request.image).hexdigest() != (selected.sha256 if selected else page.image_sha256)
    ):
        raise ValueError("Request differs from its authorized attempt, context or image")


def publication_request_hash(unit, wire, request):
    if isinstance(wire, NoEligibleAttributes):
        if request is not None or unit.stage != STAGES[1]:
            raise ValueError("A skipped attribute stage cannot have a dispatch")
        return contract_hash(wire)
    validate_dispatch_binding(unit, wire, request)
    return dispatch_hash(request)


def store_result(
    session, unit, snapshot, wire, result, observations, request=None, *, recognition_diagnostics=()
):
    from powerforge_extraction.publication_records import publish

    parent = prerequisite_result(session, unit)
    skip = isinstance(result, NoEligibleAttributes)
    if unit.stage == STAGES[0]:
        result = ImageRecognitionResult.model_validate(result)
    if (
        result.stage != unit.stage
        or result.version != wire.version
        or result.page_context_hash != wire.page_context_hash
    ):
        raise ValueError("Result differs from the pinned request")
    if not skip and (
        wire.page.owner != snapshot.layout.owner
        or wire.page.layout_sha256 != snapshot.layout.identity_hash
        or wire.page.preparation_sha256 != snapshot.prepared.manifest.identity_hash
        or wire.page.source_sha256 != snapshot.prepared.manifest.original.sha256
        or wire.page.page_image_id != snapshot.image.id
        or wire.page.image_sha256 != snapshot.image.sha256
        or wire.page.image_bytes != snapshot.image.size_bytes
        or (wire.page.image_width, wire.page.image_height)
        != (snapshot.image.width_px, snapshot.image.height_px)
        or contract_hash(wire.page) != wire.page_context_hash
    ):
        raise ValueError("Publication differs from the authorized page snapshot")
    if unit.stage == STAGES[1] and (
        parent is None
        or parent.result_hash != result.upstream_hash
        or parent.page_context_hash != result.page_context_hash
        or skip != (not attribute_catalog(recognition_result(parent)))
    ):
        raise ValueError("Result differs from its committed recognition prerequisite")
    request_hash = publication_request_hash(unit, wire, request)
    if not skip:
        delivery = session.get(UnitExecution, unit.id)
        if delivery is None or delivery.provider_request_hash != request_hash:
            raise ValueError("Publication differs from the dispatched request")
    stage = StageResult(
        work_unit_id=unit.id,
        run_id=unit.run_id,
        document_page_id=UUID(unit.execution_metadata["source_page_id"]),
        stage=unit.stage,
        outcome="NO_ELIGIBLE_ATTRIBUTES" if skip else "RESULT",
        page_context_hash=result.page_context_hash,
        upstream_work_unit_id=parent.work_unit_id if parent else None,
        upstream_hash=parent.result_hash if parent else None,
        request_hash=request_hash,
        result_hash=contract_hash(result),
        payload=result.model_dump(mode="json"),
        diagnostics=list(recognition_diagnostics),
    )
    session.add(stage)
    session.flush()
    if not skip:
        publish(session, stage, wire.page.page_image_id, observations)
    counts = {
        "candidates": len(observations),
        "evidence": sum(len(o.evidence) for o in observations),
    }
    if unit.stage == STAGES[0] and (metrics := active_performance.get()) is not None:
        counts.update(
            {
                key: value
                for key in (
                    "recognition_missing_locations",
                    "recognition_invalid_locations",
                    "recognition_ineligible_locations",
                    "recognition_rejected_relationships",
                    "recognition_diagnostics_omitted",
                )
                if (value := getattr(metrics, key)) is not None
            }
        )
    return counts


class FakeExtractionProvider:
    def __init__(self, scenario):
        self.scenario = scenario

    def execute(self, request):
        from powerforge_ai.extraction import ErrorCode, ProviderFailure

        if self.scenario in {"transient", "interrupted"} and request.attempt_number == 1:
            raise ProviderFailure(ErrorCode.UNAVAILABLE)
        if self.scenario in {"invalid", "permanent"}:
            raise ProviderFailure(ErrorCode.INVALID)
        if request.stage == STAGES[1]:
            return AttributeOutput(b'{"assertions":[]}', ExecutionUsage(), request)
        equipment = (
            [
                dict(
                    type="TWO_WINDING_TRANSFORMER",
                    tag=None,
                    type_locations=[],
                    tag_locations=[],
                    parent_row=None,
                    parent_tag=None,
                    parent_locations=[],
                )
            ]
            if self.scenario != "empty"
            else []
        )
        return RecognitionOutput(
            canonical_json({"equipment": equipment}).encode(), ExecutionUsage(), request
        )
