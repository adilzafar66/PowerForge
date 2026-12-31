"""Recover interrupted document work, route admitted inventory and summarize progress."""

import logging
from datetime import timedelta
from decimal import Decimal
from time import monotonic

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from powerforge_document_processing.models import Document, RevisionDocument
from powerforge_document_processing.storage.base import StorageError
from powerforge_extraction.audit.receipts import _load_response, _receipt_key
from powerforge_extraction.configuration.profile import PROFILE
from powerforge_extraction.configuration.stage_models import (
    ATTRIBUTES,
    pinned_stage,
)
from powerforge_extraction.configuration.versions import BATCH_VERSION, WORKFLOW_VERSION
from powerforge_extraction.orchestration.authorization import now
from powerforge_extraction.orchestration.dispatch import (
    ACTIVE,
    HOLD_CODES,
    UNIT_ACTIVE,
    UNKNOWN,
    UNSENT_EXPIRED,
    _admission_lock,
    _allowed,
    _binding,
    _close_unsent,
    _dispatch_lock,
    _fail,
    _ledger,
    _request,
    _settle,
    _settlement,
    _update_ledger,
    exposure,
)
from powerforge_extraction.orchestration.launch import (
    enqueue_attempt,
    still_in_scope,
)
from powerforge_extraction.orchestration.requests import (
    TransportLimits,
)
from powerforge_extraction.persistence.controls import (
    RunExecution,
)
from powerforge_extraction.persistence.enums import ExtractionRunStatus as RS
from powerforge_extraction.persistence.enums import WorkUnitStatus as US
from powerforge_extraction.persistence.models import (
    ExtractionRun,
    ExtractionWorkUnit,
)
from powerforge_extraction.persistence.operations import (
    ExtractionOperation,
    OperationItem,
)
from powerforge_extraction.persistence.relations import (
    BATCH_OWNERS,
)
from powerforge_extraction.persistence.results import read_plan
from powerforge_extraction.persistence.workflow import (
    read_recognition,
    seal_plan,
)
from powerforge_extraction.sources.cache import load_source
from powerforge_extraction.sources.document import digest

logger = logging.getLogger(__name__)


def _recover_unit(factory, storage, settings, audit_factory, unit_id):
    with factory() as session:
        binding = _binding(session, unit_id)
        work, _, _, operation, delivery = binding
        record = _ledger(session, unit_id)
        if work.status == US.PENDING:
            expired_count = (
                record
                and record["input_tokens"] is None
                and record["count_deadline"] <= now(session)
            )
            if not expired_count:
                return
        elif (
            not record
            or record["reserved_usd"] is None
            or record["settled_usd"] is not None
            or (work.status not in (US.RUNNING, US.FAILED, US.CANCELLED))
        ):
            return
        else:
            expired_count = False
            raw, request = None, None
            token = delivery.token
            if delivery.provider_started_at is not None:
                days = operation.policy["transport"]["retention_days"]
                try:
                    # Billing recovery requires no original source or rerendering.
                    raw = _load_response(
                        audit_factory(work.stage, days), _receipt_key(work, operation)
                    )
                except (StorageError, ValueError, OSError, RuntimeError):
                    # Keep the reservation until a receipt or independent settlement is available.
                    pass
            elif work.lease_expires_at > now(session):
                return
            if (
                raw is not None
                and work.status == US.RUNNING
                and work.lease_expires_at > now(session)
                and _allowed(session, settings, binding)
            ):
                try:
                    request = _request(session, storage, binding)
                except (StorageError, ValueError, OSError, RuntimeError):
                    pass
    with factory.begin() as session:
        if not _dispatch_lock(session, unit_id):
            return
        _admission_lock(session)
        binding = _binding(session, unit_id, lock=True)
        work, _, _, operation, delivery = binding
        record = _ledger(session, unit_id)
        timestamp = now(session)
        if expired_count:
            if work.status == US.PENDING and record["input_tokens"] is None:
                _fail(work, timestamp, "INPUT_COUNT_INTERRUPTED")
            return
        if not record or record["settled_usd"] is not None or not record["reserved_usd"]:
            return
        if raw is not None:
            try:
                _, cost = _settlement(raw, record, pinned_stage(operation.policy, work.stage))
            except (ValueError, RecursionError):
                if work.status == US.RUNNING:
                    _fail(work, timestamp, UNKNOWN)
                return
            if request is not None:
                _settle(session, settings, unit_id, request, raw, token)
            else:
                _update_ledger(
                    session,
                    unit_id,
                    settled_usd=cost,
                    response_sha256=digest(raw),
                    reconciliation="Late retained response settled without publication",
                )
                if work.status == US.RUNNING:
                    _fail(work, timestamp, "RETAINED_RESPONSE_NOT_PUBLISHED")
        elif work.status == US.RUNNING and work.lease_expires_at <= timestamp:
            if delivery.provider_started_at is None:
                _close_unsent(session, work, timestamp, UNSENT_EXPIRED)
            else:
                _fail(work, timestamp, UNKNOWN)


