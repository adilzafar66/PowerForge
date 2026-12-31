"""Prepare locally, then bind a single authorization to document extraction operations."""

from contextlib import closing
from dataclasses import asdict, dataclass
from decimal import ROUND_UP, Decimal
from io import BytesIO
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator
from sqlalchemy import select

from powerforge_ai.serialization import identity_hash
from powerforge_ai.transport.providers import adapter
from powerforge_document_processing.models import (
    Document,
    DocumentPage,
    DocumentProcessingRun,
    RevisionDocument,
)
from powerforge_document_processing.storage.base import (
    ObjectAlreadyExists,
    ObjectNotFound,
    StorageError,
)
from powerforge_extraction.controls import RunExecution, UnitExecution
from powerforge_extraction.enums import WorkUnitStatus
from powerforge_extraction.errors import ExtractionConflict, ExtractionDisabled, ExtractionError
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.operation_models import (
    ExtractionOperation,
    OperationItem,
    OperationPreview,
    OperationRequest,
)
from powerforge_extraction.operation_plan import scoped_sources
from powerforge_extraction.operations import issue_preview, now, writable
from powerforge_persistence import Project, ProjectRevision

from .batching import BATCH_VERSION
from .models import ATTRIBUTES, RECOGNITION, effective_stages, execution_provider, pinned_stage
from .persistence import WORKFLOWS, attempt_binding, create_workflow
from .profile import PROFILE
from .requests import RequestCapacityError, TransportLimits, build_recognition_request
from .source import (
    PreparedPage,
    PreparedSource,
    SourceBinding,
    digest,
    ordered_positions,
    prepare_source,
)

MODE = "unified-document-v1"


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision_document_id: UUID
    pages: tuple[PositiveInt, ...] | None = None


class UnifiedSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    documents: tuple[Selection, ...] = Field(min_length=1, max_length=50)
    ceiling_usd: Decimal = Field(gt=0, max_digits=14, decimal_places=8, allow_inf_nan=False)

    @model_validator(mode="after")
    def distinct(self):
        if len({row.revision_document_id for row in self.documents}) != len(self.documents):
            raise ValueError("Select each revision document once")
        return self


def limits(settings):
    return TransportLimits(
        max_body_bytes=settings.extraction_max_request_bytes,
        max_images=settings.extraction_unified_max_images,
        max_image_pixels=settings.extraction_max_image_pixels,
        # Historic transport cap. Each selected model can impose a lower bound.
        max_context_tokens=1_050_000,
    )


def transport_policy(settings):
    return {
        "limits": asdict(limits(settings)),
        "max_document_bytes": settings.extraction_max_document_bytes,
        "per_document": settings.extraction_max_concurrent_per_run,
        "global": settings.extraction_max_concurrent_global,
        "requests_per_minute": settings.extraction_unified_requests_per_minute,
        "tokens_per_minute": settings.extraction_unified_tokens_per_minute,
        "max_calls_per_run": settings.extraction_max_calls,
        "timeout_seconds": settings.extraction_timeout_seconds,
        "retention_days": settings.extraction_response_audit_retention_days,
    }


def check_enabled(settings, stages=None):
    if not settings.extraction_enabled or (
        not settings.extraction_use_fake_provider
        and (
            not settings.extraction_external_enabled
            or (
                stages is not None
                and not all(adapter(config.provider).ready(settings) for config in stages.values())
            )
        )
    ):
        raise ExtractionDisabled("Unified document extraction is unavailable.")


def stage_details(policy):
    stages = {stage: pinned_stage(policy, stage) for stage in (RECOGNITION, ATTRIBUTES)}
    return {
        stage: config.public() | {"provider": execution_provider(policy, config)}
        for stage, config in stages.items()
    }


def _read(storage, key, bound):
    with closing(storage.get(key)) as stream:
        data = bytearray()
        while chunk := stream.read(min(1024 * 1024, bound + 1 - len(data))):
            data.extend(chunk)
            if len(data) > bound:
                raise ExtractionError("Source exceeds the authorized byte limit.")
        return bytes(data)


def _cache_key(identity, sha, role):
    return f"extraction-prepared/{identity}/{sha}.{role}"


