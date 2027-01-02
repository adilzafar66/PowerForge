"""Offline document execution against the real PostgreSQL coordinator and I.1–I.3."""

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from queue import Queue
from unittest.mock import Mock
from uuid import UUID, uuid4

import pymupdf
import pytest
from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from engineering_support import seed_revision
from powerforge_api.services.extraction_run_summary import document_run_summaries
from powerforge_api.services.extraction_service import ExtractionReadService
from powerforge_document_processing.models import (
    Document,
    DocumentPage,
    DocumentProcessingRun,
    RevisionDocument,
)
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.audit.storage import ResponseAudit
from powerforge_extraction.configuration.stage_models import (
    ATTRIBUTES,
    RECOGNITION,
    baseline_stage,
)
from powerforge_extraction.errors import AuditUnavailable, ExtractionConflict
from powerforge_extraction.orchestration import dispatch as execute
from powerforge_extraction.orchestration import launch, recovery
from powerforge_extraction.orchestration.coordinator import ExtractionCoordinator
from powerforge_extraction.persistence.models import (
    ExtractionAICall,
    ExtractionRun,
    ExtractionWorkUnit,
)
from powerforge_extraction.persistence.operations import (
    ExtractionOperation,
    OperationItem,
)
from powerforge_extraction.persistence.relations import CITATIONS
from powerforge_extraction.persistence.results import (
    read_claims,
    read_plan,
    read_result_history,
)
from powerforge_extraction.sources import cache
from powerforge_extraction.sources.document import digest
from powerforge_extraction.sources.scope import DEFAULT_PROFILE
from powerforge_shared.config import Settings
from test_document_extraction import _assertion, _pdf, _provider, _row
from test_document_extraction_persistence import database as database
from test_migration_0006 import scratch_url as scratch_url

pytestmark = pytest.mark.integration


class Provider:
    def __init__(self, *, rows=None, assertions=None, exact=500):
        self.rows = rows if rows is not None else [_row(), _row(position="second")]
        self.assertions = (
            assertions if assertions is not None else [_assertion("nominal_voltage", 208, "V")]
        )
        self.exact = exact
        self.counted = []
        self.generated = []
        self.failure = False
        self.batch_rows = None
        self.entered = None
        self.release = None

    def count(self, wire):
        self.counted.append(wire)
        return self.exact

    def generate(self, wire, *, deadline):
        execute.require_dispatch_window(deadline)
        self.generated.append(wire)
        if self.entered is not None:
            self.entered.set()
            assert self.release.wait(timeout=20)
        if self.failure:
            raise TimeoutError
        request = json.loads(wire)
        count_body = {
            key: request[key]
            for key in ("model", "input", "instructions", "reasoning", "text", "truncation")
        }
        assert count_body in [json.loads(item) for item in self.counted]
        if request["text"]["format"]["name"] == "refined_engineering_inventory":
            payload = {"equipment": self.rows, "unresolved": []}
        elif request["text"]["format"]["name"] == "multi_page_equipment_batch":
            schema = request["text"]["format"]["schema"]
            owners = schema["properties"]["equipment"]["items"]["properties"]["equipment_id"][
                "enum"
            ]
            payload = {
                "equipment": self.batch_rows
                if self.batch_rows is not None
                else [{"equipment_id": owner, "assertions": self.assertions} for owner in owners]
            }
        else:
            payload = {"assertions": self.assertions}
        raw = json.loads(_provider(payload, model=request["model"]))
        raw["usage"] = {
            "input_tokens": 100,
            "output_tokens": 50,
            "input_tokens_details": {"cached_tokens": 20},
        }
        return json.dumps(raw).encode()


@pytest.fixture
def runtime(database):
    storage = InMemoryObjectStorage()
    audit = InMemoryObjectStorage("audit")
    settings = Settings(_env_file=None, extraction_use_fake_provider=True)
    return database, storage, audit, settings


def sources(runtime, count, *, original=None):
    factory, storage, _, _ = runtime
    with factory() as session:
        project, revision = seed_revision(session)
        ids = []
        for index in range(count):
            raw = original.read_bytes() if original else _pdf(3)
            with pymupdf.open(stream=raw, filetype="pdf") as pdf:
                page_count = len(pdf)
            key = f"original/{uuid4()}"
            storage.put(key, BytesIO(raw), len(raw), "application/pdf")
            document = Document(
                project_id=project,
                original_filename=original.name if original else f"fixture{index}.pdf",
                storage_key=key,
                mime_type="application/pdf",
                file_extension="pdf",
                size_bytes=len(raw),
                sha256=digest(raw),
            )
            session.add(document)
            session.flush()
            stamp = datetime.now(UTC)
            session.add(
                DocumentProcessingRun(
                    document_id=document.id,
                    processor_version=DEFAULT_PROFILE.processor_version,
                    profile_hash=DEFAULT_PROFILE.profile_hash,
                    profile_version=DEFAULT_PROFILE.profile_version,
                    status="COMPLETED",
                    pages_total=page_count,
                    pages_processed=page_count,
                    started_at=stamp,
                    completed_at=stamp,
                )
            )
            link = RevisionDocument(
                project_id=project, revision_id=revision, document_id=document.id, origin="UPLOADED"
            )
            session.add(link)
            session.add_all(
                [
                    DocumentPage(
                        document_id=document.id,
                        page_number=p,
                        source_width=200,
                        source_height=300,
                        source_unit="POINTS",
                        rotation_degrees=0,
                    )
                    for p in range(1, page_count + 1)
                ]
            )
            session.flush()
            ids.append(link.id)
        session.commit()
        return project, revision, ids


def start(runtime, *, count=1, ceiling="1.00", pages=(1, 3), original=None):
    factory, storage, _, settings = runtime
    project, revision, ids = sources(runtime, count, original=original)
    selection = launch.ExtractionSelection(
        documents=[launch.Selection(revision_document_id=i, pages=pages) for i in ids],
        ceiling_usd=Decimal(ceiling),
    )
    with factory.begin() as session:
        review = launch.preview_operation(session, settings, storage, project, revision, selection)
        assert review["stage_2_volume_known"] is False
        assert all(d["partial_coverage"] == (pages is not None) for d in review["documents"])
    with factory.begin() as session:
        key = uuid4()
        operation = launch.launch(
            session,
            settings,
            storage,
            project,
            revision,
            key,
            review["review_hash"],
            selection,
        )
        assert (
            launch.launch(
                session,
                settings,
                storage,
                project,
                revision,
                key,
                review["review_hash"],
                selection,
            ).id
            == operation.id
        )
        with pytest.raises(ExtractionConflict):
            launch.launch(
                session,
                settings,
                storage,
                project,
                revision,
                key,
                review["review_hash"],
                selection.model_copy(update={"ceiling_usd": Decimal("3")}),
            )
        return operation.id


def jobs(runtime, operation_id, stage=None):
    factory, *_ = runtime
    with factory() as session:
        query = (
            select(ExtractionWorkUnit)
            .join(
                OperationItem,
                OperationItem.extraction_run_id == ExtractionWorkUnit.run_id,
            )
            .where(OperationItem.operation_id == operation_id)
        )
        if stage:
            query = query.where(ExtractionWorkUnit.stage == stage)
        return session.scalars(
            query.order_by(ExtractionWorkUnit.run_id, ExtractionWorkUnit.id)
        ).all()


def worker(runtime, item, provider):
    factory, storage, audit, settings = runtime
    execute.execute_unit(item.id, factory, storage, settings, lambda _: provider, lambda *_: audit)


def control(runtime, operation_id):
    factory, storage, audit, settings = runtime
    with factory.begin() as session:
        session.get(ExtractionOperation, operation_id).next_check_at = datetime.now(UTC)
    recovery.reconcile(factory, storage, settings, lambda *_: audit)


def status(runtime, operation_id):
    factory, *_ = runtime
    with factory() as session:
        return recovery.detail(session, session.get(ExtractionOperation, operation_id))


@pytest.fixture
def lifecycle(runtime, monkeypatch, request):
    """Drive the production API and Celery handlers through a controlled delivery queue."""
    from extraction_worker import control as control_worker
    from extraction_worker import extraction_tasks, fake_document_extraction
    from powerforge_api.routers import extraction_operations
    from powerforge_extraction.orchestration.enqueue import (
        ADVANCE_TASK,
        UNIT_TASK,
        CeleryExtractionEnqueue,
    )

    factory, storage, audit, settings = runtime
    settings = settings.model_copy(update=getattr(request, "param", {}))
    messages = Queue()
    provider = Provider(
        rows=[_row(position="First"), _row(position="Second"), _row(kind="group", quantity=2)]
    )
    broker = Mock()

    def publish(task_name, args, **_):
        model = ExtractionOperation if task_name == ADVANCE_TASK else ExtractionWorkUnit
        with factory() as session:
            assert session.get(model, UUID(args[0])) is not None
        messages.put((task_name, args))

    broker.send_task.side_effect = publish
    for module in (control_worker, extraction_tasks):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
        monkeypatch.setattr(module, "_engine", lambda: factory.kw["bind"])
        monkeypatch.setattr(module, "build_s3_storage", lambda _: storage)
        monkeypatch.setattr(
            module, "CeleryExtractionEnqueue", lambda _: CeleryExtractionEnqueue(broker)
        )
    monkeypatch.setattr(control_worker, "response_audit_reader", lambda *_: audit)
    monkeypatch.setattr(extraction_tasks, "response_audit_writer", lambda *_: audit)
    monkeypatch.setattr(fake_document_extraction, "FakeDocumentExtraction", lambda _: provider)

    def launch_documents(count, *, ceiling="1"):
        project, revision, ids = sources(runtime, count)
        selection = launch.ExtractionSelection(
            documents=[launch.Selection(revision_document_id=i, pages=(1,)) for i in ids],
            ceiling_usd=Decimal(ceiling),
        )
        with factory.begin() as session:
            preview = launch.preview_operation(
                session, settings, storage, project, revision, selection
            )
        body = extraction_operations.StartRequest(
            selection=selection,
            review_hash=preview["review_hash"],
            request_key=uuid4(),
            external_processing_consent=True,
        )
        with factory() as session:
            operation = extraction_operations.start(
                project, revision, body, session, settings, storage, CeleryExtractionEnqueue(broker)
            )
        return project, revision, operation["id"]

    def deliver(message):
        name, args = message
        assert name in {ADVANCE_TASK, UNIT_TASK}
        if name == ADVANCE_TASK:
            control_worker.advance_extraction.run(*args)
        else:
            extraction_tasks.execute_work_unit.run(*args)

    return messages, broker, provider, launch_documents, deliver, control_worker


