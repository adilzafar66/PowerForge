"""Transaction-scoped storage for document extraction on the existing attempt ledger."""

from dataclasses import asdict, dataclass, replace
from datetime import datetime
from uuid import UUID

from sqlalchemy import insert, select, text
from sqlalchemy.orm import Session

from powerforge_ai.serialization import identity_hash
from powerforge_extraction.attributes.admission import admit_attributes
from powerforge_extraction.attributes.batching import (
    BatchRequest,
    admit_batch,
    plan_batches,
)
from powerforge_extraction.attributes.routing import (
    ExtractionPlan,
    VerifiedConfiguration,
    plan_extraction,
)
from powerforge_extraction.audit.storage import (
    ResponseAudit,
    RetainedOutput,
)
from powerforge_extraction.configuration.profile import PROFILE
from powerforge_extraction.configuration.versions import identity_version
from powerforge_extraction.errors import ErrorCode
from powerforge_extraction.orchestration.requests import (
    NO_TRANSPORT_LIMITS,
    ExtractionRequest,
    TransportLimits,
    build_recognition_request,
)
from powerforge_extraction.persistence.enums import (
    ExtractionRunStatus,
    WorkUnitStatus,
)
from powerforge_extraction.persistence.models import (
    ExtractionAICall,
    ExtractionRun,
    ExtractionWorkUnit,
)
from powerforge_extraction.persistence.relations import (
    APPLICABILITY,
    BATCH_OWNERS,
    BATCHES,
    CITATIONS,
    CLAIMS,
    MEMBERS,
    OCCURRENCES,
    PAGES,
    PLANS,
    RECOGNITION_KEY,
    RESULTS,
    UNIT_PAGES,
    UNITS,
    WORKFLOWS,
)
from powerforge_extraction.persistence.schema import require_extraction_schema
from powerforge_extraction.recognition.admission import (
    Occurrence,
    RecognitionAdmission,
    SourceDescription,
    admit_recognition,
)
from powerforge_extraction.sources.document import (
    PreparedSource,
    digest,
)
from powerforge_extraction.validation.admission import Diagnostic
from powerforge_extraction.validation.limits import MAX_ATTRIBUTE_ASSERTIONS


