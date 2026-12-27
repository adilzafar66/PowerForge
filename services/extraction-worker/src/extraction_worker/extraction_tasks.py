"""Document-extraction queue tasks; classification retains its own queue and adapter."""

from uuid import UUID

from sqlalchemy.orm import sessionmaker

from extraction_worker.celery_app import _engine, celery_app
from powerforge_ai.extraction import ErrorCode, ExtractionProvider, ProviderFailure
from powerforge_document_processing.storage.factory import build_s3_storage
from powerforge_extraction.enqueue import UNIT_TASK, CeleryExtractionEnqueue
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.extraction_profile import provider_available
from powerforge_extraction.models import ExtractionRun, ExtractionWorkUnit
from powerforge_extraction.orchestration import Claim, ExtractionCoordinator
from powerforge_extraction.response_audit import response_audit_writer
from powerforge_extraction.unified import execution as document_execution
from powerforge_extraction.unified.profile import PROFILE as DOCUMENT_PROFILE
from powerforge_shared.config import get_settings


def provider_for(claim: Claim) -> ExtractionProvider:
    settings = get_settings()
    if not provider_available(settings, claim.profile.provider):
        raise ProviderFailure(ErrorCode.DISABLED)
    if claim.profile.provider == "fake":
        from powerforge_extraction.stage_execution import FakeExtractionProvider

        return FakeExtractionProvider(claim.profile.fake_scenario)
    from extraction_worker.openai_extraction import OpenAIExtractionProvider

    return OpenAIExtractionProvider(settings, claim.profile)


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
    with factory() as session:
        work = session.get(ExtractionWorkUnit, key)
        run = session.get(ExtractionRun, work.run_id) if work else None
        document_profile = run is not None and run.profile_version == DOCUMENT_PROFILE.key
    storage = build_s3_storage(settings)
    if document_profile:
        from extraction_worker.openai_document_extraction import (
            FakeDocumentExtraction,
            OpenAIDocumentExtraction,
        )

        document_execution.execute_unit(
            key,
            factory,
            storage,
            settings,
            lambda: (
                FakeDocumentExtraction()
                if settings.extraction_use_fake_provider
                else OpenAIDocumentExtraction(settings)
            ),
            lambda stage, days: response_audit_writer(settings, days, stage),
        )
    else:
        execute_unit(key, factory, storage, settings, provider_for)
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
