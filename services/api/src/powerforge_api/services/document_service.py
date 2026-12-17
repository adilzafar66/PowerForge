"""Upload, list, get, edit, remove, restore, reuse and download links for revision documents.

Locking follows decision D11: a mutation holds the project row FOR SHARE, then the
revision row FOR UPDATE, then re-checks mutability. It never upgrades its project
lock. Object storage is written before any lock is taken, so slow uploads never hold
database locks; a failure after the write removes the object again.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, BinaryIO

from sqlalchemy import Select, and_, or_, select
from sqlalchemy.orm import Session, aliased

from powerforge_api.db_errors import integrity_guard
from powerforge_api.exceptions import (
    AIClassificationDisabled,
    ClassificationInProgressError,
    ClassificationNotAcceptable,
    ClassificationNotComplete,
    ClassificationNotRetryableError,
    ClassificationPredictionNotFound,
    ClassificationRunNotFound,
    CrossProjectDocumentAccess,
    DocumentAlreadyInRevision,
    DocumentRemoved,
    PageNotFound,
    ProcessingNotComplete,
    ProcessingNotRetryableError,
    ProjectError,
    ProjectNotFound,
    RevisionDocumentNotFound,
    RevisionNotFound,
    RevisionProjectMismatch,
    StorageDownloadFailed,
    StorageUploadFailed,
)
from powerforge_api.schemas.classification_decision import (
    HISTORICAL_DISPLAY_TYPES,
    ClassificationDecision,
    ClassificationDecisionWrite,
    EquipmentSelection,
)
from powerforge_api.schemas.documents import (
    ClassificationAlternativeResponse,
    ClassificationAttemptSummary,
    ClassificationDetailResponse,
    ClassificationPageListResponse,
    ClassificationPagePredictionResponse,
    ClassificationRunListResponse,
    ClassificationRunResponse,
    ClassificationSuggestionSummary,
    ClassificationSummaryResponse,
    DocumentPageResponse,
    DocumentStatusFilter,
    DocumentSummary,
    DownloadUrlResponse,
    PageArtifactInfo,
    ProcessingStatusResponse,
    ProcessingSummary,
    ReuseDocumentRequest,
    RevisionDocumentResponse,
    RevisionDocumentUpdate,
    UploadResponse,
)
from powerforge_api.services.file_ingest import IngestedUpload, ingest_upload
from powerforge_api.services.file_inspector import FileInspector, InspectionResult
from powerforge_api.services.revision_documents import (
    assert_documents_mutable,
)
from powerforge_api.services.revision_writes import lock_writable_revision
from powerforge_document_classification.fake import FakeClassificationProvider
from powerforge_document_classification.service import (
    ClassificationDisabled,
    ClassificationDocumentSummary,
    ClassificationHistoryEntry,
    ClassificationInProgress,
    ClassificationNotRetryable,
    ClassificationPageView,
    ClassificationService,
    DocumentClassificationEnqueue,
)
from powerforge_document_classification.service import (
    ProcessingNotComplete as ClassificationProcessingNotComplete,
)
from powerforge_document_model import (
    ClassificationRunStatus,
    ClassificationScope,
    DocumentClassification,
    DocumentOrigin,
    PageArtifactType,
    ProcessingRunStatus,
    RevisionDocumentStatus,
    build_storage_key,
)
from powerforge_document_processing.models import (
    ClassificationPrediction,
    Document,
    DocumentClassificationRun,
    DocumentPage,
    DocumentProcessingRun,
    PageArtifact,
    Project,
    ProjectRevision,
    RevisionDocument,
)
from powerforge_document_processing.processing import (
    DocumentProcessingEnqueue,
    ProcessingNotRetryable,
    ProcessingService,
)
from powerforge_document_processing.storage.base import DispositionType, ObjectStorage
from powerforge_shared.config import Settings

logger = logging.getLogger(__name__)

_LIKE_ESCAPE = "\\"
_ARTIFACT_FILENAMES = {
    PageArtifactType.ANALYSIS_IMAGE: "analysis.png",
    PageArtifactType.THUMBNAIL: "thumbnail.webp",
    PageArtifactType.NATIVE_TEXT: "native.txt",
}


class _ReadOnlyEnqueue:
    """Stand-in so a read can construct ProcessingService without publishing a task."""

    def enqueue_document_processing(self, run_id: uuid.UUID) -> None:
        return None


class _NoopClassificationEnqueue:
    """Stand-in so a classification read never publishes a task."""

    def enqueue_document_classification(self, run_id: uuid.UUID) -> None:
        return None


@dataclass(frozen=True)
class UploadMetadata:
    """Revision-scoped metadata supplied by the uploader. Blank values are None."""

    document_type: DocumentClassification = DocumentClassification.UNKNOWN
    document_number: str | None = None
    description: str | None = None
    notes: str | None = None


@dataclass(frozen=True)
class _MutationResult:
    """What a mutation did, so the caller can log and decide whether the revision changed."""

    revision_document_id: uuid.UUID
    document_id: uuid.UUID
    changed: bool = True
    log_extra: Mapping[str, Any] = field(default_factory=dict)


class DocumentService:
    def __init__(
        self,
        session: Session,
        storage: ObjectStorage,
        settings: Settings,
        enqueue: DocumentProcessingEnqueue | None = None,
        classification_enqueue: DocumentClassificationEnqueue | None = None,
    ) -> None:
        self.session = session
        self.storage = storage
        self.settings = settings
        self._enqueue = enqueue
        self._classification_enqueue = classification_enqueue

    def upload(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        fileobj: BinaryIO,
        filename: str,
        metadata: UploadMetadata | None = None,
    ) -> UploadResponse:
        metadata = metadata or UploadMetadata()
        project, revision = self._load_context(project_id, revision_id)
        assert_documents_mutable(project, revision)
        # Release the connection before the slow ingest and storage work; the locked
        # step below reloads everything it needs.
        self.session.rollback()

        document_id = uuid.uuid4()
        with ingest_upload(fileobj, filename, self.settings.max_upload_bytes) as upload:
            inspection = FileInspector(self.settings.max_image_pixels).inspect(
                upload.file, upload.extension
            )
            key = build_storage_key(project_id, document_id, upload.extension)
            self._store_object(project_id, revision_id, document_id, key, upload, inspection)
            try:
                revision_document_id, duplicate_ids = self._record(
                    project_id,
                    revision_id,
                    document_id,
                    key,
                    upload,
                    inspection,
                    metadata,
                )
            except BaseException as exc:
                self.session.rollback()
                self._log_database_failure(project_id, revision_id, document_id, exc)
                self._discard_object(project_id, document_id, key)
                raise

        # The upload is committed from here on; nothing below may remove the object.
        # Ensure runs before the response is built so a new upload already shows PENDING.
        self._ensure_processing(document_id)
        response = self._load_response(project_id, revision_id, revision_document_id)
        logger.info(
            "document uploaded",
            extra={
                "project_id": project_id,
                "revision_id": revision_id,
                "document_id": document_id,
                "revision_document_id": revision_document_id,
                "size_bytes": upload.size,
                "duplicate_detected": bool(duplicate_ids),
            },
        )
        if duplicate_ids:
            logger.info(
                "duplicate document detected",
                extra={
                    "project_id": project_id,
                    "revision_id": revision_id,
                    "document_id": document_id,
                    "duplicate_count": len(duplicate_ids),
                },
            )
        return UploadResponse(
            **response.model_dump(),
            duplicate_detected=bool(duplicate_ids),
            duplicate_document_ids=duplicate_ids,
        )

    def _ensure_processing(self, document_id: uuid.UUID) -> None:
        """Start processing after the document row is committed. Never fails the upload."""
        if self._enqueue is None:
            return
        try:
            ProcessingService(
                self.session,
                self.storage,
                self._enqueue,
            ).ensure_document_processing(document_id)
        except Exception:
            logger.exception(
                "document processing ensure failed",
                extra={"document_id": document_id},
            )

    def list_documents(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        *,
        status: DocumentStatusFilter = DocumentStatusFilter.INCLUDED,
        document_type: DocumentClassification | None = None,
        origin: DocumentOrigin | None = None,
        search: str | None = None,
    ) -> list[RevisionDocumentResponse]:
        self._load_context(project_id, revision_id)
        stmt = self._view_statement(project_id, revision_id)
        if status != DocumentStatusFilter.ALL:
            stmt = stmt.where(RevisionDocument.status == RevisionDocumentStatus(status.value))
        if document_type is not None:
            matches = [document_type] + [
                DocumentClassification(raw)
                for raw, displayed in HISTORICAL_DISPLAY_TYPES.items()
                if displayed == document_type
            ]
            stmt = stmt.where(RevisionDocument.document_type.in_(matches))
        if origin is not None:
            stmt = stmt.where(RevisionDocument.origin == origin)
        if search and search.strip():
            pattern = _like_pattern(search)
            stmt = stmt.where(
                or_(
                    Document.original_filename.ilike(pattern, escape=_LIKE_ESCAPE),
                    RevisionDocument.document_number.ilike(pattern, escape=_LIKE_ESCAPE),
                    RevisionDocument.description.ilike(pattern, escape=_LIKE_ESCAPE),
                )
            )
        stmt = stmt.order_by(
            RevisionDocument.added_at,
            Document.original_filename,
            RevisionDocument.id,
        )
        return self._with_processing(list(self.session.execute(stmt).all()))

    def get_document(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> RevisionDocumentResponse:
        self._load_context(project_id, revision_id)
        return self._load_response(project_id, revision_id, revision_document_id)

    def get_processing(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> ProcessingStatusResponse:
        """The current run for this association. No run is a 200 with a null summary."""
        _, document = self._require_association(project_id, revision_id, revision_document_id)
        return _status_response(self._processing().current_run(document.id))

    def retry_processing(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> ProcessingStatusResponse:
        """Start a new attempt after a failed run. Not a revision mutation."""
        _, document = self._require_association(project_id, revision_id, revision_document_id)
        try:
            run = self._processing().retry_failed_processing(document.id)
        except ProcessingNotRetryable as exc:
            raise ProcessingNotRetryableError("Processing cannot be retried") from exc
        return _status_response(run)

    def get_classification(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> ClassificationDetailResponse:
        """Suggestion and attempt for this association. Does not create a run or publish a task."""
        association, document = self._require_association(
            project_id, revision_id, revision_document_id
        )
        summary = self._classification().summaries_for_documents([document.id])[document.id]
        return _classification_detail(association, summary, self.settings.ai_classification_enabled)

    def list_classification_runs(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> ClassificationRunListResponse:
        """Classification history. Does not create a run or publish a task."""
        _, document = self._require_association(project_id, revision_id, revision_document_id)
        entries = self._classification().history_for_document(document.id)
        return ClassificationRunListResponse(
            enabled=self.settings.ai_classification_enabled,
            items=[_classification_run(entry) for entry in entries],
        )

    def list_classification_pages(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> ClassificationPageListResponse:
        """Page predictions from the completed suggestion. Does not create or publish a run."""
        _, document = self._require_association(project_id, revision_id, revision_document_id)
        pages = self._classification().page_predictions_for_document(document.id)
        if pages is None:
            raise ClassificationNotComplete("Classification is not complete")
        return ClassificationPageListResponse(
            enabled=self.settings.ai_classification_enabled,
            items=[_classification_page(page) for page in pages],
        )

    def reclassify(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> ClassificationDetailResponse:
        """Start a new classification attempt. Not a revision mutation."""
        _, document = self._require_association(project_id, revision_id, revision_document_id)
        try:
            self._classification(publish=True).reclassify_document(document.id)
        except (
            ClassificationDisabled,
            ClassificationProcessingNotComplete,
            ClassificationInProgress,
            ClassificationNotRetryable,
        ) as exc:
            _map_classification(exc)
        return self.get_classification(project_id, revision_id, revision_document_id)

    def retry_classification(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
        run_id: uuid.UUID,
    ) -> ClassificationDetailResponse:
        """Retry one failed classification run. Not a revision mutation."""
        _, document = self._require_association(project_id, revision_id, revision_document_id)
        run = self.session.get(DocumentClassificationRun, run_id)
        if run is None or run.document_id != document.id:
            raise ClassificationRunNotFound("Classification run not found")
        try:
            self._classification(publish=True).retry_failed_classification(run_id)
        except (
            ClassificationDisabled,
            ClassificationProcessingNotComplete,
            ClassificationInProgress,
            ClassificationNotRetryable,
        ) as exc:
            _map_classification(exc)
        return self.get_classification(project_id, revision_id, revision_document_id)

    def accept_prediction(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
        prediction_id: uuid.UUID,
    ) -> RevisionDocumentResponse:
        """Copy the predicted type onto this association and record the accepted prediction."""

        def apply(_revision: ProjectRevision) -> _MutationResult:
            association = self._load_association(project_id, revision_id, revision_document_id)
            if association.status == RevisionDocumentStatus.REMOVED:
                raise DocumentRemoved("Restore the document before accepting a classification")
            prediction = self.session.get(ClassificationPrediction, prediction_id)
            if prediction is None or prediction.document_id != association.document_id:
                raise ClassificationPredictionNotFound("Classification prediction not found")
            if prediction.scope != ClassificationScope.DOCUMENT:
                raise ClassificationNotAcceptable("Only a document prediction can be accepted")
            run = self.session.get(DocumentClassificationRun, prediction.classification_run_id)
            if (
                run is None
                or run.document_id != association.document_id
                or run.status != ClassificationRunStatus.COMPLETED
            ):
                raise ClassificationNotAcceptable("Only a completed classification can be accepted")
            if association.equipment_scope is not None:
                raise ClassificationNotAcceptable("Use a complete classification decision")
            association.decision_revision += 1
            association.document_type = prediction.predicted_type
            association.accepted_classification_prediction_id = prediction.id
            return _MutationResult(
                association.id,
                association.document_id,
                log_extra={
                    "prediction_id": prediction.id,
                    "predicted_type": prediction.predicted_type.value,
                },
            )

        result = self._mutate(project_id, revision_id, "accept_classification", apply)
        self._log("classification accepted", project_id, revision_id, result)
        return self._load_response(project_id, revision_id, result.revision_document_id)

    def list_pages(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> list[DocumentPageResponse]:
        _, document = self._require_association(project_id, revision_id, revision_document_id)
        run = self._require_completed(document.id)
        return self._pages_for(document.id, run.id)

    def get_page(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
        page_id: uuid.UUID,
    ) -> DocumentPageResponse:
        _, document = self._require_association(project_id, revision_id, revision_document_id)
        run = self._require_completed(document.id)
        page = self._require_page(document.id, page_id)
        artifacts = self._artifacts_for(run.id, [page.id])
        return _page_response(page, artifacts.get(page.id, []))

    def create_artifact_url(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
        page_id: uuid.UUID,
        artifact_type: str,
    ) -> DownloadUrlResponse:
        """Sign one artifact of the current completed run. No storage key in the body."""
        _, document = self._require_association(project_id, revision_id, revision_document_id)
        run = self._require_completed(document.id)
        page = self._require_page(document.id, page_id)
        parsed = _parse_artifact_type(artifact_type)
        artifact = self.session.scalar(
            select(PageArtifact).where(
                PageArtifact.processing_run_id == run.id,
                PageArtifact.document_page_id == page.id,
                PageArtifact.artifact_type == parsed,
            )
        )
        if artifact is None:
            raise PageNotFound("Artifact not found")
        filename = _ARTIFACT_FILENAMES[parsed]
        disposition: DispositionType = (
            "attachment" if parsed == PageArtifactType.NATIVE_TEXT else "inline"
        )
        expires_seconds = self.settings.s3_signed_url_expires_seconds
        expires_at = datetime.now(UTC) + timedelta(seconds=expires_seconds)
        try:
            url = self.storage.create_download_url(
                artifact.storage_key,
                filename,
                artifact.mime_type,
                disposition,
                expires_seconds,
            )
        except Exception as exc:
            logger.error(
                "artifact url signing failed",
                extra={
                    "project_id": project_id,
                    "document_id": document.id,
                    "page_id": page_id,
                    "error_class": type(exc).__name__,
                },
            )
            raise StorageDownloadFailed("Could not create a download link") from None
        return DownloadUrlResponse(url=url, expires_at=expires_at, filename=filename)

    def create_download_url(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
        disposition: DispositionType = "attachment",
    ) -> DownloadUrlResponse:
        """Sign a download URL for one association. A read: no locks, any status allowed."""
        self._load_context(project_id, revision_id)
        row = self.session.execute(
            self._view_statement(project_id, revision_id).where(
                RevisionDocument.id == revision_document_id
            )
        ).one_or_none()
        if row is None:
            raise RevisionDocumentNotFound(f"Document {revision_document_id} not found")
        _, document, _ = row
        key, filename, mime_type = (
            document.storage_key,
            document.original_filename,
            document.mime_type,
        )
        document_id = document.id
        expires_seconds = self.settings.s3_signed_url_expires_seconds
        expires_at = datetime.now(UTC) + timedelta(seconds=expires_seconds)
        try:
            url = self.storage.create_download_url(
                key, filename, mime_type, disposition, expires_seconds
            )
        except Exception as exc:
            logger.error(
                "download url signing failed",
                extra={
                    "project_id": project_id,
                    "revision_id": revision_id,
                    "document_id": document_id,
                    "error_class": type(exc).__name__,
                },
            )
            # The SDK message can carry endpoints or request details; never forward it.
            raise StorageDownloadFailed("Could not create a download link") from None
        logger.info(
            "document download url issued",
            extra={
                "project_id": project_id,
                "revision_id": revision_id,
                "document_id": document_id,
                "revision_document_id": revision_document_id,
                "disposition": disposition,
                "expires_seconds": expires_seconds,
            },
        )
        return DownloadUrlResponse(url=url, expires_at=expires_at, filename=filename)

    def _load_context(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
    ) -> tuple[Project, ProjectRevision]:
        project = self.session.get(Project, project_id)
        if project is None:
            raise ProjectNotFound(f"Project {project_id} not found")
        revision = self.session.get(ProjectRevision, revision_id)
        if revision is None:
            raise RevisionNotFound(f"Revision {revision_id} not found")
        if revision.project_id != project_id:
            raise RevisionProjectMismatch("Revision does not belong to this project")
        return project, revision

    def update_metadata(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
        data: RevisionDocumentUpdate,
    ) -> RevisionDocumentResponse:
        updates = data.provided_metadata()

        def apply(_revision: ProjectRevision) -> _MutationResult:
            association = self._load_association(project_id, revision_id, revision_document_id)
            if association.status == RevisionDocumentStatus.REMOVED:
                raise DocumentRemoved("Restore the document before editing its metadata")
            decision_write = data.classification_decision
            if decision_write is not None:
                self._apply_classification(association, decision_write)
            if "document_type" in updates:
                if association.equipment_scope is not None:
                    raise ClassificationNotAcceptable("Use a complete classification decision")
                association.decision_revision += 1
            changed = sorted(
                name for name, value in updates.items() if getattr(association, name) != value
            )
            for name in changed:
                setattr(association, name, updates[name])
            # Any submitted type clears acceptance, including a resubmit of the stored type.
            cleared_acceptance = False
            if (
                "document_type" in updates
                and association.accepted_classification_prediction_id is not None
            ):
                association.accepted_classification_prediction_id = None
                cleared_acceptance = True
            changed_fields = list(changed)
            if decision_write is not None or "document_type" in updates:
                changed_fields.append("decision_revision")
            if cleared_acceptance:
                changed_fields.append("accepted_classification_prediction_id")
            return _MutationResult(
                association.id,
                association.document_id,
                changed=bool(changed_fields),
                log_extra={"changed_fields": changed_fields},
            )

        result = self._mutate(project_id, revision_id, "update_document_metadata", apply)
        if result.changed:
            self._log("document metadata updated", project_id, revision_id, result)
        return self._load_response(project_id, revision_id, result.revision_document_id)

    def _apply_classification(
        self, association: RevisionDocument, write: ClassificationDecisionWrite
    ) -> None:
        if association.decision_revision != write.expected_decision_revision:
            raise ClassificationNotAcceptable("Classification changed. Reload before saving.")
        decision = write.decision
        edited = None
        if write.source_prediction_id is not None:
            summary = self._classification().summaries_for_documents([association.document_id])[
                association.document_id
            ]
            prediction = summary.suggestion
            if prediction is None or prediction.id != write.source_prediction_id:
                raise ClassificationNotAcceptable("The suggested classification changed")
            suggested = _decision_fields(prediction, prediction.predicted_type)
            if suggested is None:
                # Phase 4 has no equipment decision. Keep the raw prediction as provenance.
                edited = ["equipment", "equipment_scope", "equipment_tag"]
                if decision.document_type != prediction.predicted_type:
                    edited.insert(0, "document_type")
            else:
                edited = [
                    field
                    for field in ClassificationDecision.model_fields
                    if getattr(decision, field) != getattr(suggested, field)
                ] or None
        association.document_type = decision.document_type
        association.equipment_type = decision.equipment.registry_type
        association.equipment_choice = decision.equipment.general
        association.equipment_subtype = decision.equipment.subtype
        association.equipment_scope = decision.equipment_scope
        association.equipment_tag = decision.equipment_tag
        association.accepted_classification_prediction_id = write.source_prediction_id
        association.classification_edited_fields = edited
        association.decision_revision += 1

    def remove(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> RevisionDocumentResponse:
        def apply(_revision: ProjectRevision) -> _MutationResult:
            association = self._load_association(project_id, revision_id, revision_document_id)
            if association.status == RevisionDocumentStatus.REMOVED:
                return _MutationResult(association.id, association.document_id, changed=False)
            association.status = RevisionDocumentStatus.REMOVED
            association.removed_at = datetime.now(UTC)
            association.removed_by = None
            return _MutationResult(association.id, association.document_id)

        result = self._mutate(project_id, revision_id, "remove_document", apply)
        if result.changed:
            self._log("document removed", project_id, revision_id, result)
        return self._load_response(project_id, revision_id, result.revision_document_id)

    def restore(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> RevisionDocumentResponse:
        def apply(_revision: ProjectRevision) -> _MutationResult:
            association = self._load_association(project_id, revision_id, revision_document_id)
            if association.status == RevisionDocumentStatus.INCLUDED:
                return _MutationResult(association.id, association.document_id, changed=False)
            association.status = RevisionDocumentStatus.INCLUDED
            association.removed_at = None
            association.removed_by = None
            return _MutationResult(association.id, association.document_id)

        result = self._mutate(project_id, revision_id, "restore_document", apply)
        if result.changed:
            self._log("document restored", project_id, revision_id, result)
        return self._load_response(project_id, revision_id, result.revision_document_id)

    def reuse(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        data: ReuseDocumentRequest,
    ) -> RevisionDocumentResponse:
        overrides = data.provided_metadata()

        def apply(_revision: ProjectRevision) -> _MutationResult:
            # The source revision is deliberately not locked: only the target is, so two
            # reuses in opposite directions cannot deadlock. The source is read after the
            # target lock, and a concurrent change to it only affects this snapshot.
            source = self.session.execute(
                select(RevisionDocument)
                .where(RevisionDocument.id == data.source_revision_document_id)
                .execution_options(populate_existing=True)
            ).scalar_one_or_none()
            if source is None:
                raise RevisionDocumentNotFound(
                    f"Document {data.source_revision_document_id} not found"
                )
            if source.project_id != project_id:
                raise CrossProjectDocumentAccess(
                    "The source document belongs to a different project"
                )
            # Checked before anything else: reusing into the source's own revision, or
            # into a revision that already holds the document, is a conflict.
            existing = self._existing_association(revision_id, source.document_id)
            if existing is not None:
                if existing.status == RevisionDocumentStatus.REMOVED:
                    message = (
                        "This document was removed from the revision; restore it instead "
                        "of adding it again"
                    )
                else:
                    message = "This document is already in the revision"
                raise DocumentAlreadyInRevision(message, existing.id, existing.status.value)
            if source.status == RevisionDocumentStatus.REMOVED:
                raise DocumentRemoved(
                    "The source document was removed from its revision; restore it first"
                )

            if "document_type" in overrides and source.equipment_scope is not None:
                raise ClassificationNotAcceptable("Use a complete classification decision")
            fields = {
                "document_type": source.document_type,
                "equipment_type": source.equipment_type,
                "equipment_choice": source.equipment_choice,
                "equipment_subtype": source.equipment_subtype,
                "equipment_scope": source.equipment_scope,
                "equipment_tag": source.equipment_tag,
                "classification_edited_fields": source.classification_edited_fields,
                "decision_revision": source.decision_revision,
                "document_number": source.document_number,
                "description": source.description,
                "notes": source.notes,
                **overrides,
            }
            accepted_prediction_id = (
                None
                if "document_type" in overrides
                else source.accepted_classification_prediction_id
            )
            association = RevisionDocument(
                project_id=project_id,
                revision_id=revision_id,
                document_id=source.document_id,
                origin=DocumentOrigin.INHERITED,
                inherited_from_revision_id=source.revision_id,
                status=RevisionDocumentStatus.INCLUDED,
                accepted_classification_prediction_id=accepted_prediction_id,
                **fields,
            )
            if data.classification_decision is not None:
                self._apply_classification(association, data.classification_decision)
            else:
                association.decision_revision = 0
            self.session.add(association)
            self.session.flush()
            return _MutationResult(
                association.id,
                source.document_id,
                log_extra={
                    "source_revision_document_id": source.id,
                    "source_revision_id": source.revision_id,
                },
            )

        result = self._mutate(
            project_id,
            revision_id,
            "reuse_document",
            apply,
            {
                "uq_revision_documents_revision_id_document_id": DocumentAlreadyInRevision(
                    "This document is already in the revision; if it was removed, "
                    "restore it instead"
                )
            },
        )
        self._log("document reused", project_id, revision_id, result)
        return self._load_response(project_id, revision_id, result.revision_document_id)

    def _mutate(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        operation: str,
        apply: Callable[[ProjectRevision], _MutationResult],
        constraint_errors: Mapping[str, ProjectError] | None = None,
    ) -> _MutationResult:
        """Run ``apply`` under the shared lock-and-recheck path, then commit.

        Project and revision existence is checked first (404s). ``apply`` runs with the
        project locked FOR SHARE, the revision locked FOR UPDATE and mutability re-checked.
        """
        self._load_context(project_id, revision_id)
        try:
            with integrity_guard(self.session, constraint_errors or {}, operation=operation):
                revision = self._lock_for_mutation(project_id, revision_id)
                result = apply(revision)
                if result.changed:
                    revision.updated_at = datetime.now(UTC)
                self.session.commit()
        except BaseException:
            # Release the locks on every failure, not only integrity errors.
            self.session.rollback()
            raise
        return result

    def _lock_for_mutation(self, project_id: uuid.UUID, revision_id: uuid.UUID) -> ProjectRevision:
        """Project FOR SHARE, then revision FOR UPDATE, then the mutability re-check (D11)."""
        return lock_writable_revision(
            self.session,
            project_id,
            revision_id,
            read_only_message="Superseded revisions have a read-only document package",
        )

    def _load_association(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> RevisionDocument:
        association = self.session.execute(
            select(RevisionDocument)
            .where(
                RevisionDocument.id == revision_document_id,
                RevisionDocument.revision_id == revision_id,
                RevisionDocument.project_id == project_id,
            )
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if association is None:
            raise RevisionDocumentNotFound(f"Document {revision_document_id} not found")
        return association

    def _existing_association(
        self,
        revision_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> RevisionDocument | None:
        return self.session.execute(
            select(RevisionDocument)
            .where(
                RevisionDocument.revision_id == revision_id,
                RevisionDocument.document_id == document_id,
            )
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()

    @staticmethod
    def _log(
        message: str,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        result: _MutationResult,
    ) -> None:
        logger.info(
            message,
            extra={
                "project_id": project_id,
                "revision_id": revision_id,
                "document_id": result.document_id,
                "revision_document_id": result.revision_document_id,
                **result.log_extra,
            },
        )

    def _store_object(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        document_id: uuid.UUID,
        key: str,
        upload: IngestedUpload,
        inspection: InspectionResult,
    ) -> None:
        try:
            self.storage.put(key, upload.file, upload.size, inspection.mime_type)
        except Exception as exc:
            logger.error(
                "object storage upload failed",
                extra={
                    "project_id": project_id,
                    "revision_id": revision_id,
                    "document_id": document_id,
                    "error_class": type(exc).__name__,
                },
            )
            # The SDK message can carry endpoints or request details; never forward it.
            raise StorageUploadFailed("Could not store the uploaded file") from None

    def _record(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        document_id: uuid.UUID,
        key: str,
        upload: IngestedUpload,
        inspection: InspectionResult,
        metadata: UploadMetadata,
    ) -> tuple[uuid.UUID, list[uuid.UUID]]:
        with integrity_guard(self.session, {}, operation="upload_document"):
            revision = self._lock_for_mutation(project_id, revision_id)

            duplicate_ids = list(
                self.session.scalars(
                    select(Document.id)
                    .where(Document.project_id == project_id, Document.sha256 == upload.sha256)
                    .order_by(Document.uploaded_at, Document.id)
                )
            )
            self.session.add(
                Document(
                    id=document_id,
                    project_id=project_id,
                    original_filename=upload.filename,
                    storage_key=key,
                    mime_type=inspection.mime_type,
                    file_extension=upload.extension,
                    size_bytes=upload.size,
                    sha256=upload.sha256,
                )
            )
            self.session.flush()
            association = RevisionDocument(
                project_id=project_id,
                revision_id=revision_id,
                document_id=document_id,
                origin=DocumentOrigin.UPLOADED,
                status=RevisionDocumentStatus.INCLUDED,
                document_type=metadata.document_type,
                document_number=metadata.document_number,
                description=metadata.description,
                notes=metadata.notes,
            )
            self.session.add(association)
            self.session.flush()
            revision.updated_at = datetime.now(UTC)
            revision_document_id = association.id
            self.session.commit()
        return revision_document_id, duplicate_ids

    def _log_database_failure(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        document_id: uuid.UUID,
        exc: BaseException,
    ) -> None:
        # Mutability and ownership rejections are expected outcomes, not faults.
        level = logging.WARNING if isinstance(exc, ProjectError) else logging.ERROR
        logger.log(
            level,
            "document database step failed",
            extra={
                "project_id": project_id,
                "revision_id": revision_id,
                "document_id": document_id,
                "error_class": type(exc).__name__,
            },
        )

    def _discard_object(self, project_id: uuid.UUID, document_id: uuid.UUID, key: str) -> None:
        """Best-effort removal of an object whose database record was not committed."""
        try:
            self.storage.delete(key)
        except Exception as exc:
            logger.error(
                "orphan object cleanup failed",
                extra={
                    "project_id": project_id,
                    "document_id": document_id,
                    "error_class": type(exc).__name__,
                },
            )

    def _view_statement(self, project_id: uuid.UUID, revision_id: uuid.UUID) -> Select[Any]:
        inherited = aliased(ProjectRevision)
        stmt = (
            select(RevisionDocument, Document, inherited.identifier)
            .join(
                Document,
                and_(
                    Document.id == RevisionDocument.document_id,
                    Document.project_id == RevisionDocument.project_id,
                ),
            )
            .outerjoin(inherited, inherited.id == RevisionDocument.inherited_from_revision_id)
            .where(
                RevisionDocument.project_id == project_id,
                RevisionDocument.revision_id == revision_id,
            )
        )
        return stmt

    def _load_response(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> RevisionDocumentResponse:
        stmt = self._view_statement(project_id, revision_id)
        row = self.session.execute(
            stmt.where(RevisionDocument.id == revision_document_id)
        ).one_or_none()
        if row is None:
            raise RevisionDocumentNotFound(f"Document {revision_document_id} not found")
        return self._with_processing([row])[0]

    def _with_processing(self, rows: list[Any]) -> list[RevisionDocumentResponse]:
        document_ids = [row[1].id for row in rows]
        runs = self._processing().current_runs(document_ids)
        summaries = self._classification().summaries_for_documents(document_ids)
        enabled = self.settings.ai_classification_enabled
        return [
            _to_response(*row, runs.get(row[1].id), summaries[row[1].id], enabled) for row in rows
        ]

    def _processing(self) -> ProcessingService:
        enqueue = self._enqueue if self._enqueue is not None else _ReadOnlyEnqueue()
        return ProcessingService(self.session, self.storage, enqueue)

    def _classification(self, *, publish: bool = False) -> ClassificationService:
        """Reads use a no-op enqueue. Only reclassify and retry publish a task."""
        port: DocumentClassificationEnqueue
        if publish and self._classification_enqueue is not None:
            port = self._classification_enqueue
        else:
            port = _NoopClassificationEnqueue()
        return ClassificationService(
            self.session,
            self.storage,
            port,
            FakeClassificationProvider(),
            self.settings,
        )

    def _require_association(
        self,
        project_id: uuid.UUID,
        revision_id: uuid.UUID,
        revision_document_id: uuid.UUID,
    ) -> tuple[RevisionDocument, Document]:
        """Load the association without the mutation lock. Removed rows are included."""
        self._load_context(project_id, revision_id)
        row = self.session.execute(
            self._view_statement(project_id, revision_id).where(
                RevisionDocument.id == revision_document_id
            )
        ).one_or_none()
        if row is None:
            raise RevisionDocumentNotFound(f"Document {revision_document_id} not found")
        association, document, _identifier = row
        return association, document

    def _require_completed(self, document_id: uuid.UUID) -> DocumentProcessingRun:
        run = self._processing().current_run(document_id)
        if run is None or run.status != ProcessingRunStatus.COMPLETED:
            raise ProcessingNotComplete("Processing is not complete")
        return run

    def _require_page(self, document_id: uuid.UUID, page_id: uuid.UUID) -> DocumentPage:
        page = self.session.get(DocumentPage, page_id)
        if page is None or page.document_id != document_id:
            raise PageNotFound("Page not found")
        return page

    def _pages_for(self, document_id: uuid.UUID, run_id: uuid.UUID) -> list[DocumentPageResponse]:
        pages = list(
            self.session.scalars(
                select(DocumentPage)
                .where(DocumentPage.document_id == document_id)
                .order_by(DocumentPage.page_number, DocumentPage.id)
            ).all()
        )
        artifacts = self._artifacts_for(run_id, [page.id for page in pages])
        return [_page_response(page, artifacts.get(page.id, [])) for page in pages]

    def _artifacts_for(
        self,
        run_id: uuid.UUID,
        page_ids: list[uuid.UUID],
    ) -> dict[uuid.UUID, list[PageArtifact]]:
        if not page_ids:
            return {}
        rows = self.session.scalars(
            select(PageArtifact).where(
                PageArtifact.processing_run_id == run_id,
                PageArtifact.document_page_id.in_(page_ids),
            )
        ).all()
        grouped: dict[uuid.UUID, list[PageArtifact]] = {}
        for artifact in rows:
            grouped.setdefault(artifact.document_page_id, []).append(artifact)
        return grouped


def _like_pattern(term: str) -> str:
    escaped = (
        term.strip()
        .replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", f"{_LIKE_ESCAPE}%")
        .replace("_", f"{_LIKE_ESCAPE}_")
    )
    return f"%{escaped}%"


def _decision_fields(row, document_type: DocumentClassification) -> ClassificationDecision | None:
    if row.equipment_scope is None:
        return None
    return ClassificationDecision(
        document_type=document_type,
        equipment=EquipmentSelection(
            registry_type=row.equipment_type,
            general=row.equipment_choice,
            subtype=row.equipment_subtype,
        ),
        equipment_scope=row.equipment_scope,
        equipment_tag=row.equipment_tag,
    )


def _to_response(
    association: RevisionDocument,
    document: Document,
    inherited_identifier: str | None,
    run: DocumentProcessingRun | None = None,
    summary: ClassificationDocumentSummary | None = None,
    classification_enabled: bool = False,
) -> RevisionDocumentResponse:
    return RevisionDocumentResponse(
        id=association.id,
        revision_id=association.revision_id,
        document=DocumentSummary.model_validate(document),
        origin=association.origin,
        inherited_from_revision_id=association.inherited_from_revision_id,
        inherited_from_revision_identifier=inherited_identifier,
        status=association.status,
        document_type=association.document_type,
        display_document_type=HISTORICAL_DISPLAY_TYPES.get(
            association.document_type, association.document_type
        ),
        decision_revision=association.decision_revision,
        classification_decision=_decision_fields(association, association.document_type),
        classification_source_prediction_id=association.accepted_classification_prediction_id,
        classification_edited_fields=association.classification_edited_fields,
        document_number=association.document_number,
        description=association.description,
        notes=association.notes,
        added_at=association.added_at,
        removed_at=association.removed_at,
        processing=_summary(run),
        classification=_classification_summary(association, summary, classification_enabled),
    )


def _summary(run: DocumentProcessingRun | None) -> ProcessingSummary | None:
    if run is None:
        return None
    return ProcessingSummary(
        status=run.status,
        attempt_count=run.attempt_count,
        pages_processed=run.pages_processed,
        pages_total=run.pages_total,
        error_code=run.error_code,
        error_message=run.error_message,
    )


def _classification_summary(
    association: RevisionDocument,
    summary: ClassificationDocumentSummary | None,
    enabled: bool,
) -> ClassificationSummaryResponse:
    if summary is None:
        return ClassificationSummaryResponse(enabled=enabled)
    suggestion = None
    prediction = summary.suggestion
    suggestion_run = summary.suggestion_run
    if prediction is not None and suggestion_run is not None:
        suggestion = ClassificationSuggestionSummary(
            prediction_id=prediction.id,
            predicted_type=prediction.predicted_type,
            confidence_band=prediction.confidence_band,
            accepted=(
                association.accepted_classification_prediction_id == prediction.id
                and association.classification_edited_fields is None
            ),
            requires_page_classification=bool(suggestion_run.requires_page_classification),
        )
    attempt = None
    if summary.attempt is not None:
        attempt = _attempt(summary.attempt)
    return ClassificationSummaryResponse(enabled=enabled, suggestion=suggestion, attempt=attempt)


def _classification_detail(
    association: RevisionDocument,
    summary: ClassificationDocumentSummary,
    enabled: bool,
) -> ClassificationDetailResponse:
    base = _classification_summary(association, summary, enabled)
    prediction = summary.suggestion
    return ClassificationDetailResponse(
        enabled=base.enabled,
        suggestion=base.suggestion,
        attempt=base.attempt,
        confidence_score=None if prediction is None else float(prediction.confidence_score),
        alternatives=[] if prediction is None else _alternatives(prediction.alternatives),
        rationale=None if prediction is None else prediction.rationale,
    )


def _classification_run(entry: ClassificationHistoryEntry) -> ClassificationRunResponse:
    run = entry.run
    prediction = entry.prediction
    return ClassificationRunResponse(
        id=run.id,
        status=run.status,
        stage=run.stage,
        pages_total=run.pages_total,
        pages_classified=run.pages_classified,
        error_code=run.error_code,
        created_at=run.created_at,
        attempt_number=run.attempt_number,
        provider=run.provider,
        model=run.model,
        classifier_version=run.classifier_version,
        taxonomy_version=run.taxonomy_version,
        prompt_version=run.prompt_version,
        sampling_profile_version=run.sampling_profile_version,
        processing_run_id=run.processing_run_id,
        predicted_type=None if prediction is None else prediction.predicted_type,
        confidence_band=None if prediction is None else prediction.confidence_band,
        confidence_score=None if prediction is None else float(prediction.confidence_score),
    )


def _classification_page(page: ClassificationPageView) -> ClassificationPagePredictionResponse:
    prediction = page.prediction
    return ClassificationPagePredictionResponse(
        page_number=page.page_number,
        predicted_type=prediction.predicted_type,
        confidence_band=prediction.confidence_band,
        confidence_score=float(prediction.confidence_score),
        alternatives=_alternatives(prediction.alternatives),
        rationale=prediction.rationale,
    )


def _attempt(run: DocumentClassificationRun) -> ClassificationAttemptSummary:
    return ClassificationAttemptSummary(
        id=run.id,
        status=run.status,
        stage=run.stage,
        pages_total=run.pages_total,
        pages_classified=run.pages_classified,
        error_code=run.error_code,
    )


def _alternatives(raw: object) -> list[ClassificationAlternativeResponse]:
    if not isinstance(raw, list):
        return []
    items: list[ClassificationAlternativeResponse] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        type_name = entry.get("type")
        score = entry.get("score")
        if (
            isinstance(type_name, str)
            and isinstance(score, int | float | Decimal)
            and not isinstance(score, bool)
        ):
            items.append(ClassificationAlternativeResponse(type=type_name, score=float(score)))
    return items


def _map_classification(exc: Exception) -> None:
    if isinstance(exc, ClassificationDisabled):
        raise AIClassificationDisabled("AI classification is disabled") from exc
    if isinstance(exc, ClassificationProcessingNotComplete):
        raise ProcessingNotComplete("Processing is not complete") from exc
    if isinstance(exc, ClassificationInProgress):
        raise ClassificationInProgressError("Classification is in progress", exc.run_id) from exc
    if isinstance(exc, ClassificationNotRetryable):
        raise ClassificationNotRetryableError("Classification cannot be retried") from exc
    raise exc


def _status_response(run: DocumentProcessingRun | None) -> ProcessingStatusResponse:
    if run is None:
        return ProcessingStatusResponse()
    return ProcessingStatusResponse(
        processing=_summary(run),
        processor_version=run.processor_version,
        profile_version=run.profile_version,
        profile_hash=run.profile_hash,
    )


def _page_response(page: DocumentPage, artifacts: list[PageArtifact]) -> DocumentPageResponse:
    ordered = sorted(artifacts, key=lambda artifact: artifact.artifact_type.value)
    return DocumentPageResponse(
        id=page.id,
        page_number=page.page_number,
        source_width=page.source_width,
        source_height=page.source_height,
        source_unit=page.source_unit,
        rotation_degrees=page.rotation_degrees,
        native_text_char_count=page.native_text_char_count,
        artifacts=[
            PageArtifactInfo(
                artifact_type=artifact.artifact_type,
                mime_type=artifact.mime_type,
                width_px=artifact.width_px,
                height_px=artifact.height_px,
            )
            for artifact in ordered
        ],
    )


def _parse_artifact_type(value: str) -> PageArtifactType:
    try:
        return PageArtifactType(value)
    except ValueError as exc:
        raise PageNotFound("Artifact not found") from exc
