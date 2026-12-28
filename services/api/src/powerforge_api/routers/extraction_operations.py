"""Phase 6F review, consent and recovery at the revision boundary."""

from dataclasses import asdict
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import Field, StrictBool, StrictInt, field_validator, model_validator
from sqlalchemy import select

from powerforge_api.routers.errors import model_api_errors
from powerforge_api.routers.extraction import (
    EnqueueDep,
    SessionDep,
    SettingsDep,
    action_errors,
    dispatch_committed,
)
from powerforge_api.services.extraction_operations import operation_detail
from powerforge_api.services.extraction_register import revision_read_only
from powerforge_api.services.revision_writes import lock_writable_revision
from powerforge_document_processing.models import RevisionDocument
from powerforge_document_processing.storage.base import ObjectStorage
from powerforge_document_processing.storage.factory import get_object_storage
from powerforge_extraction.errors import ExtractionConflict, ExtractionNotFound
from powerforge_extraction.operation_models import ExtractionOperation, OperationItem
from powerforge_extraction.operation_plan import (
    MAX_DOCUMENTS,
    Contract,
    OperationSelection,
    preview_operation,
    source_options,
)
from powerforge_extraction.operations import (
    admit_operation,
    cancel_operation,
    cancel_operation_item,
    get_operation,
    issue_preview,
    retry_operation_item,
)
from powerforge_extraction.unified import execution as unified_execution
from powerforge_extraction.unified import launch as unified_launch
from powerforge_extraction.unified.persistence import (
    read_claims,
    read_plan,
    read_recognition,
    read_result_history,
)

StorageDep = Annotated[ObjectStorage, Depends(get_object_storage)]

router = APIRouter(
    prefix="/api/projects/{project_id}/revisions/{revision_id}/extraction/operations",
    tags=["extraction operations"],
)


class SourcesRequest(Contract):
    revision_document_ids: list[UUID] = Field(min_length=1, max_length=MAX_DOCUMENTS)

    @field_validator("revision_document_ids")
    @classmethod
    def distinct(cls, ids):
        if len(set(ids)) != len(ids):
            raise ValueError("Select each document once")
        return ids


class StartRequest(Contract):
    selection: OperationSelection
    review_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_key: UUID
    external_processing_consent: Literal[True]

    @field_validator("external_processing_consent", mode="before")
    @classmethod
    def require_explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit consent for OpenAI processing is required")
        return value


class UnifiedStartRequest(StartRequest):
    selection: unified_launch.UnifiedSelection


class RetryRequest(Contract):
    revision_document_id: UUID
    step: Literal["layout", "resume", "auto"] | None = None
    stage: Literal["EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"] | None = None
    page_id: UUID | None = None
    expected_attempt: StrictInt | None = Field(default=None, ge=1)
    expected_attempts: StrictInt = Field(default=0, ge=0)
    acknowledge_unknown_outcome: StrictBool = False

    @model_validator(mode="after")
    def target(self):
        if self.stage is not None:
            if self.step is not None or self.page_id is None or self.expected_attempt is None:
                raise ValueError("Select the page and expected attempt for this AI stage")
        elif self.step is None or self.page_id is not None or self.expected_attempt is not None:
            raise ValueError("Select either a preparation action or a page stage")
        return self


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
        options = (
            unified_launch.source_options if settings.extraction_unified_enabled else source_options
        )
        return {
            **options(session, settings, project_id, revision_id, body.revision_document_ids),
            "read_only": readonly,
        }


@router.post("/preview")
def preview(
    project_id: UUID,
    revision_id: UUID,
    body: OperationSelection | unified_launch.UnifiedSelection,
    session: SessionDep,
    settings: SettingsDep,
    storage: StorageDep,
):
    with action_errors(session):
        if settings.extraction_unified_enabled:
            if not isinstance(body, unified_launch.UnifiedSelection):
                raise ExtractionConflict("Submit a document-scoped extraction preview.")
            response = unified_launch.preview_operation(
                session, settings, storage, project_id, revision_id, body
            )
            session.commit()
            return response
        if not isinstance(body, OperationSelection):
            raise ExtractionConflict("Unified extraction is disabled.")
        readonly = revision_read_only(session, project_id, revision_id)
        result = preview_operation(session, settings, project_id, revision_id, body)
        if readonly:
            result.errors.append("This revision is read-only.")
        response = issue_preview(session, revision_id, result)
        session.commit()
        return response