def test_upload_processing_and_extraction_without_classification(runtime, lifecycle, monkeypatch):
    from importlib import import_module

    from fastapi.testclient import TestClient

    from document_worker.celery_app import process_document_run
    from powerforge_api.db import get_session
    from powerforge_api.main import app
    from powerforge_document_processing.enqueue import (
        PROCESS_RUN_TASK,
        CeleryProcessingEnqueue,
        get_processing_enqueue,
    )
    from powerforge_document_processing.storage import factory as storage_factory
    from powerforge_extraction.orchestration.enqueue import (
        CeleryExtractionEnqueue,
        get_extraction_enqueue,
    )
    from powerforge_shared.config import get_settings

    factory, storage, _, settings = runtime
    messages, broker, provider, _, deliver, _ = lifecycle
    provider.rows = [_row(), _row(position="Second")]
    processing_publish = Mock()
    monkeypatch.setattr(CeleryProcessingEnqueue, "_client", lambda _: processing_publish)

    def sessions():
        with factory() as session:
            yield session

    with factory.begin() as session:
        project, revision = seed_revision(session)
    for dep, substitute in {
        get_session: sessions,
        storage_factory.get_object_storage: lambda: storage,
        get_settings: lambda: settings,
        get_processing_enqueue: CeleryProcessingEnqueue,
        get_extraction_enqueue: lambda: CeleryExtractionEnqueue(broker),
    }.items():
        monkeypatch.setitem(app.dependency_overrides, dep, substitute)
    worker_module = import_module("document_worker.celery_app")
    monkeypatch.setattr(worker_module, "_open_session", factory)
    monkeypatch.setattr(storage_factory, "build_s3_storage", lambda _: storage)

    client = TestClient(app)
    root = f"/api/projects/{project}/revisions/{revision}"
    uploaded = client.post(
        root + "/documents", files={"file": ("engineering.pdf", _pdf(3), "application/pdf")}
    )
    assert uploaded.status_code == 201, uploaded.text
    doc = uploaded.json()["id"]
    assert uploaded.json()["document_type"] == "UNKNOWN"
    assert uploaded.json()["processing"]["status"] == "PENDING"
    (published,) = processing_publish.send_task.call_args_list
    assert published.args == (PROCESS_RUN_TASK,)
    process_document_run.run(*published.kwargs["args"])
    processing_publish.send_task.assert_called_once()
    assert client.get(f"{root}/documents/{doc}").json()["processing"]["status"] == "COMPLETED"
    assert not any(
        "/classification" in path for path in client.get("/openapi.json").json()["paths"]
    )

    path = root + "/extraction/operations"
    selection = {"documents": [{"revision_document_id": doc}], "ceiling_usd": "1"}
    preview = client.post(path + "/preview", json=selection)
    assert preview.status_code == 200, preview.text
    launched = client.post(
        path,
        json={
            "selection": selection,
            "review_hash": preview.json()["review_hash"],
            "request_key": str(uuid4()),
            "external_processing_consent": True,
        },
    )
    assert launched.status_code == 202, launched.text
    while not messages.empty():
        deliver(messages.get_nowait())
    assert len(provider.generated) == len(provider.counted) == 2
    operation = client.get(path + "/" + launched.json()["id"]).json()
    assert operation["phase"] == "settled"
    (item,) = operation["items"]
    assert item["phase"] == "completed"
    assert item["extraction_completed"] == 2


def test_notifications_complete_multiple_documents_without_periodic_recovery(runtime, lifecycle):
    messages, _, provider, launch_documents, deliver, _ = lifecycle
    _, _, operation = launch_documents(2)
    deliver(messages.get_nowait())
    recognition = [messages.get_nowait() for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(deliver, recognition))
        completed = [messages.get_nowait() for _ in range(2)]
        list(pool.map(deliver, [*completed, completed[0]]))
    assert messages.qsize() == 4
    for _ in range(4):
        deliver(messages.get_nowait())
    while not messages.empty():
        deliver(messages.get_nowait())
    assert status(runtime, operation)["phase"] == "settled"
    assert len(provider.generated) == len(provider.counted) == 6
    assert (
        sum(
            json.loads(body)["text"]["format"]["name"] == "multi_page_equipment_batch"
            for body in provider.generated
        )
        == 2
    )
    for event in [*recognition, *completed]:
        deliver(event)
    while not messages.empty():
        deliver(messages.get_nowait())
    assert len(provider.generated) == len(provider.counted) == 6


def test_notifications_honor_committed_cancellation(runtime, lifecycle):
    from powerforge_api.routers import extraction_operations
    from powerforge_extraction.orchestration.enqueue import CeleryExtractionEnqueue

    messages, broker, provider, launch_documents, deliver, _ = lifecycle
    project, revision, operation = launch_documents(1)
    deliver(messages.get_nowait())
    recognition = messages.get_nowait()
    with runtime[0]() as session:
        extraction_operations.cancel(
            project, revision, operation, session, runtime[3], CeleryExtractionEnqueue(broker)
        )
    deliver(messages.get_nowait())
    deliver(recognition)
    while not messages.empty():
        deliver(messages.get_nowait())
    assert status(runtime, operation)["items"][0]["phase"] == "cancelled"
    assert not provider.counted and not provider.generated


@pytest.mark.parametrize("lifecycle", [{"extraction_max_concurrent_per_run": 1}], indirect=True)
def test_completion_wakes_work_waiting_for_a_generation_slot(runtime, lifecycle):
    messages, _, provider, launch_documents, deliver, control_worker = lifecycle
    _, _, operation = launch_documents(1)
    for _ in range(3):  # Authorization notification, recognition job, completion notification.
        deliver(messages.get_nowait())
    first = messages.get_nowait()
    assert messages.empty()
    provider.entered, provider.release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        active = pool.submit(deliver, first)
        try:
            assert provider.entered.wait(8)
            # A delayed notification from another operation cannot open this document's slot.
            for _ in range(10):
                control_worker.advance_extraction.run(str(uuid4()))
            assert len(provider.counted) == len(provider.generated) == 2
            assert messages.empty()
        finally:
            provider.release.set()
        active.result(timeout=10)
    deliver(messages.get_nowait())
    deliver(messages.get_nowait())
    deliver(messages.get_nowait())
    assert status(runtime, operation)["phase"] == "settled"
    assert len(provider.counted) == len(provider.generated) == 3


def test_unrelated_notifications_leave_budget_waiter_asleep(runtime, lifecycle):
    messages, _, provider, launch_documents, deliver, control_worker = lifecycle
    _, _, unrelated = launch_documents(1)
    while not messages.empty():
        deliver(messages.get_nowait())
    assert status(runtime, unrelated)["phase"] == "settled"
    provider.counted.clear()
    provider.generated.clear()

    _, _, operation = launch_documents(1, ceiling="0.18")
    for _ in range(3):
        deliver(messages.get_nowait())
    first, waiting = messages.get_nowait(), messages.get_nowait()
    provider.entered, provider.release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        active = pool.submit(deliver, first)
        try:
            assert provider.entered.wait(8)
            deliver(waiting)
            assert len(provider.counted) == 3 and len(provider.generated) == 2
            reads = len(runtime[1].calls_for("get"))
            for _ in range(10):
                control_worker.advance_extraction.run(str(unrelated))
            assert messages.empty()
            assert len(runtime[1].calls_for("get")) == reads
        finally:
            provider.release.set()
        active.result(timeout=10)
    deliver(messages.get_nowait())
    assert messages.get_nowait() == waiting
    deliver(waiting)
    deliver(messages.get_nowait())
    assert status(runtime, operation)["phase"] == "settled"
    assert len(provider.counted) == len(provider.generated) == 3


@pytest.mark.parametrize("lifecycle", [{"extraction_max_concurrent_global": 1}], indirect=True)
def test_queued_delivery_occupies_global_slot_until_completion(runtime, lifecycle):
    messages, _, provider, launch_documents, deliver, control_worker = lifecycle
    _, _, operation = launch_documents(2)
    deliver(messages.get_nowait())
    first = messages.get_nowait()
    for _ in range(3):
        control_worker.advance_extraction.run(str(operation))
    assert messages.empty()
    deliver(first)
    for _ in range(11):
        deliver(messages.get_nowait())
    assert messages.empty()
    assert status(runtime, operation)["phase"] == "settled"
    assert len(provider.counted) == len(provider.generated) == 6


