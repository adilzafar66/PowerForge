"""Read-only, revision-membership-scoped extraction queries."""

from datetime import datetime
from itertools import chain
from uuid import UUID

from sqlalchemy import Select, func, select, tuple_
from sqlalchemy.orm import Session

from powerforge_ai.serialization import identity_hash
from powerforge_api.exceptions import RevisionDocumentNotFound
from powerforge_api.schemas.extraction import (
    AssertionRejection,
    AttemptCost,
    AttemptUsage,
    Coverage,
    ExecutionSummary,
    ExtractionSummary,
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
from powerforge_extraction.audit.storage import ResponseAudit
from powerforge_extraction.configuration.versions import READABLE_EXTRACTION_VERSIONS
from powerforge_extraction.orchestration.launch import stage_details
from powerforge_extraction.orchestration.recovery import current_provider_jobs
from powerforge_extraction.persistence.controls import (
    RunExecution,
    UnitExecution,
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
from powerforge_extraction.persistence.operations import (
    ExtractionOperation,
    OperationItem,
)
from powerforge_extraction.persistence.relations import (
    BATCH_OWNERS,
    CLAIMS,
    OCCURRENCES,
    RESULTS,
)
from powerforge_extraction.persistence.results import read_plan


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
            ExtractionRun.context_revision_id == self.revision_id,
            ExtractionRun.initiated_from_revision_document_id == self.revision_document_id,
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
        counts = {run.id: self._document_counts(run.id) for run in rows}
        summaries = document_run_summaries(
            self.session,
            {
                run.id: run.status
                for run in rows
                if run.profile_version in READABLE_EXTRACTION_VERSIONS
            },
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

    def coverage(self, run: ExtractionRun, manifest: dict):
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
        effective = current_provider_jobs(manifest, rows)
        required = {r.unit_key for r in effective if r.required}
        successful = [r for r in effective if r.status == WorkUnitStatus.COMPLETED]
        completed = {r.unit_key for r in successful if r.required}
        return (
            Coverage(
                required_units=len(required),
                completed_required_units=len(completed),
                effective_work_unit_ids=[r.id for r in successful],
                complete=run.status == ExtractionRunStatus.COMPLETED and required == completed,
            ),
            rows,
            effective,
        )

    def detail(self, run_id: UUID) -> RunDetail:
        run = self._run(run_id)
        summary = self._document_counts(run.id)
        summary["document_summary"] = document_run_summaries(self.session, {run.id: run.status})[
            run.id
        ]
        cost, pending = document_cost(self.session, run.id)
        plan = read_plan(self.session, run.id)
        manifest = plan["manifest"] if plan else {}
        coverage, rows, effective = self.coverage(run, manifest)
        effective_ids = set(coverage.effective_work_unit_ids)
        control = self.session.get(RunExecution, run.id)
        configuration = control.configuration if control else {}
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
                profile_key=run.profile_version,
                execution_kind="EXTRACTION",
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
        computed = {
            "execution_profile",
            "effective",
            "retryable",
            "stale",
            "provider_calls",
            "usage",
            "latency_ms",
            "estimated_cost",
            "validation_diagnostics",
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
        stages = (
            stage_details(self.session.get(ExtractionOperation, original.operation_id).policy)
            if original
            else None
        )
        return RunDetail(
            run=RunResponse.model_validate(run).model_copy(update=summary),
            operation_id=original.operation_id if original else None,
            stages=stages,
            coverage=coverage,
            assertion_rejections=self._assertion_rejections(manifest, effective)
            if summary["document_summary"].rejected_assertions
            else [],
            execution=execution,
            settled_document_cost_usd=cost,
            document_cost_pending=bool(pending),
            can_browse_candidates=True,
            attempts=[
                UnitResponse.model_validate(
                    {
                        **{
                            k: getattr(r, k) for k in UnitResponse.model_fields if k not in computed
                        },
                        **_attempt_telemetry(calls.get(r.id), r.id in started_ids),
                        "execution_profile": stages.get(r.stage) if stages else None,
                        "effective": r.id in effective_ids,
                        "assertion_validation": _assertion_validation(audits.get(r.id)),
                        "retryable": False,
                        "stale": r.status == WorkUnitStatus.RUNNING
                        and r.lease_expires_at is not None
                        and r.lease_expires_at <= now,
                    }
                )
                for r in rows
            ],
        )

    def _assertion_rejections(self, manifest, effective):
        """Read persisted assertion diagnostics without opening restricted provider receipts."""
        equipment = {}
        for decision in manifest.get("decisions", ()):
            occurrence = decision.get("occurrence")
            if decision["unit_id"] and occurrence:
                name = occurrence["tag"] or occurrence["position"] or occurrence["equipment_type"]
                equipment.setdefault(decision["unit_id"], []).append(name)

        attempts = [row.id for row in effective if row.stage == "ATTRIBUTE_EXTRACTION"]
        rows = chain.from_iterable(
            self.session.execute(
                select(table.c.work_unit_id, table.c.unit_id, table.c.diagnostics)
                .where(table.c.work_unit_id.in_(attempts), table.c.unit_id.is_not(None))
                .order_by(table.c.work_unit_id, table.c.unit_id)
            ).all()
            for table in (RESULTS, BATCH_OWNERS)
        )
        return [
            AssertionRejection(
                attempt_id=attempt,
                equipment=", ".join(dict.fromkeys(equipment.get(unit, ()))) or None,
                ordinal=issue["ordinal"],
                attribute=issue.get("attribute"),
                rejected_value=issue.get("rejected_value"),
                rejected_unit=issue.get("rejected_unit"),
                reason=issue["code"],
            )
            for attempt, unit, diagnostics in rows
            for issue in diagnostics
            if type(issue.get("ordinal")) is int
        ]

    def _document_counts(self, run_id: UUID) -> dict:
        return {
            key: self.session.scalar(
                select(func.count()).select_from(table).where(table.c.run_id == run_id)
            )
            for key, table in (("equipment_count", OCCURRENCES), ("attribute_count", CLAIMS))
        }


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
