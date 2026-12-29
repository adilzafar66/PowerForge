"""Set-based extraction status for bounded sets of revision document associations."""

from uuid import UUID

from sqlalchemy import and_, case, exists, func, or_, select, true
from sqlalchemy.orm import Session, aliased

from powerforge_api.exceptions import ProjectError, RevisionNotFound
from powerforge_api.schemas.extraction import (
    DocumentExtractionStatus,
    PendingOperation,
    RegisterRun,
)
from powerforge_api.services.extraction_run_summary import document_run_summaries
from powerforge_api.services.revision_writes import assert_revision_mutable
from powerforge_document_model import DEFAULT_PROFILE
from powerforge_document_processing.models import (
    DocumentProcessingRun,
    PageArtifact,
    RevisionDocument,
)
from powerforge_extraction.controls import RunExecution
from powerforge_extraction.enrichment_profiles import PURPOSE
from powerforge_extraction.models import ExtractionRun, ExtractionWorkUnit
from powerforge_extraction.operation_models import ExtractionOperation, OperationItem
from powerforge_extraction.publication_records import Candidate
from powerforge_extraction.unified.execution import HOLD_CODES
from powerforge_extraction.unified.persistence import CLAIMS, OCCURRENCES, PLANS, RESULTS
from powerforge_extraction.unified.profile import PROFILE as UNIFIED_PROFILE
from powerforge_persistence import Project, ProjectRevision

PROFILE_KEY = func.coalesce(
    RunExecution.configuration["key"].as_string(), ExtractionRun.profile_version
)


def revision_read_only(session: Session, project_id: UUID, revision_id: UUID) -> bool:
    context = session.execute(
        select(Project, ProjectRevision)
        .join(ProjectRevision, ProjectRevision.project_id == Project.id)
        .where(Project.id == project_id, ProjectRevision.id == revision_id)
    ).one_or_none()
    if context is None:
        raise RevisionNotFound("Revision not found")
    try:
        assert_revision_mutable(*context)
    except ProjectError:
        return True
    return False


