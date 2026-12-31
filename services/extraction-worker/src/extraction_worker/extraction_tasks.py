"""Document-extraction queue tasks; classification retains its own queue and adapter."""

import logging
from time import monotonic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from extraction_worker.celery_app import _engine, celery_app
from powerforge_document_processing.storage.factory import build_s3_storage
from powerforge_extraction.audit.storage import response_audit_writer
from powerforge_extraction.orchestration import dispatch as document_execution
from powerforge_extraction.orchestration.coordinator import ExtractionCoordinator
from powerforge_extraction.orchestration.enqueue import (
    UNIT_TASK,
    CeleryExtractionEnqueue,
    queue_wait_ms,
)
from powerforge_extraction.persistence.models import ExtractionWorkUnit
from powerforge_extraction.persistence.operations import OperationItem
from powerforge_shared.config import MAX_EXTRACTION_STAGE_TIMEOUT_SECONDS, get_settings

# A delivery may count and generate sequentially under the same pinned timeout.
# Leave time for source preparation, receipt persistence, settlement and cleanup.
DOCUMENT_TASK_SOFT_LIMIT = 2 * MAX_EXTRACTION_STAGE_TIMEOUT_SECONDS + 90
DOCUMENT_TASK_HARD_LIMIT = DOCUMENT_TASK_SOFT_LIMIT + 30
logger = logging.getLogger(__name__)


@celery_app.task(
    shared=False,
    name=UNIT_TASK,
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=DOCUMENT_TASK_SOFT_LIMIT,
    time_limit=DOCUMENT_TASK_HARD_LIMIT,
    ignore_result=True,
)
def execute_work_unit(task, unit_id: str) -> None:
    settings = get_settings()
    factory = sessionmaker(bind=_engine(), autoflush=False, expire_on_commit=False)
    key = UUID(unit_id)
    from extraction_worker.fake_document_extraction import FakeDocumentExtraction
    from powerforge_ai.transport.providers import adapter

    wait_ms = queue_wait_ms(task.request.headers)
    started = monotonic()
    document_execution.execute_unit(
        key,
        factory,
        build_s3_storage(settings),
        settings,
        lambda config: (
            FakeDocumentExtraction(config)
            if settings.extraction_use_fake_provider
            else adapter(config.provider).transport(settings, config)
        ),
        lambda stage, days: response_audit_writer(settings, days, stage),
    )
    with factory() as session:
        operation_id = session.scalar(
            select(OperationItem.operation_id)
            .join(ExtractionWorkUnit, ExtractionWorkUnit.run_id == OperationItem.extraction_run_id)
            .where(
                ExtractionWorkUnit.id == key,
                ExtractionWorkUnit.finished_at.is_not(None),
                OperationItem.owns_extraction,
            )
        )
    if operation_id is not None:
        CeleryExtractionEnqueue(celery_app).notify_operation(operation_id)
    logger.info(
        "extraction job delivered",
        extra={
            "work_unit_id": key,
            "queue_wait_ms": wait_ms,
            "worker_ms": round((monotonic() - started) * 1000),
        },
    )


@celery_app.task(
    shared=False,
    name="source_enrichment.execute_unit",
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=135,
    time_limit=150,
    ignore_result=True,
)
def execute_source_unit(unit_id: str) -> None:
    from extraction_worker.tesseract import TesseractProvider
    from powerforge_extraction.evidence.layout_execution import execute_enrichment

    settings = get_settings()
    factory = sessionmaker(bind=_engine(), autoflush=False, expire_on_commit=False)
    execute_enrichment(
        UUID(unit_id),
        factory,
        build_s3_storage(settings),
        settings,
        lambda: TesseractProvider(
            settings.enrichment_tesseract_binary, settings.enrichment_tessdata_directory
        ),
    )
    with factory.begin() as session:
        ExtractionCoordinator(session, settings).dispatch(
            CeleryExtractionEnqueue(celery_app), purpose=None
        )
