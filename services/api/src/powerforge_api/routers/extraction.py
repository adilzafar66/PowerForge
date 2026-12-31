"""Revision-scoped extraction run resources."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from powerforge_api.db import get_session
from powerforge_api.exceptions import ProjectError
from powerforge_api.routers.errors import http_for, model_api_errors
from powerforge_api.schemas.extraction import (
    ExtractionRegisterStatus,
    ExtractionSummary,
    RunDetail,
    RunList,
)
from powerforge_api.services import extraction_results
from powerforge_api.services.extraction_register import register_status
from powerforge_api.services.extraction_service import ExtractionReadService
from powerforge_api.services.revision_writes import lock_writable_revision
from powerforge_document_processing.storage.base import ObjectStorage, StorageError
from powerforge_document_processing.storage.factory import get_object_storage
from powerforge_extraction.errors import ExtractionError
from powerforge_extraction.orchestration.coordinator import ExtractionCoordinator
from powerforge_extraction.orchestration.enqueue import (
    CeleryExtractionEnqueue,
    get_extraction_enqueue,
)
from powerforge_extraction.sources.cache import load_source
from powerforge_shared.config import Settings, get_settings

router = APIRouter(
    prefix="/api/projects/{project_id}/revisions/{revision_id}/documents/{revision_document_id}/extraction",
    tags=["extraction"],
)


register_router = APIRouter(
    prefix="/api/projects/{project_id}/revisions/{revision_id}/extraction",
    tags=["extraction"],
)


@register_router.get("/status", response_model=ExtractionRegisterStatus)
def revision_status(
    project_id: UUID,
    revision_id: UUID,
    revision_document_ids: Annotated[list[UUID], Query(min_length=1, max_length=100)],
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ExtractionRegisterStatus:
    with model_api_errors():
        return ExtractionRegisterStatus(
            items=register_status(
                session,
                project_id,
                revision_id,
                revision_document_ids,
            )
        )


def service(
    project_id: UUID,
    revision_id: UUID,
    revision_document_id: UUID,
    session: Annotated[Session, Depends(get_session)],
) -> ExtractionReadService:
    try:
        return ExtractionReadService(session, project_id, revision_id, revision_document_id)
    except ProjectError as exc:
        raise http_for(exc) from exc


Service = Annotated[ExtractionReadService, Depends(service)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


@router.get("", response_model=ExtractionSummary)
def summary(reader: Service) -> ExtractionSummary:
    return reader.summary()


@router.get("/runs", response_model=RunList)
def history(
    reader: Service, limit: Limit = 50, cursor: Annotated[str | None, Query(max_length=512)] = None
) -> RunList:
    with model_api_errors():
        return reader.history(limit, cursor)


@router.get("/runs/{run_id}", response_model=RunDetail)
def detail(
    project_id: UUID,
    reader: Service,
    run_id: UUID,
    settings: Annotated[Settings, Depends(get_settings)],
) -> RunDetail:
    with model_api_errors():
        return reader.detail(run_id)


@contextmanager
def action_errors(session: Session) -> Iterator[None]:
    try:
        with model_api_errors():
            yield
    except ExtractionError as exc:
        session.rollback()
        raise HTTPException(
            status_code=exc.status_code, detail={"detail": str(exc), "code": exc.code}
        ) from None
    except Exception:
        session.rollback()
        raise


def dispatch_committed(
    session: Session, settings: Settings, enqueue: CeleryExtractionEnqueue
) -> None:
    try:
        ExtractionCoordinator(session, settings).dispatch(enqueue, purpose=None)
        session.commit()
    except Exception as exc:
        session.rollback()
        logging.getLogger(__name__).warning(
            "extraction delivery awaits recovery", extra={"error_class": type(exc).__name__}
        )


SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
EnqueueDep = Annotated[CeleryExtractionEnqueue, Depends(get_extraction_enqueue)]


def lock_viewer_action(reader: ExtractionReadService, project_id: UUID):
    lock_writable_revision(reader.session, project_id, reader.revision_id)
    return type(reader)(reader.session, project_id, reader.revision_id, reader.revision_document_id)


@router.get("/runs/{run_id}/document-results")
def document_results(
    reader: Service,
    run_id: UUID,
    request: Request,
    settings: SettingsDep,
    occurrence_id: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None,
):
    with model_api_errors():
        run = extraction_results.workflow(reader, run_id)
        return extraction_results.results(
            reader,
            run,
            can_review=bool(extraction_results.actor(request, settings, run)),
            occurrence_id=occurrence_id,
        )


@router.get("/runs/{run_id}/document-sources/{page_number}/image")
def document_image(
    reader: Service,
    run_id: UUID,
    page_number: int,
    storage: Annotated[ObjectStorage, Depends(get_object_storage)],
):
    with action_errors(reader.session):
        run = extraction_results.workflow(reader, run_id)
        if page_number not in run.selected_pages:
            raise HTTPException(404, "Page is outside the extraction source")
        try:
            source = load_source(reader.session, storage, run.id, pages=(page_number,))
        except (StorageError, ValueError, OSError) as exc:
            raise HTTPException(404, "The pinned source page is unavailable") from exc
        return Response(
            source.pages[0].webp,
            media_type="image/webp",
            headers={"Cache-Control": "private, no-store"},
        )


@router.post("/runs/{run_id}/claims/{attempt}/{ordinal}/reviews", status_code=201)
def review_claim(
    reader: Service,
    run_id: UUID,
    attempt: UUID,
    ordinal: int,
    request: Request,
    settings: SettingsDep,
    body: extraction_results.ClaimReview,
):
    with action_errors(reader.session):
        reader = lock_viewer_action(reader, reader.project_id)
        run = extraction_results.workflow(reader, run_id)
        key = extraction_results.submit_review(
            reader, run, attempt, ordinal, body, extraction_results.actor(request, settings, run)
        )
        reader.session.commit()
        return {"id": key}


@router.get("/runs/{run_id}/claims/{attempt}/{ordinal}/reviews/{occurrence_id}")
def claim_reviews(reader: Service, run_id: UUID, attempt: UUID, ordinal: int, occurrence_id: str):
    with model_api_errors():
        run = extraction_results.workflow(reader, run_id)
        return {
            "items": [
                dict(row)
                for row in extraction_results.review_history(
                    reader, run, attempt, ordinal, occurrence_id
                )
            ]
        }