def reconcile_charge(
    session, operation_id, work_unit_id, *, verified_cost: Decimal, reference: str
):
    """Settle a terminal attempt from a verified final billing receipt."""
    if not _dispatch_lock(session, work_unit_id):
        raise ValueError("Cannot reconcile an active transport")
    _admission_lock(session)
    binding = _binding(session, work_unit_id, lock=True)
    if binding is None or binding[3].id != operation_id or binding[0].status != US.FAILED:
        raise ValueError("Reconciliation requires the operation's terminal attempt")
    entry = _ledger(session, work_unit_id)
    if (
        entry is None
        or entry["reserved_usd"] is None
        or not verified_cost.is_finite()
        or not 0 <= verified_cost <= entry["reserved_usd"]
        or not reference.strip()
    ):
        raise ValueError("Billing receipt does not fit the pinned exposure")
    if entry["settled_usd"] is not None:
        if entry["settled_usd"] != verified_cost or entry["reconciliation"] != reference:
            raise ValueError("Conflicting billing reconciliation")
        return
    _update_ledger(session, work_unit_id, settled_usd=verified_cost, reconciliation=reference)
    binding[3].next_check_at = now(session)


def _items(session, operation_id):
    return list(
        session.scalars(
            select(OperationItem)
            .where(OperationItem.operation_id == operation_id)
            .order_by(OperationItem.revision_document_id)
        )
    )


def _units(session, run_id):
    return list(
        session.scalars(
            select(ExtractionWorkUnit)
            .where(ExtractionWorkUnit.run_id == run_id)
            .order_by(ExtractionWorkUnit.id)
        )
    )


def current_provider_jobs(manifest, jobs):
    """Omit free count-only batch attempts replaced by the sealed individual requests."""
    batches = manifest.get("batches", ())
    if not batches:
        return jobs
    keys = {job.unit_key for job in jobs}
    controls = {
        row["unit"]["unit_id"]: "ATTRIBUTE_EXTRACTION:" + row["request_identity"]
        for row in manifest.get("units", ())
    }
    replaced = {
        batch["unit_key"]
        for batch in batches
        if all(controls[unit_id] in keys for unit_id in batch["unit_ids"])
    }
    return [job for job in jobs if job.unit_key not in replaced]


def _equipment_outcomes(session, run_id, manifest, jobs):
    batches = {row["unit_key"]: row for row in manifest.get("batches", ())}
    admissions = (
        dict(
            session.execute(
                select(BATCH_OWNERS.c.unit_id, BATCH_OWNERS.c.status).where(
                    BATCH_OWNERS.c.run_id == run_id
                )
            ).all()
        )
        if batches
        else {}
    )
    outcomes = []
    for job in jobs:
        batch = batches.get(job.unit_key)
        if batch is None:
            outcomes.append((job.status, job.error_code))
        elif job.status == US.COMPLETED:
            outcomes.extend(
                (US.COMPLETED, None)
                if admissions.get(member) in {"completed", "partial"}
                else (US.FAILED, "INVALID_BATCH_OWNER")
                for member in batch["unit_ids"]
            )
        else:
            outcomes.extend((job.status, job.error_code) for _ in batch["unit_ids"])
    return outcomes