def create_workflow(
    session: Session,
    source: PreparedSource,
    request: ExtractionRequest,
    *,
    provider: str = "openai",
    requested_by: UUID | None = None,
    launch_identity: str | None = None,
) -> ExtractionRun:
    """Register an immutable launch input and coalesce the same active workflow."""
    require_extraction_schema(session)
    if request != build_recognition_request(
        source, selection=request.pages, configuration=request.configuration
    ):
        raise ValueError("Recognition request differs from the prepared workflow source")
    binding = source.binding
    document_id = session.execute(
        text("""
        SELECT document_id FROM revision_documents
        WHERE id=:document AND revision_id=:revision AND project_id=:project
          AND status='INCLUDED' FOR UPDATE
        """),
        {
            "document": binding.revision_document_id,
            "revision": binding.revision_id,
            "project": binding.project_id,
        },
    ).scalar_one_or_none()
    if document_id is None:
        raise ValueError("The prepared source is outside the included revision")
    manifest = {
        **asdict(binding),
        "profile_hash": request.profile_fingerprint,
        "source_identity": request.source_identity,
        "selected_pages": request.pages,
        "page_count": request.document_page_count,
        "format": source.format,
        "representation": PROFILE.source_representation,
        "renderer": dict(source.versions),
        "launch_identity": launch_identity,
        "blocks": [
            {
                "page": page.number,
                "block_sha256": block_hash,
                "text_sha256": page.text_sha256,
                "image_sha256": page.image_sha256,
                "width": page.width,
                "height": page.height,
                "rotation": page.rotation,
            }
            for page, block_hash in zip(
                source.select(request.pages), request.page_digests, strict=True
            )
        ],
    }
    manifest_hash = identity_hash(manifest)
    input_hash = identity_hash([manifest_hash, request.identity, provider])
    existing = session.scalar(
        select(ExtractionRun).where(
            ExtractionRun.document_id == document_id,
            ExtractionRun.input_identity_hash == input_hash,
            ExtractionRun.status.in_((ExtractionRunStatus.PENDING, ExtractionRunStatus.RUNNING)),
        )
    )
    if existing is not None:
        pinned = session.scalar(
            select(WORKFLOWS.c.manifest_hash).where(
                WORKFLOWS.c.run_id == existing.id,
            )
        )
        if pinned != manifest_hash:
            raise ValueError("Active workflow differs from its immutable manifest")
        return existing
    run = ExtractionRun(
        document_id=document_id,
        processing_run_id=UUID(binding.processing_run_id),
        initiated_from_revision_document_id=UUID(binding.revision_document_id),
        context_revision_id=UUID(binding.revision_id),
        requested_by=requested_by,
        context_fingerprint=request.scope_digest,
        extractor_version=PROFILE.key,
        schema_version=PROFILE.key,
        registry_version=PROFILE.registry_version,
        profile_version=PROFILE.key,
        profile_hash=request.profile_fingerprint,
        input_identity_hash=input_hash,
        provider=provider,
        model=request.model_config.model,
        prompt_version=PROFILE.recognition_prompt_version,
        prompt_hash=identity_hash([PROFILE.recognition_prompt_version, request.body_sha256]),
        selected_pages=list(request.pages),
        input_artifact_ids=[],
        stages=["EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"],
        status=ExtractionRunStatus.PENDING,
    )
    session.add(run)
    session.flush()
    session.execute(
        insert(WORKFLOWS).values(
            run_id=run.id,
            document_id=document_id,
            processing_run_id=run.processing_run_id,
            source_identity=request.source_identity,
            manifest=manifest,
            manifest_hash=manifest_hash,
            recognition_identity=request.identity,
            request_hash=request.body_sha256,
            count_hash=request.count_sha256,
        )
    )
    session.execute(
        insert(PAGES),
        [
            dict(
                run_id=run.id,
                document_id=document_id,
                document_page_id=UUID(page.page_id),
                page_number=page.number,
            )
            for page in source.select(request.pages)
        ],
    )
    return run


@dataclass(frozen=True, slots=True)
class AttemptBinding:
    key: str
    stage: str
    pages: tuple[int, ...]
    request_identity: str
    body_sha256: str
    count_sha256: str

    @property
    def execution_metadata(self) -> dict:
        return {"document_request_identity": self.request_identity}


def attempt_binding(
    session: Session, run_id: UUID, unit_id: str | None = None, *, batch_id: str | None = None
) -> AttemptBinding:
    """Read an immutable binding for the existing work-unit and delivery records."""
    if batch_id is not None:
        batch = (
            session.execute(
                select(BATCHES).where(BATCHES.c.run_id == run_id, BATCHES.c.batch_id == batch_id)
            )
            .mappings()
            .one()
        )
        return AttemptBinding(
            batch["unit_key"],
            "ATTRIBUTE_EXTRACTION",
            tuple(batch["pages"]),
            batch["batch_id"],
            batch["request_hash"],
            batch["count_hash"],
        )
    if unit_id is None:
        workflow = (
            session.execute(select(WORKFLOWS).where(WORKFLOWS.c.run_id == run_id)).mappings().one()
        )
        return AttemptBinding(
            RECOGNITION_KEY,
            "EQUIPMENT_RECOGNITION",
            tuple(workflow["manifest"]["selected_pages"]),
            workflow["recognition_identity"],
            workflow["request_hash"],
            workflow["count_hash"],
        )
    unit = (
        session.execute(select(UNITS).where(UNITS.c.run_id == run_id, UNITS.c.unit_id == unit_id))
        .mappings()
        .one()
    )
    return AttemptBinding(
        unit["unit_key"],
        "ATTRIBUTE_EXTRACTION",
        tuple(unit["pages"]),
        unit["request_identity"],
        unit["request_hash"],
        unit["count_hash"],
    )


def _diagnostics(issues):
    return [
        asdict(issue) | {"issues": [item.model_dump(mode="json") for item in issue.issues]}
        for issue in issues
    ]


