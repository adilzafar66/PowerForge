"""Build bounded classification requests from one completed processing run.

Read only the verified thumbnail artifacts.
"""

from __future__ import annotations

from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from powerforge_ai.providers import ClassificationImageInput
from powerforge_document_classification.errors import ClassificationErrorCode
from powerforge_document_classification.whole_document import WholeDocumentRequest, validate_limits
from powerforge_document_model import PageArtifactType
from powerforge_document_processing.models import Document, DocumentPage, PageArtifact
from powerforge_document_processing.storage.base import ObjectNotFound, ObjectStorage


class ClassificationAssemblyError(Exception):
    """Input or artifact problem found before a provider result can be stored."""

    def __init__(self, code: ClassificationErrorCode) -> None:
        self.code = code
        super().__init__(code.value)


def load_page_set(
    session: Session,
    document_id: object,
    pages_total: int | None,
) -> list[DocumentPage]:
    """Return pages 1..pages_total. Higher page numbers are ignored."""
    if pages_total is None or pages_total < 1:
        raise ClassificationAssemblyError(ClassificationErrorCode.CLASSIFICATION_INPUT_ERROR)
    pages = list(
        session.scalars(
            select(DocumentPage)
            .where(
                DocumentPage.document_id == document_id,
                DocumentPage.page_number >= 1,
                DocumentPage.page_number <= pages_total,
            )
            .order_by(DocumentPage.page_number)
        ).all()
    )
    expected = list(range(1, pages_total + 1))
    if [page.page_number for page in pages] != expected:
        raise ClassificationAssemblyError(ClassificationErrorCode.CLASSIFICATION_INPUT_ERROR)
    return pages


def build_whole_document_request(
    session: Session,
    storage: ObjectStorage,
    document: Document,
    processing_run_id: UUID,
    pages: list[DocumentPage],
) -> WholeDocumentRequest:
    validate_limits(len(pages), 0)
    artifacts = session.scalars(
        select(PageArtifact).where(
            PageArtifact.processing_run_id == processing_run_id,
            PageArtifact.artifact_type == PageArtifactType.THUMBNAIL,
            PageArtifact.document_page_id.in_([page.id for page in pages]),
        )
    ).all()
    by_page = {artifact.document_page_id: artifact for artifact in artifacts}
    if len(by_page) != len(pages):
        raise ClassificationAssemblyError(ClassificationErrorCode.ARTIFACT_UNAVAILABLE)
    validate_limits(len(pages), sum(4 * ((a.size_bytes + 2) // 3) for a in artifacts))
    images = []
    for page in pages:
        artifact = by_page[page.id]
        try:
            stream = storage.get(artifact.storage_key)
            try:
                data = stream.read(artifact.size_bytes + 1)
            finally:
                stream.close()
        except ObjectNotFound as exc:
            raise ClassificationAssemblyError(ClassificationErrorCode.ARTIFACT_UNAVAILABLE) from exc
        if (
            artifact.mime_type not in {"image/webp", "image/png", "image/jpeg"}
            or len(data) != artifact.size_bytes
            or sha256(data).hexdigest() != artifact.sha256
        ):
            raise ClassificationAssemblyError(ClassificationErrorCode.ARTIFACT_UNAVAILABLE)
        images.append(
            ClassificationImageInput(
                page_number=page.page_number,
                mime_type=artifact.mime_type,
                data=data,
            )
        )
    return WholeDocumentRequest(filename=document.original_filename, images=tuple(images))
