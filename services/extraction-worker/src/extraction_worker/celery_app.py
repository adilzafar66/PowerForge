from __future__ import annotations

from functools import lru_cache

from celery import Celery
from sqlalchemy import create_engine

from powerforge_shared.config import get_settings
from powerforge_shared.logging import configure_logging

settings = get_settings()
configure_logging(settings.log_level)


def create_app(name, settings, *, imports=()):
    celery_app = Celery(
        name,
        broker=settings.redis_url,
        backend=settings.redis_url,
    )
    celery_app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        task_track_started=True,
        imports=imports,
        worker_prefetch_multiplier=1,
        worker_hijack_root_logger=False,
        broker_connection_timeout=2,
        broker_transport_options={"socket_connect_timeout": 2, "socket_timeout": 2},
    )
    return celery_app


celery_app = create_app(
    "extraction_worker", settings, imports=("extraction_worker.extraction_tasks",)
)


@lru_cache
def _engine():
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        future=True,
        connect_args={"connect_timeout": 2},
        pool_timeout=5,
    )


@celery_app.task(shared=False, name="extraction_worker.heartbeat")
def heartbeat() -> dict[str, str]:
    return {"status": "ok", "worker": "extraction-worker"}