def _batch_publication(request, response):
    admission = admit_batch(request, response)
    results = {row.equipment_id: row for row in admission.results}
    owners, claims = [], []
    diagnostics = [asdict(item) for item in admission.diagnostics]
    for slot, member in enumerate(request.members):
        result = results.get(member.equipment_id)
        unit = member.control.unit
        assertions = (
            [
                replace(item, ordinal=slot * MAX_ATTRIBUTE_ASSERTIONS + item.ordinal)
                for item in result.admission.assertions
            ]
            if result
            else []
        )
        issues = _diagnostics(result.admission.diagnostics) if result else []
        diagnostics.extend({"equipment_id": member.equipment_id, **issue} for issue in issues)
        owners.append(
            {
                "unit_id": unit.unit_id,
                "status": result.admission.status if result else "invalid",
                "response_ordinal": result.ordinal if result else None,
                "ordinals": [item.ordinal for item in assertions],
                "diagnostics": issues,
            }
        )
        if assertions:
            claims.append((result.ordinal, unit, assertions))
    return admission, diagnostics, owners, sorted(claims, key=lambda row: row[0])


def publish_result(
    session: Session,
    attempt: ExtractionWorkUnit,
    request: ExtractionRequest | BatchRequest,
    response: bytes,
    retained: RetainedOutput,
    *,
    finished_at: datetime,
    telemetry: ExtractionAICall | None = None,
) -> str:
    """Admit audited bytes and settle the existing attempt in the caller's transaction.

    The caller sets the current lease token. Raw bytes live in restricted object storage.
    """
    run = session.get(ExtractionRun, attempt.run_id, with_for_update=True)
    batch = isinstance(request, BatchRequest)
    payload = request.request if batch else request
    unit_id = payload.unit.unit_id if payload.unit else None
    binding = attempt_binding(
        session, run.id, unit_id, batch_id=request.identity if batch else None
    )
    if (
        attempt.stage != binding.stage
        or attempt.unit_key != binding.key
        or request.identity != binding.request_identity
        or payload.body_sha256 != binding.body_sha256
        or payload.count_sha256 != binding.count_sha256
        or payload.pages != binding.pages
        or retained.digest != digest(response)
        or retained.size != len(response)
    ):
        raise ValueError("Publication does not match the pinned request and retained response")
    recorded = (
        session.execute(select(RESULTS).where(RESULTS.c.work_unit_id == attempt.id))
        .mappings()
        .one_or_none()
    )
    if recorded is not None:
        audit = session.get(ResponseAudit, attempt.id)
        if (audit.output_sha256, audit.object_key) != (retained.digest, retained.key):
            raise ValueError("Conflicting publication for the same attempt")
        return recorded["result_identity"]
    if telemetry is not None and (
        telemetry.work_unit_id != attempt.id
        or telemetry.run_id != run.id
        or telemetry.document_id != run.document_id
        or telemetry.processing_run_id != run.processing_run_id
        or telemetry.model != payload.model_config.model
        or telemetry.provider
        != ("fake" if run.provider == "fake" else payload.model_config.provider)
    ):
        raise ValueError("Telemetry differs from its document attempt")

    result_identity = identity_hash(
        [
            request.identity,
            str(attempt.id),
            retained.digest,
            identity_version(PROFILE.admission_version),
        ]
    )
    owners, claims, unresolved = [], [], []
    if batch:
        admission, diagnostics, owners, claims = _batch_publication(request, response)
        ordinals = [item.ordinal for _, _, assertions in claims for item in assertions]
    elif payload.stage == "recognition":
        admission = admit_recognition(payload, response, result_id=str(attempt.id))
        result_identity = admission.result_identity
        ordinals = [item.ordinal for item in admission.occurrences]
        unresolved = list(admission.unresolved)
        diagnostics = _diagnostics(admission.diagnostics)
    else:
        admission = admit_attributes(payload, response)
        ordinals = [item.ordinal for item in admission.assertions]
        claims = [(1, payload.unit, admission.assertions)]
        diagnostics = _diagnostics(admission.diagnostics)
    invalid = admission.status == "invalid"
    session.add(
        ResponseAudit(
            work_unit_id=attempt.id,
            run_id=run.id,
            document_page_id=None,
            stage=attempt.stage,
            execution_profile={
                "provider": "fake" if run.provider == "fake" else payload.model_config.provider,
                "model": payload.model_config.model,
                "reasoning_effort": payload.model_config.reasoning_effort,
                "fingerprint": payload.model_config.fingerprint,
            },
            request_hash=payload.body_sha256,
            object_key=retained.key,
            output_sha256=retained.digest,
            output_bytes=retained.size,
            expires_at=retained.expires_at,
            quarantined=0,
            rejections=[],
            fatal_diagnostics=[{"code": "invalid_document_admission"}] if invalid else [],
        )
    )
    if telemetry is not None:
        session.add(telemetry)
    session.flush()
    session.execute(
        insert(RESULTS).values(
            work_unit_id=attempt.id,
            run_id=run.id,
            unit_key=attempt.unit_key,
            unit_id=unit_id,
            stage=attempt.stage,
            status=admission.status,
            request_identity=request.identity,
            request_hash=payload.body_sha256,
            result_identity=result_identity,
            ordinals=ordinals,
            diagnostics=diagnostics,
            unresolved=unresolved,
        )
    )
    if isinstance(admission, RecognitionAdmission):
        if admission.occurrences:
            session.execute(
                insert(OCCURRENCES),
                [
                    dict(
                        run_id=run.id,
                        occurrence_id=row.occurrence_id,
                        work_unit_id=attempt.id,
                        ordinal=row.ordinal,
                        observation=asdict(row),
                    )
                    for row in admission.occurrences
                ],
            )
    else:
        if owners:
            session.execute(
                insert(BATCH_OWNERS),
                [dict(work_unit_id=attempt.id, run_id=run.id, **owner) for owner in owners],
            )
        for _, unit, assertions in claims:
            _store_claims(session, attempt, unit, assertions)

    attempt.finished_at = finished_at
    attempt.status = WorkUnitStatus.FAILED if invalid else WorkUnitStatus.COMPLETED
    attempt.error_code = ErrorCode.INVALID.value if invalid else None
    attempt.output_counts = {"admitted": len(ordinals), "diagnostics": len(diagnostics)}
    session.flush()
    return result_identity