def test_periodic_recovery_handles_a_lost_launch_and_completion(runtime, lifecycle):
    messages, broker, provider, launch_documents, deliver, control_worker = lifecycle
    publish = broker.send_task.side_effect
    broker.send_task.side_effect = ConnectionError("broker offline")
    _, _, operation = launch_documents(1)
    assert messages.empty()
    broker.send_task.side_effect = publish
    control_worker.reconcile(control_worker.celery_app)
    recognition = messages.get_nowait()

    broker.send_task.side_effect = ConnectionError("broker offline")
    deliver(recognition)
    assert messages.empty()
    assert status(runtime, operation)["items"][0]["phase"] == "routing"
    with runtime[0].begin() as session:
        session.get(ExtractionOperation, operation).next_check_at = datetime.now(UTC)
    broker.send_task.side_effect = publish
    control_worker.reconcile(control_worker.celery_app)
    while not messages.empty():
        deliver(messages.get_nowait())
    assert status(runtime, operation)["phase"] == "settled"
    assert len(provider.generated) == len(provider.counted) == 3


def test_recognizes_routes_extracts_and_persists(runtime):
    op = start(runtime, count=2)
    provider = Provider()
    recognition = jobs(runtime, op)
    assert len(recognition) == 2
    assert {item.stage for item in recognition} == {"EQUIPMENT_RECOGNITION"}
    worker(runtime, recognition[0], provider)
    worker(runtime, recognition[0], provider)
    assert len(provider.generated) == 1
    assert not jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    control(runtime, op)
    attrs = jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    assert len(attrs) == 1 and {i.run_id for i in attrs} == {recognition[0].run_id}
    assert status(runtime, op)["phase"] == "active"
    worker(runtime, recognition[1], provider)
    control(runtime, op)
    attrs = jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    assert len(attrs) == 2
    for job in attrs:
        worker(runtime, job, provider)
    control(runtime, op)
    result = status(runtime, op)
    assert result["phase"] == "settled"
    assert {doc["phase"] for doc in result["items"]} == {"completed"}
    assert all(doc["eligible_units"] == 2 and doc["settled"] == 2 for doc in result["items"])
    assert Decimal(result["settled_usd"]) == Decimal("0.000331") * 4
    assert Decimal(result["reserved_usd"]) == 0
    assert len(provider.counted) == len(provider.generated) == 4
    assert [
        item["text"].splitlines()[0]
        for item in json.loads(provider.generated[0])["input"][0]["content"][1::2]
    ] == ["Original PDF page 1 of 3.", "Original PDF page 3 of 3."]
    with runtime[0]() as session:
        assert len(read_claims(session, recognition[0].run_id)) == 2
        assert session.get(ResponseAudit, recognition[0].id).document_page_id is None


def test_mixed_stages_bind_requests_and_settle_at_original_rates(runtime, tmp_path):
    from powerforge_ai.models.registry import REGISTRY_PATH
    from powerforge_extraction.persistence.models import ExtractionAICall

    registry = tmp_path / "models.toml"
    registry.write_text(REGISTRY_PATH.read_text())
    settings = runtime[3].model_copy(
        update={
            "extraction_model_registry": str(registry),
            "extraction_stage2_model": "gpt-6-luna",
            "extraction_stage2_reasoning_effort": "high",
            "extraction_stage2_max_output_tokens": 20000,
            "extraction_stage2_timeout_seconds": 130,
        }
    )
    configured = (*runtime[:3], settings)
    op = start(configured, ceiling="0.1646")
    (recognition,) = jobs(configured, op)
    provider = Provider()
    seen = []

    def dispatch(job):
        def transport(config):
            seen.append(config)
            return provider

        execute.execute_unit(
            job.id, *configured[:2], configured[3], transport, lambda *_: configured[2]
        )

    # The deployment registry is intentionally unavailable by the time the work is delivered.
    registry.unlink()
    configured = (*configured[:3], settings.model_copy(update={"extraction_timeout_seconds": 110}))
    dispatch(recognition)
    control(configured, op)
    (attributes,) = jobs(configured, op, ATTRIBUTES)
    dispatch(attributes)
    control(configured, op)
    assert [job.model for job in seen] == ["gpt-6.1-terra", "gpt-6-luna"]
    assert [job.timeout_seconds for job in seen] == [100, 130]
    assert [json.loads(wire)["max_output_tokens"] for wire in provider.generated] == [32768, 20000]
    assert [json.loads(wire)["reasoning"]["effort"] for wire in provider.generated] == [
        "low",
        "high",
    ]
    assert [json.loads(wire)["model"] for wire in provider.counted] == [job.model for job in seen]
    assert Decimal(status(configured, op)["settled_usd"]) == Decimal("0.0003642")
    with configured[0]() as session:
        operation = session.get(ExtractionOperation, op)
        assert operation.policy["stages"][ATTRIBUTES]["fingerprint"] == seen[1].fingerprint
        for job, config in zip((recognition, attributes), seen, strict=True):
            provenance = {
                "provider": "fake",
                "model": config.model,
                "reasoning_effort": config.reasoning_effort,
                "fingerprint": config.fingerprint,
            }
            attempt_profile = session.scalar(
                text("SELECT profile FROM extraction_attempt_profiles WHERE work_unit_id=:id"),
                {"id": job.id},
            )
            assert attempt_profile == provenance
            assert execute._ledger(session, job.id)["reserved_usd"] == config.reserve(500)
            assert session.get(ResponseAudit, job.id).execution_profile == provenance
            call = session.scalar(
                select(ExtractionAICall).where(ExtractionAICall.work_unit_id == job.id)
            )
            assert (call.provider, call.model, call.pricing_basis) == (
                "fake",
                config.model,
                config.definition.pricing_basis,
            )


def test_worker_can_count_and_generate_at_maximum_stage_timeout(runtime, monkeypatch):
    from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded

    from extraction_worker import extraction_tasks, fake_document_extraction
    from powerforge_ai.transport import providers as transport

    factory, storage, audit, settings = runtime
    settings = settings.model_copy(update={"extraction_stage1_timeout_seconds": 300})
    configured = (*runtime[:3], settings)
    operation = start(configured)
    (recognition,) = jobs(configured, operation)
    task = extraction_tasks.execute_work_unit
    elapsed = 0
    clock = execute.now
    ticks = execute.monotonic
    monkeypatch.setattr(execute, "now", lambda session: clock(session) + timedelta(seconds=elapsed))
    monkeypatch.setattr(execute, "monotonic", lambda: ticks() + elapsed)
    monkeypatch.setattr(transport, "monotonic", lambda: ticks() + elapsed)

    def advance(seconds):
        nonlocal elapsed
        elapsed += seconds
        if elapsed >= task.time_limit:
            raise TimeLimitExceeded
        if elapsed >= task.soft_time_limit:
            raise SoftTimeLimitExceeded

    class SlowProvider(Provider):
        def count(self, wire):
            advance(299)
            return super().count(wire)

        def generate(self, wire, *, deadline):
            advance(299)
            return super().generate(wire, deadline=deadline)

    provider = SlowProvider(rows=[])
    save_response = execute._save_response

    def slow_receipt(*args):
        advance(10)
        save_response(*args)

    def make_provider(config):
        assert config.timeout_seconds == 300
        return provider

    monkeypatch.setattr(execute, "_save_response", slow_receipt)
    monkeypatch.setattr(fake_document_extraction, "FakeDocumentExtraction", make_provider)
    monkeypatch.setattr(extraction_tasks, "get_settings", lambda: settings)
    monkeypatch.setattr(extraction_tasks, "_engine", lambda: factory.kw["bind"])
    monkeypatch.setattr(extraction_tasks, "build_s3_storage", lambda _: storage)
    monkeypatch.setattr(extraction_tasks, "response_audit_writer", lambda *_: audit)
    monkeypatch.setattr(extraction_tasks.CeleryExtractionEnqueue, "notify_operation", Mock())

    task.run(str(recognition.id))
    task.run(str(recognition.id))
    assert elapsed == 608
    assert len(provider.counted) == len(provider.generated) == 1
    with factory() as session:
        attempt = session.get(ExtractionWorkUnit, recognition.id)
        assert attempt.status == "COMPLETED"
        assert session.get(ResponseAudit, recognition.id) is not None
        assert execute._ledger(session, recognition.id)["settled_usd"] == Decimal("0.000331")


