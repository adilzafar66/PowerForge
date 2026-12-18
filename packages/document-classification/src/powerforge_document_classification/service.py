"""Ensure, retry, reclassify, and claim classification runs.

The enqueue argument is a port with ``enqueue_document_classification(run_id)``.
This module does not import FastAPI, Celery, or a vendor SDK.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, null, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from powerforge_ai.providers import ClassificationUsage
from powerforge_document_classification.assembly import (
    ClassificationAssemblyError,
    build_whole_document_request,
    load_page_set,
)
from powerforge_document_classification.errors import (
    ClassificationErrorCode,
    ClassificationProviderError,
)
from powerforge_document_classification.identity import CLASSIFIER_VERSION, classifier_identity_hash
from powerforge_document_classification.profile import ClassificationProfile
from powerforge_document_classification.whole_document import (
    CONTRACT_HASH,
    WholeDocumentProvider,
    WholeDocumentResponse,
    validate_limits,
)
from powerforge_document_model import (
    DEFAULT_PROFILE,
    ClassificationCallKind,
    ClassificationRunStatus,
    ClassificationScope,
    ClassificationStage,
    ConfidenceBand,
    ProcessingProfile,
    ProcessingRunStatus,
)
from powerforge_document_processing.models import (
    ClassificationAICall,
    ClassificationPrediction,
    Document,
    DocumentClassificationRun,
    DocumentPage,
    DocumentProcessingRun,
)
from powerforge_document_processing.storage.base import ObjectStorage
from powerforge_shared.config import Settings, get_settings

logger = logging.getLogger(__name__)

_ONE_LIVE = "uq_document_classification_runs_one_live"
_PROCESSING_LIVE = (
    ProcessingRunStatus.PENDING,
    ProcessingRunStatus.RUNNING,
    ProcessingRunStatus.COMPLETED,
)
_IN_FLIGHT = (ClassificationRunStatus.PENDING, ClassificationRunStatus.RUNNING)
_ERROR_MESSAGES = {
    ClassificationErrorCode.CLASSIFICATION_LIMIT_EXCEEDED: (
        "The full document exceeds classification limits. Enter its classification manually."
    ),
    ClassificationErrorCode.CLASSIFICATION_INCOMPATIBLE: "Classification configuration changed",
    ClassificationErrorCode.AI_CLASSIFICATION_DISABLED: "Automatic classification is disabled",
    ClassificationErrorCode.ARTIFACT_UNAVAILABLE: "A page thumbnail is not available",
    ClassificationErrorCode.PROVIDER_UNAVAILABLE: "The classification provider is unavailable",
    ClassificationErrorCode.PROVIDER_TIMEOUT: "The classification provider timed out",
    ClassificationErrorCode.INVALID_PROVIDER_RESPONSE: (
        "The classification provider returned an invalid result"
    ),
    ClassificationErrorCode.CLASSIFICATION_INPUT_ERROR: "The classification input is incomplete",
    ClassificationErrorCode.UNKNOWN_CLASSIFICATION_ERROR: "Classification failed",
    ClassificationErrorCode.CLASSIFICATION_TASK_TIMEOUT: "Classification timed out",
}


class ClassificationDisabled(Exception):
    """Classification is turned off. Nothing is inserted."""

    code = ClassificationErrorCode.AI_CLASSIFICATION_DISABLED

    def __init__(self) -> None:
        super().__init__(self.code.value)


class ProcessingNotComplete(Exception):
    """The active processing run is missing or not COMPLETED."""

    def __init__(self) -> None:
        super().__init__("Processing is not complete")


class ClassificationInProgress(Exception):
    """This identity already has a PENDING or RUNNING run."""

    def __init__(self, run_id: UUID) -> None:
        self.run_id = run_id
        super().__init__("Classification is in progress")


class ClassificationNotRetryable(Exception):
    """The target run is not the newest FAILED run for its identity."""

    def __init__(self) -> None:
        super().__init__("Classification cannot be retried")


@dataclass(frozen=True)
class ClassificationDocumentSummary:
    """Suggestion and newest attempt for one document. Reads do not enqueue."""

    suggestion_run: DocumentClassificationRun | None
    suggestion: ClassificationPrediction | None
    attempt: DocumentClassificationRun | None


@dataclass(frozen=True)
class ClassificationHistoryEntry:
    """One run and its document prediction, when the run produced one."""

    run: DocumentClassificationRun
    prediction: ClassificationPrediction | None


@dataclass(frozen=True)
class ClassificationPageView:
    """A page prediction from the suggestion's completed run."""

    page_number: int
    prediction: ClassificationPrediction


