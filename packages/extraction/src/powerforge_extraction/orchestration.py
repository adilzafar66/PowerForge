"""Database-authoritative execution. Methods flush; callers own transactions/commits."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import exists, func, or_, select, text
from sqlalchemy.orm import Session, aliased

from powerforge_ai.extraction import (
    ErrorCode,
    ExecutionUsage,
    ExtractionRequest,
    ProviderFailure,
    ValidationIssue,
)
from powerforge_document_processing.models import (
    DocumentPage,
    PageArtifact,
)
from powerforge_extraction.contracts import AICallInput, WorkUnitInput
from powerforge_extraction.controls import RunExecution, UnitExecution
from powerforge_extraction.dependencies import latest_units, retryable_keys, unit_key
from powerforge_extraction.enums import ExtractionRunStatus as RS
from powerforge_extraction.enums import WorkUnitStatus as US
from powerforge_extraction.errors import (
    ExtractionConflict,
    ExtractionDisabled,
    ExtractionError,
    ExtractionNotFound,
    LeaseLost,
)
from powerforge_extraction.models import ExtractionRun, ExtractionWorkUnit
from powerforge_extraction.performance import active_performance, elapsed_ms, measure
from powerforge_extraction.persistence import ExtractionPersistence
from powerforge_extraction.profiles import (
    ExecutionProfile,
    read_profile,
)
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
    profile: ExecutionProfile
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

    def start(
        self,
        document_id: UUID,
        *,
        revision_document_id: UUID | None = None,
        profile_key: str = "phase-6r",
        pages: list[int] | None = None,
        mode: str = "ensure",
        enrichment_bindings=None,
        confirmed_equipment=None,
    ) -> ExtractionRun:
        from powerforge_extraction.extraction_profile import KEY
        from powerforge_extraction.run_planning import plan_extraction_run

        if profile_key != KEY:
            raise ExtractionError("Unknown extraction profile")
        return plan_extraction_run(
            self,
            document_id,
            revision_document_id,
            pages,
            mode,
            enrichment_bindings,
            confirmed_equipment,
        )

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

    def claim(self, unit_id: UUID, *, purpose: str = "EXTRACTION") -> Claim | None:
        # Serializes admission across processes without holding a lock during provider I/O.
        self.session.execute(text("SELECT pg_advisory_xact_lock(6006001)"))
        unit = self.session.get(ExtractionWorkUnit, unit_id)
        if unit is None:
            return None
        run = self._run(unit.run_id)
        if run.execution_purpose != purpose or run.profile_version == "unified-terra-low-v1":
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
            from powerforge_extraction.layout_service import validate_layout_plan
            from powerforge_extraction.layout_sources import prerequisite_unit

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
        from powerforge_extraction.extraction_profile import (
            DirectExtractionProfile,
            ExtractionProfile,
            provider_available,
        )
        from powerforge_extraction.stage_execution import prerequisite_result, validate_plan

        no_call = False
        queue_wait_ms = None
        if isinstance(profile, ExtractionProfile):
            try:
                validate_plan(self.session, unit, profile)
                ready_at = delivery.available_at
                if unit.stage == "ATTRIBUTE_EXTRACTION" and not isinstance(
                    profile, DirectExtractionProfile
                ):
                    from powerforge_extraction.stage_contracts import attribute_catalog
                    from powerforge_extraction.stage_execution import recognition_result

                    parent = prerequisite_result(self.session, unit)
                    if parent is None:
                        return None
                    no_call = not attribute_catalog(recognition_result(parent))
                    ready_at = max(
                        delivery.available_at,
                        self.session.get(ExtractionWorkUnit, parent.work_unit_id).finished_at,
                    )
                # Use the same PostgreSQL clock for eligibility and claim.
                queue_wait_ms = max(0, (now - ready_at) // timedelta(milliseconds=1))
            except (ValueError, KeyError, StopIteration):
                unit.status, unit.error_code, unit.finished_at = (
                    US.FAILED,
                    ErrorCode.INPUT.value,
                    now,
                )
                self.session.flush()
                self.aggregate(run)
                return None
        if not no_call and control.calls_admitted >= profile.max_calls:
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
            len(running)
            >= (
                self.settings.enrichment_max_concurrent_global
                if purpose == "SOURCE_ENRICHMENT"
                else self.settings.extraction_max_concurrent_global
            )
            or sum(r[0] == run.id for r in running) >= profile.max_concurrent
        ):
            return None
        if not provider_available(self.settings, profile.provider):
            unit.status, unit.error_code, unit.finished_at = (
                US.FAILED,
                ErrorCode.DISABLED.value,
                now,
            )
            self.session.flush()
            self.aggregate(run)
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
        control.calls_admitted += int(not no_call)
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
            queue_wait_ms,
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

    def mark_provider_started(
        self, unit_id: UUID, token: UUID, request: ExtractionRequest | None = None, *, wire=None
    ) -> None:
        """Persist the external-call boundary, with no transaction held over the call."""
        run, unit, delivery = self._authorized(unit_id, token, action="dispatch")
        if delivery.provider_started_at is not None:
            raise LeaseLost("This attempt already crossed the provider-call boundary")
        profile = read_profile(self._execution(run.id).configuration)
        from powerforge_extraction.extraction_profile import provider_available

        if profile.provider == "local":
            raise ValueError("Local source jobs cannot start an AI call")
        if not provider_available(self.settings, profile.provider):
            raise ProviderFailure(ErrorCode.DISABLED)
        if profile.provider == "openai":
            from powerforge_extraction.operations import live_admission_authorized

            if not live_admission_authorized(self.session, run, profile):
                raise ProviderFailure(ErrorCode.DISABLED)
        from powerforge_extraction.direct_ownership import committed_owner
        from powerforge_extraction.extraction_profile import DirectExtractionProfile
        from powerforge_extraction.provider_body import dispatch_hash
        from powerforge_extraction.stage_contracts import stage_schema_version
        from powerforge_extraction.stage_execution import (
            prerequisite_result,
            recognition_result,
            require_extraction_schema,
            validate_dispatch_binding,
            validate_plan,
        )

        require_extraction_schema(self.session)

        if request is None or (
            request.work_unit_id != unit.id
            or request.unit_key != unit.unit_key
            or request.attempt_number != unit.attempt_number
            or request.stage != unit.stage
            or request.model != profile.model
            or request.timeout_seconds != profile.timeout_seconds
            or request.max_output_tokens != profile.max_output_tokens
            or request.instructions != profile.instructions_for(unit.stage)
            or request.response_model is not profile.response_model_for(unit.stage)
            or request.schema_version != stage_schema_version(unit.stage)
            or request.request_digest_version != profile.request_digest_for(unit.stage)
            or request.reasoning_effort != profile.reasoning_effort_for(unit.stage)
            or request.reasoning_effort != unit.execution_metadata.get("attribute_reasoning_effort")
        ):
            raise ValueError("Request differs from its pinned extraction stage")
        if request.stage == "ATTRIBUTE_EXTRACTION" or profile.image_rendition is not None:
            from powerforge_extraction.stage_contracts import (
                DirectAttributeRequest,
                ImageRecognitionRequest,
                PageAttributeRequest,
                validate_request,
            )

            expected = (
                PageAttributeRequest
                if request.stage == "ATTRIBUTE_EXTRACTION"
                else ImageRecognitionRequest
            )
            if isinstance(profile, DirectExtractionProfile):
                expected = DirectAttributeRequest
            if not isinstance(wire, expected):
                raise ValueError("Provider dispatch requires the authorized page context")
            snapshot = validate_plan(self.session, unit, profile)
            validate_request(wire, expected_owner=snapshot.layout.owner)
            validate_dispatch_binding(unit, wire, request)
            if (
                snapshot.layout.identity_hash != wire.page.layout_sha256
                or snapshot.image.sha256 != wire.page.image_sha256
                or snapshot.image.id != wire.page.page_image_id
                or snapshot.image.size_bytes != wire.page.image_bytes
                or (snapshot.image.width_px, snapshot.image.height_px)
                != (wire.page.image_width, wire.page.image_height)
                or wire.page.image_width * wire.page.image_height > profile.max_image_pixels
                or len(request.image) > profile.max_input_bytes
                or (wire.page.dispatch_image is not None and profile.image_rendition is None)
                or snapshot.prepared.manifest.identity_hash != wire.page.preparation_sha256
                or snapshot.prepared.manifest.original.sha256 != wire.page.source_sha256
            ):
                raise ValueError("Provider dispatch differs from the pinned source")
            if isinstance(wire, PageAttributeRequest):
                parent = prerequisite_result(self.session, unit)
                if (
                    parent is None
                    or recognition_result(parent) != wire.upstream
                    or parent.result_hash != wire.upstream_hash
                ):
                    raise ValueError("Stage 2 dispatch differs from the pinned prerequisite")
            elif isinstance(wire, DirectAttributeRequest):
                if committed_owner(self.session, unit) != wire.confirmed_owner:
                    raise ValueError("Stage 2 dispatch differs from the pinned confirmed owner")
        request_hash = dispatch_hash(request)
        started_at = self.now()
        delivery.provider_request_hash = request_hash
        delivery.provider_started_at = started_at
        self.session.flush()

    def _telemetry(
        self,
        unit: ExtractionWorkUnit,
        profile: ExecutionProfile,
        now: datetime,
        outcome: str,
        error: str | None,
        usage: ExecutionUsage | None,
        diagnostics: tuple[ValidationIssue, ...] = (),
    ) -> None:
        if profile.provider == "local":
            return
        started = self.session.get(UnitExecution, unit.id).provider_started_at
        if started is None:
            return
        from powerforge_extraction.stage_contracts import stage_schema_version

        prompt_version, prompt_hash = profile.prompt_version, profile.prompt_hash
        schema_version, correlation = stage_schema_version(unit.stage), str(unit.id)
        # Missing usage stays unknown; admissions retain interrupted call uncertainty.
        cost = None
        if (
            usage
            and profile.pricing_basis
            and profile.input_usd_per_million is not None
            and profile.output_usd_per_million is not None
            and usage.input_tokens is not None
            and usage.output_tokens is not None
        ):
            cost = (
                usage.input_tokens * profile.input_usd_per_million
                + usage.output_tokens * profile.output_usd_per_million
            ) / 1_000_000
        self.persistence.record_ai_call(
            unit.id,
            AICallInput(
                provider=profile.provider,
                model=profile.model,
                prompt_version=prompt_version,
                prompt_hash=prompt_hash,
                schema_version=schema_version,
                request_correlation_id=correlation,
                outcome=outcome,
                error_code=error,
                validation_diagnostics=diagnostics,
                started_at=started,
                finished_at=now,
                duration_ms=max(0, int((now - started).total_seconds() * 1000)),
                input_tokens=usage.input_tokens if usage else None,
                cached_input_tokens=usage.cached_input_tokens if usage else None,
                output_tokens=usage.output_tokens if usage else None,
                estimated_cost_usd=cost,
                pricing_basis=profile.pricing_basis if cost is not None else None,
            ),
        )

    def complete_stage(
        self,
        unit_id,
        token,
        wire,
        result,
        usage,
        publication=None,
        *,
        audit=None,
        request=None,
        recognition_diagnostics=(),
        attempt_start=None,
    ):
        from powerforge_extraction.response_audit import record_audit
        from powerforge_extraction.stage_contracts import NoEligibleAttributes
        from powerforge_extraction.stage_execution import store_result, validate_plan

        with measure("db_publish"):
            run, unit, delivery = self._authorized(unit_id, token, action="publication")
            if isinstance(result, NoEligibleAttributes) != (delivery.provider_started_at is None):
                raise ValueError("Stage outcome differs from the provider call boundary")
            if run.execution_purpose != "EXTRACTION":
                raise ValueError("AI stage results require an extraction run")
            profile = read_profile(self._execution(run.id).configuration)
            if publication is None:
                raise ValueError("Stage completion requires verified publication")
            snapshot = validate_plan(self.session, unit, profile)
            if audit is not None:
                record_audit(self.session, unit, *audit)
            unit.output_counts = store_result(
                self.session,
                unit,
                snapshot,
                wire,
                result,
                publication,
                request,
                recognition_diagnostics=recognition_diagnostics,
            )
        self._telemetry(unit, profile, self.now(), "SUCCEEDED", None, usage)
        self._save_performance(unit, attempt_start)
        unit.status, unit.finished_at = US.COMPLETED, self.now()
        self.session.flush()
        units = self._units(run.id)
        successful = {row.unit_key for row in units if row.status == US.COMPLETED}
        run.units_completed = len(successful)
        run.pages_processed = sum(
            all(unit_key(stage, page) in successful for stage in profile.stages)
            for page in run.selected_pages
        )
        self.aggregate(run)

    def _append_retry(
        self,
        run: ExtractionRun,
        failed: ExtractionWorkUnit,
        profile: ExecutionProfile,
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

    @staticmethod
    def _save_performance(unit, attempt_start):
        performance = active_performance.get()
        if performance is not None and attempt_start is not None:
            performance.attempt_total_ms = elapsed_ms(attempt_start)
            unit.performance = performance.model_dump(mode="json", exclude_none=True)

    def fail(
        self,
        unit_id: UUID,
        token: UUID,
        code: ErrorCode,
        usage: ExecutionUsage | None = None,
        *,
        diagnostics: tuple[ValidationIssue, ...] = (),
        audit=None,
        attempt_start=None,
    ) -> None:
        from powerforge_extraction.response_audit import record_audit

        run, unit, _ = self._authorized(unit_id, token, action="failure_settlement")
        profile = read_profile(self._execution(run.id).configuration)
        if audit is not None:
            record_audit(self.session, unit, *audit)
        self._telemetry(unit, profile, self.now(), "FAILED", code.value, usage, diagnostics)
        self._settle_failure(run, unit, profile, code.value, attempt_start=attempt_start)

    def _settle_failure(
        self,
        run: ExtractionRun,
        unit: ExtractionWorkUnit,
        profile: ExecutionProfile,
        code: str,
        *,
        attempt_start=None,
    ) -> None:
        if profile.provider == "openai" and code in {
            ErrorCode.INTERRUPTED.value,
            ErrorCode.TIMEOUT.value,
            ErrorCode.UNAVAILABLE.value,
        }:
            from powerforge_extraction.operation_models import (
                UNKNOWN_PROVIDER_OUTCOME,
                managed_remote_run,
            )

            delivery = self.session.get(UnitExecution, unit.id)
            if (
                delivery
                and delivery.provider_started_at
                and managed_remote_run(self.session, run.id)
            ):
                code = UNKNOWN_PROVIDER_OUTCOME
        finished = self.now()
        self._save_performance(unit, attempt_start)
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

    def retry(
        self,
        run_id: UUID,
        *,
        purpose: str = "EXTRACTION",
        acknowledge_unknown_outcome: bool = False,
        page_id: UUID | None = None,
        stage: str | None = None,
        expected_attempt: int | None = None,
    ) -> ExtractionRun:
        from powerforge_extraction.operations import check_retry_slots, lock_retry_operations

        run = self._run(run_id)
        if run.profile_version == "unified-terra-low-v1":
            raise ExtractionConflict("Use the document extraction operation for this run")
        operations = lock_retry_operations(self.session, run_id)
        if run.execution_purpose != purpose:
            raise ExtractionNotFound("Run not found")
        active = run.status in ACTIVE
        if purpose == "EXTRACTION":
            from powerforge_extraction.stage_execution import require_extraction_schema

            try:
                require_extraction_schema(self.session)
            except ValueError as exc:
                raise ExtractionConflict(str(exc)) from None
        elif active:
            return run
        if run.status in (RS.COMPLETED, RS.CANCELLED):
            raise ExtractionConflict(
                "Completed/cancelled history is immutable; request explicit re-extraction"
            )
        control = self._execution(run.id)
        try:
            profile = read_profile(control.configuration)
        except ValueError:
            raise ExtractionConflict(
                "Pinned extraction resources are unavailable; review a new extraction"
            ) from None
        if active:
            return run
        from powerforge_extraction.extraction_profile import provider_available

        if not provider_available(self.settings, profile.provider):
            raise ExtractionDisabled("Extraction provider is disabled")
        if control.calls_admitted >= profile.max_calls:
            raise ExtractionConflict(
                "Provider-call budget exhausted; explicit re-extraction is required"
            )
        units = self._units(run.id)
        latest = latest_units(units)
        keys = retryable_keys(units, profile.max_attempts)
        eligible = [u for u in latest.values() if u.unit_key in keys]
        if stage is not None:
            target = next(
                (
                    u
                    for u in latest.values()
                    if u.stage == stage
                    and u.execution_metadata.get("source_page_id") == str(page_id)
                ),
                None,
            )
            if target is None:
                raise ExtractionNotFound("Extraction page stage not found")
            if target.attempt_number != expected_attempt:
                raise ExtractionConflict("The selected attempt changed")
            if target in eligible:
                eligible = [target]
                # Reopen a dependent that was never called because recognition failed.
                eligible.extend(
                    u
                    for u in latest.values()
                    if u.unit_key in keys
                    and u.error_code == ErrorCode.DEPENDENCY.value
                    and u.execution_metadata.get("prerequisite_key") == target.unit_key
                )
            else:
                eligible = []
        if not eligible:
            raise ExtractionConflict(
                "No unsuccessful logical units remain within the pinned attempt limit"
            )
        from powerforge_extraction.operation_models import UNKNOWN_PROVIDER_OUTCOME

        if not acknowledge_unknown_outcome and any(
            unit.error_code == UNKNOWN_PROVIDER_OUTCOME for unit in eligible
        ):
            raise ExtractionConflict(
                "Provider outcome unknown. Confirm that retry may incur another charge."
            )
        check_retry_slots(self.session, operations, run_id)
        run.status, run.finished_at, run.error_code = RS.RUNNING, None, None
        self.session.flush()
        for unit in eligible:
            self._append_retry(run, unit, profile, delayed=False)
        return run

    def cancel(self, run_id: UUID, *, purpose: str = "EXTRACTION") -> ExtractionRun:
        run = self._run(run_id)
        if run.profile_version == "unified-terra-low-v1":
            raise ExtractionConflict("Use the document extraction operation for this run")
        if run.execution_purpose != purpose:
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
                    ExtractionRun.profile_version != "unified-terra-low-v1",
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
        rows = list(
            self.session.scalars(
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
                .limit(limit)
                .with_for_update(of=UnitExecution, skip_locked=True)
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