def test_authorized_requests_survive_a_changed_bundled_registry_and_cold_worker(
    runtime, monkeypatch, tmp_path
):
    from powerforge_ai.models import registry as model_registry
    from powerforge_extraction.configuration import stage_models as models

    operation = start(runtime, count=2, ceiling="0.70")
    first, second = jobs(runtime, operation, RECOGNITION)
    provider = Provider()
    worker(runtime, first, provider)
    control(runtime, operation)
    (first_batch,) = jobs(runtime, operation, ATTRIBUTES)
    factory, storage, audit, settings = runtime

    def rebuild(job):
        with factory() as session:
            request = execute._request(session, storage, execute._binding(session, job.id))
            return request.request if isinstance(request, execute.BatchRequest) else request

    sealed = {job.id: rebuild(job) for job in (second, first_batch)}
    previous_registry = model_registry.REGISTRY_PATH.read_text()
    registry = tmp_path / "models.toml"
    registry.write_text(
        previous_registry.replace('input_per_million = "1"', 'input_per_million = "1.6"').replace(
            '"no_truncation"]', '"no_truncation", "new_feature"]'
        )
    )
    with monkeypatch.context() as patch:
        patch.setattr(model_registry, "REGISTRY_PATH", registry)
        models._default.cache_clear()
        try:
            changed = settings.model_copy(
                update={
                    "extraction_stage1_model": "gpt-6-luna",
                    "extraction_stage1_reasoning_effort": "high",
                    "extraction_timeout_seconds": 150,
                }
            )
            restarted = (
                sessionmaker(factory.kw["bind"], expire_on_commit=False),
                storage,
                audit,
                changed,
            )
            assert models.effective_stages(changed)[
                ATTRIBUTES
            ].definition.input_per_million == Decimal("1.6")
            for job in (second, first_batch):
                rebuilt = rebuild(job)
                original = sealed[job.id]
                assert rebuilt.identity == original.identity
                assert rebuilt.model_config == original.model_config
                assert rebuilt.wire == original.wire
                assert rebuilt.count_wire == original.count_wire
                worker(restarted, job, provider)
            control(restarted, operation)
            (second_batch,) = [
                job for job in jobs(restarted, operation, ATTRIBUTES) if job.id != first_batch.id
            ]
            worker(restarted, second_batch, provider)
            control(restarted, operation)
            result = status(restarted, operation)
            assert result["phase"] == "settled"
            assert len(provider.counted) == len(provider.generated) == 4
            assert Decimal(result["settled_usd"]) == Decimal("0.001324")
        finally:
            models._default.cache_clear()


def test_preview_cannot_authorize_a_changed_attribute_model(runtime):
    factory, storage, _, settings = runtime
    project, revision, ids = sources(runtime, 1)
    selection = launch.ExtractionSelection(
        documents=[launch.Selection(revision_document_id=ids[0])], ceiling_usd=Decimal("1")
    )
    with factory.begin() as session:
        review = launch.preview_operation(session, settings, storage, project, revision, selection)
    assert review["stages"][RECOGNITION]["model"] == "gpt-6.1-terra"
    assert review["stages"][ATTRIBUTES]["model"] == "gpt-6.1-terra"
    changed = settings.model_copy(update={"extraction_stage2_model": "gpt-6-luna"})
    with factory.begin() as session, pytest.raises(ExtractionConflict, match="changed"):
        launch.launch(
            session, changed, storage, project, revision, uuid4(), review["review_hash"], selection
        )


@pytest.mark.parametrize(
    ("filename", "source_page", "row", "assertion", "expected"),
    [
        (
            "101946_Eaton_Extracted.pdf",
            1,
            _row(tag="2N0M1", pages=(1,), uncertainties=["Nameplate ID field is blank."]),
            _assertion("nominal_voltage", 208, "V"),
            "0.208",
        ),
        (
            "generator_drawings_teksan_2.pdf",
            25,
            _row(
                equipment_type="LV_BREAKER",
                position="Mainline",
                pages=(1, 3),
                uncertainties=["The installed breaker model is unresolved."],
            ),
            _assertion("pole_count", 4, None),
            4,
        ),
    ],
    ids=["eaton-drawing-designation", "teksan-four-pole-mainline"],
)
def test_recognition_corrections_survive_autonomous_extraction(
    runtime, filename, source_page, row, assertion, expected
):
    directory = os.environ.get("POWERFORGE_I6A_SOURCE_DIR")
    original = Path(directory) / filename if directory else None
    if original:
        row = row | {"sources": [row["sources"][0] | {"page": source_page}]}
        assertion = assertion | {"evidence": [assertion["evidence"][0] | {"page": source_page}]}
    op = start(runtime, pages=None if original else (1, 3), original=original)
    provider = Provider(rows=[row], assertions=[assertion])
    (recognition,) = jobs(runtime, op)
    worker(runtime, recognition, provider)
    control(runtime, op)
    (extraction,) = jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    assert extraction.page_numbers == [entry["page"] for entry in row["sources"]]
    worker(runtime, extraction, provider)
    control(runtime, op)
    with runtime[0]() as session:
        (claim,) = read_claims(session, recognition.run_id)
        (decision,) = read_plan(session, recognition.run_id)["manifest"]["decisions"]
    assert decision["disposition"] == "routed"
    assert decision["occurrence"]["tag"] == row["tag"]
    assert decision["occurrence"]["uncertainties"] == row["uncertainties"]
    assert claim["canonical_value"] == expected
    assert claim["members"][0]["occurrence_id"] == decision["occurrence"]["occurrence_id"]
    assert claim["citations"][0]["page_number"] == (source_page if original else 1)
    assert status(runtime, op)["phase"] == "settled"


def test_parallel_generations_obey_document_and_global_caps(runtime):
    op = start(runtime, count=3)
    provider = Provider(
        rows=[_row(position=f"Circuit {n}", kind="group", quantity=2) for n in range(3)]
    )
    for job in jobs(runtime, op):
        worker(runtime, job, provider)
    control(runtime, op)
    units = jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    release = threading.Event()
    active = [Provider() for _ in range(4)]
    for item in active:
        item.entered, item.release = threading.Event(), release
    # Two workers for each document, plus a denied fifth worker for each run.
    selected = [units[0], units[1], units[3], units[4]]
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [
            pool.submit(worker, runtime, unit, provider)
            for unit, provider in zip(selected, active, strict=True)
        ]
        try:
            assert all(item.entered.wait(8) for item in active)
            blocked = Provider()
            worker(runtime, units[2], blocked)
            worker(runtime, units[6], blocked)
            assert (
                len(blocked.counted) == 2
            )  # Both inputs can be counted without reserving generation.
            assert not blocked.generated
            assert Decimal(status(runtime, op)["reserved_usd"]) == Decimal("0.16434") * 4
        finally:
            release.set()
        for future in futures:
            future.result(timeout=10)
    for index in (2, 5, 6, 7, 8):
        worker(runtime, units[index], blocked)
    control(runtime, op)
    assert status(runtime, op)["phase"] == "settled"


def test_budget_waits_for_settlement_then_preserves_partial_results(runtime):
    op = start(runtime, ceiling="0.16468")
    provider = Provider(rows=[_row(), _row(kind="group", quantity=2)])
    worker(runtime, jobs(runtime, op)[0], provider)
    control(runtime, op)
    first, second = jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    inflight = Provider()
    inflight.entered, inflight.release = threading.Event(), threading.Event()
    waiting = Provider()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker, runtime, first, inflight)
        try:
            assert inflight.entered.wait(8)
            worker(runtime, second, waiting)
            assert len(waiting.counted) == 1 and not waiting.generated
        finally:
            inflight.release.set()
        future.result(timeout=10)
    worker(runtime, second, waiting)
    control(runtime, op)
    result = status(runtime, op)
    assert result["items"][0]["phase"] == "partially_completed"
    assert result["items"][0]["errors"] == ["BUDGET_EXHAUSTED"]
    assert Decimal(result["settled_usd"]) == Decimal("0.000662")
    assert len(waiting.counted) == 1 and not waiting.generated
    with runtime[0]() as session:
        run = session.get(ExtractionRun, first.run_id)
        summary = document_run_summaries(session, {run.id: run.status})[run.id]
    assert summary.outcome == "PARTIALLY_COMPLETED"
    assert summary.held_requests == summary.completed_requests == 1
    assert summary.failed_requests == 0


def test_run_summary_keeps_assertion_warnings_and_failed_recognition_distinct(runtime):
    admitted = _assertion("nominal_voltage", 208, "V")
    provider = Provider(
        rows=[_row(tag="H2"), _row(scope="unresolved", kind="context")],
        assertions=[admitted, admitted | {"value": "208Y/120"}],
    )
    op = start(runtime)
    (recognition,) = jobs(runtime, op)
    worker(runtime, recognition, provider)
    control(runtime, op)
    worker(runtime, jobs(runtime, op, "ATTRIBUTE_EXTRACTION")[0], provider)
    control(runtime, op)
    with runtime[0]() as session:
        run = session.get(ExtractionRun, recognition.run_id)
        operation = session.get(ExtractionOperation, op)
        summary = document_run_summaries(session, {run.id: run.status})[run.id]
        detail = ExtractionReadService(
            session,
            operation.project_id,
            operation.revision_id,
            run.initiated_from_revision_document_id,
        ).detail(run.id)
    assert summary.outcome == "COMPLETED_WITH_WARNINGS"
    assert summary.completed_requests == summary.rejected_assertions == 1
    assert summary.partial_admission
    assert summary.review_equipment == 1 and summary.operational_holds == 0
    assert detail.run.attribute_count == 1 and detail.run.document_summary == summary
    (rejection,) = detail.assertion_rejections
    assert (rejection.equipment, rejection.attribute, rejection.rejected_value) == (
        "H2",
        "nominal_voltage",
        "208Y/120",
    )
    assert (rejection.rejected_unit, rejection.reason) == ("V", "registry_proposal_value")

    op = start(runtime)
    (recognition,) = jobs(runtime, op)
    provider.failure = True
    worker(runtime, recognition, provider)
    control(runtime, op)
    with runtime[0]() as session:
        run = session.get(ExtractionRun, recognition.run_id)
        summary = document_run_summaries(session, {run.id: run.status})[run.id]
    assert summary.outcome == "FAILED"
    assert not summary.extraction_requests


