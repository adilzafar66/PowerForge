"""Bounded Celery notification transport. PostgreSQL delivery records survive failure."""

import logging
from time import time
from uuid import UUID

from celery import Celery

from powerforge_shared.config import get_settings

UNIT_TASK = "document_extraction.execute_unit"
RECOVER_TASK = "document_extraction.reconcile"
ADVANCE_TASK = "document_extraction.advance"
QUEUE = "document_extraction"
CONTROL_QUEUE = "extraction_control"
SOURCE_QUEUE = "source_enrichment"
SOURCE_TASK = "source_enrichment.execute_unit"
SENT_AT = "extraction_sent_at"

logger = logging.getLogger(__name__)


def queue_wait_ms(headers) -> int | None:
    sent_at = (headers or {}).get(SENT_AT)
    return max(0, round((time() - sent_at) * 1000)) if sent_at is not None else None


class CeleryExtractionEnqueue:
    def __init__(self, app: Celery | None = None) -> None:
        self.app = app

    def _broker(self) -> Celery:
        if self.app is None:
            self.app = Celery("powerforge_extraction", broker=get_settings().redis_url)
            self.app.conf.update(
                broker_connection_timeout=2,
                broker_transport_options={
                    "socket_connect_timeout": 2,
                    "socket_timeout": 2,
                    "retry_on_timeout": False,
                },
            )
        return self.app

    def enqueue(self, unit_id: UUID) -> None:
        self._broker().send_task(
            UNIT_TASK,
            args=[str(unit_id)],
            queue=QUEUE,
            headers={SENT_AT: time()},
            retry=False,
        )

    def enqueue_source(self, unit_id: UUID) -> None:
        self._broker().send_task(SOURCE_TASK, args=[str(unit_id)], queue=SOURCE_QUEUE, retry=False)

    def notify_operation(self, operation_id: UUID) -> None:
        """Wake control after the caller commits, leaving durable recovery on failure."""
        try:
            self._broker().send_task(
                ADVANCE_TASK,
                args=[str(operation_id)],
                queue=CONTROL_QUEUE,
                headers={SENT_AT: time()},
                retry=False,
            )
        except Exception as exc:
            logger.warning(
                "extraction progression awaits recovery",
                extra={"operation_id": operation_id, "error_class": type(exc).__name__},
            )


def get_extraction_enqueue() -> CeleryExtractionEnqueue:
    return CeleryExtractionEnqueue()
