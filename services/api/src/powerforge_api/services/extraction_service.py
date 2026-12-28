"""Read-only, revision-membership-scoped extraction queries."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, exists, func, or_, select, tuple_
from sqlalchemy.orm import Session

from powerforge_api.exceptions import RevisionDocumentNotFound
from powerforge_api.schemas.extraction import (
    AttemptCost,
    AttemptUsage,
    Coverage,
    ExecutionSummary,
    ExtractionSummary,
    HistoricalClassificationReview,
    ReviewClassificationFields,
    ReviewedReuse,
    RunDetail,
    RunList,
    RunResponse,
    UnitResponse,
)
from powerforge_api.services.extraction_cursor import decode_cursor, encode_cursor
from powerforge_api.services.extraction_run_summary import document_cost, document_run_summaries
from powerforge_document_model import RevisionDocumentStatus
from powerforge_document_processing.models import (
    Document,
    ProjectRevision,
    RevisionDocument,
)
from powerforge_extraction.controls import RunExecution, UnitExecution
from powerforge_extraction.dependencies import retryable_keys
from powerforge_extraction.direct_ownership import (
    DirectRunOwner,
    extraction_route,
    reviewed_classification,
)
from powerforge_extraction.enums import (
    ExtractionRunStatus,
    WorkUnitStatus,
)
from powerforge_extraction.extraction_profile import DIRECT_VERSION, ExtractionProfile
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.models import (
    ExtractionAICall,
    ExtractionRun,
    ExtractionWorkUnit,
)
from powerforge_extraction.operation_models import ExtractionOperation, OperationItem
from powerforge_extraction.operation_plan import PlannedDocument
from powerforge_extraction.profiles import read_profile
from powerforge_extraction.publication_records import Candidate
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_execution import StageResult
from powerforge_extraction.unified.persistence import CLAIMS, OCCURRENCES
from powerforge_extraction.unified.profile import PROFILE as UNIFIED_PROFILE


class ExtractionReadService:
    def __init__(
        self, session: Session, project_id: UUID, revision_id: UUID, revision_document_id: UUID
    ) -> None:
        self.session = session
        self.project_id = project_id
        self.revision_document_id = revision_document_id
        self.revision_id = revision_id
        self.document_id = session.scalar(
            select(RevisionDocument.document_id)
            .join(Document, Document.id == RevisionDocument.document_id)
            .join(ProjectRevision, ProjectRevision.id == RevisionDocument.revision_id)
            .where(
                RevisionDocument.id == revision_document_id,
                RevisionDocument.project_id == project_id,
                RevisionDocument.revision_id == revision_id,
                RevisionDocument.status == RevisionDocumentStatus.INCLUDED,
                Document.project_id == project_id,
                ProjectRevision.project_id == project_id,
            )
        )
        if self.document_id is None:
            raise RevisionDocumentNotFound("Included document not found")

    def _runs(self) -> Select[tuple[ExtractionRun]]:
        return select(ExtractionRun).where(
            ExtractionRun.document_id == self.document_id,
            ExtractionRun.execution_purpose == "EXTRACTION",
            or_(
                ExtractionRun.context_revision_id.is_(None),
                ExtractionRun.context_revision_id == self.revision_id,
            ),
            or_(
                ExtractionRun.profile_version != UNIFIED_PROFILE.key,
                ExtractionRun.initiated_from_revision_document_id == self.revision_document_id,
            ),
        )

    def _run(self, run_id: UUID) -> ExtractionRun:
        row = self.session.scalar(self._runs().where(ExtractionRun.id == run_id))
        if row is None:
            raise RevisionDocumentNotFound("Extraction run not found")
        return row

    def summary(self) -> ExtractionSummary:
        ordered = self._runs().order_by(ExtractionRun.created_at.desc(), ExtractionRun.id.desc())
        result = self.session.scalar(
            ordered.where(
                ExtractionRun.status.in_(
                    [ExtractionRunStatus.COMPLETED, ExtractionRunStatus.PARTIALLY_COMPLETED]
                )
            ).limit(1)
        )
        current = self.session.scalar(ordered.limit(1))
        return ExtractionSummary(
            latest_result=RunResponse.model_validate(result) if result else None,
            current_run=RunResponse.model_validate(current) if current else None,
        )

    def history(self, limit: int, cursor: str | None) -> RunList:
        stmt = self._runs()
        total = self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        scope = identity_hash(
            ["history", str(self.project_id), str(self.revision_id), str(self.revision_document_id)]
        )
        anchor = decode_cursor(cursor, scope, (datetime.fromisoformat, UUID)) if cursor else None
        keys = (ExtractionRun.created_at, ExtractionRun.id)
        backwards = bool(anchor and anchor[0] == "previous")
        if anchor:
            comparison = (
                tuple_(*keys) > tuple_(*anchor[1])
                if backwards
                else (tuple_(*keys) < tuple_(*anchor[1]))
            )
            stmt = stmt.where(comparison)
        ordering = keys if backwards else tuple(key.desc() for key in keys)
        batch = list(self.session.scalars(stmt.order_by(*ordering).limit(limit + 1)))
        extra = len(batch) > limit
        rows = batch[:limit]
        if backwards:
            rows.reverse()
        next_cursor = previous_cursor = None
        if rows:
            if backwards or extra:
                next_cursor = encode_cursor(scope, "next", (rows[-1].created_at, rows[-1].id))
            if (backwards and extra) or (anchor and not backwards):
                previous_cursor = encode_cursor(scope, "previous", (rows[0].created_at, rows[0].id))
        counts = {
            row.run_id: {"equipment_count": row.equipment, "attribute_count": row.attributes}
            for row in self.session.execute(
                select(
                    Candidate.run_id,
                    func.count().filter(Candidate.kind == "EQUIPMENT").label("equipment"),
                    func.count().filter(Candidate.kind == "ATTRIBUTE").label("attributes"),
                )
                .where(Candidate.run_id.in_([run.id for run in rows]))
                .group_by(Candidate.run_id)
            )
        }
        for run in rows:
            if run.profile_version == UNIFIED_PROFILE.key:
                counts[run.id] = self._document_counts(run.id)
        summaries = document_run_summaries(
            self.session,
            {run.id: run.status for run in rows if run.profile_version == UNIFIED_PROFILE.key},
        )
        return RunList(
            items=[
                RunResponse.model_validate(r).model_copy(
                    update={
                        **counts.get(r.id, {}),
                        "document_summary": summaries.get(r.id),
                    }
                )
                for r in rows
            ],
            total=total,
            next_cursor=next_cursor,
            previous_cursor=previous_cursor,
        )

    def coverage(self, run: ExtractionRun) -> tuple[Coverage, list[ExtractionWorkUnit]]:
        rows = list(
            self.session.scalars(
                select(ExtractionWorkUnit)
                .where(ExtractionWorkUnit.run_id == run.id)
                .order_by(
                    ExtractionWorkUnit.unit_key,
                    ExtractionWorkUnit.attempt_number,
                    ExtractionWorkUnit.id,
                )
            )
        )
        required = {r.unit_key for r in rows if r.required}
        successful = [r for r in rows if r.status == WorkUnitStatus.COMPLETED]
        completed = {r.unit_key for r in successful if r.required}
        return Coverage(
            required_units=len(required),
            completed_required_units=len(completed),
            effective_work_unit_ids=[r.id for r in successful],
            complete=run.status == ExtractionRunStatus.COMPLETED and required == completed,
        ), rows

    def detail(self, run_id: UUID) -> RunDetail:
        run = self._run(run_id)
        document_profile = run.profile_version == UNIFIED_PROFILE.key
        summary = {}
        cost, pending = None, 0
        if document_profile:
            summary = self._document_counts(run.id)
            summary["document_summary"] = document_run_summaries(
                self.session, {run.id: run.status}
            )[run.id]
            cost, pending = document_cost(self.session, run.id)
        coverage, rows = self.coverage(run)
        control = self.session.get(RunExecution, run.id)
        configuration = control.configuration if control else {}
        try:
            installed_profile = read_profile(configuration) if control else None
        except ValueError:
            installed_profile = None
        profile = installed_profile if isinstance(installed_profile, ExtractionProfile) else None
        eligible = retryable_keys(rows, profile.max_attempts) if profile else set()
        now = self.session.scalar(select(func.clock_timestamp()))
        calls = {
            call.work_unit_id: call
            for call in self.session.scalars(
                select(ExtractionAICall).where(ExtractionAICall.run_id == run.id)
            )
        }
        started_ids = set(
            self.session.scalars(
                select(UnitExecution.work_unit_id).where(
                    UnitExecution.run_id == run.id, UnitExecution.provider_started_at.is_not(None)
                )
            )
        )
        execution = None
        if control:
            started = len(started_ids)
            all_reported = len(calls) == started
            execution = ExecutionSummary(
                profile_key=UNIFIED_PROFILE.key if document_profile else configuration["key"],
                execution_kind="EXTRACTION"
                if document_profile
                else configuration["execution_kind"],
                cancel_requested_at=control.cancel_requested_at,
                calls_admitted=control.calls_admitted,
                call_budget=configuration["max_calls"],
                reported_calls=len(calls),
                provider_calls_started=started,
                unreported_provider_calls=max(0, started - len(calls)),
                unreported_admissions=control.calls_admitted - len(calls),
                input_tokens=sum(c.input_tokens for c in calls.values())
                if all_reported
                and calls
                and all(c.input_tokens is not None for c in calls.values())
                else None,
                output_tokens=sum(c.output_tokens for c in calls.values())
                if all_reported
                and calls
                and all(c.output_tokens is not None for c in calls.values())
                else None,
                estimated_cost_usd=sum(c.estimated_cost_usd for c in calls.values())
                if all_reported
                and calls
                and all(c.estimated_cost_usd is not None for c in calls.values())
                else None,
            )
        results = {
            row.work_unit_id: row
            for row in self.session.scalars(select(StageResult).where(StageResult.run_id == run.id))
        }
        computed = {
            "effective",
            "retryable",
            "stale",
            "stage_outcome",
            "result_sha256",
            "provider_calls",
            "usage",
            "latency_ms",
            "estimated_cost",
            "stage_diagnostics",
            "discrepancies",
            "validation_diagnostics",
            "input_capacity",
            "assertion_validation",
        }
        audits = {
            audit.work_unit_id: audit
            for audit in self.session.scalars(
                select(ResponseAudit).where(ResponseAudit.run_id == run.id)
            )
        }
        scoped_items = (
            select(OperationItem)
            .join(ExtractionOperation, ExtractionOperation.id == OperationItem.operation_id)
            .where(
                OperationItem.revision_document_id == self.revision_document_id,
                OperationItem.extraction_run_id == run.id,
                ExtractionOperation.project_id == self.project_id,
                ExtractionOperation.revision_id == self.revision_id,
            )
        )
        original = self.session.scalar(scoped_items.where(OperationItem.owns_extraction))
        reviewed = (
            PlannedDocument.model_validate(original.selection).reviewed_classification
            if original and not document_profile
            else None
        )
        reuse = self.session.scalar(
            scoped_items.where(
                ~OperationItem.owns_extraction,
                # Batch cancellation marks active reused items and preserves completed ones.
                OperationItem.cancel_requested_at.is_(None),
                OperationItem.selection["reviewed_classification"].astext.is_not(None),
            )
            .order_by(ExtractionOperation.created_at.desc(), ExtractionOperation.id.desc())
            .limit(1)
        )
        later_review = (
            PlannedDocument.model_validate(reuse.selection).reviewed_classification
            if reuse
            else None
        )
        owner_row = self.session.get(DirectRunOwner, run.id)
        owner = owner_row.equipment() if owner_row else None
        association = self.session.get(RevisionDocument, self.revision_document_id)
        return RunDetail(
            run=RunResponse.model_validate(run).model_copy(update=summary),
            operation_id=original.operation_id if original else None,
            reviewed_classification=reviewed,
            reviewed_reuse=(
                ReviewedReuse(operation_id=reuse.operation_id, classification=later_review)
                if later_review
                else None
            ),
            confirmed_equipment=owner,
            classification_review=(
                None
                if document_profile
                else _classification_review(run, reviewed, owner, association)
            ),
            coverage=coverage,
            execution=execution,
            settled_document_cost_usd=cost,
            document_cost_pending=bool(pending),
            can_browse_candidates=document_profile
            or self.session.scalar(
                select(
                    exists().where(
                        StageResult.run_id == run_id,
                        StageResult.outcome == "RESULT",
                        StageResult.direct_owner_id.is_not(None),
                    )
                )
                if run.profile_version == "phase-65-direct-v1"
                else select(exists().where(Candidate.run_id == run_id))
            ),
            attempts=[
                UnitResponse.model_validate(
                    {
                        **{
                            k: getattr(r, k) for k in UnitResponse.model_fields if k not in computed
                        },
                        **_attempt_telemetry(calls.get(r.id), r.id in started_ids),
                        "result_sha256": results[r.id].result_hash if r.id in results else None,
                        "effective": r.status == WorkUnitStatus.COMPLETED,
                        "stage_outcome": results[r.id].outcome if r.id in results else None,
                        "stage_diagnostics": results[r.id].diagnostics if r.id in results else [],
                        "discrepancies": (
                            results[r.id].payload.get("discrepancies", [])
                            if r.id in results and results[r.id].direct_owner_id is not None
                            else []
                        ),
                        "input_capacity": (r.performance or {}).get("input_capacity"),
                        "assertion_validation": _assertion_validation(audits.get(r.id)),
                        "retryable": bool(
                            profile
                            and run.status
                            in {ExtractionRunStatus.FAILED, ExtractionRunStatus.PARTIALLY_COMPLETED}
                            and r.status in {WorkUnitStatus.FAILED, WorkUnitStatus.CANCELLED}
                            and r.attempt_number < profile.max_attempts
                            and r.unit_key in eligible
                            and control.calls_admitted < profile.max_calls
                            and not any(
                                other.unit_key == r.unit_key
                                and other.attempt_number > r.attempt_number
                                for other in rows
                            )
                        ),
                        "stale": r.status == WorkUnitStatus.RUNNING
                        and r.lease_expires_at is not None
                        and r.lease_expires_at <= now,
                    }
                )
                for r in rows
            ],
        )

    def _document_counts(self, run_id: UUID) -> dict:
        return {
            key: self.session.scalar(
                select(func.count()).select_from(table).where(table.c.run_id == run_id)
            )
            for key, table in (("equipment_count", OCCURRENCES), ("attribute_count", CLAIMS))
        }


def _classification_cleared(original, current):
    return (
        current.document_type == current.scope == current.equipment_choice == "UNKNOWN"
        and current.registry_type is None
        and current.subtype is None
        and current.tag is None
        and (
            original.document_type != "UNKNOWN"
            or original.equipment_choice not in (None, "UNKNOWN")
            or original.scope not in (None, "UNKNOWN")
            or original.registry_type is not None
            or original.subtype is not None
            or original.tag is not None
        )
    )


def _classification_review(run, reviewed, owner, association):
    original_route = "DIRECT" if run.profile_version == DIRECT_VERSION else "STANDARD"
    current_route, _, _ = extraction_route(association)
    current = ReviewClassificationFields(**dict(reviewed_classification(association)))
    original = None
    if reviewed is not None:
        original = ReviewClassificationFields(**dict(reviewed))
    elif owner is not None:
        # Earlier Direct results pinned the subject but lacked a full review snapshot.
        original = ReviewClassificationFields(**dict(owner.decision), equipment_choice=None)
    changed = (
        [
            key
            for key in ReviewClassificationFields.model_fields
            if getattr(original, key) != getattr(current, key)
        ]
        if original is not None
        else []
    )
    if original_route != current_route:
        changed.append("route")
    if original is None and original_route != current_route:
        severity = "WARNING"
        explanation = "The route changed. The original classification snapshot is unavailable."
    elif original is None:
        severity = "UNAVAILABLE"
        explanation = "The original classification snapshot is unavailable for this revision."
    elif not changed:
        severity = "UNCHANGED"
        explanation = "The current confirmed classification matches the extraction context."
    elif _classification_cleared(original, current):
        severity = "WARNING"
        explanation = "The confirmed classification used for this extraction was cleared."
    elif "route" in changed or "scope" in changed:
        severity = "WARNING"
        explanation = "The extraction route or applicable equipment scope changed after submission."
    elif original_route == "DIRECT" and set(changed) & {
        "registry_type",
        "subtype",
        "equipment_choice",
    }:
        severity = "WARNING"
        explanation = "The current equipment classification differs from the pinned Direct subject."
    else:
        severity = "INFORMATIONAL"
        explanation = (
            "The classification changed. Standard extraction searches the full equipment registry."
            if original_route == "STANDARD"
            else "The tag or document type changed. The pinned Direct subject remains in this run."
        )
    return HistoricalClassificationReview(
        original=original,
        current=current,
        changed_fields=changed,
        original_route=original_route,
        current_route=current_route,
        severity=severity,
        explanation=explanation,
    )


def _assertion_validation(audit):
    if audit is None:
        return None
    return {
        "state": (
            "REJECTED"
            if audit.fatal_diagnostics
            else "PARTIALLY_VALIDATED"
            if audit.quarantined
            else "VALIDATED"
        ),
        "counts": dict(
            received=audit.received,
            accepted=audit.accepted,
            quarantined=audit.quarantined,
        )
        if audit.received is not None
        else None,
        "rejections": [item["issues"][0] for item in audit.rejections[:32]],
    }


def _attempt_telemetry(call, started):
    usage = None
    cost = None
    if call and call.input_tokens is not None and call.output_tokens is not None:
        usage = AttemptUsage(input_tokens=call.input_tokens, output_tokens=call.output_tokens)
        if call.estimated_cost_usd is not None and call.pricing_basis:
            cost = AttemptCost(amount=call.estimated_cost_usd, pricing_version=call.pricing_basis)
    return {
        "provider_calls": int(started),
        "usage": usage,
        "estimated_cost": cost,
        "latency_ms": call.duration_ms if call else None,
        "validation_diagnostics": call.validation_diagnostics if call else [],
    }