def test_unknown_outcome_keeps_exposure_and_duplicate_delivery_is_inert(runtime):
    op = start(runtime)
    job = jobs(runtime, op)[0]
    provider = Provider()
    provider.failure = True
    worker(runtime, job, provider)
    worker(runtime, job, provider)
    control(runtime, op)
    assert len(provider.generated) == len(provider.counted) == 1
    result = status(runtime, op)
    assert result["phase"] == "awaiting_reconciliation"
    assert Decimal(result["reserved_usd"]) == Decimal("0.16434")
    with runtime[0].begin() as session:
        recovery.reconcile_charge(
            session, op, job.id, verified_cost=Decimal("0.001"), reference="Test billing receipt"
        )
    control(runtime, op)
    assert status(runtime, op)["phase"] == "settled"
    assert Decimal(status(runtime, op)["settled_usd"]) == Decimal("0.001")


@pytest.mark.parametrize("recover_before_resuming", [False, True])
def test_expired_reservation_cannot_dispatch_after_budget_is_released(
    runtime, recover_before_resuming
):
    factory, storage, audit, settings = runtime
    ceiling = baseline_stage(ATTRIBUTES).reserve(500)
    op = start(runtime, count=2, ceiling=str(ceiling))
    stale, replacement = jobs(runtime, op)
    reserved, resume = threading.Event(), threading.Event()

    class PauseAfterReserve:
        commits = 0

        def __call__(self):
            return factory()

        @contextmanager
        def begin(self):
            with factory.begin() as session:
                yield session
            self.commits += 1
            if self.commits == 3:
                reserved.set()
                assert resume.wait(12)

    class FullReservationProvider(Provider):
        def generate(self, wire, *, deadline):
            result = json.loads(super().generate(wire, deadline=deadline))
            result["usage"] = {"input_tokens": 500, "output_tokens": 32768}
            return json.dumps(result).encode()

    paused, other = FullReservationProvider(rows=[]), FullReservationProvider(rows=[])
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            execute.execute_unit,
            stale.id,
            PauseAfterReserve(),
            storage,
            settings,
            lambda _: paused,
            lambda *_: audit,
        )
        try:
            assert reserved.wait(8)
            assert not paused.generated
            with factory.begin() as session:
                work = session.get(ExtractionWorkUnit, stale.id)
                work.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
            if recover_before_resuming:
                control(runtime, op)
                assert Decimal(status(runtime, op)["reserved_usd"]) == 0
                worker(runtime, replacement, other)
                assert len(other.generated) == 1
        finally:
            resume.set()
        future.result(timeout=10)
    assert not paused.generated
    with factory() as session:
        attempt = session.get(ExtractionWorkUnit, stale.id)
        assert attempt.error_code == execute.UNSENT_EXPIRED
        assert execute._ledger(session, stale.id)["settled_usd"] == 0
    if not recover_before_resuming:
        worker(runtime, replacement, other)
    assert len(other.generated) == 1
    assert Decimal(status(runtime, op)["settled_usd"]) == ceiling


def test_active_transport_keeps_its_slot_and_reservation_after_lease_expiry(runtime):
    factory, storage, audit, settings = runtime
    settings = settings.model_copy(update={"extraction_max_concurrent_global": 1})
    runtime = factory, storage, audit, settings
    op = start(runtime, count=2)
    inflight, other = jobs(runtime, op)
    provider = Provider(rows=[])
    provider.entered, provider.release = threading.Event(), threading.Event()
    waiting = Provider(rows=[])
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker, runtime, inflight, provider)
        try:
            assert provider.entered.wait(8)
            with factory.begin() as session:
                work = session.get(ExtractionWorkUnit, inflight.id)
                work.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
            control(runtime, op)
            with factory.begin() as session, pytest.raises(ValueError):
                recovery.reconcile_charge(
                    session, op, inflight.id, verified_cost=Decimal(0), reference="Offline receipt"
                )
            worker(runtime, other, waiting)
            assert not waiting.generated
            assert Decimal(status(runtime, op)["reserved_usd"]) == baseline_stage(
                ATTRIBUTES
            ).reserve(500)
        finally:
            provider.release.set()
        future.result(timeout=10)
    worker(runtime, other, waiting)
    control(runtime, op)
    assert len(waiting.counted) == len(waiting.generated) == 1
    assert status(runtime, op)["phase"] == "settled"


def test_stage_two_rebuild_uses_only_bound_pages(runtime):
    factory, storage, _, _ = runtime
    op = start(runtime)
    provider = Provider(rows=[_row(pages=(1,)), _row(position="second", pages=(3,))])
    (recognition,) = jobs(runtime, op)
    worker(runtime, recognition, provider)
    with factory() as session:
        source = cache.load_source(session, storage, recognition.run_id)
    unbound = next(page for page in source.pages if page.number == 3)
    key = cache._cache_key(source.identity, unbound.image_sha256, "webp")
    storage.delete(key)
    control(runtime, op)
    with factory() as session:
        manifest = read_plan(session, recognition.run_id)["manifest"]
    assert [row["disposition"] for row in manifest["decisions"]] == ["routed", "held"]
    (extraction,) = jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    assert extraction.page_numbers == [1]
    storage.calls.clear()
    worker(runtime, extraction, provider)
    assert key not in storage.calls_for("get")
    assert len(provider.counted) == len(provider.generated) == 2
    with factory() as session:
        assert len(read_claims(session, recognition.run_id)) == 1


def test_stage_two_refuses_to_dispatch_when_a_bound_page_is_lost(runtime):
    factory, storage, _, _ = runtime
    op = start(runtime)
    provider = Provider(rows=[_row()])
    (recognition,) = jobs(runtime, op)
    worker(runtime, recognition, provider)
    control(runtime, op)
    (extraction,) = jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    assert extraction.page_numbers == [1, 3]
    with factory() as session:
        source = cache.load_source(session, storage, recognition.run_id)
    page = next(page for page in source.pages if page.number == 3)
    storage.delete(cache._cache_key(source.identity, page.image_sha256, "webp"))
    worker(runtime, extraction, provider)
    (result,) = jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    assert result.error_code == "SOURCE_UNAVAILABLE"
    assert len(provider.counted) == len(provider.generated) == 1
    control(runtime, op)
    with factory() as session:
        run = session.get(ExtractionRun, recognition.run_id)
        summary = document_run_summaries(session, {run.id: run.status})[run.id]
    assert summary.outcome == "BLOCKED"
    assert summary.held_requests == 1


def test_receipt_recovers_after_interrupted_publication(runtime, monkeypatch):
    op = start(runtime)
    job = jobs(runtime, op)[0]
    provider = Provider()
    with monkeypatch.context() as patch:

        def interrupted(*args):
            raise RuntimeError("Simulated process interruption")

        patch.setattr(execute, "_settle", interrupted)
        with pytest.raises(RuntimeError, match="interruption"):
            worker(runtime, job, provider)
    assert jobs(runtime, op)[0].status == "RUNNING"
    assert status(runtime, op)["items"][0]["inventory_count"] is None
    worker(runtime, job, provider)
    control(runtime, op)
    assert len(provider.generated) == 1
    assert len(jobs(runtime, op, "ATTRIBUTE_EXTRACTION")) == 1


@pytest.mark.parametrize("recover_receipt", [False, True])
def test_settlement_survives_a_backward_clock_step(runtime, monkeypatch, recover_receipt):
    op = start(runtime)
    (job,) = jobs(runtime, op)
    provider = Provider(rows=[])
    settle = execute._settle

    def settle_with_clock_step(session, settings, unit_id, *args):
        work = session.get(ExtractionWorkUnit, unit_id)
        shifted_time = work.started_at - timedelta(milliseconds=6)
        with monkeypatch.context() as patch:
            patch.setattr(execute, "now", lambda _: shifted_time)
            return settle(session, settings, unit_id, *args)

    if recover_receipt:
        with monkeypatch.context() as patch:
            patch.setattr(execute, "_settle", Mock(side_effect=RuntimeError("interrupted")))
            with pytest.raises(RuntimeError, match="interrupted"):
                worker(runtime, job, provider)
        monkeypatch.setattr(recovery, "_settle", settle_with_clock_step)
        control(runtime, op)
    else:
        monkeypatch.setattr(execute, "_settle", settle_with_clock_step)
        worker(runtime, job, provider)
        control(runtime, op)

    with runtime[0]() as session:
        work = session.get(ExtractionWorkUnit, job.id)
        call = session.scalars(select(ExtractionAICall).filter_by(work_unit_id=job.id)).one()
        assert work.status == "COMPLETED"
        assert work.finished_at == call.finished_at == call.started_at
        assert call.duration_ms == 0
        assert execute._ledger(session, job.id)["settled_usd"] == call.estimated_cost_usd > 0
    worker(runtime, job, provider)
    assert status(runtime, op)["phase"] == "settled"
    assert len(provider.generated) == len(provider.counted) == 1