def _progress(session, storage, settings, operation, item, *, trigger):
    if item.extraction_run_id is None:
        return
    run = session.get(ExtractionRun, item.extraction_run_id, with_for_update=True)
    if run.status not in ACTIVE:
        return
    units = _units(session, run.id)
    if (
        operation.policy["profile_fingerprint"] != PROFILE.fingerprint
        or not still_in_scope(session, operation, item)
        or operation.policy.get("attribute_batching") != BATCH_VERSION
    ):
        item.cancel_requested_at = item.cancel_requested_at or now(session)
    cancelled = operation.cancel_requested_at or item.cancel_requested_at
    if cancelled:
        control = session.get(RunExecution, run.id)
        control.cancel_requested_at = control.cancel_requested_at or now(session)
        for work in units:
            if work.status == US.PENDING:
                _fail(work, now(session), "EXTRACTION_CANCELLED", cancel=True)
        # Terminal runs cannot contain active jobs. The control worker disables autoflush.
        session.flush()
    elif read_plan(session, run.id) is None and read_recognition(session, run.id) is not None:
        recognized_at = next(
            (
                work.finished_at
                for work in units
                if work.stage == "EQUIPMENT_RECOGNITION" and work.status == US.COMPLETED
            ),
            None,
        )
        wait_ms = (
            max(0, round((now(session) - recognized_at).total_seconds() * 1000))
            if recognized_at is not None
            else None
        )
        start = monotonic()
        source = load_source(session, storage, run.id, allow_missing=True)
        loaded = monotonic()
        plan = seal_plan(
            session,
            run.id,
            source,
            limits=TransportLimits(**operation.policy["transport"]["limits"]),
            configuration=pinned_stage(operation.policy, ATTRIBUTES),
        )
        planned = monotonic()
        batches = read_plan(session, run.id)["manifest"].get("batches", ())
        batched = {unit_id for batch in batches for unit_id in batch["unit_ids"]}
        units.extend(
            enqueue_attempt(session, run, request.unit.unit_id)
            for request in plan.requests
            if request.unit.unit_id not in batched
        )
        units.extend(enqueue_attempt(session, run, batch_id=batch["batch_id"]) for batch in batches)
        logger.info(
            "attribute extraction planned",
            extra={
                "run_id": run.id,
                "operation_id": operation.id,
                "trigger": trigger,
                "recognition_wait_ms": wait_ms,
                "source_load_ms": round((loaded - start) * 1000),
                "planning_ms": round((planned - loaded) * 1000),
                "enqueue_records_ms": round((monotonic() - planned) * 1000),
            },
        )
    plan_record = read_plan(session, run.id)
    manifest = plan_record["manifest"] if plan_record else {}
    units = current_provider_jobs(manifest, units)
    completed = [work for work in units if work.status == US.COMPLETED]
    run.units_total = len(units)
    run.units_completed = len(completed)
    run.pages_processed = len({page for work in completed for page in work.page_numbers})
    if any(work.status in UNIT_ACTIVE for work in units):
        return
    # Read the clock before setting terminal state, so ORM autoflush cannot split the update.
    finished_at = now(session)
    if cancelled:
        run.status, run.error_code = RS.CANCELLED, "EXTRACTION_CANCELLED"
    elif completed and len(completed) == len(units):
        if any(
            status == US.FAILED
            for status, _ in _equipment_outcomes(
                session,
                run.id,
                manifest,
                [work for work in units if work.stage == "ATTRIBUTE_EXTRACTION"],
            )
        ):
            run.status, run.error_code = RS.PARTIALLY_COMPLETED, "UNSUCCESSFUL_WORK_UNITS"
            run.finished_at = finished_at
            return
        run.status = RS.COMPLETED
        # A completed request stream may still contain held routes or partial admission.
        if manifest.get("status") in {"partial", "blocked"}:
            run.error_code = "ROUTING_ISSUES"
    elif completed:
        run.status, run.error_code = RS.PARTIALLY_COMPLETED, "UNSUCCESSFUL_WORK_UNITS"
    else:
        run.status, run.error_code = RS.FAILED, "RECOGNITION_DID_NOT_COMPLETE"
    run.finished_at = finished_at


def advance_operation(factory, storage, settings, operation_id, *, trigger="notification"):
    """Advance committed work using the same operation lock for both wake-ups and recovery."""
    with factory.begin() as session:
        operation = session.get(ExtractionOperation, operation_id, with_for_update=True)
        if (
            operation is None
            or operation.policy.get("workflow") != WORKFLOW_VERSION
            or operation.next_check_at is None
        ):
            return
        items = _items(session, operation_id)
        for item in items:
            try:
                with session.begin_nested():
                    _progress(session, storage, settings, operation, item, trigger=trigger)
            except StorageError:
                # A missing source is held visibly, with the admitted inventory retained.
                item.blocked_reason = "ROUTING_SOURCE_UNAVAILABLE"
        pending = any(
            session.get(ExtractionRun, item.extraction_run_id).status in ACTIVE
            for item in items
            if item.extraction_run_id is not None
        )
        _, outstanding = exposure(session, operation_id)
        if not pending and not outstanding:
            operation.next_check_at = None
        elif trigger == "periodic":
            # A stream of duplicate notifications must not postpone receipt recovery.
            operation.next_check_at = now(session) + timedelta(
                seconds=settings.extraction_recovery_interval_seconds
            )


def reconcile(factory, storage, settings, audit_factory, limit=20):
    """Recover receipts, resume local routing, then close settled operations."""
    with factory() as session:
        due = list(
            session.scalars(
                select(ExtractionOperation.id)
                .where(
                    ExtractionOperation.policy["workflow"].astext == WORKFLOW_VERSION,
                    ExtractionOperation.next_check_at <= now(session),
                )
                .order_by(ExtractionOperation.next_check_at, ExtractionOperation.id)
                .limit(limit)
            )
        )
    for operation_id in due:
        with factory() as session:
            unit_ids = list(
                session.scalars(
                    select(ExtractionWorkUnit.id)
                    .join(
                        OperationItem,
                        OperationItem.extraction_run_id == ExtractionWorkUnit.run_id,
                    )
                    .where(OperationItem.operation_id == operation_id)
                )
            )
        for unit_id in unit_ids:
            try:
                _recover_unit(factory, storage, settings, audit_factory, unit_id)
            except (SQLAlchemyError, ValueError, RecursionError):
                # Roll back a failed receipt settlement without skipping other attempts.
                continue
        advance_operation(factory, storage, settings, operation_id, trigger="periodic")


