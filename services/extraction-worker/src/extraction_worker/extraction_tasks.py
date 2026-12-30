"""Document-extraction queue tasks; classification retains its own queue and adapter."""

from uuid import UUID

from sqlalchemy.orm import sessionmaker

from extraction_worker.celery_app import _engine, celery_app
from powerforge_document_processing.storage.factory import build_s3_storage
from powerforge_extraction.enqueue import UNIT_TASK, CeleryExtractionEnqueue
from powerforge_extraction.orchestration import ExtractionCoordinator
from powerforge_extraction.response_audit import response_audit_writer
from powerforge_extraction.unified import execution as document_execution
from powerforge_shared.config import get_settings


@celery_app.task(
    shared=False,
    name=UNIT_TASK,
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=330,
    time_limit=345,
    ignore_result=True,
)
def execute_work_unit(unit_id: str) -> None:
    settings = get_settings()
    factory = sessionmaker(bind=_engine(), autoflush=False, expire_on_commit=False)
    key = UUID(unit_id)
    from extraction_worker.fake_document_extraction import FakeDocumentExtraction
    from powerforge_extraction.unified.provider import adapter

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
    with factory.begin() as session:
        ExtractionCoordinator(session, settings).dispatch(
            CeleryExtractionEnqueue(celery_app), purpose=None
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
    from powerforge_extraction.layout_execution import execute_enrichment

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
