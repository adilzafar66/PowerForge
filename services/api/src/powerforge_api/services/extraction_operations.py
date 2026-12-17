"""Scoped operation read models. Only live included items expose source and run details."""

from sqlalchemy import select

from powerforge_document_processing.models import Document, RevisionDocument
from powerforge_extraction.controls import RunExecution
from powerforge_extraction.dependencies import latest_units, retryable_keys
from powerforge_extraction.extraction_profile import provider_available
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.operation_models import UNKNOWN_PROVIDER_OUTCOME
from powerforge_extraction.operation_plan import OperationPolicy, PlannedDocument
from powerforge_extraction.operations import (
    RESUMABLE_OPERATION_REASONS,
    child_runs,
    included,
    items_for,
)
from powerforge_extraction.orchestration import ACTIVE
from powerforge_extraction.profiles import read_profile
from powerforge_extraction.stage_execution import StageResult


def describe_run(session, run, settings, can_write):
    units = session.scalars(
        select(ExtractionWorkUnit).where(ExtractionWorkUnit.run_id == run.id)
    ).all()
    control = session.get(RunExecution, run.id)
    enabled = provider_available(settings, run.provider)
    try:
        profile = read_profile(control.configuration) if control else None
    except ValueError:
        profile = None
        enabled = False
    keys = retryable_keys(units, profile.max_attempts) if profile else set()
    latest = list(latest_units(units).values())
    finished_pages = {
        unit.page_numbers[0]
        for unit in latest
        if unit.stage == "ATTRIBUTE_EXTRACTION"
        and unit.status in {"COMPLETED", "FAILED", "CANCELLED"}
    }
    stages = []
    for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
        page_attempts = [unit for unit in latest if unit.stage == stage]
        if page_attempts:
            stages.append(
                {
                    "stage": stage,
                    "completed": sum(unit.status == "COMPLETED" for unit in page_attempts),
                    "failed": sum(unit.status == "FAILED" for unit in page_attempts),
                    "active": sum(unit.status == "RUNNING" for unit in page_attempts),
                    "total": len(page_attempts),
                }
            )
    return {
        "run_id": run.id,
        "status": run.status,
        "error_code": run.error_code,
        "attempts": len(units),
        "pages_succeeded": run.pages_processed,
        "pages_finished": len(finished_pages),
        "stage_progress": stages,
        "retry_targets": [
            {
                "page_id": unit.execution_metadata["source_page_id"],
                "page_number": unit.page_numbers[0],
                "stage": unit.stage,
                "expected_attempt": unit.attempt_number,
                "unknown_provider_outcome": unit.error_code == UNKNOWN_PROVIDER_OUTCOME,
            }
            for unit in latest_units(units).values()
            if run.provider != "local"
            and unit.unit_key in keys
            and unit.error_code != "PREREQUISITE_FAILED"
        ],
        "stage_outcomes": [
            {"page_id": row.document_page_id, "stage": row.stage, "outcome": row.outcome}
            for row in session.scalars(select(StageResult).where(StageResult.run_id == run.id))
        ]
        if run.provider != "local"
        else [],
        "unknown_provider_outcome": any(
            unit.error_code == UNKNOWN_PROVIDER_OUTCOME for unit in latest_units(units).values()
        ),
        "can_retry": bool(
            can_write
            and enabled
            and keys
            and run.status in {"FAILED", "PARTIALLY_COMPLETED"}
            and control.calls_admitted < control.configuration["max_calls"]
        ),
    }


def pending_step(status):
    return {
        "run_id": None,
        "status": status,
        "error_code": None,
        "attempts": 0,
        "pages_succeeded": 0,
        "pages_finished": 0,
        "stage_progress": [],
        "retry_targets": [],
        "stage_outcomes": [],
        "unknown_provider_outcome": False,
        "can_retry": False,
    }


def item_status(layout, extraction, blocked, cancelled):
    statuses = [extraction["status"]]
    if "RUNNING" in statuses or layout["status"] == "RUNNING":
        return "RUNNING"
    if "PENDING" in statuses or layout["status"] == "PENDING":
        return "QUEUED"
    if all(status == "COMPLETED" for status in statuses):
        return "COMPLETED"
    if any(status in {"COMPLETED", "PARTIALLY_COMPLETED"} for status in statuses):
        return "PARTIAL"
    if cancelled or all(status == "CANCELLED" for status in statuses):
        return "CANCELLED"
    if not extraction["run_id"] and layout["status"] in {"FAILED", "PARTIALLY_COMPLETED"}:
        return "FAILED"
    if blocked:
        return "BLOCKED"
    if any(status in {"FAILED", "CANCELLED"} for status in statuses):
        return "FAILED"
    return "QUEUED"