def test_capacity_empty_and_revoked_documents_do_not_dispatch_stage_two(runtime):
    for rows, exact, expected, error in [
        ([], 500, "empty", None),
        ([], 200_001, "blocked", "INPUT_CAPACITY"),
        ([_row(scope="auxiliary")], 500, "empty", None),
        ([_row(scope="unresolved")], 500, "blocked", None),
    ]:
        op = start(runtime, pages=None)
        provider = Provider(rows=rows, exact=exact)
        worker(runtime, jobs(runtime, op)[0], provider)
        control(runtime, op)
        result = status(runtime, op)
        assert result["items"][0]["phase"] == expected
        assert result["items"][0]["errors"] == ([error] if error else [])
        assert len(provider.generated) == (0 if error else 1)
        assert not jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
        with runtime[0]() as session:
            run = session.get(ExtractionRun, jobs(runtime, op)[0].run_id)
            summary = document_run_summaries(session, {run.id: run.status})[run.id]
        assert summary.outcome == ("BLOCKED" if error else "COMPLETED")
        assert summary.review_equipment == int(bool(rows and rows[0]["scope"] == "unresolved"))
        assert summary.excluded_equipment == int(bool(rows and rows[0]["scope"] == "auxiliary"))
    op = start(runtime)
    result = status(runtime, op)
    with runtime[0].begin() as session:
        item = result["items"][0]
        source = session.get(RevisionDocument, UUID(str(item["revision_document_id"])))
        source.status, source.removed_at = "REMOVED", datetime.now(UTC)
    provider = Provider()
    worker(runtime, jobs(runtime, op)[0], provider)
    control(runtime, op)
    assert not provider.counted
    assert status(runtime, op)["items"] == []
    assert jobs(runtime, op)[0].status == "CANCELLED"


def test_preflight_holds_an_oversized_document_without_blocking_other_documents(runtime):
    factory, storage, audit, settings = runtime
    settings = settings.model_copy(update={"extraction_max_images": 1})
    runtime = factory, storage, audit, settings
    project, revision, ids = sources(runtime, 2)
    selection = launch.ExtractionSelection(
        documents=[
            launch.Selection(revision_document_id=ids[0]),
            launch.Selection(revision_document_id=ids[1], pages=(1,)),
        ],
        ceiling_usd=Decimal("1"),
    )
    with factory.begin() as session:
        review = launch.preview_operation(session, settings, storage, project, revision, selection)
        assert [row["hold_reason"] for row in review["documents"] if "hold_reason" in row] == [
            "image_count_capacity"
        ]
    with factory.begin() as session:
        op = launch.launch(
            session, settings, storage, project, revision, uuid4(), review["review_hash"], selection
        ).id
    (job,) = jobs(runtime, op)
    assert job.page_numbers == [1]
    provider = Provider(rows=[])
    worker(runtime, job, provider)
    control(runtime, op)
    assert len(provider.counted) == len(provider.generated) == 1
    result = status(runtime, op)
    items = {row["revision_document_id"]: row for row in result["items"]}
    assert items[ids[0]]["phase"] == "blocked"
    assert items[ids[0]]["selected_pages"] == [1, 2, 3]
    assert items[ids[1]]["phase"] == "empty"
    assert result["phase"] == "settled"


def test_expired_lease_retains_response_and_settles_without_late_publication(runtime, monkeypatch):
    op = start(runtime)
    job = jobs(runtime, op)[0]
    provider = Provider()
    with monkeypatch.context() as patch:

        def interrupted(*args):
            raise RuntimeError("Simulated process interruption")

        patch.setattr(execute, "_settle", interrupted)
        with pytest.raises(RuntimeError, match="interruption"):
            worker(runtime, job, provider)
    with runtime[0].begin() as session:
        work = session.get(ExtractionWorkUnit, job.id)
        work.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    control(runtime, op)
    result = status(runtime, op)
    assert result["phase"] == "settled"
    assert result["items"][0]["inventory_count"] is None
    assert result["items"][0]["errors"] == ["RETAINED_RESPONSE_NOT_PUBLISHED"]
    assert Decimal(result["settled_usd"]) == Decimal("0.000331")
    assert not jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    assert len(runtime[2].calls_for("put")) == 1
    assert len(provider.generated) == 1


def test_cancel_preserves_completed_units_and_accounts_in_flight_response(runtime):
    op = start(runtime)
    provider = Provider(
        rows=[_row(position=f"Circuit {n}", kind="group", quantity=2) for n in range(3)]
    )
    worker(runtime, jobs(runtime, op)[0], provider)
    control(runtime, op)
    prior, inflight, unused = jobs(runtime, op, "ATTRIBUTE_EXTRACTION")
    worker(runtime, prior, provider)
    blocked = Provider()
    blocked.entered, blocked.release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker, runtime, inflight, blocked)
        try:
            assert blocked.entered.wait(8)
            with runtime[0].begin() as session:
                operation = session.get(ExtractionOperation, op)
                operation.cancel_requested_at = datetime.now(UTC)
            worker(runtime, unused, provider)
        finally:
            blocked.release.set()
        future.result(timeout=10)
    control(runtime, op)
    result = status(runtime, op)
    assert result["items"][0]["phase"] == "cancelled"
    assert Decimal(result["settled_usd"]) == Decimal("0.000331") * 3
    assert len(provider.generated) == 2
    with runtime[0]() as session:
        assert len(read_claims(session, prior.run_id)) == 1
        assert session.get(ResponseAudit, inflight.id) is None
        run = session.get(ExtractionRun, prior.run_id)
        assert document_run_summaries(session, {run.id: run.status})[run.id].outcome == "CANCELLED"


def test_preview_launch_status_and_results_use_the_backend_routes(runtime, monkeypatch):
    from fastapi.testclient import TestClient

    from powerforge_api.db import get_session
    from powerforge_api.main import app
    from powerforge_document_processing.storage.factory import get_object_storage
    from powerforge_shared.config import get_settings

    factory, storage, _, settings = runtime
    project, revision, ids = sources(runtime, 1)

    def sessions():
        with factory() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, sessions)
    monkeypatch.setitem(app.dependency_overrides, get_object_storage, lambda: storage)
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)
    client = TestClient(app)
    path = f"/api/projects/{project}/revisions/{revision}/extraction/operations"
    doc = str(ids[0])
    options = client.post(f"{path}/sources", json={"revision_document_ids": [doc]})
    assert options.status_code == 200
    assert options.json()["items"][0]["available_pages"] == [1, 2, 3]
    selection = {
        "documents": [{"revision_document_id": doc, "pages": [1, 3]}],
        "ceiling_usd": "0.65",
    }
    preview = client.post(f"{path}/preview", json=selection)
    assert preview.status_code == 200, preview.text
    launch_body = {
        "selection": selection,
        "review_hash": preview.json()["review_hash"],
        "request_key": str(uuid4()),
        "external_processing_consent": True,
    }
    denied = client.post(path, json=launch_body | {"external_processing_consent": False})
    assert denied.status_code == 422
    launched = client.post(path, json=launch_body)
    assert launched.status_code == 202, launched.text
    op = UUID(launched.json()["id"])
    assert client.post(path, json=launch_body).json()["id"] == str(op)
    initial = client.get(f"{path}/{op}")
    assert initial.json()["items"][0]["phase"] == "recognizing"
    register_path = f"/api/projects/{project}/revisions/{revision}/extraction/status"
    register_params = {"revision_document_ids": doc}
    registered = client.get(register_path, params=register_params)
    assert registered.status_code == 200, registered.text
    assert (
        registered.json()["items"][0]["extraction"]["active_runs"][0]["document_phase"]
        == "recognizing"
    )
    provider = Provider(
        rows=[
            _row(),
            _row(scope="unresolved", position="Spare position"),
            _row(scope="reference", position="Reference position"),
        ]
    )
    worker(runtime, jobs(runtime, op)[0], provider)
    control(runtime, op)
    worker(runtime, jobs(runtime, op, "ATTRIBUTE_EXTRACTION")[0], provider)
    control(runtime, op)
    result = client.get(f"{path}/{op}/items/{doc}/results")
    assert result.status_code == 200, result.text
    assert result.json()["claims"][0]["proposal"]["value"] == 208
    assert len(result.json()["admissions"]) == 2

    run_id = jobs(runtime, op)[0].run_id
    run_path = (
        f"/api/projects/{project}/revisions/{revision}/documents/{doc}/extraction/runs/{run_id}"
    )
    register = client.get(
        f"/api/projects/{project}/revisions/{revision}/extraction/status",
        params={"revision_document_ids": doc},
    )
    assert register.status_code == 200, register.text
    entry = register.json()["items"][0]
    assert entry["ineligible_reason"] is None  # No legacy analysis artifact is required.
    assert entry["extraction"]["effective_result"]["equipment_count"] == 3
    assert entry["extraction"]["effective_result"]["attribute_count"] == 1
    presentation = entry["extraction"]["effective_result"]["document_summary"]
    assert presentation["outcome"] == "COMPLETED"
    assert presentation["review_equipment"] == presentation["excluded_equipment"] == 1
    assert presentation["completed_requests"] == presentation["eligible_equipment"] == 1
    history = client.get(run_path.rsplit("/", 1)[0])
    assert history.status_code == 200, history.text
    assert history.json()["items"][0]["equipment_count"] == 3
    assert history.json()["items"][0]["document_summary"] == presentation
    run_detail = client.get(run_path)
    assert run_detail.status_code == 200, run_detail.text
    assert run_detail.json()["run"]["attribute_count"] == 1
    assert run_detail.json()["run"]["document_summary"] == presentation
    assert Decimal(run_detail.json()["settled_document_cost_usd"]) == Decimal("0.000662")
    assert not run_detail.json()["document_cost_pending"]
    assert not run_detail.json()["can_retry"]
    picture = client.get(f"{run_path}/document-sources/3/image")
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/webp"
    assert client.get(f"{run_path}/document-sources/2/image").status_code == 404
    document = client.get(f"{run_path}/document-results")
    assert document.status_code == 200, document.text
    assert document.json()["can_review"]
    assertion = document.json()["claims"][0]
    owner = assertion["members"][0]["occurrence_id"]
    reviews = f"{run_path}/claims/{assertion['work_unit_id']}/{assertion['ordinal']}/reviews"
    review = {
        "occurrence_id": owner,
        "expected_review_id": None,
        "disposition": "supported",
        "rationale": "Verified the voltage in the applicable schedule",
        "evidence": [{"page": 3, "anchor": "Voltage schedule, panel row"}],
    }
    assert client.post(reviews, json=review | {"actor": "untrusted"}).status_code == 422
    with monkeypatch.context() as patch:
        patch.setitem(
            app.dependency_overrides,
            get_settings,
            lambda: settings.model_copy(update={"extraction_use_fake_provider": False}),
        )
        assert client.post(reviews, json=review).status_code == 403
    assert (
        client.post(
            reviews,
            json=review
            | {
                "evidence": [{"page": 2, "anchor": "Voltage schedule"}],
            },
        ).status_code
        == 422
    )
    recorded = client.post(reviews, json=review)
    assert recorded.status_code == 201, recorded.text
    assert client.post(reviews, json=review).status_code == 409
    events = client.get(f"{reviews}/{owner}")
    assert events.status_code == 200, events.text
    (event,) = events.json()["items"]
    assert event["actor"] == "local-test-operator"
    assert event["evidence"][0]["block_sha256"]
    refreshed = client.get(f"{run_path}/document-results").json()["claims"][0]
    assert refreshed["members"][0]["effective_disposition"] == "supported"
    assert refreshed["proposal"] == assertion["proposal"]
    assert result.json()["claims"][0]["members"][0]["disposition"] == "proposed"