def _store_claims(session, attempt, unit, assertions):
    scope = dict(work_unit_id=attempt.id, run_id=attempt.run_id, unit_id=unit.unit_id)
    claims, locators, applicability = [], [], []
    for assertion in assertions:
        submitted = assertion.submitted
        claims.append(
            dict(
                **scope,
                ordinal=assertion.ordinal,
                proposal=submitted,
                canonical_value=assertion.canonical_value,
                canonical_unit=assertion.canonical_unit,
            )
        )
        evidence = [
            submitted["evidence"],
            *(item["evidence"] for item in submitted.get("inputs", [])),
        ]
        for input_number, citations in enumerate(evidence):
            locators.extend(
                dict(
                    **scope,
                    assertion_ordinal=assertion.ordinal,
                    input_ordinal=input_number,
                    locator_ordinal=index,
                    page_number=loc["page"],
                    anchor=loc["anchor"],
                )
                for index, loc in enumerate(citations, 1)
            )
        applicability.extend(
            dict(
                **scope,
                assertion_ordinal=assertion.ordinal,
                occurrence_id=member,
                disposition="unresolved" if submitted["origin"] == "UNRESOLVED" else "proposed",
            )
            for member in unit.member_ids
        )
    if claims:
        session.execute(insert(CLAIMS), claims)
        session.execute(insert(CITATIONS), locators)
        session.execute(insert(APPLICABILITY), applicability)