def _cache(storage, source):
    for page in source.pages:
        for sha, role, data, mime in (
            (page.text_sha256, "txt", page.native_text.encode(), "text/plain"),
            (page.image_sha256, "webp", page.webp, "image/webp"),
        ):
            try:
                storage.put(_cache_key(source.identity, sha, role), BytesIO(data), len(data), mime)
            except ObjectAlreadyExists:
                # Every subsequent read validates the exact hashes through the request builder.
                pass


def load_source(session, storage, run_id, *, pages=None, allow_missing=False):
    workflow = (
        session.execute(select(WORKFLOWS).where(WORKFLOWS.c.run_id == run_id)).mappings().one()
    )
    manifest = workflow["manifest"]
    binding = SourceBinding(
        **{
            key: manifest[key]
            for key in (
                "project_id",
                "revision_id",
                "revision_document_id",
                "processing_run_id",
                "source_sha256",
            )
        },
        page_ids=tuple(manifest["page_ids"]),
    )
    identity = workflow["source_identity"]
    rows = manifest["blocks"]
    if pages is not None:
        positions = ordered_positions(len(binding.page_ids), pages)
        by_page = {row["page"]: row for row in rows}
        if any(page not in by_page for page in positions):
            raise ExtractionError("Requested pages are outside the prepared source manifest.")
        rows = [by_page[page] for page in positions]
    blocks = []
    for row in rows:
        try:
            text = _read(storage, _cache_key(identity, row["text_sha256"], "txt"), 32_000_000)
            image = _read(storage, _cache_key(identity, row["image_sha256"], "webp"), 32_000_000)
        except ObjectNotFound:
            if not allow_missing:
                raise
            continue
        if digest(text) != row["text_sha256"] or digest(image) != row["image_sha256"]:
            if allow_missing:
                continue
            raise ExtractionError("A prepared source block differs from its manifest.")
        blocks.append(
            PreparedPage(
                row["page"],
                binding.page_ids[row["page"] - 1],
                manifest["page_count"],
                text.decode(),
                image,
                row["width"],
                row["height"],
                row["rotation"],
                row["text_sha256"],
                row["image_sha256"],
            )
        )
    return PreparedSource(
        binding,
        tuple(blocks),
        manifest["format"],
        tuple(manifest["renderer"].items()),
    )


@dataclass(frozen=True)
class Preview:
    policy: dict
    documents: tuple
    review_hash: str

    def response(self):
        stages = stage_details(self.policy)
        return {
            "workflow": MODE,
            "stages": stages,
            "profile": {
                "key": PROFILE.key,
                "model": stages[RECOGNITION]["model"],
                "provider": self.policy["provider"],
            },
            "documents": [row[0] for row in self.documents],
            "pricing": self.policy["pricing"],
            "ceiling_usd": self.policy["ceiling_usd"],
            "stage_2_volume_known": False,
            "exact_counts_included_in_consent": True,
        }


