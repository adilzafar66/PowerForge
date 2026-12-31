"""Database-authoritative execution. Methods flush; callers own transactions/commits."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import exists, func, or_, select, text
from sqlalchemy.orm import Session, aliased

from powerforge_document_processing.models import (
    DocumentPage,
    PageArtifact,
)
from powerforge_extraction.configuration.local_profiles import (
    LocalSourceProfile,
    read_profile,
)
from powerforge_extraction.errors import (
    ErrorCode,
    ExtractionConflict,
    ExtractionError,
    ExtractionNotFound,
    LeaseLost,
)
from powerforge_extraction.orchestration.dependencies import (
    latest_units,
    retryable_keys,
)
from powerforge_extraction.orchestration.dispatch import ready_provider_delivery_ids
from powerforge_extraction.persistence.controls import (
    RunExecution,
    UnitExecution,
)
from powerforge_extraction.persistence.enums import ExtractionRunStatus as RS
from powerforge_extraction.persistence.enums import WorkUnitStatus as US
from powerforge_extraction.persistence.inputs import WorkUnitInput
from powerforge_extraction.persistence.models import (
    ExtractionRun,
    ExtractionWorkUnit,
)
from powerforge_extraction.persistence.work_units import ExtractionPersistence
from powerforge_shared.config import Settings

logger = logging.getLogger(__name__)
ACTIVE = (RS.PENDING, RS.RUNNING)
UNIT_ACTIVE = (US.PENDING, US.RUNNING)
TRANSIENT = {
    ErrorCode.TIMEOUT.value,
    ErrorCode.UNAVAILABLE.value,
    ErrorCode.RATE_LIMIT.value,
    ErrorCode.INTERRUPTED.value,
    ErrorCode.SOURCE_UNAVAILABLE.value,
    "OCR_TIMEOUT",
    "OCR_INTERRUPTED",
}


class Enqueue(Protocol):
    def enqueue(self, unit_id: UUID) -> None: ...

    def enqueue_source(self, unit_id: UUID) -> None: ...


@dataclass(frozen=True)
class Claim:
    run_id: UUID
    unit_id: UUID
    token: UUID
    profile: LocalSourceProfile
    unit_key: str
    attempt_number: int
    artifact_id: UUID
    document_page_id: UUID
    page_number: int
    storage_key: str
    artifact_type: str
    mime_type: str
    size_bytes: int
    sha256: str
    queue_wait_ms: int | None = None


def dependency_ready():
    """Correlated SQL gate so blocked deliveries cannot occupy the dispatch window."""
    upstream = aliased(ExtractionWorkUnit)
    key = ExtractionWorkUnit.execution_metadata["prerequisite_key"].astext
    return or_(
        key.is_(None),
        exists(
            select(upstream.id).where(
                upstream.run_id == ExtractionWorkUnit.run_id,
                upstream.unit_key == key,
                upstream.status == US.COMPLETED,
            )
        ).correlate(ExtractionWorkUnit),
    )


def blocked_dependency():
    upstream = aliased(ExtractionWorkUnit)
    key = ExtractionWorkUnit.execution_metadata["prerequisite_key"].astext
    return key.is_not(None) & ~exists(
        select(upstream.id).where(
            upstream.run_id == ExtractionWorkUnit.run_id,
            upstream.unit_key == key,
            upstream.status.in_((*UNIT_ACTIVE, US.COMPLETED)),
        )
    ).correlate(ExtractionWorkUnit)


class ExtractionCoordinator:
    def __init__(self, session: Session, settings: Settings) -> None:
        self.session, self.settings = session, settings
        self.persistence = ExtractionPersistence(session)

    def now(self) -> datetime:
        return self.session.scalar(select(func.clock_timestamp()))

    def _run(self, run_id: UUID) -> ExtractionRun:
        run = self.session.scalar(
            select(ExtractionRun)
            .where(ExtractionRun.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if run is None:
            raise ExtractionError("Extraction run not found")
        return run

    def _execution(self, run_id: UUID) -> RunExecution:
        row = self.session.get(RunExecution, run_id, populate_existing=True)
        if row is None:
            raise ExtractionConflict("Run has no pinned execution configuration")
        return row

    def _delivery(self, unit: ExtractionWorkUnit, available: datetime) -> None:
        self.session.add(
            UnitExecution(
                work_unit_id=unit.id,
                run_id=unit.run_id,
                unit_key=unit.unit_key,
                available_at=available,
                dispatch_after=available,
            )
        )
        self.session.flush()

    def _units(self, run_id: UUID) -> list[ExtractionWorkUnit]:
        return list(
            self.session.scalars(
                select(ExtractionWorkUnit)
                .where(ExtractionWorkUnit.run_id == run_id)
                .order_by(ExtractionWorkUnit.unit_key, ExtractionWorkUnit.attempt_number)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )

    def aggregate(self, run: ExtractionRun) -> None:
        units = self._units(run.id)
        latest = latest_units(units)
        for unit in latest.values():
            parent = unit.execution_metadata.get("prerequisite_key")
            if (
                unit.status == US.PENDING
                and parent
                and (
                    parent not in latest
                    or latest[parent].status not in (*UNIT_ACTIVE, US.COMPLETED)
                )
            ):
                unit.status, unit.error_code, unit.finished_at = (
                    US.FAILED,
                    ErrorCode.DEPENDENCY.value,
                    self.now(),
                )
        self.session.flush()
        if any(u.status in UNIT_ACTIVE for u in units):
            return
        required = {u.unit_key for u in units if u.required}
        success = {u.unit_key for u in units if u.required and u.status == US.COMPLETED}
        control = self._execution(run.id)
        run.status = (
            RS.CANCELLED
            if control.cancel_requested_at
            else (
                RS.COMPLETED
                if required and required == success
                else RS.PARTIALLY_COMPLETED
                if success
                else RS.FAILED
            )
        )
        run.finished_at = self.now()
        run.error_code = (
            None
            if run.status == RS.COMPLETED
            else (
                "EXTRACTION_CANCELLED" if run.status == RS.CANCELLED else "UNSUCCESSFUL_WORK_UNITS"
            )
        )
        self.session.flush()

    def claim(self, unit_id: UUID, *, purpose: str = "SOURCE_ENRICHMENT") -> Claim | None:
        # Serializes admission across processes without holding a lock during provider I/O.
        self.session.execute(text("SELECT pg_advisory_xact_lock(6006001)"))
        unit = self.session.get(ExtractionWorkUnit, unit_id)
        if unit is None:
            return None
        run = self._run(unit.run_id)
        if purpose != "SOURCE_ENRICHMENT" or run.execution_purpose != purpose:
            return None
        control = self._execution(run.id)
        unit = self.session.get(ExtractionWorkUnit, unit_id, populate_existing=True)
        delivery = self.session.get(UnitExecution, unit_id, populate_existing=True)
        now = self.now()
        if (
            run.status not in ACTIVE
            or control.cancel_requested_at
            or unit.status != US.PENDING
            or delivery is None
            or delivery.available_at > now
        ):
            return None
        try:
            profile = read_profile(control.configuration)
        except ValueError:
            self._fail_incompatible_profile(run)
            return None
        if (profile.provider == "local") != (purpose == "SOURCE_ENRICHMENT"):
            return None
        if profile.version == "source-layout-profile-v1":
            from powerforge_extraction.evidence.layout_service import validate_layout_plan
            from powerforge_extraction.evidence.layout_sources import prerequisite_unit

            try:
                validate_layout_plan(unit, profile)
            except ValueError:
                unit.status, unit.error_code, unit.finished_at = (
                    US.FAILED,
                    ErrorCode.INPUT.value,
                    now,
                )
                self.session.flush()
                self.aggregate(run)
                return None
            if unit.stage == "SPATIAL_LAYOUT" and prerequisite_unit(self.session, unit) is None:
                self.aggregate(run)
                return None
        if control.calls_admitted >= profile.max_calls:
            unit.status, unit.error_code, unit.finished_at = US.FAILED, ErrorCode.BUDGET.value, now
            self.session.flush()
            self.aggregate(run)
            return None
        running = list(
            self.session.execute(
                select(ExtractionWorkUnit.run_id)
                .join(ExtractionRun, ExtractionRun.id == ExtractionWorkUnit.run_id)
                .join(UnitExecution, UnitExecution.work_unit_id == ExtractionWorkUnit.id)
                .where(
                    ExtractionWorkUnit.status == US.RUNNING,
                    ExtractionRun.execution_purpose == purpose,
                )
            )
        )
        if (
            len(running) >= self.settings.enrichment_max_concurrent_global
            or sum(r[0] == run.id for r in running) >= profile.max_concurrent
        ):
            return None
        token = uuid4()
        if run.status == RS.PENDING:
            run.status, run.started_at = RS.RUNNING, now
            self.session.flush()
        timeout = (
            profile.layout_timeout_seconds
            if profile.version == "source-layout-profile-v1" and unit.stage == "SPATIAL_LAYOUT"
            else profile.timeout_seconds
        )
        unit.status, unit.started_at, unit.heartbeat_at = US.RUNNING, now, now
        unit.lease_expires_at = now + timedelta(seconds=min(profile.lease_seconds, timeout + 15))
        delivery.token = token
        delivery.hard_deadline_at = now + timedelta(seconds=timeout + 15)
        control.calls_admitted += 1
        self.session.flush()
        artifact = self.session.get(PageArtifact, UUID(unit.input_artifact_ids[0]))
        page = self.session.get(DocumentPage, artifact.document_page_id)
        return Claim(
            run.id,
            unit.id,
            token,
            profile,
            unit.unit_key,
            unit.attempt_number,
            artifact.id,
            page.id,
            page.page_number,
            artifact.storage_key,
            artifact.artifact_type.value,
            artifact.mime_type,
            artifact.size_bytes,
            artifact.sha256,
            None,
        )

    def _authorized(self, unit_id: UUID, token: UUID, *, action: str = "execution"):
        unit = self.session.get(ExtractionWorkUnit, unit_id)
        if unit is None:
            logger.warning(
                "extraction lease denied",
                extra={
                    "work_unit_id": str(unit_id),
                    "lease_action": action,
                    "lease_reason": "UNIT_MISSING",
                },
            )
            raise LeaseLost("Execution lease no longer owns this attempt")
        run = self._run(unit.run_id)
        unit = self.session.get(ExtractionWorkUnit, unit_id, populate_existing=True)
        delivery = self.session.get(UnitExecution, unit_id, populate_existing=True)
        control = self._execution(run.id)
        now = self.now()
        reason = None
        if control.cancel_requested_at:
            reason = "CANCELLED"
        elif run.status != RS.RUNNING or unit.status != US.RUNNING:
            reason = "INACTIVE"
        elif delivery is None or delivery.token != token:
            reason = "TOKEN_MISMATCH"
        elif delivery.hard_deadline_at <= now:
            reason = "HARD_DEADLINE"
        elif unit.lease_expires_at <= now:
            reason = "LEASE_EXPIRED"
        if reason:
            logger.warning(
                "extraction lease denied",
                extra={
                    "work_unit_id": str(unit_id),
                    "lease_action": action,
                    "lease_reason": reason,
                    "db_now": now.isoformat(),
                    "heartbeat_at": unit.heartbeat_at.isoformat() if unit.heartbeat_at else None,
                    "lease_expires_at": (
                        unit.lease_expires_at.isoformat() if unit.lease_expires_at else None
                    ),
                },
            )
            raise LeaseLost("Execution lease no longer owns this attempt")
        self.session.execute(
            text("SELECT set_config('powerforge.extraction_lease_token', :token, true)"),
            {"token": str(token)},
        )
        return run, unit, delivery

    def heartbeat(self, unit_id: UUID, token: UUID) -> bool:
        try:
            run, unit, delivery = self._authorized(unit_id, token, action="heartbeat")
        except LeaseLost:
            return False
        profile = read_profile(self._execution(run.id).configuration)
        now = self.now()
        unit.heartbeat_at = now
        unit.lease_expires_at = min(
            delivery.hard_deadline_at, now + timedelta(seconds=profile.lease_seconds)
        )
        self.session.flush()
        return True

    def _append_retry(
        self,
        run: ExtractionRun,
        failed: ExtractionWorkUnit,
        profile: LocalSourceProfile,
        *,
        delayed: bool,
    ) -> ExtractionWorkUnit:
        new = self.persistence.create_work_unit(
            run.id,
            WorkUnitInput(
                unit_key=failed.unit_key,
                stage=failed.stage,
                page_numbers=failed.page_numbers,
                input_artifact_ids=[UUID(x) for x in failed.input_artifact_ids],
                required=failed.required,
                attempt_number=failed.attempt_number + 1,
                retry_of_work_unit_id=failed.id,
                execution_metadata=failed.execution_metadata,
            ),
        )
        seconds = (
            min(300, profile.backoff_seconds * 2 ** (failed.attempt_number - 1)) if delayed else 0
        )
        self._delivery(new, self.now() + timedelta(seconds=seconds))
        return new

    def _settle_failure(
        self,
        run: ExtractionRun,
        unit: ExtractionWorkUnit,
        profile: LocalSourceProfile,
        code: str,
    ) -> None:
        finished = self.now()
        unit.status, unit.error_code, unit.finished_at = US.FAILED, code, finished
        self.session.flush()
        control = self._execution(run.id)
        if (
            code in TRANSIENT
            and unit.attempt_number < profile.max_attempts
            and control.calls_admitted < profile.max_calls
        ):
            self._append_retry(run, unit, profile, delayed=True)
        self.aggregate(run)

    def retry(self, run_id: UUID, *, purpose: str) -> ExtractionRun:
        run = self._run(run_id)
        if purpose != "SOURCE_ENRICHMENT" or run.execution_purpose != purpose:
            raise ExtractionNotFound("Run not found")
        if run.status in ACTIVE:
            return run
        if run.status in (RS.COMPLETED, RS.CANCELLED):
            raise ExtractionConflict("Completed or cancelled source runs are immutable")
        control = self._execution(run.id)
        profile = read_profile(control.configuration)
        if control.calls_admitted >= profile.max_calls:
            raise ExtractionConflict("Source processing budget exhausted")
        units = self._units(run.id)
        keys = retryable_keys(units, profile.max_attempts)
        eligible = [u for u in latest_units(units).values() if u.unit_key in keys]
        if not eligible:
            raise ExtractionConflict(
                "No unsuccessful source units remain within the pinned attempt limit"
            )
        run.status, run.finished_at, run.error_code = RS.RUNNING, None, None
        self.session.flush()
        for unit in eligible:
            self._append_retry(run, unit, profile, delayed=False)
        return run

    def cancel(self, run_id: UUID, *, purpose: str) -> ExtractionRun:
        run = self._run(run_id)
        if purpose != "SOURCE_ENRICHMENT" or run.execution_purpose != purpose:
            raise ExtractionNotFound("Run not found")
        if run.status == RS.CANCELLED:
            return run
        if run.status == RS.COMPLETED:
            raise ExtractionConflict("A completed run cannot be cancelled")
        if run.status not in ACTIVE:
            raise ExtractionConflict("Only active runs can be cancelled")
        control = self._execution(run.id)
        control.cancel_requested_at = self.now()
        for unit in self._units(run.id):
            if unit.status in UNIT_ACTIVE:
                unit.status, unit.finished_at, unit.error_code = (
                    US.CANCELLED,
                    self.now(),
                    "EXTRACTION_CANCELLED",
                )
        self.session.flush()
        self.aggregate(run)
        return run

    def _fail_incompatible_profile(self, run):
        for unit in self._units(run.id):
            if unit.status in UNIT_ACTIVE:
                unit.status, unit.finished_at, unit.error_code = (
                    US.FAILED,
                    self.now(),
                    "EXTRACTION_PROFILE_UNAVAILABLE",
                )
        self.session.flush()
        self.aggregate(run)

    def reconcile(self, limit: int = 100) -> int:
        now = self.now()
        # Healthy active runs must not consume the bounded recovery window. Once an
        # expired attempt settles, its pending retry yields the next cycle to other runs.
        expired_at = (
            select(func.min(ExtractionWorkUnit.lease_expires_at))
            .where(
                ExtractionWorkUnit.run_id == ExtractionRun.id,
                ExtractionWorkUnit.status == US.RUNNING,
                ExtractionWorkUnit.lease_expires_at <= now,
            )
            .correlate(ExtractionRun)
            .scalar_subquery()
        )
        has_active_units = exists(
            select(ExtractionWorkUnit.id).where(
                ExtractionWorkUnit.run_id == ExtractionRun.id,
                ExtractionWorkUnit.status.in_(UNIT_ACTIVE),
            )
        ).correlate(ExtractionRun)
        has_blocked_units = exists(
            select(ExtractionWorkUnit.id).where(
                ExtractionWorkUnit.run_id == ExtractionRun.id,
                ExtractionWorkUnit.status == US.PENDING,
                blocked_dependency(),
            )
        ).correlate(ExtractionRun)
        runs = list(
            self.session.scalars(
                select(ExtractionRun)
                .join(RunExecution, RunExecution.run_id == ExtractionRun.id)
                .where(
                    ExtractionRun.status.in_(ACTIVE),
                    ExtractionRun.execution_purpose == "SOURCE_ENRICHMENT",
                    or_(expired_at.is_not(None), ~has_active_units, has_blocked_units),
                )
                .order_by(expired_at.asc().nulls_last(), ExtractionRun.id)
                .limit(limit)
                .with_for_update(of=ExtractionRun, skip_locked=True)
            )
        )
        recovered = 0
        for run in runs:
            try:
                profile = read_profile(self._execution(run.id).configuration)
            except ValueError:
                self._fail_incompatible_profile(run)
                continue
            for unit in self._units(run.id):
                if unit.status == US.RUNNING and unit.lease_expires_at <= self.now():
                    self._settle_failure(run, unit, profile, ErrorCode.INTERRUPTED.value)
                    recovered += 1
            # No provider call is fabricated for interrupted/ambiguous external work.
            if run.status in ACTIVE:
                self.aggregate(run)
        return recovered

    def dispatch(
        self, enqueue: Enqueue, limit: int = 100, *, purpose: str | None = "EXTRACTION"
    ) -> int:
        now = self.now()
        ready = (
            select(UnitExecution)
            .join(ExtractionWorkUnit, ExtractionWorkUnit.id == UnitExecution.work_unit_id)
            .join(ExtractionRun, ExtractionRun.id == UnitExecution.run_id)
            .where(
                ExtractionWorkUnit.status == US.PENDING,
                ExtractionRun.status.in_(ACTIVE),
                UnitExecution.available_at <= now,
                UnitExecution.dispatch_after <= now,
                dependency_ready(),
                True if purpose is None else ExtractionRun.execution_purpose == purpose,
            )
            .order_by(UnitExecution.dispatch_after, UnitExecution.work_unit_id)
        )
        locked = ready.with_for_update(of=UnitExecution, skip_locked=True)
        rows = []
        if purpose in (None, "EXTRACTION"):
            selected = ready_provider_delivery_ids(self.session, self.settings, ready, now, limit)
            if selected:
                rows.extend(
                    self.session.scalars(locked.where(UnitExecution.work_unit_id.in_(selected)))
                )
        if purpose != "EXTRACTION" and len(rows) < limit:
            rows.extend(
                self.session.scalars(
                    locked.where(ExtractionRun.execution_purpose != "EXTRACTION").limit(
                        limit - len(rows)
                    )
                )
            )
        sent = 0
        for delivery in rows:
            delivery.dispatch_after = now + timedelta(
                seconds=self.settings.extraction_redispatch_seconds
            )
            delivery.dispatch_count += 1
            try:
                delivery_purpose = self.session.get(
                    ExtractionRun, delivery.run_id
                ).execution_purpose
                if delivery_purpose == "SOURCE_ENRICHMENT":
                    enqueue.enqueue_source(delivery.work_unit_id)
                else:
                    enqueue.enqueue(delivery.work_unit_id)
            except Exception as exc:
                logger.warning(
                    "extraction dispatch deferred", extra={"error_class": type(exc).__name__}
                )
                break
            else:
                delivery.dispatched_at = now
                sent += 1
        self.session.flush()
        return sent