def read_recognition(session: Session, run_id: UUID) -> RecognitionAdmission | None:
    """Recover a usable committed inventory without reopening the restricted response."""
    result = (
        session.execute(
            select(RESULTS).where(
                RESULTS.c.run_id == run_id,
                RESULTS.c.stage == "EQUIPMENT_RECOGNITION",
                RESULTS.c.status != "invalid",
            )
        )
        .mappings()
        .one_or_none()
    )
    if result is None:
        return None
    workflow = (
        session.execute(
            select(WORKFLOWS).where(
                WORKFLOWS.c.run_id == run_id,
            )
        )
        .mappings()
        .one()
    )
    rows = session.scalars(
        select(OCCURRENCES.c.observation)
        .where(
            OCCURRENCES.c.work_unit_id == result["work_unit_id"],
        )
        .order_by(OCCURRENCES.c.ordinal)
    )
    inventory = tuple(
        Occurrence(
            **(
                row
                | {
                    "sources": tuple(SourceDescription(**loc) for loc in row["sources"]),
                    "uncertainties": tuple(row["uncertainties"]),
                }
            )
        )
        for row in rows
    )
    # Recognition diagnostics are sanitized codes and ordinals. No provider bytes are required.
    diagnostics = tuple(
        Diagnostic(**(row | {"issues": tuple(row["issues"])})) for row in result["diagnostics"]
    )
    manifest = workflow["manifest"]
    return RecognitionAdmission(
        result["request_identity"],
        workflow["source_identity"],
        tuple(manifest["selected_pages"]),
        tuple(row["block_sha256"] for row in manifest["blocks"]),
        result["result_identity"],
        result["status"],
        inventory,
        tuple(result["unresolved"]),
        diagnostics,
    )


def seal_plan(
    session: Session,
    run_id: UUID,
    source: PreparedSource,
    *,
    limits: TransportLimits = NO_TRANSPORT_LIMITS,
    verified_configurations: tuple[VerifiedConfiguration, ...] = (),
    configuration=None,
) -> ExtractionPlan:
    """Rebuild the route transactionally from the committed inventory and seal it once."""
    session.get(ExtractionRun, run_id, with_for_update=True)
    recognition = read_recognition(session, run_id)
    if recognition is None:
        raise ValueError("A sealed plan requires committed recognition")
    plan = plan_extraction(
        source,
        recognition,
        limits=limits,
        verified_configurations=verified_configurations,
        configuration=configuration,
    )
    manifest = plan.manifest()
    batches = [
        {
            "batch_id": item.identity,
            "unit_key": f"ATTRIBUTE_EXTRACTION:batch:{item.identity}",
            "equipment_type": item.members[0].control.unit.equipment_type,
            "request_hash": item.request.body_sha256,
            "count_hash": item.request.count_sha256,
            "pages": item.request.pages,
            "unit_ids": [member.control.unit.unit_id for member in item.members],
        }
        for item in plan_batches(source, recognition, plan).requests
        if isinstance(item, BatchRequest)
    ]
    if batches:
        manifest["batches"] = batches
    binding = identity_hash(manifest)
    prior = session.scalar(select(PLANS.c.plan_hash).where(PLANS.c.run_id == run_id))
    if prior is not None:
        if prior != binding:
            raise ValueError("The run already has a different sealed plan")
        return plan
    recognition_attempt_id = session.scalar(
        select(RESULTS.c.work_unit_id).where(
            RESULTS.c.run_id == run_id,
            RESULTS.c.result_identity == recognition.result_identity,
        )
    )
    session.execute(
        insert(PLANS).values(
            run_id=run_id,
            recognition_work_unit_id=recognition_attempt_id,
            recognition_result_identity=recognition.result_identity,
            plan_hash=binding,
            manifest=manifest,
        )
    )
    for request in plan.requests:
        unit = request.unit
        session.execute(
            insert(UNITS).values(
                run_id=run_id,
                unit_id=unit.unit_id,
                unit_key=f"ATTRIBUTE_EXTRACTION:{request.identity}",
                kind=unit.kind,
                quantity=unit.quantity,
                equipment_type=unit.equipment_type,
                member_ids=unit.member_ids,
                pages=request.pages,
                request_identity=request.identity,
                request_hash=request.body_sha256,
                count_hash=request.count_sha256,
            )
        )
        session.execute(
            insert(MEMBERS),
            [
                dict(run_id=run_id, unit_id=unit.unit_id, occurrence_id=member)
                for member in unit.member_ids
            ],
        )
        session.execute(
            insert(UNIT_PAGES),
            [dict(run_id=run_id, unit_id=unit.unit_id, page_number=page) for page in request.pages],
        )
    if batches:
        session.execute(insert(BATCHES), [dict(run_id=run_id, **item) for item in batches])
    return plan