def prepare_preview(session, settings, storage, project_id, revision_id, selection):
    stages = effective_stages(settings)
    check_enabled(settings, stages)
    recognition = stages[RECOGNITION]
    if len(selection.documents) > settings.extraction_operation_max_documents:
        raise ExtractionError("Select fewer documents per operation.")
    if not writable(session.get(Project, project_id), session.get(ProjectRevision, revision_id)):
        raise ExtractionConflict("This revision is read-only.")
    selected = sorted(selection.documents, key=lambda row: row.revision_document_id)
    sources = scoped_sources(
        session, project_id, revision_id, [row.revision_document_id for row in selected]
    )
    documents = []
    for row in selected:
        resolved = sources.get(row.revision_document_id)
        if resolved is None or resolved[0].status != "INCLUDED" or resolved[2] is None:
            raise ExtractionError("Select an included document with completed processing.")
        association, document, processing = resolved
        ids = tuple(
            str(page_id)
            for page_id in session.scalars(
                select(DocumentPage.id)
                .where(DocumentPage.document_id == document.id)
                .order_by(DocumentPage.page_number)
            )
        )
        try:
            pages = ordered_positions(len(ids), row.pages)
        except ValueError as exc:
            raise ExtractionError("Select valid original pages in source order.") from exc
        description = {
            "filename": document.original_filename,
            "revision_document_id": str(association.id),
            "document_id": str(document.id),
            "processing_run_id": str(processing.id),
            "source_sha256": document.sha256,
            "pages": pages,
            "original_page_count": len(ids),
            "partial_coverage": len(pages) != len(ids),
        }
        if document.size_bytes > settings.extraction_max_document_bytes:
            documents.append((description | {"hold_reason": "SOURCE_BYTE_CAPACITY"}, None, None))
            continue
        try:
            prepared = prepare_source(
                _read(storage, document.storage_key, settings.extraction_max_document_bytes),
                SourceBinding(
                    project_id=str(project_id),
                    revision_id=str(revision_id),
                    revision_document_id=str(association.id),
                    processing_run_id=str(processing.id),
                    source_sha256=document.sha256,
                    page_ids=ids,
                ),
                extension=document.file_extension,
                selection=pages,
            )
            request = build_recognition_request(
                prepared, selection=pages, limits=limits(settings), configuration=recognition
            )
        except RequestCapacityError as exc:
            documents.append((description | {"hold_reason": exc.code}, None, None))
        except (ValueError, OSError, RuntimeError, StorageError, ExtractionError):
            documents.append((description | {"hold_reason": "SOURCE_UNAVAILABLE"}, None, None))
        else:
            documents.append(
                (
                    description
                    | {
                        "request_identity": request.identity,
                        "source_identity": prepared.identity,
                        "stage_1_maximum_usd": str(recognition.reserve(request.input_limit)),
                    },
                    prepared,
                    request,
                )
            )
    policy = {
        "workflow": MODE,
        "ceiling_usd": format(selection.ceiling_usd.normalize(), "f"),
        "provider": "fake" if settings.extraction_use_fake_provider else recognition.provider,
        "stages": {
            stage: {
                "configuration": config.model_dump(mode="json"),
                "fingerprint": config.fingerprint,
            }
            for stage, config in stages.items()
        },
        "profile_fingerprint": PROFILE.fingerprint,
        "pricing": {
            "basis": recognition.definition.pricing_basis,
            "input_per_million": str(recognition.definition.input_per_million),
            "cached_input_per_million": str(recognition.definition.cached_input_per_million),
            "output_per_million": str(recognition.definition.output_per_million),
            "exact_count_usd": "0",
        },
        "transport": transport_policy(settings),
    }
    policy["attribute_batching"] = BATCH_VERSION
    review_hash = identity_hash(
        [str(project_id), str(revision_id), policy, [row[0] for row in documents]]
    )
    return Preview(policy, tuple(documents), review_hash)


def preview_operation(session, settings, storage, project_id, revision_id, selection):
    prepared = prepare_preview(session, settings, storage, project_id, revision_id, selection)
    return issue_preview(session, revision_id, prepared)


def enqueue_attempt(session, run, unit_id=None, *, batch_id=None):
    binding = attempt_binding(session, run.id, unit_id, batch_id=batch_id)
    work = ExtractionWorkUnit(
        run_id=run.id,
        document_id=run.document_id,
        processing_run_id=run.processing_run_id,
        unit_key=binding.key,
        stage=binding.stage,
        attempt_number=1,
        required=True,
        page_numbers=list(binding.pages),
        input_artifact_ids=[],
        execution_metadata=binding.execution_metadata,
        status=WorkUnitStatus.PENDING,
    )
    session.add(work)
    session.flush()
    timestamp = now(session)
    session.add(
        UnitExecution(
            work_unit_id=work.id,
            run_id=run.id,
            unit_key=work.unit_key,
            available_at=timestamp,
            dispatch_after=timestamp,
        )
    )
    return work


