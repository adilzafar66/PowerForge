"""Locate included documents and their completed processing versions."""

from sqlalchemy import and_, select

from powerforge_document_model import DEFAULT_PROFILE
from powerforge_document_processing.models import Document, DocumentProcessingRun, RevisionDocument


def scoped_sources(session, project_id, revision_id, ids):
    """Same active processing profile as Documents. Missing IDs never expose foreign metadata."""
    processing = DocumentProcessingRun
    rows = session.execute(
        select(RevisionDocument, Document, processing)
        .join(Document, Document.id == RevisionDocument.document_id)
        .outerjoin(
            processing,
            and_(
                processing.document_id == Document.id,
                processing.processor_version == DEFAULT_PROFILE.processor_version,
                processing.profile_hash == DEFAULT_PROFILE.profile_hash,
                processing.status == "COMPLETED",
            ),
        )
        .where(
            RevisionDocument.project_id == project_id,
            RevisionDocument.revision_id == revision_id,
            RevisionDocument.id.in_(ids),
            Document.project_id == project_id,
        )
    )
    return {row[0].id: tuple(row) for row in rows}
