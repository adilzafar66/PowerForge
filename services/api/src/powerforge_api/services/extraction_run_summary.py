"""Read-side summaries of extraction runs for the document register and Run Logs."""

from collections import defaultdict

from sqlalchemy import and_, cast, func, select
from sqlalchemy.dialects.postgresql import JSONPATH

from powerforge_api.schemas.extraction import DocumentRunSummary
from powerforge_extraction.orchestration.dispatch import (
    DISPATCH,
    HOLD_CODES,
)
from powerforge_extraction.orchestration.recovery import current_provider_jobs
from powerforge_extraction.persistence.enums import ExtractionRunStatus as RunStatus
from powerforge_extraction.persistence.enums import WorkUnitStatus as UnitStatus
from powerforge_extraction.persistence.models import ExtractionWorkUnit
from powerforge_extraction.persistence.relations import (
    BATCH_OWNERS,
    PLANS,
    RESULTS,
)

ENGINEERING_HOLDS = {
    "unresolved_supply",
    "unresolved_equipment_type",
    "no_usable_sources",
    "missing_group_quantity",
}
OPERATIONAL_HOLDS = HOLD_CODES | {"SOURCE_UNAVAILABLE"}


def _assertion_rejection_count(diagnostics):
    return func.jsonb_array_length(
        func.jsonb_path_query_array(
            diagnostics, cast('$[*] ? (@.ordinal.type() == "number")', JSONPATH)
        )
    )


def document_run_summaries(session, statuses):
    if not statuses:
        return {}
    plans = dict(
        session.execute(
            select(PLANS.c.run_id, PLANS.c.manifest).where(PLANS.c.run_id.in_(list(statuses)))
        ).all()
    )
    work = ExtractionWorkUnit
    batch_rejections = (
        select(
            BATCH_OWNERS.c.work_unit_id,
            func.sum(_assertion_rejection_count(BATCH_OWNERS.c.diagnostics)).label("rejected"),
            func.bool_or(BATCH_OWNERS.c.status == "invalid").label("invalid_owner"),
        )
        .where(BATCH_OWNERS.c.run_id.in_(list(statuses)))
        .group_by(BATCH_OWNERS.c.work_unit_id)
        .subquery()
    )
    jobs = defaultdict(list)
    for job in session.execute(
        select(
            work.run_id,
            work.unit_key,
            work.stage,
            work.status,
            work.error_code,
            RESULTS.c.status.label("admission"),
            _assertion_rejection_count(RESULTS.c.diagnostics).label("assertion_diagnostics"),
            func.jsonb_array_length(RESULTS.c.unresolved).label("unresolved"),
            batch_rejections.c.rejected,
            batch_rejections.c.invalid_owner,
        )
        .outerjoin(RESULTS, RESULTS.c.work_unit_id == work.id)
        .outerjoin(batch_rejections, batch_rejections.c.work_unit_id == work.id)
        .where(work.run_id.in_(list(statuses)))
    ):
        jobs[job.run_id].append(job)
    return {
        run_id: _summarize(status, plans.get(run_id, {}), jobs[run_id])
        for run_id, status in statuses.items()
    }


def _summarize(status, manifest, jobs):
    jobs = current_provider_jobs(manifest, jobs)
    decisions = manifest.get("decisions", ())
    route_holds = [
        row
        for row in decisions
        if row["disposition"] == "held" and row["reason"] not in ENGINEERING_HOLDS
    ]
    review = sum(
        row["disposition"] in {"routed", "held"}
        and (
            row["reason"] in ENGINEERING_HOLDS
            or bool((row.get("occurrence") or {}).get("uncertainties"))
        )
        for row in decisions
    )
    recognition = next((job for job in jobs if job.stage == "EQUIPMENT_RECOGNITION"), None)
    extraction = [job for job in jobs if job.stage == "ATTRIBUTE_EXTRACTION"]
    completed = sum(job.status == UnitStatus.COMPLETED for job in extraction)
    held = sum(
        job.status == UnitStatus.FAILED and job.error_code in OPERATIONAL_HOLDS
        for job in extraction
    )
    failed = sum(job.status == UnitStatus.FAILED for job in extraction) - held
    incomplete_batch = any(
        job.status == UnitStatus.COMPLETED and job.invalid_owner for job in extraction
    )
    partial = any(job.admission == "partial" for job in jobs)
    rejected = sum(
        job.rejected if job.rejected is not None else job.assertion_diagnostics or 0
        for job in extraction
    )
    outcome = None
    if status == RunStatus.CANCELLED:
        outcome = "CANCELLED"
    elif status not in {RunStatus.PENDING, RunStatus.RUNNING}:
        if not recognition or recognition.status != UnitStatus.COMPLETED:
            outcome = (
                "BLOCKED"
                if recognition and recognition.error_code in OPERATIONAL_HOLDS
                else "FAILED"
            )
        elif completed and (failed or incomplete_batch or held or route_holds):
            outcome = "PARTIALLY_COMPLETED"
        elif failed:
            outcome = "FAILED"
        elif held or route_holds:
            outcome = "BLOCKED"
        elif rejected:
            outcome = "COMPLETED_WITH_WARNINGS"
        else:
            outcome = "COMPLETED" if status == RunStatus.COMPLETED else status.value
    return DocumentRunSummary(
        outcome=outcome,
        recognition_status=recognition.status if recognition else None,
        eligible_equipment=sum(row["disposition"] == "routed" for row in decisions)
        + len(route_holds),
        review_equipment=review,
        excluded_equipment=sum(row["disposition"] == "excluded" for row in decisions),
        unresolved_notes=(recognition.unresolved or 0) if recognition else 0,
        extraction_requests=len(extraction),
        completed_requests=completed,
        failed_requests=failed,
        held_requests=held,
        operational_holds=len(route_holds),
        partial_admission=partial,
        rejected_assertions=rejected,
        issues=sorted(
            {job.error_code for job in jobs if job.error_code and job.status == UnitStatus.FAILED}
            | {row["reason"] for row in route_holds}
            | ({"INVALID_BATCH_OWNER"} if incomplete_batch else set())
        ),
    )


def document_cost(session, run_id):
    return session.execute(
        select(
            func.sum(DISPATCH.c.settled_usd),
            func.count().filter(
                and_(DISPATCH.c.settled_usd.is_(None), DISPATCH.c.reserved_usd > 0)
            ),
        )
        .select_from(
            DISPATCH.join(ExtractionWorkUnit, ExtractionWorkUnit.id == DISPATCH.c.work_unit_id)
        )
        .where(ExtractionWorkUnit.run_id == run_id)
    ).one()