@pytest.fixture
def batched(runtime):
    factory, storage, audit, settings = runtime
    return (
        factory,
        storage,
        audit,
        settings,
    )


def test_batch_dispatch_preserves_ownership_and_partial_progress(batched):
    op = start(batched, pages=None)
    provider = Provider(
        rows=[
            _row(pages=(1, 2, 3), tag="MAIN"),
            _row(pages=(1,), tag="BRANCH"),
            _row(pages=(1,), tag="SPARE"),
            _row(pages=(1,), scope="reference", tag="REFERENCE"),
        ]
    )
    (recognition_job,) = jobs(batched, op)
    worker(batched, recognition_job, provider)
    control(batched, op)
    (batch,) = jobs(batched, op, "ATTRIBUTE_EXTRACTION")
    assert batch.unit_key.startswith("ATTRIBUTE_EXTRACTION:batch:")
    assert batch.page_numbers == [1, 2, 3]
    enqueue = Mock()
    with batched[0].begin() as session:
        assert ExtractionCoordinator(session, batched[3]).dispatch(enqueue) == 1
    enqueue.enqueue.assert_called_once_with(batch.id)
    (info,) = status(batched, op)["items"]
    assert info["batched_extraction"] and info["eligible_units"] == 3
    assert info["extraction_settled"] == 0

    calculation = _assertion(
        "nominal_voltage",
        600,
        "V",
        origin="CALCULATED",
        relationship="Sum of applicable winding voltages",
        inputs=[
            {
                "name": "Winding A",
                "value": 600,
                "unit": "V",
                "evidence": [{"page": 3, "anchor": "Main winding data"}],
            },
        ],
    )
    provider.batch_rows = [
        {
            "equipment_id": "E2",
            "assertions": [_assertion("nominal_voltage", 208, "V"), calculation],
        },
        {
            "equipment_id": "E1",
            "assertions": [
                calculation,
                _assertion(
                    "nominal_voltage", 480, "V", conditions="Alternate operating configuration"
                ),
            ],
        },
    ]
    worker(batched, batch, provider)
    worker(batched, batch, provider)
    control(batched, op)
    (info,) = status(batched, op)["items"]
    assert info["phase"] == "partially_completed"
    assert [
        info[key] for key in ("extraction_settled", "extraction_completed", "extraction_failed")
    ] == [3, 2, 1]
    assert len(provider.counted) == len(provider.generated) == 2
    with batched[0].begin() as session:
        run = session.get(ExtractionRun, batch.run_id)
        assert run.status == "PARTIALLY_COMPLETED"
        summary = document_run_summaries(session, {run.id: run.status})[run.id]
        assert summary.outcome == "PARTIALLY_COMPLETED"
        assert (
            summary.extraction_requests,
            summary.completed_requests,
            summary.rejected_assertions,
        ) == (1, 1, 1)
        operation = session.get(ExtractionOperation, op)
        detail = ExtractionReadService(
            session,
            operation.project_id,
            operation.revision_id,
            run.initiated_from_revision_document_id,
        ).detail(run.id)
        (rejection,) = detail.assertion_rejections
        assert (rejection.equipment, rejection.attribute, rejection.rejected_value) == (
            "BRANCH",
            "nominal_voltage",
            "600",
        )
        assert rejection.reason == "evidence_outside_request"
        decisions = read_plan(session, run.id)["manifest"]["decisions"]
        tags = {row["occurrence"]["occurrence_id"]: row["occurrence"]["tag"] for row in decisions}
        claims = read_claims(session, run.id)
        assert sorted(
            (tags[row["members"][0]["occurrence_id"]], row["canonical_value"]) for row in claims
        ) == [("BRANCH", "0.208"), ("MAIN", "0.48"), ("MAIN", "0.6")]
        assert all(len(row["members"]) == 1 for row in claims)
        results = read_result_history(session, run.id)[-1]
        assert results["status"] == "partial"
        assert sorted(row["status"] for row in results["equipment_results"]) == [
            "completed",
            "invalid",
            "partial",
        ]
        branch = next(row for row in claims if row["canonical_value"] == "0.208")
        with pytest.raises(DBAPIError), session.begin_nested():
            session.execute(
                insert(CITATIONS).values(
                    work_unit_id=batch.id,
                    run_id=run.id,
                    unit_id=branch["unit_id"],
                    assertion_ordinal=branch["ordinal"],
                    input_ordinal=0,
                    locator_ordinal=2,
                    page_number=3,
                    anchor="Other equipment data",
                )
            )
        assert execute.exposure(session, op) == (Decimal("0.000662"), Decimal(0))


@pytest.mark.parametrize("over_capacity", [False, True])
def test_batch_success_and_free_count_only_fallback(batched, over_capacity):
    op = start(batched)
    provider = Provider()
    worker(batched, jobs(batched, op)[0], provider)
    control(batched, op)
    (batch,) = jobs(batched, op, "ATTRIBUTE_EXTRACTION")
    provider.exact = 60_001 if over_capacity else 500
    worker(batched, batch, provider)
    worker(batched, batch, provider)
    control(batched, op)
    subsequent = [job for job in jobs(batched, op, "ATTRIBUTE_EXTRACTION") if job.id != batch.id]
    if over_capacity:
        assert len(subsequent) == 2
        assert len(provider.generated) == 1 and len(provider.counted) == 2
        provider.exact = 500
        for job in subsequent:
            worker(batched, job, provider)
        control(batched, op)
    else:
        assert not subsequent
    (info,) = status(batched, op)["items"]
    assert info["phase"] == "completed" and info["extraction_completed"] == 2
    assert info["errors"] == []
    assert len(provider.generated) == (3 if over_capacity else 2)
    with batched[0]() as session:
        run = session.get(ExtractionRun, batch.run_id)
        summary = document_run_summaries(session, {run.id: run.status})[run.id]
        assert summary.extraction_requests == (2 if over_capacity else 1)
        assert summary.held_requests == 0
        assert len(read_claims(session, run.id)) == 2
        if over_capacity:
            record = execute._ledger(session, batch.id)
            assert record["reserved_usd"] is None and record["settled_usd"] is None


def test_batch_budget_rejection_never_queues_individual_provider_attempts(batched):
    op = start(batched, ceiling="0.16451")
    provider = Provider()
    worker(batched, jobs(batched, op)[0], provider)
    control(batched, op)
    (batch,) = jobs(batched, op, "ATTRIBUTE_EXTRACTION")
    worker(batched, batch, provider)
    control(batched, op)
    (info,) = status(batched, op)["items"]
    assert info["extraction_settled"] == 2 and info["extraction_completed"] == 0
    assert info["errors"] == ["BUDGET_EXHAUSTED"]
    assert len(provider.generated) == 1
    assert len(jobs(batched, op, "ATTRIBUTE_EXTRACTION")) == 1


