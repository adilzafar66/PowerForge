"""Phase 6F review, consent and recovery at the revision boundary."""

from dataclasses import asdict
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from powerforge_api.routers.errors import model_api_errors
from powerforge_api.routers.extraction import (
    EnqueueDep,
    SessionDep,
    SettingsDep,
    action_errors,
)
from powerforge_api.services.extraction_register import revision_read_only
from powerforge_api.services.extraction_run_summary import document_run_summaries
from powerforge_api.services.revision_writes import lock_writable_revision
from powerforge_document_processing.models import RevisionDocument
from powerforge_document_processing.storage.base import ObjectStorage
from powerforge_document_processing.storage.factory import get_object_storage
from powerforge_extraction.configuration.versions import READABLE_WORKFLOW_VERSIONS
from powerforge_extraction.errors import ExtractionNotFound
from powerforge_extraction.orchestration import launch as extraction_launch
from powerforge_extraction.orchestration import recovery as extraction_recovery
from powerforge_extraction.orchestration.authorization import (
    get_operation,
    now,
)
from powerforge_extraction.persistence.models import ExtractionRun
from powerforge_extraction.persistence.operations import (
    ExtractionOperation,
    OperationItem,
)
from powerforge_extraction.persistence.results import (
    read_claims,
    read_plan,
    read_result_history,
)
from powerforge_extraction.persistence.workflow import read_recognition

MAX_DOCUMENTS = 50

StorageDep = Annotated[ObjectStorage, Depends(get_object_storage)]

router = APIRouter(
    prefix="/api/projects/{project_id}/revisions/{revision_id}/extraction/operations",
    tags=["extraction operations"],
)


class SourcesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    revision_document_ids: list[UUID] = Field(min_length=1, max_length=MAX_DOCUMENTS)

    @field_validator("revision_document_ids")
    @classmethod
    def distinct(cls, ids):
        if len(set(ids)) != len(ids):
            raise ValueError("Select each document once")
        return ids


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    selection: extraction_launch.ExtractionSelection
    review_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_key: UUID
    external_processing_consent: Literal[True]

    @field_validator("external_processing_consent", mode="before")
    @classmethod
    def require_explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit consent for OpenAI processing is required")
        return value


@router.post("/sources")
def sources(
    project_id: UUID,
    revision_id: UUID,
    body: SourcesRequest,
    session: SessionDep,
    settings: SettingsDep,
):
    with model_api_errors():
        readonly = revision_read_only(session, project_id, revision_id)
        return {
            **extraction_launch.source_options(
                session, settings, project_id, revision_id, body.revision_document_ids
            ),
            "read_only": readonly,
        }


@router.post("/preview")
def preview(
    project_id: UUID,
    revision_id: UUID,
    body: extraction_launch.ExtractionSelection,
    session: SessionDep,
    settings: SettingsDep,
    storage: StorageDep,
):
    with action_errors(session):
        response = extraction_launch.preview_operation(
            session, settings, storage, project_id, revision_id, body
        )
        session.commit()
        return response


@router.post("", status_code=202)
def start(
    project_id: UUID,
    revision_id: UUID,
    body: StartRequest,
    session: SessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    enqueue: EnqueueDep,
):
    with action_errors(session):
        lock_writable_revision(session, project_id, revision_id)
        operation = extraction_launch.launch(
            session,
            settings,
            storage,
            project_id,
            revision_id,
            body.request_key,
            body.review_hash,
            body.selection,
        )
        operation_id = operation.id
        session.commit()
        enqueue.notify_operation(operation_id)
        return {"id": operation_id}


@router.get("")
def recent(
    project_id: UUID,
    revision_id: UUID,
    session: SessionDep,
    revision_document_id: UUID | None = None,
):
    with model_api_errors():
        revision_read_only(session, project_id, revision_id)
        stmt = (
            select(ExtractionOperation.id, ExtractionOperation.created_at)
            .distinct()
            .join(OperationItem, OperationItem.operation_id == ExtractionOperation.id)
            .join(RevisionDocument, RevisionDocument.id == OperationItem.revision_document_id)
            .where(
                ExtractionOperation.project_id == project_id,
                ExtractionOperation.revision_id == revision_id,
                RevisionDocument.project_id == project_id,
                RevisionDocument.revision_id == revision_id,
                RevisionDocument.status == "INCLUDED",
                RevisionDocument.document_id == OperationItem.document_id,
            )
        )
        stmt = (
            stmt.where(RevisionDocument.id == revision_document_id)
            if revision_document_id
            else stmt.where(ExtractionOperation.next_check_at.is_not(None))
        )
        rows = session.execute(
            stmt.order_by(
                ExtractionOperation.created_at.desc(), ExtractionOperation.id.desc()
            ).limit(10 if revision_document_id else MAX_DOCUMENTS)
        )
        return {"items": [{"id": row.id, "created_at": row.created_at} for row in rows]}