def register_status(
    session: Session, project_id: UUID, revision_id: UUID, ids: list[UUID], *, unified=False
) -> list[DocumentExtractionStatus]:
    read_only = revision_read_only(session, project_id, revision_id)

    # The document viewer serves artifacts from the completed run of DEFAULT_PROFILE.
    # Only one completed/live processing run is allowed for that document and profile.
    processing = DocumentProcessingRun
    layout = aliased(ExtractionRun)
    pending = (
        select(
            ExtractionOperation.id.label("operation_id"),
            (layout.status == "RUNNING").label("preparing"),
        )
        .join(OperationItem, OperationItem.operation_id == ExtractionOperation.id)
        .outerjoin(layout, layout.id == OperationItem.layout_run_id)
        .where(
            ExtractionOperation.project_id == project_id,
            ExtractionOperation.revision_id == revision_id,
            ExtractionOperation.next_check_at.is_not(None),
            ExtractionOperation.cancel_requested_at.is_(None),
            OperationItem.revision_document_id == RevisionDocument.id,
            OperationItem.document_id == RevisionDocument.document_id,
            OperationItem.blocked_reason.is_(None),
            OperationItem.cancel_requested_at.is_(None),
            OperationItem.extraction_run_id.is_(None),
            or_(layout.id.is_(None), layout.status.in_(["PENDING", "RUNNING", "COMPLETED"])),
        )
        .order_by(ExtractionOperation.created_at.desc(), ExtractionOperation.id.desc())
        .limit(1)
        .correlate(RevisionDocument)
        .lateral()
    )
    pre_run = (
        select(
            ExtractionOperation.created_at.label("created_at"),
            case(
                (
                    or_(
                        OperationItem.cancel_requested_at.is_not(None),
                        ExtractionOperation.cancel_requested_at.is_not(None),
                    ),
                    "CANCELLED",
                ),
                (layout.status.in_(("FAILED", "PARTIALLY_COMPLETED")), "FAILED"),
                (OperationItem.blocked_reason.is_not(None), "BLOCKED"),
                else_=None,
            ).label("outcome"),
        )
        .join(OperationItem, OperationItem.operation_id == ExtractionOperation.id)
        .outerjoin(layout, layout.id == OperationItem.layout_run_id)
        .where(
            ExtractionOperation.revision_id == revision_id,
            ExtractionOperation.project_id == project_id,
            OperationItem.revision_document_id == RevisionDocument.id,
            OperationItem.document_id == RevisionDocument.document_id,
            OperationItem.extraction_run_id.is_(None),
        )
        .order_by(ExtractionOperation.created_at.desc(), ExtractionOperation.id.desc())
        .limit(1)
        .correlate(RevisionDocument)
        .lateral()
    )
    associations = session.execute(
        select(
            RevisionDocument,
            processing.id.label("processing_run_id"),
            exists(
                select(PageArtifact.id).where(
                    PageArtifact.processing_run_id == processing.id,
                    PageArtifact.artifact_type == "ANALYSIS_IMAGE",
                )
            ).label("has_image"),
            pending.c.operation_id,
            pending.c.preparing,
            pre_run.c.outcome,
            pre_run.c.created_at,
        )
        .outerjoin(
            processing,
            and_(
                processing.document_id == RevisionDocument.document_id,
                processing.processor_version == DEFAULT_PROFILE.processor_version,
                processing.profile_hash == DEFAULT_PROFILE.profile_hash,
                processing.status == "COMPLETED",
            ),
        )
        .outerjoin(pending, true())
        .outerjoin(pre_run, true())
        .where(
            RevisionDocument.project_id == project_id,
            RevisionDocument.revision_id == revision_id,
            RevisionDocument.id.in_(ids),
        )
    ).all()
    status_by_id = {}
    included = {}
    processing_ids = []
    pre_run_dates = {}
    for (
        association,
        processing_id,
        has_image,
        operation_id,
        preparing,
        outcome,
        date,
    ) in associations:
        reason = None
        if association.status != "INCLUDED":
            reason = "REMOVED"
        else:
            included[association.document_id] = association.id
            if processing_id:
                processing_ids.append(processing_id)
            if read_only:
                reason = "READ_ONLY"
            elif not unified and association.document_type == "SINGLE_LINE_DIAGRAM":
                reason = "TOPOLOGY_DEFERRED"
            elif not processing_id:
                reason = "PROCESSING_REQUIRED"
            elif not unified and not has_image:
                reason = "NO_PAGE_ARTIFACTS"
        if date:
            pre_run_dates[association.id] = date
        status_by_id[association.id] = DocumentExtractionStatus(
            revision_document_id=association.id,
            processing_run_id=processing_id if association.status == "INCLUDED" else None,
            ineligible_reason=reason,
            pre_admission_outcome=outcome if reason != "REMOVED" else None,
            pending_operation=(
                PendingOperation(id=operation_id, preparing=bool(preparing))
                if operation_id and reason != "REMOVED"
                else None
            ),
        )

    if not included:
        return [status_by_id[id_] for id_ in dict.fromkeys(ids) if id_ in status_by_id]

    run = ExtractionRun
    document_profile = run.profile_version == UNIFIED_PROFILE.key
    order = (run.created_at.desc(), run.id.desc())

    def result_columns():
        return (
            func.jsonb_array_length(run.selected_pages).label("requested_pages"),
            run.pages_processed.label("pages_succeeded"),
            *(
                case(
                    (
                        document_profile,
                        select(func.count())
                        .select_from(table)
                        .where(table.c.run_id == run.id)
                        .correlate(run)
                        .scalar_subquery(),
                    ),
                    else_=select(func.count(Candidate.id))
                    .where(Candidate.run_id == run.id, Candidate.kind == kind)
                    .correlate(run)
                    .scalar_subquery(),
                ).label(label)
                for kind, label, table in (
                    ("EQUIPMENT", "equipment_count", OCCURRENCES),
                    ("ATTRIBUTE", "attribute_count", CLAIMS),
                )
            ),
        )

    has_candidates = or_(
        exists().where(Candidate.run_id == run.id),
        exists().where(OCCURRENCES.c.run_id == run.id),
    )
    active = run.status.in_(("PENDING", "RUNNING"))
    plan_status = (
        select(PLANS.c.manifest["status"].astext)
        .where(PLANS.c.run_id == run.id)
        .correlate(run)
        .scalar_subquery()
    )
    recognized = exists().where(
        RESULTS.c.run_id == run.id,
        RESULTS.c.stage == "EQUIPMENT_RECOGNITION",
        RESULTS.c.status != "invalid",
    )
    held = exists().where(
        ExtractionWorkUnit.run_id == run.id, ExtractionWorkUnit.error_code.in_(HOLD_CODES)
    )
    partial_admission = exists().where(RESULTS.c.run_id == run.id, RESULTS.c.status == "partial")
    document_phase = case(
        (
            document_profile,
            case(
                (
                    active,
                    case(
                        (plan_status.is_not(None), "extracting"),
                        (recognized, "routing"),
                        else_="recognizing",
                    ),
                ),
                (and_(run.status == "FAILED", held), "blocked"),
                (and_(run.status == "COMPLETED", plan_status == "blocked"), "blocked"),
                (and_(run.status == "COMPLETED", plan_status == "empty"), "empty"),
                (
                    and_(
                        run.status == "COMPLETED", or_(plan_status == "partial", partial_admission)
                    ),
                    "partial",
                ),
            ),
        ),
    )
    published = and_(run.execution_purpose == "EXTRACTION", has_candidates)
    empty = and_(run.execution_purpose == "EXTRACTION", run.status == "COMPLETED", ~has_candidates)
    direct = run.profile_version == "phase-65-direct-v1"
    scoped = (
        select(
            run.id,
            run.document_id,
            run.status,
            run.processing_run_id,
            run.created_at,
            PROFILE_KEY.label("profile_key"),
            document_phase.label("document_phase"),
            run.execution_purpose,
            *result_columns(),
            active.label("active"),
            published.label("populated"),
            and_(empty, ~direct).label("recognition_empty"),
            and_(empty, direct).label("attributes_empty"),
            func.row_number()
            .over(partition_by=(run.document_id, run.execution_purpose), order_by=order)
            .label("attempt_rank"),
            func.row_number()
            .over(
                partition_by=(run.document_id, published),
                order_by=(active, *order),
            )
            .label("populated_rank"),
            func.row_number()
            .over(
                partition_by=(run.document_id, or_(published, empty)),
                order_by=(active, *order),
            )
            .label("result_rank"),
        )
        .join(RunExecution, RunExecution.run_id == run.id)
        .where(
            run.document_id.in_(included),
            or_(run.context_revision_id.is_(None), run.context_revision_id == revision_id),
            or_(
                and_(run.execution_purpose == PURPOSE, run.processing_run_id.in_(processing_ids)),
                run.execution_purpose == "EXTRACTION",
            ),
        )
        .subquery()
    )
    rows = session.execute(
        select(scoped)
        .where(
            or_(
                scoped.c.attempt_rank == 1,
                and_(scoped.c.active, scoped.c.execution_purpose == "EXTRACTION"),
                and_(scoped.c.populated, scoped.c.populated_rank == 1),
                and_(
                    or_(scoped.c.populated, scoped.c.recognition_empty, scoped.c.attributes_empty),
                    scoped.c.result_rank == 1,
                ),
            )
        )
        .order_by(scoped.c.created_at.desc(), scoped.c.id.desc())
    ).all()
    summaries = document_run_summaries(
        session, {row.id: row.status for row in rows if row.profile_key == UNIFIED_PROFILE.key}
    )
    for row in rows:
        status = status_by_id[included[row.document_id]]
        value = RegisterRun.model_validate(row)
        value.document_summary = summaries.get(row.id)
        if row.execution_purpose == PURPOSE:
            status.enrichment = value
            continue
        runs = status.extraction
        if row.attempt_rank == 1:
            runs.latest_attempt = value
            if pre_run_dates.get(status.revision_document_id, row.created_at) <= row.created_at:
                status.pre_admission_outcome = None
        if row.active:
            runs.active_runs.append(value)
        if row.result_rank == 1 and (
            row.populated or row.recognition_empty or row.attributes_empty
        ):
            runs.effective_result = value
        if row.populated and row.populated_rank == 1:
            runs.previous_populated_result = value
    for status in status_by_id.values():
        runs = status.extraction
        if not (
            runs.effective_result
            and (runs.effective_result.recognition_empty or runs.effective_result.attributes_empty)
        ):
            runs.previous_populated_result = None

    return [status_by_id[id_] for id_ in dict.fromkeys(ids) if id_ in status_by_id]
