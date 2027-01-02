"""Document/processing ORM mappings and compatibility project/revision exports.

The API and document-worker both load these mappings. The worker does not
import FastAPI.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from powerforge_document_model import (
    DocumentOrigin,
    DocumentType,
    PageArtifactType,
    ProcessingRunStatus,
    RevisionDocumentStatus,
    SourceUnit,
)

# Compatibility exports: existing API/worker imports keep the same class identities.
from powerforge_persistence import Base as Base
from powerforge_persistence import Project as Project
from powerforge_persistence import ProjectRevision as ProjectRevision
from powerforge_persistence.projects import (
    project_status_enum as project_status_enum,
)
from powerforge_persistence.projects import (
    revision_status_enum as revision_status_enum,
)

document_type_enum = ENUM(
    DocumentType,
    name="document_type",
    create_type=False,
    values_callable=lambda enum: [member.value for member in enum],
)
document_origin_enum = ENUM(
    DocumentOrigin,
    name="document_origin",
    create_type=False,
    values_callable=lambda enum: [member.value for member in enum],
)
revision_document_status_enum = ENUM(
    RevisionDocumentStatus,
    name="revision_document_status",
    create_type=False,
    values_callable=lambda enum: [member.value for member in enum],
)
processing_run_status_enum = ENUM(
    ProcessingRunStatus,
    name="processing_run_status",
    create_type=False,
    values_callable=lambda enum: [member.value for member in enum],
)
page_artifact_type_enum = ENUM(
    PageArtifactType,
    name="page_artifact_type",
    create_type=False,
    values_callable=lambda enum: [member.value for member in enum],
)
source_unit_enum = ENUM(
    SourceUnit,
    name="source_unit",
    create_type=False,
    values_callable=lambda enum: [member.value for member in enum],
)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("storage_key", name="uq_documents_storage_key"),
        UniqueConstraint("project_id", "id", name="uq_documents_project_id_id"),
        CheckConstraint("size_bytes > 0", name="ck_documents_size_positive"),
        Index("ix_documents_project_id", "project_id"),
        Index("ix_documents_project_id_sha256", "project_id", "sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", name="fk_documents_project_id"),
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    file_extension: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class RevisionDocument(Base):
    """Revision-scoped association of a Document.

    ``project_id`` is intentionally denormalized so composite foreign keys can
    guarantee the revision, document, and inheritance source share one project.
    """

    __tablename__ = "revision_documents"
    __table_args__ = (
        UniqueConstraint(
            "revision_id",
            "document_id",
            name="uq_revision_documents_revision_id_document_id",
        ),
        ForeignKeyConstraint(
            ["project_id", "revision_id"],
            ["project_revisions.project_id", "project_revisions.id"],
            name="fk_revision_documents_revision",
        ),
        ForeignKeyConstraint(
            ["project_id", "document_id"],
            ["documents.project_id", "documents.id"],
            name="fk_revision_documents_document",
        ),
        ForeignKeyConstraint(
            ["project_id", "inherited_from_revision_id"],
            ["project_revisions.project_id", "project_revisions.id"],
            name="fk_revision_documents_inherited_from",
        ),
        CheckConstraint(
            "(origin = 'INHERITED') = (inherited_from_revision_id IS NOT NULL)",
            name="ck_revision_documents_origin_inherited_from",
        ),
        CheckConstraint(
            "(status = 'REMOVED') = (removed_at IS NOT NULL)",
            name="ck_revision_documents_status_removed_at",
        ),
        CheckConstraint(
            "inherited_from_revision_id IS NULL OR inherited_from_revision_id <> revision_id",
            name="ck_revision_documents_inherited_not_self",
        ),
        Index("ix_revision_documents_revision_id", "revision_id"),
        Index("ix_revision_documents_document_id", "document_id"),
        Index("ix_revision_documents_revision_id_status", "revision_id", "status"),
        Index(
            "ix_revision_documents_revision_id_document_type",
            "revision_id",
            "document_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    origin: Mapped[DocumentOrigin] = mapped_column(document_origin_enum, nullable=False)
    inherited_from_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[RevisionDocumentStatus] = mapped_column(
        revision_document_status_enum,
        nullable=False,
        server_default=text("'INCLUDED'::revision_document_status"),
    )
    document_type: Mapped[DocumentType] = mapped_column(
        document_type_enum,
        nullable=False,
        server_default=text("'UNKNOWN'::document_type"),
    )
    equipment_type: Mapped[str | None] = mapped_column(Text)
    equipment_choice: Mapped[str | None] = mapped_column(Text)
    equipment_subtype: Mapped[str | None] = mapped_column(Text)
    equipment_scope: Mapped[str | None] = mapped_column(Text)
    equipment_tag: Mapped[str | None] = mapped_column(Text)
    metadata_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    document_number: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    added_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    document: Mapped[Document] = relationship(
        viewonly=True,
        foreign_keys=[project_id, document_id],
        primaryjoin=(
            "and_(RevisionDocument.project_id == Document.project_id, "
            "RevisionDocument.document_id == Document.id)"
        ),
    )
    revision: Mapped[ProjectRevision] = relationship(
        viewonly=True,
        foreign_keys=[project_id, revision_id],
        primaryjoin=(
            "and_(RevisionDocument.project_id == ProjectRevision.project_id, "
            "RevisionDocument.revision_id == ProjectRevision.id)"
        ),
    )


class DocumentPage(Base):
    """Stable logical page of a Document. Not tied to a processing run."""

    __tablename__ = "document_pages"
    __table_args__ = (
        UniqueConstraint(
            "document_id",
            "page_number",
            name="uq_document_pages_document_id_page_number",
        ),
        UniqueConstraint("id", "document_id", name="uq_document_pages_id_document_id"),
        CheckConstraint("page_number >= 1", name="ck_document_pages_page_number_positive"),
        CheckConstraint(
            "rotation_degrees IN (0, 90, 180, 270)",
            name="ck_document_pages_rotation_degrees",
        ),
        Index("ix_document_pages_document_id", "document_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", name="fk_document_pages_document_id"),
        nullable=False,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    source_width: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    source_height: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    source_unit: Mapped[SourceUnit] = mapped_column(source_unit_enum, nullable=False)
    rotation_degrees: Mapped[int] = mapped_column(Integer, nullable=False)
    native_text_char_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class DocumentProcessingRun(Base):
    """One attempt to process a document under a processor version and profile hash."""

    __tablename__ = "document_processing_runs"
    __table_args__ = (
        Index("ix_document_processing_runs_document_id", "document_id"),
        Index(
            "ix_document_processing_runs_target",
            "document_id",
            "processor_version",
            "profile_hash",
        ),
        Index(
            "uq_document_processing_runs_one_live",
            "document_id",
            "processor_version",
            "profile_hash",
            unique=True,
            postgresql_where=text("status IN ('PENDING', 'RUNNING', 'COMPLETED')"),
        ),
        UniqueConstraint(
            "id",
            "document_id",
            name="uq_document_processing_runs_id_document_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", name="fk_document_processing_runs_document_id"),
        nullable=False,
    )
    processor_version: Mapped[str] = mapped_column(Text, nullable=False)
    profile_version: Mapped[str] = mapped_column(Text, nullable=False)
    profile_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[ProcessingRunStatus] = mapped_column(
        processing_run_status_enum,
        nullable=False,
        server_default=text("'PENDING'::processing_run_status"),
    )
    pages_total: Mapped[int | None] = mapped_column(Integer)
    pages_processed: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)


class PageArtifact(Base):
    """Derived file for one page of one processing attempt."""

    __tablename__ = "page_artifacts"
    __table_args__ = (
        UniqueConstraint("storage_key", name="uq_page_artifacts_storage_key"),
        UniqueConstraint(
            "processing_run_id",
            "document_page_id",
            "artifact_type",
            name="uq_page_artifacts_run_page_type",
        ),
        Index("ix_page_artifacts_document_page_id", "document_page_id"),
        Index("ix_page_artifacts_processing_run_id", "processing_run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    document_page_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("document_pages.id", name="fk_page_artifacts_document_page_id"),
        nullable=False,
    )
    processing_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("document_processing_runs.id", name="fk_page_artifacts_processing_run_id"),
        nullable=False,
    )
    artifact_type: Mapped[PageArtifactType] = mapped_column(page_artifact_type_enum, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    width_px: Mapped[int | None] = mapped_column(Integer)
    height_px: Mapped[int | None] = mapped_column(Integer)
    effective_dpi: Mapped[Decimal | None] = mapped_column(Numeric)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


# Exact artifact context available to Phase 6 composite provenance foreign keys.
PageArtifact.__table__.append_constraint(
    UniqueConstraint(
        "id", "processing_run_id", "document_page_id", name="uq_page_artifacts_context"
    )
)