class DocumentClassificationEnqueue(Protocol):
    """Port that schedules classification for one run id."""

    def enqueue_document_classification(self, run_id: UUID) -> None:
        """Schedule classification for ``run_id``. May raise if the broker is down."""
        ...


@dataclass(frozen=True, slots=True)
class _Identity:
    processing_run_id: UUID
    identity_hash: str
    provider: str
    model: str
    classifier_version: str
    taxonomy_version: str
    prompt_version: str
    sampling_profile_version: str
    sampling_profile_hash: str


def classification_profile(settings: Settings) -> ClassificationProfile:
    """Profile used for sampling and the identity hash. Image detail comes from settings."""
    return ClassificationProfile(image_detail=settings.ai_classification_image_detail)


class ClassificationService:
    """Lifecycle for classification of one immutable document."""

    def __init__(
        self,
        session: Session,
        storage: ObjectStorage,
        enqueue: DocumentClassificationEnqueue,
        provider: WholeDocumentProvider,
        settings: Settings | None = None,
        *,
        processing_profile: ProcessingProfile = DEFAULT_PROFILE,
    ) -> None:
        self.session = session
        self.storage = storage
        self._enqueue = enqueue
        self._provider = provider
        self.settings = settings if settings is not None else get_settings()
        self.profile = classification_profile(self.settings)
        self.processing_profile = processing_profile

    def ensure_document_classification(
        self, document_id: UUID, *, processing_run_id: UUID | None = None
    ) -> DocumentClassificationRun:
        """Reuse a compatible completed or in-flight run. A failed run is not retried."""
        self._require_enabled()
        self._lock_document_classification(document_id)
        identity = self._current_identity(document_id)
        if processing_run_id is not None and processing_run_id != identity.processing_run_id:
            raise ProcessingNotComplete
        if (
            processing_run_id is not None
            and self.session.scalar(
                select(DocumentClassificationRun.id)
                .where(
                    DocumentClassificationRun.processing_run_id == processing_run_id,
                    DocumentClassificationRun.classifier_identity_hash != identity.identity_hash,
                )
                .limit(1)
            )
            is not None
        ):
            # A redelivered historical processing event cannot opt into a new configuration.
            existing = self.session.scalar(
                select(DocumentClassificationRun)
                .where(
                    DocumentClassificationRun.processing_run_id == processing_run_id,
                )
                .order_by(DocumentClassificationRun.created_at.desc())
                .limit(1)
            )
            if existing is not None and self._newest(document_id, identity.identity_hash) is None:
                return existing
        completed = self._latest(
            document_id, identity.identity_hash, ClassificationRunStatus.COMPLETED
        )
        if completed is not None:
            return completed
        running = self._latest(document_id, identity.identity_hash, ClassificationRunStatus.RUNNING)
        if running is not None:
            return running
        pending = self._latest(document_id, identity.identity_hash, ClassificationRunStatus.PENDING)
        if pending is not None:
            self._enqueue_run(pending)
            return pending
        failed = self._latest(document_id, identity.identity_hash, ClassificationRunStatus.FAILED)
        if failed is not None:
            return failed
        run, inserted = self._insert_pending(document_id, identity, retry_of_run_id=None)
        if not inserted:
            return run
        return self._commit_and_enqueue(run)

    def retry_failed_classification(self, run_id: UUID) -> DocumentClassificationRun:
        """Republish an unclaimed run or create the next attempt after a failure."""
        self._require_enabled()
        target = self.session.get(DocumentClassificationRun, run_id)
        if target is None:
            raise ClassificationNotRetryable
        self._lock_document_classification(target.document_id)
        self.session.refresh(target)
        if target.status not in (ClassificationRunStatus.PENDING, ClassificationRunStatus.FAILED):
            raise ClassificationNotRetryable
        identity = self._current_identity(target.document_id)
        if identity.identity_hash != target.classifier_identity_hash:
            raise ClassificationNotRetryable
        if target.status == ClassificationRunStatus.PENDING:
            if target.error_code != ClassificationErrorCode.CLASSIFICATION_ENQUEUE_FAILED:
                raise ClassificationNotRetryable
            self._enqueue_run(target)
            return target
        live = self._live(target.document_id, identity.identity_hash)
        if live is not None:
            raise ClassificationInProgress(live.id)
        newest = self._newest(target.document_id, identity.identity_hash)
        if newest is None or newest.id != target.id:
            raise ClassificationNotRetryable
        run, inserted = self._insert_pending(
            target.document_id,
            identity,
            retry_of_run_id=target.id,
        )
        if not inserted:
            raise ClassificationInProgress(run.id)
        return self._commit_and_enqueue(run)

    def reclassify_document(self, document_id: UUID) -> DocumentClassificationRun:
        """Insert a pending run for the current identity even when a completed run exists."""
        self._require_enabled()
        self._lock_document_classification(document_id)
        identity = self._current_identity(document_id)
        live = self._live(document_id, identity.identity_hash)
        if live is not None:
            raise ClassificationInProgress(live.id)
        run, inserted = self._insert_pending(document_id, identity, retry_of_run_id=None)
        if not inserted:
            raise ClassificationInProgress(run.id)
        return self._commit_and_enqueue(run)

    def claim_and_classify(self, run_id: UUID) -> None:
        """Claim a PENDING run and classify it. Any other status returns without a provider call."""
        if not self._claim(run_id):
            return
        try:
            self._classify(run_id)
        except ClassificationAssemblyError as exc:
            self._fail(run_id, exc.code)
        except ClassificationProviderError as exc:
            self._fail(run_id, exc.code, diagnostic=exc.diagnostic)
        except ValidationError:
            self._fail(run_id, ClassificationErrorCode.INVALID_PROVIDER_RESPONSE)
        except Exception as exc:
            if exc.__class__.__name__ == "SoftTimeLimitExceeded":
                raise
            logger.error("classification failed", extra={"run_id": str(run_id)})
            self._fail(run_id, ClassificationErrorCode.UNKNOWN_CLASSIFICATION_ERROR)

    def mark_task_timeout(self, run_id: UUID) -> None:
        """Mark a RUNNING run failed after the Celery soft time limit. The caller re-raises."""
        self._fail(run_id, ClassificationErrorCode.CLASSIFICATION_TASK_TIMEOUT)

    def latest_completed_document_prediction(
        self, document_id: UUID
    ) -> ClassificationPrediction | None:
        return self.summaries_for_documents([document_id])[document_id].suggestion

    def summaries_for_documents(
        self, document_ids: Collection[UUID]
    ) -> dict[UUID, ClassificationDocumentSummary]:
        """Suggestion and newest attempt for every id. One pass; this read does not enqueue."""
        ids = list(dict.fromkeys(document_ids))
        if not ids:
            return {}
        profile = self.processing_profile
        processing_rows = self.session.scalars(
            select(DocumentProcessingRun).where(
                DocumentProcessingRun.document_id.in_(ids),
                DocumentProcessingRun.processor_version == profile.processor_version,
                DocumentProcessingRun.profile_hash == profile.profile_hash,
            )
        ).all()
        current: dict[UUID, DocumentProcessingRun] = {}
        for processing in processing_rows:
            incumbent = current.get(processing.document_id)
            if incumbent is None or _prefer_processing(processing, incumbent):
                current[processing.document_id] = processing
        completed_processing = {
            document_id: _identity_from_settings(
                self.settings, self.profile, processing.id
            ).identity_hash
            for document_id, processing in current.items()
            if processing.status == ProcessingRunStatus.COMPLETED
        }
        classification_rows = self.session.scalars(
            select(DocumentClassificationRun)
            .where(DocumentClassificationRun.document_id.in_(ids))
            .order_by(
                DocumentClassificationRun.created_at.desc(),
                DocumentClassificationRun.attempt_number.desc(),
            )
        ).all()
        attempts: dict[UUID, DocumentClassificationRun] = {}
        suggestions: dict[UUID, DocumentClassificationRun] = {}
        for run in classification_rows:
            identity = completed_processing.get(run.document_id)
            if identity != run.classifier_identity_hash:
                continue
            attempts.setdefault(run.document_id, run)
            if (
                run.status == ClassificationRunStatus.COMPLETED
                and run.document_id not in suggestions
            ):
                suggestions[run.document_id] = run
        suggestion_ids = [run.id for run in suggestions.values()]
        predictions = self._document_predictions(suggestion_ids)
        return {
            document_id: ClassificationDocumentSummary(
                suggestion_run=suggestions.get(document_id),
                suggestion=(
                    predictions.get(suggestions[document_id].id)
                    if document_id in suggestions
                    else None
                ),
                attempt=attempts.get(document_id),
            )
            for document_id in ids
        }

    def history_for_document(self, document_id: UUID) -> list[ClassificationHistoryEntry]:
        """Every classification run for the document, newest first. This read does not enqueue."""
        runs = list(
            self.session.scalars(
                select(DocumentClassificationRun)
                .where(DocumentClassificationRun.document_id == document_id)
                .order_by(
                    DocumentClassificationRun.created_at.desc(),
                    DocumentClassificationRun.attempt_number.desc(),
                )
            ).all()
        )
        predictions = self._document_predictions([run.id for run in runs])
        return [ClassificationHistoryEntry(run, predictions.get(run.id)) for run in runs]

    def page_predictions_for_document(
        self, document_id: UUID
    ) -> list[ClassificationPageView] | None:
        """Last completed historical page predictions, regardless of the active classifier."""
        run_id = self.session.scalar(
            select(DocumentClassificationRun.id)
            .where(
                DocumentClassificationRun.document_id == document_id,
                DocumentClassificationRun.status == ClassificationRunStatus.COMPLETED,
                DocumentClassificationRun.requires_page_classification.is_(True),
            )
            .order_by(DocumentClassificationRun.created_at.desc())
            .limit(1)
        )
        if run_id is None:
            return (
                [] if self.latest_completed_document_prediction(document_id) is not None else None
            )
        rows = self.session.execute(
            select(ClassificationPrediction, DocumentPage.page_number)
            .join(DocumentPage, DocumentPage.id == ClassificationPrediction.document_page_id)
            .where(
                ClassificationPrediction.classification_run_id == run_id,
                ClassificationPrediction.scope == ClassificationScope.PAGE,
            )
            .order_by(DocumentPage.page_number)
        ).all()
        return [
            ClassificationPageView(page_number=page_number, prediction=prediction)
            for prediction, page_number in rows
        ]

    def _document_predictions(
        self, run_ids: Collection[UUID]
    ) -> dict[UUID, ClassificationPrediction]:
        ids = list(run_ids)
        if not ids:
            return {}
        rows = self.session.scalars(
            select(ClassificationPrediction).where(
                ClassificationPrediction.classification_run_id.in_(ids),
                ClassificationPrediction.scope == ClassificationScope.DOCUMENT,
            )
        ).all()
        return {prediction.classification_run_id: prediction for prediction in rows}

    def _require_enabled(self) -> None:
        if not self.settings.ai_classification_enabled:
            raise ClassificationDisabled

    def _lock_document_classification(self, document_id: UUID) -> None:
        """Serialize creation and retry for this document until the run decision commits."""
        self.session.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(f"classification:{document_id}", 0)
                )
            )
        )

    def _current_identity(self, document_id: UUID) -> _Identity:
        processing = self._require_completed_processing(document_id)
        return _identity_from_settings(self.settings, self.profile, processing.id)

    def _require_completed_processing(self, document_id: UUID) -> DocumentProcessingRun:
        processing = self._current_processing(document_id)
        if processing is None or processing.status != ProcessingRunStatus.COMPLETED:
            raise ProcessingNotComplete
        return processing

    def _current_processing(self, document_id: UUID) -> DocumentProcessingRun | None:
        query = select(DocumentProcessingRun).where(
            DocumentProcessingRun.document_id == document_id,
            DocumentProcessingRun.processor_version == self.processing_profile.processor_version,
            DocumentProcessingRun.profile_hash == self.processing_profile.profile_hash,
        )
        live = self.session.scalar(query.where(DocumentProcessingRun.status.in_(_PROCESSING_LIVE)))
        if live is not None:
            return live
        return self.session.scalar(
            query.where(DocumentProcessingRun.status == ProcessingRunStatus.FAILED)
            .order_by(DocumentProcessingRun.created_at.desc())
            .limit(1)
        )

    def _latest(
        self,
        document_id: UUID,
        identity_hash: str,
        status: ClassificationRunStatus,
    ) -> DocumentClassificationRun | None:
        return self.session.scalar(
            select(DocumentClassificationRun)
            .where(
                DocumentClassificationRun.document_id == document_id,
                DocumentClassificationRun.classifier_identity_hash == identity_hash,
                DocumentClassificationRun.status == status,
            )
            .order_by(DocumentClassificationRun.created_at.desc())
            .limit(1)
        )

    def _live(self, document_id: UUID, identity_hash: str) -> DocumentClassificationRun | None:
        return self.session.scalar(
            select(DocumentClassificationRun)
            .where(
                DocumentClassificationRun.document_id == document_id,
                DocumentClassificationRun.classifier_identity_hash == identity_hash,
                DocumentClassificationRun.status.in_(_IN_FLIGHT),
            )
            .order_by(DocumentClassificationRun.created_at.desc())
            .limit(1)
        )

    def _newest(self, document_id: UUID, identity_hash: str) -> DocumentClassificationRun | None:
        return self.session.scalar(
            select(DocumentClassificationRun)
            .where(
                DocumentClassificationRun.document_id == document_id,
                DocumentClassificationRun.classifier_identity_hash == identity_hash,
            )
            .order_by(
                DocumentClassificationRun.created_at.desc(),
                DocumentClassificationRun.attempt_number.desc(),
            )
            .limit(1)
        )

    def _next_attempt(self, document_id: UUID, identity_hash: str) -> int:
        count = self.session.scalar(
            select(func.count())
            .select_from(DocumentClassificationRun)
            .where(
                DocumentClassificationRun.document_id == document_id,
                DocumentClassificationRun.classifier_identity_hash == identity_hash,
            )
        )
        return int(count or 0) + 1

    def _insert_pending(
        self,
        document_id: UUID,
        identity: _Identity,
        *,
        retry_of_run_id: UUID | None,
    ) -> tuple[DocumentClassificationRun, bool]:
        run = DocumentClassificationRun(
            document_id=document_id,
            processing_run_id=identity.processing_run_id,
            retry_of_run_id=retry_of_run_id,
            attempt_number=self._next_attempt(document_id, identity.identity_hash),
            classifier_version=identity.classifier_version,
            taxonomy_version=identity.taxonomy_version,
            prompt_version=identity.prompt_version,
            sampling_profile_version=identity.sampling_profile_version,
            sampling_profile_hash=identity.sampling_profile_hash,
            classifier_identity_hash=identity.identity_hash,
            provider=identity.provider,
            model=identity.model,
            status=ClassificationRunStatus.PENDING,
            pages_total=0,
            pages_classified=0,
        )
        try:
            with self.session.begin_nested():
                self.session.add(run)
                self.session.flush()
        except IntegrityError as exc:
            if run in self.session:
                self.session.expunge(run)
            if _constraint_name(exc) != _ONE_LIVE:
                raise
            winner = self._live(document_id, identity.identity_hash)
            if winner is None:
                raise
            return winner, False
        return run, True

    def _commit_and_enqueue(self, run: DocumentClassificationRun) -> DocumentClassificationRun:
        run_id = run.id
        document_id = run.document_id
        self._commit()
        self._log(run_id, document_id, ClassificationRunStatus.PENDING)
        self._enqueue_id(run_id, document_id)
        loaded = self.session.get(DocumentClassificationRun, run_id)
        if loaded is None:
            raise ProcessingNotComplete
        return loaded

    def _enqueue_run(self, run: DocumentClassificationRun) -> None:
        self._enqueue_id(run.id, run.document_id)

    def _enqueue_id(self, run_id: UUID, document_id: UUID) -> None:
        pending = update(DocumentClassificationRun).where(
            DocumentClassificationRun.id == run_id,
            DocumentClassificationRun.status == ClassificationRunStatus.PENDING,
        )
        code = ClassificationErrorCode.CLASSIFICATION_ENQUEUE_FAILED
        try:
            self._enqueue.enqueue_document_classification(run_id)
        except Exception:
            logger.warning(
                "document classification enqueue failed",
                extra={"run_id": str(run_id), "document_id": str(document_id)},
            )
            self.session.execute(
                pending.values(
                    error_code=code.value, error_message="Could not queue classification"
                )
            )
        else:
            self.session.execute(
                pending.where(DocumentClassificationRun.error_code == code.value).values(
                    error_code=None, error_message=None
                )
            )
        # A broker error can occur after delivery. Never put a claimed run back in PENDING.
        self._commit()

    def _claim(self, run_id: UUID) -> bool:
        document_id = self.session.execute(
            update(DocumentClassificationRun)
            .where(
                DocumentClassificationRun.id == run_id,
                DocumentClassificationRun.status == ClassificationRunStatus.PENDING,
            )
            .values(
                status=ClassificationRunStatus.RUNNING,
                started_at=func.now(),
                error_code=None,
                error_message=None,
                stage=ClassificationStage.DOCUMENT,
            )
            .returning(DocumentClassificationRun.document_id)
        ).scalar_one_or_none()
        if document_id is None:
            self.session.rollback()
            return False
        self._commit()
        self._log(run_id, document_id, ClassificationRunStatus.RUNNING)
        return True

    def _classify(self, run_id: UUID) -> None:
        self._check_dispatch(run_id)
        run = self._load_run(run_id)
        document = self.session.get(Document, run.document_id)
        processing = self.session.get(DocumentProcessingRun, run.processing_run_id)
        if document is None or processing is None:
            raise ClassificationAssemblyError(ClassificationErrorCode.CLASSIFICATION_INPUT_ERROR)
        validate_limits(processing.pages_total or 0, 0)
        pages = load_page_set(self.session, document.id, processing.pages_total)
        request = build_whole_document_request(
            self.session, self.storage, document, processing.id, pages
        )
        # Validate the same serialization and limits that the live adapter will use.
        request.provider_body(
            self.settings.ai_classification_model, self.settings.ai_classification_reasoning_effort
        )
        numbers = [image.page_number for image in request.images]
        run.pages_total = len(numbers)
        self._commit()
        self.session.expire_all()
        self._check_dispatch(run_id)
        # Revalidate the provider result without serializing implicit defaults as supplied keys.
        response = WholeDocumentResponse.model_validate(
            self._provider.classify_whole_document(request).model_dump(exclude_unset=True)
        )
        self.session.expire_all()
        self._check_dispatch(run_id)
        run = self._load_run(run_id)
        if response.usage.image_count != len(numbers):
            raise ClassificationProviderError(ClassificationErrorCode.INVALID_PROVIDER_RESPONSE)
        decision = response.result
        self.session.add(
            ClassificationPrediction(
                classification_run_id=run.id,
                document_id=run.document_id,
                scope=ClassificationScope.DOCUMENT,
                predicted_type=decision.document_type,
                equipment_type=decision.equipment.registry_type,
                equipment_choice=decision.equipment.general,
                equipment_subtype=decision.equipment.subtype,
                equipment_scope=decision.equipment_scope,
                equipment_tag=decision.equipment_tag,
                # Legacy NOT NULL columns. No confidence is exposed for this contract.
                confidence_score=Decimal(0),
                confidence_band=ConfidenceBand.LOW,
            )
        )
        self._store_call(run, ClassificationCallKind.DOCUMENT, numbers, response.usage)
        run.inspection_manifest = {
            "image_pages": numbers,
            "artifact_type": "THUMBNAIL",
            "detail": "low",
        }
        run.requires_page_classification = False
        run.pages_classified = len(numbers)
        run.status = ClassificationRunStatus.COMPLETED
        run.completed_at = datetime.now(UTC)
        document_id = run.document_id
        self._commit()
        self._log_usage(run_id, document_id, ClassificationRunStatus.COMPLETED)

    def _check_dispatch(self, run_id: UUID) -> None:
        run = self._load_run(run_id)
        if not self.settings.ai_classification_enabled:
            raise ClassificationProviderError(ClassificationErrorCode.AI_CLASSIFICATION_DISABLED)
        try:
            identity = self._current_identity(run.document_id)
        except ProcessingNotComplete:
            identity = None
        if (
            run.status != ClassificationRunStatus.RUNNING
            or identity is None
            or identity.identity_hash != run.classifier_identity_hash
        ):
            raise ClassificationProviderError(ClassificationErrorCode.CLASSIFICATION_INCOMPATIBLE)

    def _store_call(
        self,
        run: DocumentClassificationRun,
        kind: ClassificationCallKind,
        page_numbers: list[int] | None,
        usage: ClassificationUsage,
    ) -> None:
        self.session.add(
            ClassificationAICall(
                classification_run_id=run.id,
                call_kind=kind,
                page_numbers=null() if page_numbers is None else page_numbers,
                provider=usage.provider,
                model=usage.model,
                provider_response_id=usage.provider_response_id,
                input_tokens=usage.input_tokens,
                cached_input_tokens=usage.cached_input_tokens,
                output_tokens=usage.output_tokens,
                reasoning_tokens=usage.reasoning_tokens,
                image_count=usage.image_count,
                latency_ms=usage.latency_ms,
            )
        )

    def _fail(
        self, run_id: UUID, code: ClassificationErrorCode, *, diagnostic: str | None = None
    ) -> None:
        self.session.rollback()
        run = self.session.get(DocumentClassificationRun, run_id)
        if run is None or run.status != ClassificationRunStatus.RUNNING:
            return
        document_id = run.document_id
        run.status = ClassificationRunStatus.FAILED
        run.error_code = code.value
        run.error_message = diagnostic or _ERROR_MESSAGES.get(code, "Classification failed")
        run.failed_at = datetime.now(UTC)
        self._commit()
        self._log_usage(run_id, document_id, ClassificationRunStatus.FAILED, error_code=code.value)

    def _load_run(self, run_id: UUID) -> DocumentClassificationRun:
        run = self.session.get(DocumentClassificationRun, run_id)
        if run is None:
            raise ClassificationProviderError(ClassificationErrorCode.INVALID_PROVIDER_RESPONSE)
        return run

    def _usage_totals(self, run_id: UUID) -> tuple[int, int, int]:
        rows = self.session.scalars(
            select(ClassificationAICall).where(ClassificationAICall.classification_run_id == run_id)
        ).all()
        input_tokens = sum(row.input_tokens or 0 for row in rows)
        output_tokens = sum(row.output_tokens or 0 for row in rows)
        latency_ms = sum(row.latency_ms for row in rows)
        return input_tokens, output_tokens, latency_ms

    def _log_usage(
        self,
        run_id: UUID,
        document_id: UUID,
        status: ClassificationRunStatus,
        *,
        error_code: str | None = None,
    ) -> None:
        input_tokens, output_tokens, latency_ms = self._usage_totals(run_id)
        self._log(
            run_id,
            document_id,
            status,
            error_code=error_code,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
        )

    def _log(
        self,
        run_id: UUID,
        document_id: UUID,
        status: ClassificationRunStatus,
        *,
        error_code: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        latency_ms: int | None = None,
    ) -> None:
        extra: dict[str, object] = {
            "run_id": str(run_id),
            "document_id": str(document_id),
            "status": status.value,
        }
        if error_code is not None:
            extra["error_code"] = error_code
        if input_tokens is not None:
            extra["input_tokens"] = input_tokens
        if output_tokens is not None:
            extra["output_tokens"] = output_tokens
        if latency_ms is not None:
            extra["latency_ms"] = latency_ms
        logger.info("classification run status changed", extra=extra)

    def _commit(self) -> None:
        self.session.commit()
        self.session.expire_all()


