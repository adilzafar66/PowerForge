"""Dedicated reconciliation consumer. This app registers only the control task."""

import logging
from datetime import UTC, datetime
from time import monotonic
from uuid import UUID

from sqlalchemy.orm import sessionmaker

from extraction_worker.celery_app import _engine, create_app
from powerforge_document_processing.storage.factory import build_s3_storage
from powerforge_extraction.audit.storage import response_audit_reader
from powerforge_extraction.orchestration import recovery as document_execution
from powerforge_extraction.orchestration.coordinator import ExtractionCoordinator
from powerforge_extraction.orchestration.enqueue import (
    ADVANCE_TASK,
    CONTROL_QUEUE,
    RECOVER_TASK,
    CeleryExtractionEnqueue,
)
from powerforge_extraction.orchestration.enqueue import (
    queue_wait_ms as delivery_wait_ms,
)
from powerforge_shared.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()
celery_app = create_app("extraction_control", settings)


@celery_app.task(
    name=ADVANCE_TASK,
    bind=True,
    ignore_result=True,
    soft_time_limit=60,
    time_limit=90,
    shared=False,
)
def advance_extraction(task, operation_id: str):
    settings = get_settings()
    if settings.enrichment_worker_only:
        return
    key = UUID(operation_id)
    factory = sessionmaker(bind=_engine(), autoflush=False, expire_on_commit=False)
    wait_ms = delivery_wait_ms(task.request.headers)
    started = monotonic()
    document_execution.advance_operation(factory, build_s3_storage(settings), settings, key)
    advanced = monotonic()
    # The plan transaction has committed. Dispatch may also fill slots freed for other runs.
    with factory.begin() as session:
        sent = ExtractionCoordinator(session, settings).dispatch(
            CeleryExtractionEnqueue(celery_app)
        )
    logger.info(
        "extraction notification processed",
        extra={
            "operation_id": key,
            "queue_wait_ms": wait_ms,
            "operation_ms": round((advanced - started) * 1000),
            "dispatch_ms": round((monotonic() - advanced) * 1000),
            "dispatched": sent,
        },
    )


def reconcile(app, *, queue_wait_ms=None):
    settings = get_settings()
    factory = sessionmaker(bind=_engine(), autoflush=False, expire_on_commit=False)
    start = monotonic()
    with factory.begin() as session:
        recovered = ExtractionCoordinator(session, settings).reconcile()
    swept = monotonic()
    if not settings.enrichment_worker_only:
        storage = build_s3_storage(settings)
        document_execution.reconcile(
            factory,
            storage,
            settings,
            lambda stage, days: response_audit_reader(settings, days, stage),
        )
    advanced = monotonic()
    with factory.begin() as session:
        sent = ExtractionCoordinator(session, settings).dispatch(
            CeleryExtractionEnqueue(app), purpose=None
        )
    logger.info(
        "extraction reconciliation completed",
        extra={
            "queue_wait_ms": queue_wait_ms,
            "recovered": recovered,
            "dispatched": sent,
            "lease_sweep_ms": round((swept - start) * 1000),
            "operations_ms": round((advanced - swept) * 1000),
            "redispatch_ms": round((monotonic() - advanced) * 1000),
        },
    )


@celery_app.task(
    name=RECOVER_TASK,
    bind=True,
    ignore_result=True,
    soft_time_limit=60,
    time_limit=90,
    shared=False,
)
def reconcile_extraction(task):
    queue_wait_ms = None
    if task.request.expires:
        expires = datetime.fromisoformat(task.request.expires).astimezone(UTC)
        remaining = (expires - datetime.now(UTC)).total_seconds()
        queue_wait_ms = max(
            0, round((settings.extraction_recovery_interval_seconds - remaining) * 1000)
        )
    reconcile(celery_app, queue_wait_ms=queue_wait_ms)


celery_app.conf.beat_schedule = {
    "reconcile-extraction-and-source": {
        "task": RECOVER_TASK,
        "schedule": settings.extraction_recovery_interval_seconds,
        "options": {
            "queue": CONTROL_QUEUE,
            "expires": settings.extraction_recovery_interval_seconds,
        },
    },
}
