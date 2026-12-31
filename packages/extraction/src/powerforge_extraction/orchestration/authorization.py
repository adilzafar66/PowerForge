"""Shared consent and revision operation helpers."""

import secrets
from datetime import timedelta

from sqlalchemy import delete, func, select

from powerforge_extraction.errors import ExtractionNotFound
from powerforge_extraction.persistence.operations import (
    ExtractionOperation,
    OperationPreview,
)

PREVIEW_LIFETIME = timedelta(minutes=15)


def now(session):
    return session.scalar(select(func.clock_timestamp()))


def issue_preview(session, revision_id, preview):
    response = preview.response()
    if preview.review_hash is None:
        return {**response, "review_expires_at": None}
    timestamp = now(session)
    session.execute(
        delete(OperationPreview).where(
            OperationPreview.revision_id == revision_id, OperationPreview.expires_at <= timestamp
        )
    )
    record = OperationPreview(
        id=secrets.token_hex(32),
        revision_id=revision_id,
        plan_hash=preview.review_hash,
        expires_at=timestamp + PREVIEW_LIFETIME,
    )
    session.add(record)
    return {**response, "review_hash": record.id, "review_expires_at": record.expires_at}


def get_operation(session, project_id, revision_id, operation_id, *, lock=False):
    stmt = select(ExtractionOperation).where(
        ExtractionOperation.id == operation_id,
        ExtractionOperation.project_id == project_id,
        ExtractionOperation.revision_id == revision_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    operation = session.scalar(stmt)
    if operation is None:
        raise ExtractionNotFound("Extraction operation not found.")
    return operation


def writable(project, revision):
    return (
        project is not None
        and revision is not None
        and project.status not in {"ARCHIVED", "CANCELLED"}
        and revision.status != "SUPERSEDED"
    )