def operation_status(states, cancelled):
    if "RUNNING" in states:
        return "RUNNING"
    if "QUEUED" in states:
        return "QUEUED"
    if states and all(state == "COMPLETED" for state in states):
        return "COMPLETED"
    if cancelled:
        return "CANCELLED"
    if any(state in {"COMPLETED", "PARTIAL"} for state in states):
        return "PARTIAL"
    if "BLOCKED" in states:
        return "BLOCKED"
    return "FAILED" if "FAILED" in states else "CANCELLED"


def operation_detail(session, settings, operation, *, can_write):
    policy = OperationPolicy.model_validate(operation.policy)
    rows = items_for(session, operation)
    associations = {
        row.id: row
        for row in session.scalars(
            select(RevisionDocument).where(
                RevisionDocument.id.in_([item.revision_document_id for item in rows])
            )
        )
    }
    visible = [
        item
        for item in rows
        if included(associations.get(item.revision_document_id), operation, item)
    ]
    documents = {
        row.id: row.original_filename
        for row in session.scalars(
            select(Document).where(Document.id.in_([item.document_id for item in visible]))
        )
    }
    runs = child_runs(session, visible)
    cancelled = operation.cancel_requested_at is not None
    descriptions = {
        run_id: describe_run(session, run, settings, can_write and not cancelled)
        for run_id, run in runs.items()
        if run.context_revision_id in (None, operation.revision_id)
    }
    can_cancel = False
    items = []
    for item in visible:
        planned = PlannedDocument.model_validate(item.selection)
        layout = descriptions.get(item.layout_run_id)
        local_ready = all(page.spatial_result_id for page in planned.pages)
        layout_blocked = layout and layout["status"] not in (*ACTIVE, "COMPLETED")
        blocked = item.blocked_reason or ("PREPARATION_UNSUCCESSFUL" if layout_blocked else None)
        item_cancelled = cancelled or item.cancel_requested_at is not None
        waiting = "CANCELLED" if item_cancelled else "BLOCKED" if blocked else "WAITING"
        if layout is None:
            layout = pending_step("REUSED" if local_ready else waiting)
        extraction = descriptions.get(item.extraction_run_id, pending_step(waiting))
        if item_cancelled:
            layout = {**layout, "can_retry": False}
            extraction = {**extraction, "can_retry": False}
        item_can_cancel = (
            can_write
            and waiting == "WAITING"
            and (not extraction["run_id"] or extraction["status"] in ACTIVE)
        )
        if item.cancel_requested_at and not item.owns_extraction:
            # The shared run has its own progress and lifecycle outside this item.
            extraction = {
                **extraction,
                "status": "CANCELLED",
                "stage_progress": [],
                "stage_outcomes": [],
                "pages_finished": 0,
                "pages_succeeded": 0,
            }
        can_cancel |= item_can_cancel
        items.append(
            {
                "revision_document_id": item.revision_document_id,
                "filename": documents[item.document_id],
                "processing_run_id": item.processing_run_id,
                "pages": planned.selection.pages,
                "force_ocr_pages": planned.selection.force_ocr_pages,
                "route": planned.route or "STANDARD",
                "routing_reason": planned.routing_reason,
                "reviewed_classification": planned.reviewed_classification,
                "first_pass_calls": planned.first_pass_calls,
                "maximum_provider_admissions": planned.maximum_provider_admissions,
                "status": "CANCELLED"
                if item.cancel_requested_at
                or (cancelled and (not extraction["run_id"] or extraction["status"] in ACTIVE))
                else item_status(layout, extraction, blocked, cancelled),
                "can_cancel": item_can_cancel,
                "blocked_reason": blocked,
                "can_resume": can_write
                and not item_cancelled
                and not item.extraction_run_id
                and item.blocked_reason in RESUMABLE_OPERATION_REASONS,
                "layout": layout,
                "extraction": extraction,
            }
        )
    unavailable = len(rows) - len(visible)
    return {
        "id": operation.id,
        "created_at": operation.created_at,
        "status": operation_status(
            [item["status"] for item in items] + ["BLOCKED"] * unavailable, cancelled
        ),
        "cancel_requested": cancelled,
        "can_cancel": can_write and can_cancel,
        "mode": policy.mode,
        "provider_admissions": policy.provider_admissions,
        "unavailable_sources": unavailable,
        "items": items,
    }