def detail(session, operation):
    spent, outstanding = exposure(session, operation.id)
    items = []
    for item in _items(session, operation.id):
        source = session.get(RevisionDocument, item.revision_document_id)
        if source is None or source.status != "INCLUDED":
            continue
        document = session.get(Document, item.document_id)
        metadata = {
            "revision_document_id": item.revision_document_id,
            "filename": document.original_filename,
            "processing_run_id": item.processing_run_id,
            "cancel_requested": bool(item.cancel_requested_at),
        }
        if item.extraction_run_id is None:
            items.append(
                {
                    **metadata,
                    "run_id": None,
                    "phase": "blocked",
                    "blocked_reason": item.blocked_reason,
                    "selected_pages": item.selection["pages"],
                    "eligible_units": 0,
                    "settled": 0,
                }
            )
            continue
        run = session.get(ExtractionRun, item.extraction_run_id)
        plan = read_plan(session, run.id)
        inventory = read_recognition(session, run.id)
        occurrences = inventory.occurrences if inventory else ()
        manifest = plan["manifest"] if plan else {}
        units = current_provider_jobs(manifest, _units(session, run.id))
        recognition_job = next(work for work in units if work.stage == "EQUIPMENT_RECOGNITION")
        extraction_jobs = [work for work in units if work.stage == "ATTRIBUTE_EXTRACTION"]
        outcomes = _equipment_outcomes(session, run.id, manifest, extraction_jobs)
        held = [work.error_code for work in units if work.error_code in HOLD_CODES]
        partial_admission = any(
            work.status == US.COMPLETED and work.output_counts.get("diagnostics", 0)
            for work in units
        )
        phase = run.status.value.lower()
        if run.status in ACTIVE:
            phase = "extracting" if plan else "routing" if inventory else "recognizing"
        elif run.status == RS.FAILED and held:
            phase = "blocked"
        elif run.status == RS.COMPLETED and plan:
            route_status = plan["manifest"]["status"]
            if route_status in {"blocked", "empty"}:
                phase = route_status
            elif route_status == "partial" or partial_admission:
                phase = "partial"
        items.append(
            {
                **metadata,
                "run_id": run.id,
                "phase": phase,
                "inventory_count": len(occurrences) if inventory else None,
                "individual_count": sum(row.kind == "individual" for row in occurrences)
                if inventory
                else None,
                "group_quantities": [row.quantity for row in occurrences if row.kind == "group"],
                "eligible_units": len(plan["manifest"]["units"]) if plan else None,
                "shared_units": sum(
                    row["unit"]["kind"] == "common_configuration"
                    for row in plan["manifest"]["units"]
                )
                if plan
                else None,
                "dispatch_holds": held,
                "routing_holds": sum(
                    d["disposition"] == "held" for d in plan["manifest"]["decisions"]
                )
                if plan
                else None,
                "settled": sum(work.status not in UNIT_ACTIVE for work in units),
                "recognition_status": recognition_job.status,
                "batched_extraction": bool(manifest.get("batches")),
                "extraction_settled": sum(status not in UNIT_ACTIVE for status, _ in outcomes),
                "extraction_completed": sum(status == US.COMPLETED for status, _ in outcomes),
                "extraction_failed": sum(
                    status == US.FAILED and error not in HOLD_CODES for status, error in outcomes
                ),
                "failed_jobs": sum(
                    work.status == US.FAILED and work.error_code not in HOLD_CODES for work in units
                ),
                "errors": [work.error_code for work in units if work.error_code],
                "blocked_reason": item.blocked_reason,
                "selected_pages": item.selection["pages"],
            }
        )
    return {
        "id": operation.id,
        "created_at": operation.created_at,
        "workflow": operation.policy["workflow"],
        "items": items,
        "phase": "awaiting_reconciliation"
        if outstanding
        and all(item["phase"] not in {"extracting", "routing", "recognizing"} for item in items)
        else "active"
        if operation.next_check_at
        else "settled",
        "ceiling_usd": operation.policy["ceiling_usd"],
        "settled_usd": str(spent),
        "reserved_usd": str(outstanding),
        "remaining_usd": str(Decimal(operation.policy["ceiling_usd"]) - spent - outstanding),
        "cancel_requested": bool(operation.cancel_requested_at),
    }