def _prefer_processing(
    candidate: DocumentProcessingRun,
    incumbent: DocumentProcessingRun,
) -> bool:
    """True when ``candidate`` is the current processing run instead of ``incumbent``."""
    candidate_live = candidate.status in _PROCESSING_LIVE
    incumbent_live = incumbent.status in _PROCESSING_LIVE
    if candidate_live != incumbent_live:
        return candidate_live
    if candidate_live:
        return False
    return (candidate.attempt_count, candidate.created_at) > (
        incumbent.attempt_count,
        incumbent.created_at,
    )


def _identity_from_settings(
    settings: Settings,
    profile: ClassificationProfile,
    processing_run_id: UUID,
) -> _Identity:
    from powerforge_document_model.profile import hash_material_fields

    profile_hash = hash_material_fields(
        {
            "coverage": "all-thumbnails-low",
            "contract": CONTRACT_HASH,
            "reasoning": settings.ai_classification_reasoning_effort,
            "timeout": settings.ai_classification_timeout_seconds,
        }
    )
    return _Identity(
        processing_run_id=processing_run_id,
        identity_hash=classifier_identity_hash(
            provider=settings.ai_provider,
            model=settings.ai_classification_model,
            processing_run_id=str(processing_run_id),
            prompt_version=CONTRACT_HASH,
            sampling_profile_hash=profile_hash,
            taxonomy_version="phase-6.5",
        ),
        provider=settings.ai_provider,
        model=settings.ai_classification_model,
        classifier_version=CLASSIFIER_VERSION,
        taxonomy_version="phase-6.5",
        prompt_version=CONTRACT_HASH,
        sampling_profile_version="all-thumbnails",
        sampling_profile_hash=profile_hash,
    )


def _constraint_name(exc: BaseException) -> str | None:
    orig = getattr(exc, "orig", None)
    if orig is None:
        return None
    diag = getattr(orig, "diag", None)
    if diag is None:
        return None
    name = getattr(diag, "constraint_name", None)
    if not name:
        return None
    return name