@router.post("", status_code=202)
def start(
    project_id: UUID,
    revision_id: UUID,
    body: StartRequest | UnifiedStartRequest,
    session: SessionDep,
    settings: SettingsDep,
    storage: StorageDep,
):
    with action_errors(session):
        lock_writable_revision(session, project_id, revision_id)
        if settings.extraction_unified_enabled:
            if not isinstance(body, UnifiedStartRequest):
                raise ExtractionConflict("Authorize a document-scoped extraction preview.")
            operation = unified_launch.launch(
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
            return {"id": operation_id}
        if not isinstance(body.selection, OperationSelection):
            raise ExtractionConflict("Unified extraction is disabled.")
        operation = admit_operation(
            session,
            settings,
            project_id,
            revision_id,
            body.request_key,
            body.review_hash,
            body.selection,
        )
        operation_id = operation.id
        session.commit()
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
        if operation.policy.get("workflow") == unified_launch.MODE:
            response = unified_execution.detail(session, operation)
            return response | {"read_only": readonly}
        return operation_detail(session, settings, operation, can_write=not readonly)


@router.post("/{operation_id}/cancel")
def cancel(
    project_id: UUID,
    revision_id: UUID,
    operation_id: UUID,
    session: SessionDep,
    settings: SettingsDep,
):
    with action_errors(session):
        lock_writable_revision(session, project_id, revision_id)
        operation = get_operation(session, project_id, revision_id, operation_id, lock=True)
        if operation.policy.get("workflow") == unified_launch.MODE:
            if operation.next_check_at:
                from powerforge_extraction.operations import now

                operation.cancel_requested_at = operation.cancel_requested_at or now(session)
                operation.next_check_at = now(session)
                session.commit()
            return unified_execution.detail(session, operation)
        if operation_detail(session, settings, operation, can_write=True)["can_cancel"]:
            cancel_operation(session, settings, operation)
        session.commit()
        return operation_detail(session, settings, operation, can_write=True)


@router.post("/{operation_id}/items/{revision_document_id}/cancel")
def cancel_document(
    project_id: UUID,
    revision_id: UUID,
    operation_id: UUID,
    revision_document_id: UUID,
    session: SessionDep,
    settings: SettingsDep,
):
    with action_errors(session):
        lock_writable_revision(session, project_id, revision_id)
        operation = get_operation(session, project_id, revision_id, operation_id, lock=True)
        if operation.policy.get("workflow") == unified_launch.MODE:
            from powerforge_extraction.operations import now

            item = session.get(OperationItem, (operation_id, revision_document_id))
            if item is None:
                raise ExtractionNotFound("Extraction document not found.")
            if operation.next_check_at:
                item.cancel_requested_at = item.cancel_requested_at or now(session)
                operation.next_check_at = now(session)
                session.commit()
            return unified_execution.detail(session, operation)
        cancel_operation_item(session, settings, operation, revision_document_id)
        session.commit()
        return operation_detail(session, settings, operation, can_write=True)


@router.post("/{operation_id}/retry", status_code=202)
def retry(
    project_id: UUID,
    revision_id: UUID,
    operation_id: UUID,
    body: RetryRequest,
    session: SessionDep,
    settings: SettingsDep,
    enqueue: EnqueueDep,
):
    with action_errors(session):
        lock_writable_revision(session, project_id, revision_id)
        operation = get_operation(session, project_id, revision_id, operation_id, lock=True)
        if operation.policy.get("workflow") == unified_launch.MODE:
            raise ExtractionConflict("Document extraction does not retry a dispatched attempt.")
        retry_operation_item(
            session,
            settings,
            operation,
            body.revision_document_id,
            body.step or "extraction",
            body.expected_attempts,
            body.acknowledge_unknown_outcome,
            page_id=body.page_id,
            stage=body.stage,
            expected_attempt=body.expected_attempt,
        )
        session.commit()
        dispatch_committed(session, settings, enqueue)
        return operation_detail(session, settings, operation, can_write=True)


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
            operation.policy.get("workflow") != unified_launch.MODE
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