@router.get("/{operation_id}")
def detail(
    project_id: UUID,
    revision_id: UUID,
    operation_id: UUID,
    session: SessionDep,
    settings: SettingsDep,
):
    with action_errors(session):
        operation = get_operation(session, project_id, revision_id, operation_id)
        readonly = revision_read_only(session, project_id, revision_id)
        return _operation_detail(session, operation) | {"read_only": readonly}


def _operation_detail(session, operation):
    detail = extraction_recovery.detail(session, operation)
    terminal = [
        item
        for item in detail["items"]
        if item["run_id"] and item["phase"] not in {"recognizing", "routing", "extracting"}
    ]
    if terminal:
        statuses = dict(
            session.execute(
                select(ExtractionRun.id, ExtractionRun.status).where(
                    ExtractionRun.id.in_([item["run_id"] for item in terminal])
                )
            ).all()
        )
        summaries = document_run_summaries(session, statuses)
        for item in terminal:
            summary = summaries.get(item["run_id"])
            if summary and summary.outcome:
                if (summary.outcome, item["phase"]) != ("COMPLETED", "empty"):
                    item["phase"] = summary.outcome.lower()
                item["rejected_assertions"] = summary.rejected_assertions
    return detail


@router.post("/{operation_id}/cancel")
def cancel(
    project_id: UUID,
    revision_id: UUID,
    operation_id: UUID,
    session: SessionDep,
    settings: SettingsDep,
    enqueue: EnqueueDep,
):
    with action_errors(session):
        lock_writable_revision(session, project_id, revision_id)
        operation = get_operation(session, project_id, revision_id, operation_id, lock=True)
        if operation.next_check_at:
            operation.cancel_requested_at = operation.cancel_requested_at or now(session)
            operation.next_check_at = now(session)
            session.commit()
            enqueue.notify_operation(operation_id)
        return _operation_detail(session, operation)


@router.post("/{operation_id}/items/{revision_document_id}/cancel")
def cancel_document(
    project_id: UUID,
    revision_id: UUID,
    operation_id: UUID,
    revision_document_id: UUID,
    session: SessionDep,
    settings: SettingsDep,
    enqueue: EnqueueDep,
):
    with action_errors(session):
        lock_writable_revision(session, project_id, revision_id)
        operation = get_operation(session, project_id, revision_id, operation_id, lock=True)
        item = session.get(OperationItem, (operation_id, revision_document_id))
        if item is None:
            raise ExtractionNotFound("Extraction document not found.")
        if operation.next_check_at:
            item.cancel_requested_at = item.cancel_requested_at or now(session)
            operation.next_check_at = now(session)
            session.commit()
            enqueue.notify_operation(operation_id)
        return _operation_detail(session, operation)


@router.get("/{operation_id}/items/{revision_document_id}/results")
def document_results(
    project_id: UUID,
    revision_id: UUID,
    operation_id: UUID,
    revision_document_id: UUID,
    session: SessionDep,
):
    with action_errors(session):
        revision_read_only(session, project_id, revision_id)
        operation = get_operation(session, project_id, revision_id, operation_id)
        item = session.get(OperationItem, (operation_id, revision_document_id))
        source = session.get(RevisionDocument, revision_document_id)
        if (
            operation.policy.get("workflow") not in READABLE_WORKFLOW_VERSIONS
            or item is None
            or source is None
            or source.status != "INCLUDED"
            or source.revision_id != revision_id
            or source.project_id != project_id
            or source.document_id != item.document_id
        ):
            raise ExtractionNotFound("Document extraction result not found.")
        if item.extraction_run_id is None:
            return {"inventory": [], "unresolved": [], "plan": None, "claims": [], "admissions": []}
        inventory = read_recognition(session, item.extraction_run_id)
        return {
            "inventory": [asdict(row) for row in inventory.occurrences] if inventory else [],
            "unresolved": inventory.unresolved if inventory else [],
            "plan": read_plan(session, item.extraction_run_id),
            "claims": read_claims(session, item.extraction_run_id),
            "admissions": read_result_history(session, item.extraction_run_id),
        }