@pytest.mark.parametrize("cancel", [False, True])
def test_one_retained_batch_receipt_recovers_or_settles_without_publication(
    batched, monkeypatch, cancel
):
    op = start(batched)
    provider = Provider()
    worker(batched, jobs(batched, op)[0], provider)
    control(batched, op)
    (batch,) = jobs(batched, op, "ATTRIBUTE_EXTRACTION")
    with monkeypatch.context() as patch:

        def interrupted(*args):
            raise RuntimeError("Simulated interruption after audit storage")

        patch.setattr(execute, "_settle", interrupted)
        with pytest.raises(RuntimeError, match="interruption"):
            worker(batched, batch, provider)
    if cancel:
        with batched[0].begin() as session:
            session.get(ExtractionOperation, op).cancel_requested_at = datetime.now(UTC)
    worker(batched, batch, provider)
    control(batched, op)
    control(batched, op)
    (info,) = status(batched, op)["items"]
    assert info["phase"] == ("cancelled" if cancel else "completed")
    assert len(provider.generated) == len(provider.counted) == 2
    with batched[0]() as session:
        assert len(read_claims(session, batch.run_id)) == (0 if cancel else 2)
        assert execute.exposure(session, op) == (Decimal("0.000662"), Decimal(0))


def test_parallel_provider_batches_share_the_document_slot(batched):
    factory, storage, audit, settings = batched
    batched = (
        factory,
        storage,
        audit,
        settings.model_copy(update={"extraction_max_concurrent_per_run": 1}),
    )
    op = start(batched)
    recognition = Provider(rows=[_row(tag=f"CB-{i}") for i in range(6)])
    worker(batched, jobs(batched, op)[0], recognition)
    control(batched, op)
    first, second = jobs(batched, op, "ATTRIBUTE_EXTRACTION")
    blocking, waiting = Provider(), Provider()
    blocking.entered, blocking.release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker, batched, first, blocking)
        try:
            assert blocking.entered.wait(8)
            worker(batched, second, waiting)
            assert len(waiting.counted) == 1 and not waiting.generated
            assert Decimal(status(batched, op)["reserved_usd"]) == baseline_stage(
                ATTRIBUTES
            ).reserve(500)
        finally:
            blocking.release.set()
        future.result(timeout=10)
    worker(batched, second, waiting)
    control(batched, op)
    assert len(waiting.counted) == len(waiting.generated) == 1
    (info,) = status(batched, op)["items"]
    assert info["phase"] == "completed" and info["extraction_completed"] == 6


def test_batch_rebuild_does_not_reload_unrelated_cached_pages(batched):
    factory, storage, _, _ = batched
    op = start(batched)
    provider = Provider(
        rows=[
            _row(pages=(1,), tag="A"),
            _row(pages=(1,), tag="B"),
            _row(pages=(3,), tag="C", kind="group", quantity=3),
        ]
    )
    (recognition,) = jobs(batched, op)
    worker(batched, recognition, provider)
    control(batched, op)
    (batch,) = [j for j in jobs(batched, op, "ATTRIBUTE_EXTRACTION") if j.page_numbers == [1]]
    (group,) = [j for j in jobs(batched, op, "ATTRIBUTE_EXTRACTION") if j.page_numbers == [3]]
    with factory() as session:
        source = cache.load_source(session, storage, recognition.run_id)
    page = next(block for block in source.pages if block.number == 3)
    key = cache._cache_key(source.identity, page.image_sha256, "webp")
    storage.delete(key)
    storage.calls.clear()
    worker(batched, batch, provider)
    assert key not in storage.calls_for("get")
    assert len(provider.counted) == len(provider.generated) == 2
    worker(batched, group, provider)
    control(batched, op)
    (info,) = status(batched, op)["items"]
    assert info["group_quantities"] == [3]
    assert info["extraction_completed"] == 2 and info["extraction_failed"] == 1
    assert len(provider.counted) == len(provider.generated) == 2


@pytest.mark.parametrize(
    ("completed", "transport_failure", "outcome"),
    [
        (0, True, "FAILED"),
        (0, False, "BLOCKED"),
        (1, False, "PARTIALLY_COMPLETED"),
        (2, False, "COMPLETED"),
    ],
)
def test_batch_fallback_coverage_and_audit_history_through_api(
    batched, monkeypatch, completed, transport_failure, outcome
):
    from fastapi.testclient import TestClient

    from powerforge_api.db import get_session
    from powerforge_api.main import app

    factory, _, _, _ = batched
    op = start(batched)
    provider = Provider()
    (recognition,) = jobs(batched, op)
    worker(batched, recognition, provider)
    control(batched, op)
    (batch,) = jobs(batched, op, "ATTRIBUTE_EXTRACTION")
    provider.exact = 60_001
    worker(batched, batch, provider)
    individual = [item for item in jobs(batched, op, "ATTRIBUTE_EXTRACTION") if item.id != batch.id]
    assert len(individual) == 2
    with factory() as session:
        operation = session.get(ExtractionOperation, op)
        project, revision = operation.project_id, operation.revision_id
        doc = session.scalar(
            select(OperationItem.revision_document_id).where(OperationItem.operation_id == op)
        )

    def sessions():
        with factory() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, sessions)
    root = f"/api/projects/{project}/revisions/{revision}"
    run_path = f"{root}/documents/{doc}/extraction/runs/{batch.run_id}"
    with TestClient(app) as client:
        queued = client.get(run_path)
        assert queued.status_code == 200, queued.text
        assert queued.json()["coverage"]["required_units"] == 3
        assert queued.json()["coverage"]["completed_required_units"] == 1
        for index, item in enumerate(individual):
            provider.exact = 500 if index < completed or transport_failure else 60_001
            provider.failure = transport_failure
            worker(batched, item, provider)
        control(batched, op)

        response = client.get(run_path)
        assert response.status_code == 200, response.text
        detail = response.json()
        coverage = detail["coverage"]
        assert coverage["required_units"] == 3
        assert coverage["completed_required_units"] == 1 + completed
        assert set(coverage["effective_work_unit_ids"]) == {
            str(recognition.id),
            *(str(item.id) for item in individual[:completed]),
        }
        assert coverage["complete"] == (completed == 2)
        assert detail["run"]["status"] == ("COMPLETED" if completed == 2 else "PARTIALLY_COMPLETED")
        attempts = {row["id"]: row for row in detail["attempts"]}
        assert len(attempts) == 4 and not attempts[str(batch.id)]["effective"]
        assert attempts[str(batch.id)]["error_code"] == "INPUT_CAPACITY"
        summary = detail["run"]["document_summary"]
        assert summary["extraction_requests"] == 2
        assert summary["completed_requests"] == completed
        assert summary["held_requests"] == (0 if transport_failure else 2 - completed)
        assert summary["failed_requests"] == (2 if transport_failure else 0)
        assert summary["outcome"] == outcome
        history = client.get(run_path.rsplit("/", 1)[0])
        assert history.status_code == 200, history.text
        assert history.json()["items"][0]["document_summary"] == summary
        operation = client.get(f"{root}/extraction/operations/{op}")
        assert operation.status_code == 200, operation.text
        (progress,) = operation.json()["items"]
        assert progress["phase"] == outcome.lower()
        assert progress["extraction_settled"] == 2
        assert progress["extraction_completed"] == completed
        assert progress["settled"] == 3


def test_audit_initialization_failure_does_not_stop_unrelated_reconciliation(batched, monkeypatch):
    factory, storage, audit, settings = batched
    first, second = start(batched), start(batched)
    provider = Provider()
    worker(batched, jobs(batched, second)[0], provider)
    control(batched, second)
    (first_job,) = jobs(batched, first)
    (second_job,) = jobs(batched, second, "ATTRIBUTE_EXTRACTION")

    def interrupt(*_args):
        raise RuntimeError("Interrupted after retaining the response")

    with monkeypatch.context() as patch:
        patch.setattr(execute, "_settle", interrupt)
        for job in (first_job, second_job):
            with pytest.raises(RuntimeError, match="retaining"):
                worker(batched, job, provider)

    with factory.begin() as session:
        timestamp = datetime.now(UTC)
        session.get(ExtractionOperation, first).next_check_at = timestamp - timedelta(seconds=1)
        session.get(ExtractionOperation, second).next_check_at = timestamp

    def recovery_storage(stage, _days):
        if stage == "EQUIPMENT_RECOGNITION":
            raise AuditUnavailable()
        return audit

    recovery.reconcile(factory, storage, settings, recovery_storage)
    with factory() as session:
        assert execute._ledger(session, first_job.id)["settled_usd"] is None
        assert execute.exposure(session, first)[1] > 0
        assert execute._ledger(session, second_job.id)["settled_usd"] is not None
        assert len(read_claims(session, second_job.run_id)) == 2
    assert status(batched, second)["items"][0]["phase"] == "completed"

    control(batched, first)
    assert jobs(batched, first, "ATTRIBUTE_EXTRACTION")
    assert len(provider.generated) == 3


def test_control_flushes_pending_cancellation_before_terminal_transition(runtime):
    """Use the production control worker's disabled-autoflush session factory."""
    factory, storage, audit, settings = runtime
    op = start(runtime)
    (attempt,) = jobs(runtime, op)
    with factory.begin() as session:
        session.get(ExtractionOperation, op).cancel_requested_at = datetime.now(UTC)
    control_factory = sessionmaker(factory.kw["bind"], autoflush=False, expire_on_commit=False)
    recovery.reconcile(control_factory, storage, settings, lambda *_: audit)
    with factory() as session:
        assert session.get(ExtractionWorkUnit, attempt.id).status == "CANCELLED"
        assert session.get(ExtractionRun, attempt.run_id).status == "CANCELLED"
        assert execute._ledger(session, attempt.id) is None
    assert status(runtime, op)["phase"] == "settled"