def launch(
    session, settings, storage, project_id, revision_id, request_key, review_hash, selection
):
    """Called inside the revision-write lock for extraction admission."""
    check_enabled(settings)
    request_hash = identity_hash([MODE, review_hash, selection.model_dump(mode="json")])
    previous = session.get(OperationRequest, (revision_id, request_key))
    if previous is not None:
        if previous.request_hash != request_hash:
            raise ExtractionConflict("This submission key binds a different authorization.")
        return session.get(ExtractionOperation, previous.operation_id)
    review = session.get(OperationPreview, review_hash)
    if review is None or review.revision_id != revision_id or review.expires_at <= now(session):
        raise ExtractionConflict("The authorization preview is invalid or expired.")
    prepared = prepare_preview(session, settings, storage, project_id, revision_id, selection)
    if prepared.review_hash != review.plan_hash or review.expires_at <= now(session):
        raise ExtractionConflict("The reviewed sources, pricing or limits changed.")
    operation = session.scalar(
        select(ExtractionOperation).where(
            ExtractionOperation.revision_id == revision_id,
            ExtractionOperation.intent_hash == prepared.review_hash,
            ExtractionOperation.next_check_at.is_not(None),
            ExtractionOperation.cancel_requested_at.is_(None),
        )
    )
    if operation is None:
        operation = ExtractionOperation(
            project_id=project_id,
            revision_id=revision_id,
            intent_hash=prepared.review_hash,
            policy=prepared.policy,
            next_check_at=now(session),
        )
        session.add(operation)
        session.flush()
        for row, source, request in prepared.documents:
            if request is None:
                session.add(
                    OperationItem(
                        operation_id=operation.id,
                        revision_document_id=UUID(row["revision_document_id"]),
                        document_id=UUID(row["document_id"]),
                        processing_run_id=UUID(row["processing_run_id"]),
                        selection=row,
                        owns_extraction=False,
                        blocked_reason=row["hold_reason"],
                    )
                )
                continue
            _cache(storage, source)
            run = create_workflow(
                session,
                source,
                request,
                provider=prepared.policy["provider"],
                launch_identity=str(operation.id),
            )
            run.units_total = 1
            session.add(
                RunExecution(
                    run_id=run.id,
                    configuration={
                        "max_calls": settings.extraction_max_calls,
                        "authorization": prepared.review_hash,
                    },
                )
            )
            session.add(
                OperationItem(
                    operation_id=operation.id,
                    revision_document_id=UUID(row["revision_document_id"]),
                    document_id=run.document_id,
                    processing_run_id=run.processing_run_id,
                    selection=row,
                    extraction_run_id=run.id,
                    owns_extraction=True,
                )
            )
            session.flush()
            enqueue_attempt(session, run)
    session.add(
        OperationRequest(
            revision_id=revision_id,
            request_key=request_key,
            operation_id=operation.id,
            request_hash=request_hash,
        )
    )
    session.flush()
    return operation


def still_in_scope(session, operation, item):
    project = session.get(Project, operation.project_id, populate_existing=True)
    revision = session.get(ProjectRevision, operation.revision_id, populate_existing=True)
    association = session.get(RevisionDocument, item.revision_document_id, populate_existing=True)
    document = session.get(Document, item.document_id, populate_existing=True)
    processing = session.get(DocumentProcessingRun, item.processing_run_id, populate_existing=True)
    manifest = session.scalar(
        select(WORKFLOWS.c.manifest).where(WORKFLOWS.c.run_id == item.extraction_run_id)
    )
    return (
        writable(project, revision)
        and association is not None
        and document is not None
        and association.status == "INCLUDED"
        and association.revision_id == operation.revision_id
        and association.project_id == operation.project_id
        and association.document_id == item.document_id
        and document.sha256 == manifest["source_sha256"]
        and processing is not None
        and processing.document_id == document.id
        and processing.status == "COMPLETED"
        and manifest["launch_identity"] == str(operation.id)
    )


def source_options(session, settings, project_id, revision_id, ids):
    resolved = scoped_sources(session, project_id, revision_id, ids)
    items = []
    for item_id in ids:
        row = resolved.get(item_id)
        if row is None or row[0].status != "INCLUDED":
            items.append({"revision_document_id": item_id, "error": "Source is unavailable."})
            continue
        _, document, processing = row
        pages = (
            list(
                session.scalars(
                    select(DocumentPage.page_number)
                    .where(
                        DocumentPage.document_id == document.id,
                    )
                    .order_by(DocumentPage.page_number)
                )
            )
            if processing
            else []
        )
        items.append(
            {
                "revision_document_id": item_id,
                "filename": document.original_filename,
                "processing_run_id": processing.id if processing else None,
                "page_count": len(pages),
                "available_pages": pages,
                "error": (
                    "Source exceeds the configured byte limit."
                    if document.size_bytes > settings.extraction_max_document_bytes
                    else None
                    if pages
                    else "Source processing has not completed."
                ),
            }
        )
    eligible = sum(item.get("error") is None for item in items)
    stages = effective_stages(settings)
    suggested = (
        eligible * sum(config.reserve(config.input_limit) for config in stages.values())
    ).quantize(Decimal(".01"), rounding=ROUND_UP)
    return {
        "workflow": MODE,
        "items": items,
        "max_documents": settings.extraction_operation_max_documents,
        "suggested_ceiling_usd": str(suggested) if eligible else None,
    }
