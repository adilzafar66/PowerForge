"""Phase 6R admission, source barriers, recovery and scope."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from uuid import UUID, uuid4

import pymupdf
import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError

from documents_support import client, make_project, make_revision
from enrichment_support import Delivery, build_source
from powerforge_api.db import get_session_factory
from powerforge_api.main import app
from powerforge_document_processing.models import (
    Document,
    DocumentPage,
    PageArtifact,
    RevisionDocument,
)
from powerforge_document_processing.storage.base import TransientStorageError
from powerforge_extraction.controls import UnitExecution
from powerforge_extraction.enqueue import get_extraction_enqueue
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.layout_execution import execute_enrichment
from powerforge_extraction.layout_service import start_layout
from powerforge_extraction.models import ExtractionRun, ExtractionWorkUnit
from powerforge_extraction.operation_models import (
    ExtractionOperation,
    OperationItem,
    OperationRequest,
)
from powerforge_extraction.operations import now, reconcile_operations
from powerforge_extraction.orchestration import ACTIVE, ExtractionCoordinator
from powerforge_shared.config import Settings, get_settings
from test_enrichment_native import native_pdf

pytestmark = pytest.mark.integration


@pytest.fixture
def operation_context(ctx):
    factory = get_session_factory()
    fixture = Path(__file__).parent / "fixtures/enrichment/preparation_v1_environment.json"
    configuration = json.dumps(json.loads(fixture.read_text())["configuration"])
    settings = Settings(
        _env_file=None,
        enrichment_enabled=True,
        enrichment_ocr_configuration=configuration,
        extraction_external_enabled=True,
        extraction_use_fake_provider=True,
        extraction_operation_max_concurrent_documents=1,
        extraction_backoff_seconds=0,
        extraction_recovery_interval_seconds=1,
        extraction_redispatch_seconds=1,
    )
    delivery = Delivery()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_extraction_enqueue] = lambda: delivery
    yield {
        **ctx,
        "factory": factory,
        "settings": settings,
        "delivery": delivery,
        "operation_base": (
            f"/api/projects/{ctx['project_id']}/revisions/{ctx['revision_id']}/extraction"
        ),
    }
    app.dependency_overrides.pop(get_settings, None)
    app.dependency_overrides.pop(get_extraction_enqueue, None)
    with factory.begin() as session:
        for op in session.scalars(
            select(ExtractionOperation).where(
                ExtractionOperation.revision_id == UUID(ctx["revision_id"])
            )
        ):
            op.next_check_at = None
        for run in session.scalars(
            select(ExtractionRun)
            .join(Document, Document.id == ExtractionRun.document_id)
            .where(Document.project_id == UUID(ctx["project_id"]), ExtractionRun.status.in_(ACTIVE))
        ):
            ExtractionCoordinator(session, settings).cancel(run.id, purpose=run.execution_purpose)


def canonical_attribute(**overrides):
    return (
        dict(
            attribute_key="primary_voltage",
            owner_mode="INDIVIDUAL",
            owner_refs=["equipment-1"],
            origin="EXTRACTED",
            proposal={"value": "600", "unit": "V"},
            source={"kind": "LITERAL", "expression": "600 V"},
            condition=None,
            disposition="SPECIFIED",
            rationale=None,
            inputs=[],
            evidence=[{"region": None, "whole_page_basis": "Printed nameplate"}],
        )
        | overrides
    )


def new_source(ctx, filename, content=None):
    data = build_source(dict(ctx), content or native_pdf(), filename)
    return {
        "revision_document_id": data["base"].rsplit("/", 1)[-1],
        "processing_run_id": str(data["processing"]),
        "pages": [1],
    }


def wait_for_availability(ctx, unit_id):
    # Tests call the worker synchronously, without the scheduler's redelivery interval.
    deadline = monotonic() + 2
    with ctx["factory"]() as session:
        available_at = session.get(UnitExecution, unit_id).available_at
        while now(session) < available_at:
            assert monotonic() < deadline, f"Work unit {unit_id} is still unavailable"
            sleep(0.02)


def preparation(ctx, source):
    with ctx["factory"].begin() as session:
        membership = session.get(RevisionDocument, UUID(source["revision_document_id"]))
        run = start_layout(
            session,
            ctx["settings"],
            membership.document_id,
            UUID(source["processing_run_id"]),
            source["pages"],
            source.get("force_ocr_pages", []),
            membership.id,
        )
        run_id = run.id
        units = session.scalars(
            select(ExtractionWorkUnit)
            .where(ExtractionWorkUnit.run_id == run_id)
            .order_by(ExtractionWorkUnit.stage)
        ).all()
        ids = [unit.id for unit in units]
    for unit_id in ids:
        wait_for_availability(ctx, unit_id)
        assert execute_enrichment(
            unit_id,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda: pytest.fail("Native preparation should not start OCR"),
        )
    with ctx["factory"]() as session:
        assert session.get(ExtractionRun, run_id).status == "COMPLETED"
    return run_id


def reviewed(ctx, documents, **overrides):
    selection = {"documents": documents, **overrides}
    response = client.post(ctx["operation_base"] + "/operations/preview", json=selection)
    assert response.status_code == 200, response.text
    plan = response.json()
    return plan, {
        "selection": selection,
        "review_hash": plan["review_hash"],
        "request_key": str(uuid4()),
        "external_processing_consent": True,
    }


def start_operation(ctx, body):
    return client.post(ctx["operation_base"] + "/operations", json=body)


def detail_operation(ctx, operation_id):
    response = client.get(ctx["operation_base"] + f"/operations/{operation_id}")
    assert response.status_code == 200, response.text
    return response.json()


def advance(ctx, operation_id):
    with ctx["factory"].begin() as session:
        op = session.get(ExtractionOperation, UUID(operation_id))
        op.next_check_at = now(session) - timedelta(seconds=1)
    reconcile_operations(ctx["factory"], ctx["settings"], ctx["storage"])


def admitted_page(ctx, source):
    preparation(ctx, source)
    _, body = reviewed(ctx, [source])
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    operation_id = reply.json()["id"]
    advance(ctx, operation_id)
    run_id = UUID(detail_operation(ctx, operation_id)["items"][0]["extraction"]["run_id"])
    with ctx["factory"]() as session:
        units = {
            unit.stage: unit.id
            for unit in session.scalars(
                select(ExtractionWorkUnit).where(ExtractionWorkUnit.run_id == run_id)
            )
        }
    for unit_id in units.values():
        wait_for_availability(ctx, unit_id)
    return operation_id, run_id, units


def historical_catalog_manifest(manifest):
    record = manifest()
    record["attribute_descriptions"] = "registry-attribute-notes-v4"
    record["stages"][0]["description_version"] = "equipment-descriptions-v5"
    record["stages"][1]["equipment_guidance_version"] = "equipment-extraction-guidance-v3"
    return record


@pytest.mark.parametrize("change", ["publication-policy", "catalog-versions"])
def test_profile_change_stops_old_run_and_preserves_published_rows(
    operation_context, monkeypatch, change
):
    from powerforge_extraction import extraction_profile
    from powerforge_extraction.controls import RunExecution
    from powerforge_extraction.errors import ExtractionConflict
    from powerforge_extraction.publication_records import Candidate
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    ctx = operation_context
    current_manifest = extraction_profile.manifest
    with monkeypatch.context() as previous:
        if change == "catalog-versions":
            previous.setattr(
                extraction_profile,
                "manifest",
                lambda: historical_catalog_manifest(current_manifest),
            )
        else:
            previous.setattr(
                extraction_profile, "ATTRIBUTE_PUBLICATION_VERSION", "attribute-publication-v2"
            )
        source = new_source(ctx, "historical-pin.pdf")
        _, run_id, units = admitted_page(ctx, source)
        assert execute_unit(
            units["EQUIPMENT_RECOGNITION"],
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: FakeExtractionProvider("success"),
        )
    with ctx["factory"].begin() as session:
        recognition = units["EQUIPMENT_RECOGNITION"]
        attribute = units["ATTRIBUTE_EXTRACTION"]
        historical_configuration = session.get(RunExecution, run_id).configuration
        historical_hash = session.get(ExtractionRun, run_id).profile_hash
        assert historical_configuration["manifest"] != current_manifest()
        result_hash = session.get(StageResult, recognition).result_hash
        candidate = session.scalar(
            select(Candidate.id).where(Candidate.work_unit_id == recognition)
        )
        assert candidate is not None
        coordinator = ExtractionCoordinator(session, ctx["settings"])
        assert coordinator.claim(attribute) is None
        assert (
            session.get(ExtractionWorkUnit, attribute).error_code
            == "EXTRACTION_PROFILE_UNAVAILABLE"
        )
        assert session.get(ExtractionRun, run_id).status == "PARTIALLY_COMPLETED"
        assert session.get(StageResult, attribute) is None
        assert session.get(StageResult, recognition).result_hash == result_hash
        assert session.get(Candidate, candidate).work_unit_id == recognition
        with pytest.raises(ExtractionConflict, match="Pinned extraction resources"):
            coordinator.retry(run_id)

    root = ctx["operation_base"].removesuffix("/extraction")
    path = f"{root}/documents/{source['revision_document_id']}/extraction/runs/{run_id}"
    detail = client.get(path)
    assert detail.status_code == 200, detail.text
    assert detail.json()["run"]["profile_hash"] == historical_hash
    assert not detail.json()["can_retry"]
    candidates = client.get(f"{path}/candidates")
    assert candidates.status_code == 200, candidates.text
    assert candidates.json()["total"] == 1
    assert client.post(f"{path}/retry", json={}).status_code == 409
    with ctx["factory"]() as session:
        assert session.get(RunExecution, run_id).configuration == historical_configuration


@pytest.mark.parametrize("exceeded", ["bytes", "pixels", "both"])
def test_preview_reports_analysis_image_measurements(operation_context, exceeded):
    ctx = operation_context
    source = new_source(ctx, "analysis-image-limits.pdf")
    with ctx["factory"]() as session:
        image = session.scalar(
            select(PageArtifact).where(
                PageArtifact.processing_run_id == UUID(source["processing_run_id"]),
                PageArtifact.artifact_type == "ANALYSIS_IMAGE",
            )
        )
        size, width, height = image.size_bytes, image.width_px, image.height_px
    pixels = width * height
    ctx["settings"].extraction_lossless_image_rendition = False
    ctx["settings"].extraction_max_input_bytes = size - (exceeded in {"bytes", "both"})
    ctx["settings"].extraction_max_image_pixels = pixels - (exceeded in {"pixels", "both"})

    plan, _ = reviewed(ctx, [source])
    assert plan["review_hash"] is None
    assert not ctx["delivery"].ids
    (item,) = plan["items"]
    error = item["error"]
    assert error.startswith("Page 1 cannot be extracted. Its analysis image ")
    size_error = f"size {size:,} bytes exceeds the {size - 1:,}-byte limit"
    pixel_error = (
        f"resolution {width:,} × {height:,} ({pixels:,} pixels) "
        f"exceeds the {pixels - 1:,}-pixel limit"
    )
    assert (size_error in error) is (exceeded in {"bytes", "both"})
    assert (pixel_error in error) is (exceeded in {"pixels", "both"})

    ctx["settings"].extraction_max_input_bytes = size
    ctx["settings"].extraction_max_image_pixels = pixels
    at_limits, _ = reviewed(ctx, [source])
    assert at_limits["review_hash"] is not None


def test_large_page_reuses_lossless_png_across_both_stages(operation_context):
    from hashlib import sha256
    from random import Random

    from PIL import Image

    from powerforge_extraction.provider_body import dispatch_hash, encoded_body, responses_body
    from powerforge_extraction.publication_records import Fragment
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    ctx = operation_context
    settings = ctx["settings"]
    assert settings.extraction_lossless_image_rendition
    assert settings.extraction_max_input_bytes == 12 * 1024**2
    assert settings.extraction_max_request_bytes == 20 * 1024**2

    # A dense, reproducible grayscale image exceeds the direct RGB PNG budget.
    # Native fixture text keeps this test focused on extraction instead of OCR.
    noise = BytesIO()
    with Image.frombytes("L", (3200, 3200), Random(7).randbytes(3200**2)) as raster:
        raster.save(noise, "PNG")
    with pymupdf.open(stream=native_pdf()) as doc:
        page = doc[0]
        page.set_mediabox(pymupdf.Rect(0, 0, 1152, 1152))
        page.insert_image(page.rect, stream=noise.getvalue(), overlay=False)
        pdf = doc.tobytes(garbage=4, deflate=True)
    source = new_source(ctx, "large-lossless-page.pdf", pdf)
    with ctx["factory"]() as session:
        artifact = session.scalar(
            select(PageArtifact).where(
                PageArtifact.processing_run_id == UUID(source["processing_run_id"]),
                PageArtifact.artifact_type == "ANALYSIS_IMAGE",
            )
        )
        artifact_id, original_key, original_hash = (
            artifact.id,
            artifact.storage_key,
            artifact.sha256,
        )
        assert artifact.size_bytes > settings.extraction_max_input_bytes
        assert artifact.width_px * artifact.height_px <= 20_000_000

    _, run_id, units = admitted_page(ctx, source)
    dispatched = []

    class Capture(FakeExtractionProvider):
        def execute(self, request):
            dispatched.append(request)
            return super().execute(request)

    for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
        assert execute_unit(
            units[stage], ctx["factory"], ctx["storage"], settings, lambda _: Capture("success")
        )
    recognition, attribute = dispatched
    assert recognition.image == attribute.image
    assert 0 < len(recognition.image) <= settings.extraction_max_input_bytes
    assert sha256(recognition.image).hexdigest() != original_hash
    with (
        ctx["storage"].get(original_key) as stream,
        Image.open(BytesIO(stream.read())) as original,
        Image.open(BytesIO(recognition.image)) as rendition,
    ):
        assert rendition.format == "PNG" and rendition.mode == "P"
        assert rendition.size == original.size
        assert rendition.convert("RGB").tobytes() == original.tobytes()
    with ctx["factory"]() as session:
        completed = [session.get(StageResult, request.work_unit_id) for request in dispatched]
        assert completed[0].page_context_hash == completed[1].page_context_hash
        assert completed[1].upstream_hash == completed[0].result_hash
        for request, result in zip(dispatched, completed, strict=True):
            assert result.request_hash == dispatch_hash(request)
            body_size = len(encoded_body(responses_body(request, request.response_model)))
            assert 4 * 1024**2 < body_size <= settings.extraction_max_request_bytes
        assert session.get(PageArtifact, artifact_id).sha256 == original_hash
        evidence = session.scalars(select(Fragment).where(Fragment.run_id == run_id)).all()
        assert evidence and {row.page_image_id for row in evidence} == {artifact_id}


@pytest.mark.parametrize(
    ("setting", "kind"),
    [("extraction_max_input_bytes", "image"), ("extraction_max_request_bytes", "encoded_request")],
)
def test_local_capacity_failure_reports_measured_bytes_in_history(operation_context, setting, kind):
    ctx = operation_context
    setattr(ctx["settings"], setting, 1)
    source = new_source(ctx, f"capacity-{kind}.pdf")
    _, run_id, units = admitted_page(ctx, source)
    assert execute_unit(
        units["EQUIPMENT_RECOGNITION"],
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: pytest.fail("Local capacity failure must precede provider dispatch"),
    )
    base = ctx["operation_base"].removesuffix("/extraction")
    reply = client.get(
        f"{base}/documents/{source['revision_document_id']}/extraction/runs/{run_id}"
    )
    assert reply.status_code == 200, reply.text
    attempt = next(a for a in reply.json()["attempts"] if a["stage"] == "EQUIPMENT_RECOGNITION")
    assert attempt["error_code"] == "INVALID_SOURCE_INPUT"
    assert attempt["provider_calls"] == 0
    capacity = attempt["input_capacity"]
    assert capacity["kind"] == kind
    assert capacity["limit_bytes"] == 1 and capacity["actual_bytes"] > 1


def test_preview_expiry_and_revalidation_preserve_idempotent_replay(operation_context):
    from powerforge_extraction.operation_models import OperationPreview

    ctx = operation_context
    source = new_source(ctx, "expiry.pdf")
    preview, body = reviewed(ctx, [source])
    assert preview["review_expires_at"]
    assert (
        start_operation(
            ctx, {**body, "selection": {**body["selection"], "mode": "reextract"}}
        ).status_code
        == 409
    )
    ctx["settings"].extraction_max_attempts += 1
    assert start_operation(ctx, body).status_code == 409
    ctx["settings"].extraction_max_attempts -= 1
    accepted = start_operation(ctx, body)
    assert accepted.status_code == 202, accepted.text
    with ctx["factory"].begin() as session:
        record = session.get(OperationPreview, body["review_hash"])
        record.expires_at = now(session) - timedelta(seconds=1)
    assert start_operation(ctx, body).json() == accepted.json()
    expired = start_operation(ctx, {**body, "request_key": str(uuid4())})
    assert expired.status_code == 409 and "expired" in expired.text


def test_run_history_and_operation_retry_share_the_document_slot_limit(operation_context):
    from powerforge_extraction.stage_execution import FakeExtractionProvider

    ctx = operation_context
    sources = [new_source(ctx, "one.pdf"), new_source(ctx, "two.pdf")]
    for source in sources:
        preparation(ctx, source)
    _, body = reviewed(ctx, sources)
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    operation_id = reply.json()["id"]
    advance(ctx, operation_id)
    items = detail_operation(ctx, operation_id)["items"]
    first = next(item for item in items if item["extraction"]["run_id"])
    run_id = UUID(first["extraction"]["run_id"])
    with ctx["factory"]() as session:
        recognition = session.scalar(
            select(ExtractionWorkUnit.id).where(
                ExtractionWorkUnit.run_id == run_id,
                ExtractionWorkUnit.stage == "EQUIPMENT_RECOGNITION",
            )
        )
    assert execute_unit(
        recognition,
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: FakeExtractionProvider("invalid"),
    )
    advance(ctx, operation_id)
    items = detail_operation(ctx, operation_id)["items"]
    assert all(item["extraction"]["run_id"] for item in items)
    first = next(item for item in items if item["extraction"]["run_id"] == str(run_id))
    doc_id = first["revision_document_id"]
    base = ctx["operation_base"].removesuffix("/extraction")
    history = client.post(f"{base}/documents/{doc_id}/extraction/runs/{run_id}/retry")
    assert history.status_code == 409 and "slots are busy" in history.text
    target = first["extraction"]["retry_targets"][0]
    operation = client.post(
        ctx["operation_base"] + f"/operations/{operation_id}/retry",
        json={
            "revision_document_id": doc_id,
            "stage": target["stage"],
            "page_id": target["page_id"],
            "expected_attempt": target["expected_attempt"],
        },
    )
    assert operation.status_code == 409 and "slots are busy" in operation.text


def test_admission_reviews_exact_inputs_and_coalesces_concurrent_submissions(operation_context):
    ctx = operation_context
    first = new_source(ctx, "first.pdf")
    second = new_source(ctx, "second.pdf")
    root = ctx["operation_base"]
    runs_url = (
        root.removesuffix("/extraction")
        + f"/documents/{first['revision_document_id']}/extraction/runs"
    )
    assert client.post(runs_url, json={}).status_code == 405
    selected = [first, second]
    for key in ("engineering-openai-enriched-v1", "tables-openai-enriched-v1"):
        assert (
            client.post(
                root + "/operations/preview", json={"documents": selected, "profile_key": key}
            ).status_code
            == 422
        )
    discovery = client.post(
        root + "/operations/sources",
        json={"revision_document_ids": [item["revision_document_id"] for item in selected]},
    )
    assert discovery.status_code == 200, discovery.text
    assert all(item["available_pages"] == [1] for item in discovery.json()["items"])
    plan, request = reviewed(ctx, selected)
    assert plan["review_hash"]
    assert plan["planned_runs"] == 2
    assert plan["provider_admissions"] == 12
    assert all(not item["pages"][0]["reuse_layout"] for item in plan["items"])
    with ctx["factory"]() as session:
        assert (
            session.scalar(
                select(ExtractionRun.id).where(
                    ExtractionRun.processing_run_id.in_(
                        [UUID(doc["processing_run_id"]) for doc in selected]
                    )
                )
            )
            is None
        )
    assert (
        start_operation(ctx, {**request, "external_processing_consent": False}).status_code == 422
    )
    assert start_operation(ctx, {**request, "review_hash": "a" * 64}).status_code == 409
    response = client.post(
        root + "/operations/preview",
        json={
            "documents": [{**first, "force_ocr_pages": [2]}],
        },
    )
    assert response.status_code == 422

    requests = [request, {**request, "request_key": str(uuid4())}, request]
    with ThreadPoolExecutor(max_workers=3) as executor:
        responses = list(executor.map(lambda body: start_operation(ctx, body), requests))
    assert all(response.status_code == 202 for response in responses), [r.text for r in responses]
    operation_ids = {response.json()["id"] for response in responses}
    assert len(operation_ids) == 1
    [operation_id] = operation_ids
    with ctx["factory"]() as session:
        assert (
            len(
                session.scalars(
                    select(OperationRequest).where(
                        OperationRequest.operation_id == UUID(operation_id)
                    )
                ).all()
            )
            == 2
        )
    status = client.get(
        root + "/status",
        params=[
            ("revision_document_ids", first["revision_document_id"]),
        ],
    )
    assert status.json()["items"][0]["pending_operation"]["id"] == operation_id
    assert detail_operation(ctx, operation_id)["status"] == "QUEUED"

    foreign = make_project()
    revision = make_revision(foreign, "0", activate=True).json()["id"]
    assert (
        client.get(
            f"/api/projects/{foreign}/revisions/{revision}/extraction/operations/{operation_id}"
        ).status_code
        == 404
    )
    advance(ctx, operation_id)
    active = detail_operation(ctx, operation_id)
    assert sum(item["layout"]["run_id"] is not None for item in active["items"]) == 1
    assert all(item["extraction"]["run_id"] is None for item in active["items"])
    reply = client.post(root + f"/operations/{operation_id}/cancel")
    assert reply.status_code == 200 and reply.json()["cancel_requested"]
    advance(ctx, operation_id)
    cancelled = detail_operation(ctx, operation_id)
    assert sum(item["layout"]["run_id"] is not None for item in cancelled["items"]) == 1
    assert all(item["extraction"]["status"] == "CANCELLED" for item in cancelled["items"])
    assert start_operation(ctx, request).json()["id"] == operation_id
    first_admitted = next(item for item in cancelled["items"] if item["layout"]["run_id"])
    doc_id = first_admitted["revision_document_id"]
    document_base = root.removesuffix("/extraction") + f"/documents/{doc_id}"
    assert client.post(document_base + "/remove").status_code == 200
    hidden = detail_operation(ctx, operation_id)
    assert hidden["unavailable_sources"] == 1
    assert all(item["revision_document_id"] != doc_id for item in hidden["items"])
    assert first_admitted["layout"]["run_id"] not in json.dumps(hidden)


def test_missing_object_on_one_selected_page_blocks_all_provider_runs(operation_context):
    ctx = operation_context
    with pymupdf.open(stream=native_pdf(), filetype="pdf") as page, pymupdf.open() as document:
        document.insert_pdf(page)
        document.insert_pdf(page)
        source = new_source(ctx, "two-pages.pdf", document.tobytes())
    source["pages"] = [1, 2]
    preparation(ctx, source)
    plan, body = reviewed(ctx, [source])
    assert all(page["reuse_layout"] for page in plan["items"][0]["pages"])
    accepted = start_operation(ctx, body)
    assert accepted.status_code == 202, accepted.text
    operation_id = accepted.json()["id"]
    with ctx["factory"]() as session:
        key = session.scalar(
            select(PageArtifact.storage_key)
            .join(DocumentPage, DocumentPage.id == PageArtifact.document_page_id)
            .where(
                PageArtifact.processing_run_id == UUID(source["processing_run_id"]),
                PageArtifact.artifact_type == "ANALYSIS_IMAGE",
                DocumentPage.page_number == 2,
            )
        )
    original = ctx["storage"].objects[key]
    ctx["storage"].delete(key)
    advance(ctx, operation_id)
    item = detail_operation(ctx, operation_id)["items"][0]
    assert item["blocked_reason"] == "SOURCE_ARTIFACT_UNAVAILABLE"
    assert item["can_resume"]
    assert item["extraction"]["run_id"] is None
    ctx["storage"].put(key, BytesIO(original.data), len(original.data), original.content_type)
    reply = client.post(
        ctx["operation_base"] + f"/operations/{operation_id}/retry",
        json={"revision_document_id": source["revision_document_id"], "step": "resume"},
    )
    assert reply.status_code == 202, reply.text
    advance(ctx, operation_id)
    item = detail_operation(ctx, operation_id)["items"][0]
    assert item["extraction"]["run_id"]


@pytest.mark.parametrize("scenario", ["success", "empty"])
def test_unified_operation_finishes_with_immutable_page_results(operation_context, scenario):
    from powerforge_extraction.controls import RunExecution
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    ctx = operation_context
    ctx["settings"].extraction_fake_scenario = scenario
    with pymupdf.open(stream=native_pdf(), filetype="pdf") as page, pymupdf.open() as document:
        document.insert_pdf(page)
        document.insert_pdf(page)
        source = new_source(ctx, "two-pages.pdf", document.tobytes())
    source["pages"] = [1, 2]
    preparation(ctx, source)
    plan, body = reviewed(ctx, [source])
    assert plan["planned_runs"] == 1
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    operation_id = reply.json()["id"]
    advance(ctx, operation_id)
    run_id = UUID(detail_operation(ctx, operation_id)["items"][0]["extraction"]["run_id"])
    with ctx["factory"]() as session:
        units = session.scalars(
            select(ExtractionWorkUnit).where(ExtractionWorkUnit.run_id == run_id)
        ).all()
    recognition = [unit for unit in units if unit.stage == "EQUIPMENT_RECOGNITION"]
    attributes = [unit for unit in units if unit.stage == "ATTRIBUTE_EXTRACTION"]
    assert len(recognition) == len(attributes) == 2

    class FixtureProvider:
        def execute(self, request):
            result = FakeExtractionProvider("success").execute(request)
            if scenario == "empty" and request.stage == "EQUIPMENT_RECOGNITION":
                from dataclasses import replace

                payload = json.loads(result.output_text)
                payload["equipment"] = []
                result = replace(result, output_text=json.dumps(payload).encode())
            elif scenario == "empty":
                pytest.fail("Empty recognition must not start Call 2")
            return result

    def execute(unit):
        return execute_unit(
            unit.id,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: FixtureProvider(),
        )

    assert not execute(attributes[0])
    for unit in recognition + attributes:
        assert execute(unit)
        assert not execute(unit)
    with ctx["factory"]() as session:
        run = session.get(ExtractionRun, run_id)
        assert (run.status, run.pages_processed, run.units_completed) == ("COMPLETED", 2, 4)
        assert session.get(RunExecution, run_id).calls_admitted == (2 if scenario == "empty" else 4)
        results = session.scalars(select(StageResult).where(StageResult.run_id == run_id)).all()
        assert len(results) == 4
        by_unit = {row.work_unit_id: row for row in results}
        for unit in attributes:
            row = by_unit[unit.id]
            parent = by_unit[row.upstream_work_unit_id]
            assert (row.document_page_id, row.page_context_hash, row.upstream_hash) == (
                parent.document_page_id,
                parent.page_context_hash,
                parent.result_hash,
            )
            assert row.outcome == ("NO_ELIGIBLE_ATTRIBUTES" if scenario == "empty" else "RESULT")
            if scenario == "empty":
                assert parent.payload["equipment"] == []
        tables = set(inspect(session.connection()).get_table_names())
        assert "extraction_stage_results" in tables
        assert "extracted_tables" not in tables
        assert {"extraction_candidates", "extraction_evidence"} <= tables
        with pytest.raises(DBAPIError, match="Stage results are immutable"), session.begin_nested():
            session.execute(
                text("UPDATE extraction_stage_results SET outcome=outcome WHERE work_unit_id=:id"),
                {"id": recognition[0].id},
            )
    root = ctx["operation_base"].removesuffix("/extraction")
    reply = client.get(
        f"{root}/documents/{source['revision_document_id']}/extraction/runs/{run_id}"
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["operation_id"] == operation_id
    assert reply.json()["can_browse_candidates"] is (scenario != "empty")
    for attempt in reply.json()["attempts"]:
        assert attempt["result_sha256"]
        assert attempt["provider_calls"] == int(attempt["stage_outcome"] == "RESULT")
        assert attempt["estimated_cost"] is None
    assert {attempt["stage_outcome"] for attempt in reply.json()["attempts"]} == (
        {"RESULT", "NO_ELIGIBLE_ATTRIBUTES"} if scenario == "empty" else {"RESULT"}
    )
    register = client.get(
        ctx["operation_base"] + "/status",
        params={"revision_document_ids": source["revision_document_id"]},
    )
    assert register.status_code == 200, register.text
    (status,) = register.json()["items"]
    latest = status["extraction"]["latest_attempt"]
    assert latest["id"] == str(run_id)
    assert latest["pages_succeeded"] == latest["requested_pages"] == 2
    assert latest["equipment_count"] == (0 if scenario == "empty" else 2)
    sources_path = (
        f"{root}/documents/{source['revision_document_id']}/extraction/runs/{run_id}/sources"
    )
    sources = client.get(sources_path)
    assert sources.status_code == 200, sources.text
    pages = sources.json()["items"]
    assert {p["extraction_state"] for p in pages} == (
        {"NO_EQUIPMENT"} if scenario == "empty" else {"EXTRACTED"}
    )
    pin = client.get(f"{sources_path}/{pages[0]['page_id']}/image")
    assert pin.status_code == 200, pin.text
    assert pin.json()["page_image"]["id"] == pages[0]["page_image_id"]
    assert client.get(f"{sources_path}/{uuid4()}/image").status_code == 404
    effective = status["extraction"]["effective_result"]
    assert effective["id"] == str(run_id)
    assert effective["recognition_empty"] is (scenario == "empty")


@pytest.mark.parametrize("cancel", [False, True])
def test_attribute_retry_reuses_recognition_and_cancellation_fences_result(
    operation_context, cancel
):
    from powerforge_ai.extraction import ErrorCode, ProviderFailure
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    ctx = operation_context
    source = new_source(ctx, "retry.pdf")
    preparation(ctx, source)
    _, body = reviewed(ctx, [source])
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    operation_id = reply.json()["id"]
    advance(ctx, operation_id)
    run_id = UUID(detail_operation(ctx, operation_id)["items"][0]["extraction"]["run_id"])
    fake = FakeExtractionProvider("success")

    def execute(unit_id, provider=fake):
        return execute_unit(
            unit_id, ctx["factory"], ctx["storage"], ctx["settings"], lambda _claim: provider
        )

    with ctx["factory"]() as session:
        units = {
            unit.stage: unit.id
            for unit in session.scalars(
                select(ExtractionWorkUnit).where(ExtractionWorkUnit.run_id == run_id)
            )
        }
    recognition = units["EQUIPMENT_RECOGNITION"]
    attributes = units["ATTRIBUTE_EXTRACTION"]
    assert execute(recognition)
    document_root = ctx["operation_base"].removesuffix("/extraction")
    browser = (
        f"{document_root}/documents/{source['revision_document_id']}"
        f"/extraction/runs/{run_id}/candidates"
    )
    groups_before = client.get(browser, params={"view": "groups"}).json()
    assert groups_before["total"] == 1
    root = ctx["operation_base"] + f"/operations/{operation_id}"

    first = []

    class AttributeProvider:
        def execute(self, request):
            from powerforge_extraction.provider_body import dispatch_hash

            assert "equipment_extraction_guidance" in json.loads(request.text)
            first.append(dispatch_hash(request))
            if cancel:
                reply = client.post(root + "/cancel")
                assert reply.status_code == 200 and reply.json()["cancel_requested"]
                return fake.execute(request)
            raise ProviderFailure(ErrorCode.INVALID)

    assert execute(attributes, AttributeProvider()) is not cancel
    with ctx["factory"]() as session:
        assert session.get(StageResult, attributes) is None
        digest = session.get(StageResult, recognition).result_hash
        run = session.get(ExtractionRun, run_id)
        assert run.status == ("CANCELLED" if cancel else "PARTIALLY_COMPLETED")
        assert run.pages_processed == 0
    assert client.get(browser, params={"view": "groups"}).json() == groups_before
    if cancel:
        return
    response = client.post(
        root + "/retry",
        json={"revision_document_id": source["revision_document_id"], "step": "auto"},
    )
    assert response.status_code == 202, response.text
    with ctx["factory"]() as session:
        retry = session.scalar(
            select(ExtractionWorkUnit).where(
                ExtractionWorkUnit.run_id == run_id,
                ExtractionWorkUnit.attempt_number == 2,
            )
        )
        assert retry.stage == "ATTRIBUTE_EXTRACTION"
        retry_id = retry.id
    assert execute(retry_id)
    assert client.get(browser, params={"view": "groups"}).json() == groups_before
    with ctx["factory"]() as session:
        result = session.get(StageResult, retry_id)
        assert (result.upstream_work_unit_id, result.upstream_hash) == (recognition, digest)
        assert [result.request_hash] == first
        assert session.get(ExtractionRun, run_id).status == "COMPLETED"


def test_disabled_test_profile_and_insufficient_budget_block_review(operation_context):
    ctx = operation_context
    source = new_source(ctx, "limits.pdf")
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_external_enabled = False
    disabled, _ = reviewed(ctx, [source])
    assert disabled["review_hash"] is None
    assert disabled["profile"]["enabled"] is False
    settings.extraction_use_fake_provider = True
    settings.extraction_max_calls = 1
    limited, _ = reviewed(ctx, [source])
    assert limited["review_hash"] is None
    assert "admission budget" in limited["items"][0]["error"]


def test_expired_recognition_lease_is_fenced_and_reconciled(operation_context):
    from powerforge_extraction.errors import LeaseLost
    from powerforge_extraction.stage_execution import (
        FakeExtractionProvider,
        StageResult,
        request_for,
    )

    ctx = operation_context
    source = new_source(ctx, "expired-lease.pdf")
    preparation(ctx, source)
    _, body = reviewed(ctx, [source])
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    operation_id = reply.json()["id"]
    advance(ctx, operation_id)
    run_id = UUID(detail_operation(ctx, operation_id)["items"][0]["extraction"]["run_id"])
    with ctx["factory"].begin() as session:
        units = {
            unit.stage: unit.id
            for unit in session.scalars(
                select(ExtractionWorkUnit).where(ExtractionWorkUnit.run_id == run_id)
            )
        }
        recognition = units["EQUIPMENT_RECOGNITION"]
        attributes = units["ATTRIBUTE_EXTRACTION"]
        coordinator = ExtractionCoordinator(session, ctx["settings"])
        assert coordinator.claim(attributes) is None
        claim = coordinator.claim(recognition)
        assert claim is not None
    wire, request, _ = request_for(ctx["factory"], ctx["storage"], claim)
    with ctx["factory"].begin() as session:
        ExtractionCoordinator(session, ctx["settings"]).mark_provider_started(
            recognition, claim.token, request, wire=wire
        )
        session.get(ExtractionWorkUnit, recognition).lease_expires_at = now(session) - timedelta(
            seconds=1
        )
    with ctx["factory"].begin() as session:
        coordinator = ExtractionCoordinator(session, ctx["settings"])
        assert not coordinator.heartbeat(recognition, claim.token)
        assert coordinator.reconcile() == 1
        assert coordinator.claim(attributes) is None
        retry = session.scalar(
            select(ExtractionWorkUnit).where(
                ExtractionWorkUnit.run_id == run_id,
                ExtractionWorkUnit.attempt_number == 2,
            )
        )
        assert retry.stage == "EQUIPMENT_RECOGNITION"
        retry_id = retry.id

    from powerforge_extraction.recognition_admission import admit_recognition

    response = FakeExtractionProvider("success").execute(request)
    with pytest.raises(LeaseLost), ctx["factory"].begin() as session:
        ExtractionCoordinator(session, ctx["settings"]).complete_stage(
            recognition,
            claim.token,
            wire,
            admit_recognition(wire, response.output_text).result,
            response.usage,
        )
    for unit_id in (retry_id, attributes):
        assert execute_unit(
            unit_id,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: FakeExtractionProvider("success"),
        )
    with ctx["factory"]() as session:
        assert session.get(StageResult, recognition) is None
        assert session.get(StageResult, attributes).upstream_work_unit_id == retry_id
        assert session.get(ExtractionRun, run_id).status == "COMPLETED"


def test_worker_task_dispatches_only_the_ready_stage(operation_context, monkeypatch):
    from extraction_worker import extraction_tasks
    from powerforge_extraction.enqueue import QUEUE, UNIT_TASK

    ctx = operation_context
    source = new_source(ctx, "worker-task.pdf")
    preparation(ctx, source)
    _, body = reviewed(ctx, [source])
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    operation_id = reply.json()["id"]
    advance(ctx, operation_id)
    run_id = UUID(detail_operation(ctx, operation_id)["items"][0]["extraction"]["run_id"])
    with ctx["factory"]() as session:
        units = {
            unit.stage: unit.id
            for unit in session.scalars(
                select(ExtractionWorkUnit).where(ExtractionWorkUnit.run_id == run_id)
            )
        }
    recognition = units["EQUIPMENT_RECOGNITION"]
    attributes = units["ATTRIBUTE_EXTRACTION"]
    messages = []

    def send(task, *, args, queue, retry):
        messages.append((task, args, queue, retry))

    monkeypatch.setattr(extraction_tasks, "_engine", lambda: ctx["factory"].kw["bind"])
    monkeypatch.setattr(extraction_tasks, "get_settings", lambda: ctx["settings"])
    monkeypatch.setattr(extraction_tasks, "build_s3_storage", lambda _: ctx["storage"])
    monkeypatch.setattr(extraction_tasks.celery_app, "send_task", send)
    task = extraction_tasks.celery_app.tasks[UNIT_TASK]
    task.run(str(recognition))
    assert messages == [(UNIT_TASK, [str(attributes)], QUEUE, False)]
    task.run(str(attributes))
    task.run(str(recognition))
    assert len(messages) == 1
    with ctx["factory"]() as session:
        assert session.get(ExtractionRun, run_id).status == "COMPLETED"


@pytest.mark.parametrize("failure", ["missing", "same_size_corruption", "transient"])
def test_worker_reverifies_pinned_layout_after_admission(operation_context, monkeypatch, failure):
    from powerforge_ai.extraction import ErrorCode
    from powerforge_extraction.controls import UnitExecution
    from powerforge_extraction.pinned_sources import bound_snapshot
    from powerforge_extraction.stage_execution import StageResult, request_for

    ctx = operation_context
    _, run_id, units = admitted_page(ctx, new_source(ctx, "damaged-layout.pdf"))
    recognition = units["EQUIPMENT_RECOGNITION"]
    with ctx["factory"]() as session:
        key = bound_snapshot(session, session.get(ExtractionWorkUnit, recognition)).spatial_key
    storage = ctx["storage"]
    original = storage.objects[key]
    if failure != "transient":
        storage.delete(key)
        if failure == "same_size_corruption":
            corrupted = bytes([original.data[0] ^ 1]) + original.data[1:]
            storage.put(key, BytesIO(corrupted), len(corrupted), original.content_type)
    else:
        read = storage.get

        def interrupted(object_key):
            if object_key == key:
                raise TransientStorageError("test interruption")
            return read(object_key)

        monkeypatch.setattr(storage, "get", interrupted)

    assert execute_unit(
        recognition,
        ctx["factory"],
        storage,
        ctx["settings"],
        lambda _: pytest.fail("Unverified source reached the provider"),
    )
    with ctx["factory"]() as session:
        attempt = session.get(ExtractionWorkUnit, recognition)
        assert attempt.status == "FAILED"
        assert session.get(UnitExecution, recognition).provider_started_at is None
        assert session.get(StageResult, recognition) is None
        successor = session.scalar(
            select(ExtractionWorkUnit).where(
                ExtractionWorkUnit.run_id == run_id, ExtractionWorkUnit.attempt_number == 2
            )
        )
        if failure != "transient":
            assert attempt.error_code == ErrorCode.INPUT
            assert successor is None
            assert session.get(ExtractionWorkUnit, units["ATTRIBUTE_EXTRACTION"]).error_code == (
                ErrorCode.DEPENDENCY
            )
            return
        assert attempt.error_code == ErrorCode.SOURCE_UNAVAILABLE
        assert successor is not None
        retry_id = successor.id

    monkeypatch.undo()
    wait_for_availability(ctx, retry_id)
    with ctx["factory"].begin() as session:
        retry = ExtractionCoordinator(session, ctx["settings"]).claim(retry_id)
        assert retry is not None
    wire, request, pinned = request_for(ctx["factory"], storage, retry)
    assert wire.page.layout == pinned.layout
    assert request.image == pinned.image and request.text is None


def test_concurrent_redelivery_cannot_start_another_call(operation_context):
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    ctx = operation_context
    _, _, units = admitted_page(ctx, new_source(ctx, "duplicate.pdf"))
    recognition = units["EQUIPMENT_RECOGNITION"]
    entered, release = Event(), Event()

    class HeldProvider:
        def execute(self, request):
            entered.set()
            assert release.wait(10)
            return FakeExtractionProvider("success").execute(request)

    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(
            execute_unit,
            recognition,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: HeldProvider(),
        )
        try:
            assert entered.wait(10)
            assert not execute_unit(
                recognition,
                ctx["factory"],
                ctx["storage"],
                ctx["settings"],
                lambda _: pytest.fail("A duplicate delivery reached the provider"),
            )
        finally:
            release.set()
        assert worker.result(timeout=10)
    with ctx["factory"]() as session:
        assert session.get(StageResult, recognition) is not None


def test_retry_can_exhaust_budget_before_dependent_admission(operation_context):
    from powerforge_ai.extraction import ErrorCode
    from powerforge_extraction.controls import RunExecution, UnitExecution
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    ctx = operation_context
    settings = ctx["settings"]
    settings.extraction_max_calls = 2
    _, run_id, units = admitted_page(ctx, new_source(ctx, "retry-budget.pdf"))
    assert execute_unit(
        units["EQUIPMENT_RECOGNITION"],
        ctx["factory"],
        ctx["storage"],
        settings,
        lambda _: FakeExtractionProvider("transient"),
    )
    with ctx["factory"]() as session:
        successor = session.scalar(
            select(ExtractionWorkUnit).where(
                ExtractionWorkUnit.run_id == run_id, ExtractionWorkUnit.attempt_number == 2
            )
        )
        assert successor.stage == "EQUIPMENT_RECOGNITION"
        retry_id = successor.id
    assert execute_unit(
        retry_id,
        ctx["factory"],
        ctx["storage"],
        settings,
        lambda _: FakeExtractionProvider("success"),
    )
    attributes = units["ATTRIBUTE_EXTRACTION"]
    assert not execute_unit(
        attributes,
        ctx["factory"],
        ctx["storage"],
        settings,
        lambda _: pytest.fail("An exhausted budget allowed another provider call"),
    )
    with ctx["factory"]() as session:
        assert session.get(RunExecution, run_id).calls_admitted == 2
        assert session.get(UnitExecution, attributes).provider_started_at is None
        assert session.get(ExtractionWorkUnit, attributes).error_code == ErrorCode.BUDGET
        assert session.get(StageResult, retry_id) is not None
        assert session.get(StageResult, attributes) is None
        run = session.get(ExtractionRun, run_id)
        assert (run.status, run.pages_processed) == ("PARTIALLY_COMPLETED", 0)


@pytest.mark.parametrize("limit", ["calls", "attempts", "none"])
def test_unknown_provider_outcome_requires_acknowledgement_and_keeps_limits(
    operation_context, limit
):
    from powerforge_extraction.controls import RunExecution, UnitExecution
    from powerforge_extraction.operation_models import UNKNOWN_PROVIDER_OUTCOME
    from powerforge_extraction.stage_execution import StageResult, request_for

    ctx = operation_context
    settings = ctx["settings"]
    settings.extraction_max_calls = 2 if limit == "calls" else 6
    settings.extraction_max_attempts = 1 if limit == "attempts" else 3
    settings.extraction_use_fake_provider = False
    settings.extraction_external_enabled = True
    source = new_source(ctx, "unknown-outcome.pdf")
    operation_id, run_id, units = admitted_page(ctx, source)
    recognition = units["EQUIPMENT_RECOGNITION"]
    # Consume one earlier admission, before the provider boundary, to exhaust the
    # two-call budget with the next attempt.
    if limit == "calls":
        with ctx["factory"].begin() as session:
            coordinator = ExtractionCoordinator(session, settings)
            assert coordinator.claim(recognition) is not None
            session.get(ExtractionWorkUnit, recognition).lease_expires_at = now(
                session
            ) - timedelta(seconds=1)
        with ctx["factory"].begin() as session:
            assert ExtractionCoordinator(session, settings).reconcile() == 1
            recognition = session.scalar(
                select(ExtractionWorkUnit.id).where(
                    ExtractionWorkUnit.run_id == run_id, ExtractionWorkUnit.attempt_number == 2
                )
            )
    with ctx["factory"].begin() as session:
        claim = ExtractionCoordinator(session, settings).claim(recognition)
        assert claim is not None
    wire, request, _ = request_for(ctx["factory"], ctx["storage"], claim)
    with ctx["factory"].begin() as session:
        coordinator = ExtractionCoordinator(session, settings)
        coordinator.mark_provider_started(recognition, claim.token, request, wire=wire)
        session.get(ExtractionWorkUnit, recognition).lease_expires_at = now(session) - timedelta(
            seconds=1
        )
    with ctx["factory"].begin() as session:
        coordinator = ExtractionCoordinator(session, settings)
        assert coordinator.reconcile() == 1
        attempt = session.get(ExtractionWorkUnit, recognition)
        assert attempt.error_code == UNKNOWN_PROVIDER_OUTCOME
        assert not coordinator.heartbeat(recognition, claim.token)
        assert session.get(StageResult, recognition) is None
        admitted = session.get(RunExecution, run_id).calls_admitted
        assert admitted == (2 if limit == "calls" else 1)
        assert len(coordinator._units(run_id)) == admitted + 1
        assert session.get(UnitExecution, recognition).provider_started_at is not None
        retry = {
            "revision_document_id": source["revision_document_id"],
            "stage": attempt.stage,
            "page_id": attempt.execution_metadata["source_page_id"],
            "expected_attempt": attempt.attempt_number,
        }
    url = ctx["operation_base"] + f"/operations/{operation_id}/retry"
    rejected = client.post(url, json=retry)
    assert rejected.status_code == 409, rejected.text
    retry["acknowledge_unknown_outcome"] = True
    acknowledged = client.post(url, json=retry)
    if limit != "none":
        assert acknowledged.status_code == 409, acknowledged.text
        assert ("budget exhausted" if limit == "calls" else "attempt limit") in acknowledged.text
    else:
        assert "Provider outcome unknown" in rejected.text
        assert acknowledged.status_code == 202, acknowledged.text
    with ctx["factory"]() as session:
        assert session.get(RunExecution, run_id).calls_admitted == admitted


@pytest.mark.parametrize("malformed", ["schema", "tag", "json", "incomplete"])
def test_invalid_response_audit_is_fenced_and_redacted(operation_context, caplog, malformed):
    from types import SimpleNamespace

    from extraction_worker.openai_extraction import OpenAIExtractionProvider
    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_extraction.models import ExtractionAICall
    from powerforge_extraction.response_audit import ResponseAudit
    from powerforge_extraction.stage_execution import StageResult

    ctx = operation_context
    ctx["settings"].extraction_use_fake_provider = False
    private = "PRIVATE-PANEL-IDENTIFIER"
    source = new_source(ctx, "redaction.pdf")
    _, run_id, units = admitted_page(ctx, source)
    recognition = units["EQUIPMENT_RECOGNITION"]

    audit_storage = InMemoryObjectStorage()
    sent = []

    def create(**kwargs):
        payload = {}
        item = dict(
            type="LV_BREAKER",
            tag=private if malformed != "tag" else " " + private,
            type_locations=[],
            tag_locations=[],
        )
        if malformed == "schema":
            item[private] = private
        payload["equipment"] = [item]
        sent.append(b"{" if malformed == "json" else json.dumps(payload).encode())
        return SimpleNamespace(
            status="incomplete" if malformed == "incomplete" else "completed",
            incomplete_details=SimpleNamespace(reason="max_output_tokens"),
            usage=SimpleNamespace(input_tokens=85, output_tokens=30),
            output=[
                SimpleNamespace(
                    type="message",
                    content=[SimpleNamespace(type="output_text", text=sent[0].decode())],
                )
            ],
        )

    assert execute_unit(
        recognition,
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda claim: OpenAIExtractionProvider(
            ctx["settings"],
            claim.profile,
            SimpleNamespace(post=lambda *_args, **_params: create()),
        ),
        audit_storage=audit_storage,
    )
    diagnostic = {
        "category": "SCHEMA" if malformed == "schema" else "FIELD_CONSTRAINT",
        "error_type": "extra_forbidden" if malformed == "schema" else "invalid_equipment_tag",
        "path": ["equipment", 0, "*" if malformed == "schema" else "tag"],
    }
    if malformed == "json":
        diagnostic = dict(category="JSON", error_type="invalid_json_structure", path=[])
    if malformed == "incomplete":
        diagnostic = dict(category="INCOMPLETE", error_type="max_output_tokens", path=["status"])
    with ctx["factory"]() as session:
        call = session.scalar(select(ExtractionAICall).where(ExtractionAICall.run_id == run_id))
        assert call.error_code == "INVALID_PROVIDER_RESPONSE"
        assert call.output_tokens == 30
        assert call.validation_diagnostics == [diagnostic]
        audit = session.get(ResponseAudit, recognition)
        assert audit.stage == "EQUIPMENT_RECOGNITION"
        assert audit.fatal_diagnostics == [diagnostic]
        assert audit.object_key.startswith("stage1/")
        assert audit_storage.get(audit.object_key).read() == sent[0]
        assert audit.received is None and audit.accepted is None
        assert session.get(StageResult, recognition) is None
        assert session.get(ExtractionWorkUnit, units["ATTRIBUTE_EXTRACTION"]).error_code == (
            "PREREQUISITE_FAILED"
        )
    base = ctx["operation_base"].removesuffix("/extraction")
    detail = client.get(
        f"{base}/documents/{source['revision_document_id']}/extraction/runs/{run_id}"
    )
    assert detail.status_code == 200
    attempt = next(row for row in detail.json()["attempts"] if row["id"] == str(recognition))
    assert attempt["validation_diagnostics"] == [diagnostic]
    assert private not in detail.text and private not in caplog.text


def test_recognition_rejects_response_bound_to_a_different_work_unit(operation_context):
    from powerforge_extraction.models import ExtractionAICall
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    class ForeignResponseProvider:
        def execute(self, request):
            foreign_request = request.model_copy(update={"work_unit_id": uuid4()})
            return FakeExtractionProvider("success").execute(foreign_request)

    ctx = operation_context
    _, _, units = admitted_page(ctx, new_source(ctx, "recognition-binding.pdf"))
    recognition = units["EQUIPMENT_RECOGNITION"]
    assert execute_unit(
        recognition,
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: ForeignResponseProvider(),
    )
    with ctx["factory"]() as session:
        assert session.get(UnitExecution, recognition).provider_request_hash is not None
        assert session.get(StageResult, recognition) is None
        call = session.scalar(
            select(ExtractionAICall).where(ExtractionAICall.work_unit_id == recognition)
        )
        assert call.validation_diagnostics[0]["error_type"] == "request_binding_mismatch"
        assert session.get(ExtractionWorkUnit, units["ATTRIBUTE_EXTRACTION"]).error_code == (
            "PREREQUISITE_FAILED"
        )


def test_equipment_names_are_stable_across_pages_filters_and_pagination(operation_context):
    from powerforge_engineering_model.registry import get_equipment_definition
    from powerforge_extraction.stage_execution import FakeExtractionProvider

    ctx = operation_context
    with pymupdf.open(stream=native_pdf(), filetype="pdf") as page, pymupdf.open() as document:
        document.insert_pdf(page)
        document.insert_pdf(page)
        source = new_source(ctx, "two-page-names.pdf", document.tobytes())
    source["pages"] = [1, 2]
    preparation(ctx, source)
    _, body = reviewed(ctx, [source])
    operation_id = start_operation(ctx, body).json()["id"]
    advance(ctx, operation_id)
    run_id = UUID(detail_operation(ctx, operation_id)["items"][0]["extraction"]["run_id"])
    with ctx["factory"]() as session:
        units = session.scalars(
            select(ExtractionWorkUnit)
            .where(
                ExtractionWorkUnit.run_id == run_id,
                ExtractionWorkUnit.stage == "EQUIPMENT_RECOGNITION",
            )
            .order_by(ExtractionWorkUnit.page_numbers)
        ).all()
    for unit in units:
        assert execute_unit(
            unit.id,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: FakeExtractionProvider("success"),
        )
    path = ctx["operation_base"].removesuffix("/extraction")
    url = f"{path}/documents/{source['revision_document_id']}/extraction/runs/{run_id}/candidates"

    def browse(**params):
        response = client.get(url, params={"view": "groups", **params})
        assert response.status_code == 200, response.text
        return response.json()

    before = browse()
    assert (
        before["equipment_total"],
        before["matching_equipment_total"],
        before["matching_attribute_total"],
    ) == (2, 2, 0)
    display_type = get_equipment_definition("TWO_WINDING_TRANSFORMER").display_name
    assert [item["label"] for item in before["items"]] == [f"{display_type} 1", f"{display_type} 2"]
    assert all(item["matching_attribute_count"] == 0 for item in before["items"])
    assert all(item["matching_identification_count"] == 1 for item in before["items"])
    first = browse(limit=1)
    second = browse(limit=1, cursor=first["next_cursor"])
    assert second["items"] == [before["items"][1]]
    assert browse(search=f"{display_type} 2")["items"] == second["items"]
    assert (
        browse(page_id=str(units[1].execution_metadata["source_page_id"]))["items"]
        == second["items"]
    )
    assert browse(search=display_type)["items"] == before["items"]
    group_id = second["items"][0]["group_id"]
    members = client.get(url, params={"view": "members", "group_id": group_id, "kind": "ATTRIBUTE"})
    assert members.status_code == 200
    assert members.json()["items"] == []
    assert members.json()["identification"]["display_name"] == f"{display_type} 2"


@pytest.mark.parametrize(
    "case", ["wrong-upstream", "all-rejected", "storage-failure", "lease-loss"]
)
def test_attribute_audit_failure_boundaries(operation_context, case):
    from powerforge_ai.extraction import AttributeOutput, ExecutionUsage
    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_document_processing.storage.base import StorageError
    from powerforge_extraction.publication_records import Candidate
    from powerforge_extraction.response_audit import ResponseAudit
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    ctx = operation_context
    source = new_source(ctx, "attribute-audit-boundaries.pdf")
    _, run_id, units = admitted_page(ctx, source)
    attr_id = units["ATTRIBUTE_EXTRACTION"]
    expected_error = (
        "RESPONSE_AUDIT_UNAVAILABLE" if case == "storage-failure" else "INVALID_PROVIDER_RESPONSE"
    )

    class AuditStorage(InMemoryObjectStorage):
        def put(self, key, fileobj, size, content_type):
            if case == "storage-failure":
                raise StorageError("test failure")
            super().put(key, fileobj, size, content_type)
            if case == "lease-loss":
                with ctx["factory"].begin() as session:
                    ExtractionCoordinator(session, ctx["settings"]).cancel(run_id)

    audit_storage = AuditStorage()
    calls = []

    class Provider:
        def execute(self, request):
            calls.append(request.stage)
            if request.stage == "EQUIPMENT_RECOGNITION":
                return FakeExtractionProvider("success").execute(request)
            payload = {}
            if case == "wrong-upstream":
                payload["upstream_hash"] = "f" * 64
            payload["assertions"] = [canonical_attribute(source=None)]
            return AttributeOutput(json.dumps(payload).encode(), ExecutionUsage(), request)

    assert execute_unit(
        units["EQUIPMENT_RECOGNITION"],
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: Provider(),
        audit_storage=audit_storage,
    )
    finished = execute_unit(
        attr_id,
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: Provider(),
        audit_storage=audit_storage,
    )
    assert finished is (case != "lease-loss")
    assert calls == ["EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"]
    with ctx["factory"]() as session:
        stage = session.get(StageResult, attr_id)
        assert session.scalar(select(Candidate.id).where(Candidate.work_unit_id == attr_id)) is None
        attempt = session.get(ExtractionWorkUnit, attr_id)
        audit = session.get(ResponseAudit, attr_id)
        if case == "all-rejected":
            assert stage.payload["assertions"] == [] and attempt.status == "COMPLETED"
            assert (audit.received, audit.accepted, audit.quarantined) == (1, 0, 1)
        else:
            assert stage is None
            if case == "lease-loss":
                assert attempt.status == "CANCELLED" and audit is None
            else:
                assert attempt.status == "FAILED" and attempt.error_code == expected_error
                if case == "storage-failure":
                    assert audit is None
                else:
                    assert audit.received is None and audit.accepted is None


def test_diagnostic_timeout_uses_pinned_lease_and_worker_deadlines(operation_context):
    from extraction_worker.extraction_tasks import execute_work_unit
    from powerforge_extraction.stage_execution import FakeExtractionProvider

    ctx = operation_context
    ctx["settings"].extraction_timeout_seconds = 180
    _, _, units = admitted_page(ctx, new_source(ctx, "diagnostic-timeout.pdf"))
    ctx["settings"].extraction_timeout_seconds = 100
    assert execute_unit(
        units["EQUIPMENT_RECOGNITION"],
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda claim: FakeExtractionProvider("success"),
    )
    with ctx["factory"].begin() as session:
        coordinator = ExtractionCoordinator(session, ctx["settings"])
        key = units["ATTRIBUTE_EXTRACTION"]
        claim = coordinator.claim(key)
        assert claim.profile.timeout_seconds == 180
        unit = session.get(ExtractionWorkUnit, key)
        deadline = session.get(UnitExecution, key).hard_deadline_at
        assert deadline - unit.started_at == timedelta(seconds=195)
        assert coordinator.heartbeat(key, claim.token)
        assert unit.started_at < unit.lease_expires_at <= deadline
        assert 195 < execute_work_unit.soft_time_limit < execute_work_unit.time_limit


@pytest.mark.parametrize("scenario", ["connection-recovers", "lease-expires", "run-lock"])
def test_stage_two_heartbeat_during_provider_io(operation_context, monkeypatch, caplog, scenario):
    from sqlalchemy.exc import OperationalError

    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_extraction.response_audit import ResponseAudit
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    ctx = operation_context
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_lease_seconds = 3 if scenario == "run-lock" else 6
    settings.extraction_max_attempts = 1
    _, run_id, units = admitted_page(ctx, new_source(ctx, "heartbeat.pdf"))
    attr_id = units["ATTRIBUTE_EXTRACTION"]
    provider = FakeExtractionProvider("success")
    audit_storage = InMemoryObjectStorage()

    def execute(unit, adapter):
        return execute_unit(
            unit,
            ctx["factory"],
            ctx["storage"],
            settings,
            lambda _: adapter,
            audit_storage=audit_storage,
        )

    assert execute(units["EQUIPMENT_RECOGNITION"], provider)

    first_renewal = Event()
    advance_clock = Event()
    real_heartbeat = ExtractionCoordinator.heartbeat
    real_now = ExtractionCoordinator.now

    def heartbeat(self, unit_id, token):
        if scenario == "connection-recovers" and unit_id == attr_id and not first_renewal.is_set():
            first_renewal.set()
            raise OperationalError("sensitive SQL", {}, ConnectionError("sensitive credential"))
        return real_heartbeat(self, unit_id, token)

    def db_now(self):
        observed = real_now(self)
        return observed + timedelta(seconds=7) if advance_clock.is_set() else observed

    monkeypatch.setattr(ExtractionCoordinator, "heartbeat", heartbeat)
    monkeypatch.setattr(ExtractionCoordinator, "now", db_now)

    class Adapter:
        def execute(self, request):
            if scenario == "lease-expires":
                advance_clock.set()
            elif scenario == "run-lock":
                with ctx["factory"]() as session:
                    session.execute(
                        select(ExtractionRun.id).where(ExtractionRun.id == run_id).with_for_update()
                    )
                    work = session.get(ExtractionWorkUnit, attr_id)
                    deadline = monotonic() + 8
                    while now(session) <= work.lease_expires_at:
                        assert monotonic() < deadline
                        sleep(0.05)
            else:
                assert first_renewal.wait(10)
                deadline = monotonic() + 12
                while monotonic() < deadline:
                    with ctx["factory"]() as session:
                        work = session.get(ExtractionWorkUnit, attr_id)
                        if now(session) > work.started_at + timedelta(seconds=6):
                            assert work.heartbeat_at > work.started_at
                            assert work.lease_expires_at > now(session)
                            break
                    sleep(0.05)
                else:
                    pytest.fail("The initial lease period did not elapse during provider I/O")
            return provider.execute(request)

    completed = execute(attr_id, Adapter())
    if scenario in {"lease-expires", "run-lock"}:
        assert not completed
        with ctx["factory"].begin() as session:
            coordinator = ExtractionCoordinator(session, settings)
            assert coordinator.reconcile() >= 1
        assert any(
            getattr(record, "lease_action", None) == "publication"
            and getattr(record, "lease_reason", None) == "LEASE_EXPIRED"
            and record.work_unit_id == str(attr_id)
            for record in caplog.records
        )
    else:
        assert completed
        assert any(
            record.message == "extraction heartbeat unavailable"
            and record.work_unit_id == str(attr_id)
            and record.error_class == "OperationalError"
            for record in caplog.records
        )
        assert "sensitive" not in caplog.text
    with ctx["factory"]() as session:
        attempt = session.get(ExtractionWorkUnit, attr_id)
        assert (session.get(StageResult, attr_id) is not None) is completed
        assert (session.get(ResponseAudit, attr_id) is not None) is completed
        if completed:
            assert attempt.status == "COMPLETED"
        else:
            assert attempt.error_code == "EXTRACTION_PROVIDER_OUTCOME_UNKNOWN"
            assert attempt.heartbeat_at == attempt.started_at
            assert (
                len(
                    session.scalars(
                        select(ExtractionWorkUnit).where(
                            ExtractionWorkUnit.run_id == run_id,
                            ExtractionWorkUnit.stage == "ATTRIBUTE_EXTRACTION",
                        )
                    ).all()
                )
                == 1
            )


@pytest.mark.parametrize("fault", ["missing-audit", "store-failure", "stale-lease"])
def test_recognition_audit_is_atomic(operation_context, monkeypatch, fault):
    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_document_processing.storage.base import StorageError
    from powerforge_extraction import response_audit
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    ctx = operation_context
    ctx["settings"].extraction_use_fake_provider = False
    _, run_id, units = admitted_page(ctx, new_source(ctx, "recognition-audit.pdf"))

    class AuditStorage(InMemoryObjectStorage):
        def put(self, key, fileobj, size, content_type):
            if fault == "store-failure":
                raise StorageError("Audit unavailable")
            super().put(key, fileobj, size, content_type)
            if fault == "stale-lease":
                with ctx["factory"].begin() as session:
                    ExtractionCoordinator(session, ctx["settings"]).cancel(run_id)

    if fault == "missing-audit":
        monkeypatch.setattr(response_audit, "record_audit", lambda *_: None)
    recognition = units["EQUIPMENT_RECOGNITION"]
    assert execute_unit(
        recognition,
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: FakeExtractionProvider("success"),
        audit_storage=AuditStorage(),
    ) is (fault != "stale-lease")
    with ctx["factory"]() as session:
        assert session.get(response_audit.ResponseAudit, recognition) is None
        assert session.get(StageResult, recognition) is None
        assert session.get(ExtractionWorkUnit, recognition).status == (
            "CANCELLED" if fault == "stale-lease" else "FAILED"
        )


@pytest.mark.parametrize("stage", ["EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"])
@pytest.mark.parametrize("late", [False, True])
def test_publication_near_and_past_coordinator_deadline(
    operation_context, monkeypatch, caplog, stage, late
):
    from dataclasses import replace

    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_extraction.publication_records import Fragment
    from powerforge_extraction.response_audit import ResponseAudit
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult

    ctx = operation_context
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_timeout_seconds = 100
    settings.extraction_lease_seconds = 30
    _, _, units = admitted_page(ctx, new_source(ctx, "publication-deadline.pdf"))
    store = InMemoryObjectStorage()
    provider = FakeExtractionProvider("success")

    def execute(unit_id, factory):
        return execute_unit(
            unit_id, ctx["factory"], ctx["storage"], settings, factory, audit_storage=store
        )

    if stage == "ATTRIBUTE_EXTRACTION":
        assert execute(units["EQUIPMENT_RECOGNITION"], lambda _: provider)

    unit_id = units[stage]
    offset = 3
    original_now = ExtractionCoordinator.now
    monkeypatch.setattr(
        ExtractionCoordinator,
        "now",
        lambda coordinator: original_now(coordinator) + timedelta(seconds=offset),
    )

    class SlowProvider:
        def __init__(self, claim):
            self.claim = claim

        def execute(self, request):
            nonlocal offset
            for heartbeat_offset in range(13, 104, 10):
                offset = heartbeat_offset
                with ctx["factory"].begin() as session:
                    assert ExtractionCoordinator(session, settings).heartbeat(
                        unit_id, self.claim.token
                    )
            offset = 119 if late else 103
            result = provider.execute(request)
            if stage == "ATTRIBUTE_EXTRACTION":
                result = replace(
                    result,
                    output_text=json.dumps(
                        {
                            "assertions": [canonical_attribute()],
                        }
                    ).encode(),
                )
            else:
                payload = json.loads(result.output_text)
                payload["equipment"][0]["type_locations"] = [
                    {"kind": "PAGE", "basis": "Printed equipment schedule"}
                ]
                result = replace(result, output_text=json.dumps(payload).encode())
            return result

    assert execute(unit_id, SlowProvider) is not late
    if late:
        assert any(
            getattr(record, "lease_reason", None) == "HARD_DEADLINE" for record in caplog.records
        )
    with ctx["factory"]() as session:
        attempt = session.get(ExtractionWorkUnit, unit_id)
        delivery = session.get(UnitExecution, unit_id)
        assert delivery.hard_deadline_at - attempt.started_at == timedelta(seconds=115)
        assert (session.get(ResponseAudit, unit_id) is not None) is not late
        assert (session.get(StageResult, unit_id) is not None) is not late
        fragment = session.scalar(select(Fragment).where(Fragment.work_unit_id == unit_id))
        assert (fragment is not None) is not late
        if not late:
            assert fragment.localization == (
                "PAGE_REPORTED" if stage == "EQUIPMENT_RECOGNITION" else "PAGE_REPORTED"
            )
            assert attempt.finished_at < delivery.hard_deadline_at
            assert attempt.output_counts["candidates"] == 1
            expected_ready = delivery.available_at
            if stage == "ATTRIBUTE_EXTRACTION":
                parent = session.get(ExtractionWorkUnit, units["EQUIPMENT_RECOGNITION"])
                expected_ready = max(expected_ready, parent.finished_at)
            assert attempt.performance["queue_wait_ms"] == (
                (attempt.started_at - expected_ready) // timedelta(milliseconds=1)
            )


def test_recognition_image_binding_rejects_foreign_dispatch(operation_context):
    from powerforge_extraction.provider_body import dispatch_hash
    from powerforge_extraction.recognition import ImageRecognitionResult
    from powerforge_extraction.stage_execution import StageResult, request_for, store_result

    ctx = operation_context
    source = new_source(ctx, "recognition-image-binding.pdf")
    preparation(ctx, source)
    _, body = reviewed(ctx, [source])
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    operation_id = reply.json()["id"]
    advance(ctx, operation_id)
    run_id = UUID(detail_operation(ctx, operation_id)["items"][0]["extraction"]["run_id"])
    with ctx["factory"].begin() as session:
        unit_id = session.scalar(
            select(ExtractionWorkUnit.id).where(
                ExtractionWorkUnit.run_id == run_id,
                ExtractionWorkUnit.stage == "EQUIPMENT_RECOGNITION",
            )
        )
        claim = ExtractionCoordinator(session, ctx["settings"]).claim(unit_id)
        assert claim is not None

    wire, request, pinned = request_for(ctx["factory"], ctx["storage"], claim)
    assert wire.page.readings and request.text is None
    assert request.image == pinned.image
    with ctx["factory"].begin() as session:
        coordinator = ExtractionCoordinator(session, ctx["settings"])
        coordinator.mark_provider_started(unit_id, claim.token, request, wire=wire)

    with ctx["factory"].begin() as session:
        unit = session.get(ExtractionWorkUnit, unit_id)
        delivery = session.get(UnitExecution, unit_id)
        assert delivery.provider_request_hash == dispatch_hash(request)
        result = ImageRecognitionResult(page_context_hash=wire.page_context_hash, equipment=())
        for update in ({"work_unit_id": uuid4()}, {"instructions": "altered prompt"}):
            with pytest.raises(ValueError, match="authorized attempt|dispatched request"):
                store_result(
                    session,
                    unit,
                    pinned.snapshot,
                    wire,
                    result,
                    (),
                    request.model_copy(update=update),
                )
        assert session.get(StageResult, unit_id) is None


@pytest.mark.parametrize("case", ["malformed", "incomplete", "foreign", "expired", "storage"])
def test_recognition_admission_audit_uses_the_fenced_dispatch_receipt(operation_context, case):
    from hashlib import sha256

    from powerforge_ai.extraction import (
        ErrorCode,
        ExecutionUsage,
        ProviderFailure,
        RecognitionOutput,
        ValidationIssue,
    )
    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_extraction.errors import LeaseLost
    from powerforge_extraction.execution import _admit_recognition_output
    from powerforge_extraction.provider_body import dispatch_hash
    from powerforge_extraction.response_audit import ResponseAudit
    from powerforge_extraction.stage_execution import StageResult, request_for

    ctx = operation_context
    _, _, units = admitted_page(ctx, new_source(ctx, "recognition-admission-audit.pdf"))
    unit_id = units["EQUIPMENT_RECOGNITION"]
    with ctx["factory"].begin() as session:
        claim = ExtractionCoordinator(session, ctx["settings"]).claim(unit_id)
        assert claim is not None

    wire, request, _ = request_for(ctx["factory"], ctx["storage"], claim)
    with ctx["factory"].begin() as session:
        ExtractionCoordinator(session, ctx["settings"]).mark_provider_started(
            unit_id, claim.token, request, wire=wire
        )

    store = InMemoryObjectStorage()
    usage = ExecutionUsage(input_tokens=99, output_tokens=4)
    raw = b'{"equipment":[{"type":"private manufacturer identifier"}]}'
    if case == "incomplete":
        raw = b'{"equipment":[]}'
    failure = (
        ProviderFailure(
            ErrorCode.INVALID,
            usage,
            diagnostics=(ValidationIssue(category="INCOMPLETE", error_type="max_output_tokens"),),
        )
        if case == "incomplete"
        else None
    )
    supplied = (
        request.model_copy(update={"work_unit_id": uuid4()}) if case == "foreign" else request
    )
    output = RecognitionOutput(raw, usage, supplied, failure)

    if case == "storage":
        store.fail_on("put")
    if case in {"foreign", "storage"}:
        with pytest.raises(ProviderFailure) as raised:
            _admit_recognition_output(wire, request, output, usage, store, claim)
        assert raised.value.code == (ErrorCode.INVALID if case == "foreign" else ErrorCode.AUDIT)
        assert store.objects == {}
        with ctx["factory"]() as session:
            assert session.get(ResponseAudit, unit_id) is None
            assert session.get(StageResult, unit_id) is None
        return

    admission, audit = _admit_recognition_output(wire, request, output, usage, store, claim)
    assert admission.result is None and admission.fatal
    assert all("private" not in issue.model_dump_json() for issue in admission.fatal)
    (key,) = store.objects
    assert store.objects[key].data == raw
    assert key.startswith(f"stage1/{claim.profile.response_audit_retention_days}d/{unit_id}/")

    if case == "expired":
        with ctx["factory"].begin() as session:
            session.get(ExtractionWorkUnit, unit_id).lease_expires_at = now(session) - timedelta(
                seconds=1
            )
        with pytest.raises(LeaseLost), ctx["factory"].begin() as session:
            ExtractionCoordinator(session, ctx["settings"]).fail(
                unit_id, claim.token, ErrorCode.INVALID, usage, audit=audit
            )
        with ctx["factory"]() as session:
            assert session.get(ResponseAudit, unit_id) is None
            assert session.get(StageResult, unit_id) is None
        return

    # A body replacement after transport cannot bind a failed audit either.
    with pytest.raises(ValueError, match="dispatched request"), ctx["factory"].begin() as session:
        altered = (wire, audit[1], None, request.model_copy(update={"instructions": "changed"}))
        ExtractionCoordinator(session, ctx["settings"]).fail(
            unit_id, claim.token, ErrorCode.INVALID, usage, audit=altered
        )
    with ctx["factory"].begin() as session:
        ExtractionCoordinator(session, ctx["settings"]).fail(
            unit_id, claim.token, ErrorCode.INVALID, usage, diagnostics=admission.fatal, audit=audit
        )
    with ctx["factory"]() as session:
        record = session.get(ResponseAudit, unit_id)
        assert record.request_hash == dispatch_hash(request)
        assert record.object_key == key
        assert (record.output_sha256, record.output_bytes) == (sha256(raw).hexdigest(), len(raw))
        assert record.fatal_diagnostics == [
            issue.model_dump(mode="json") for issue in admission.fatal
        ]
        assert record.received is None and record.accepted is None and record.quarantined == 0
        assert session.get(ExtractionWorkUnit, unit_id).status == "FAILED"
        assert session.get(StageResult, unit_id) is None


@pytest.mark.parametrize(
    "mutation",
    [
        None,
        "empty",
        "truncated",
        "audit",
        "audit_missing",
        "audit_mismatch",
        "stale",
        "type",
        "tag",
        "reference",
        "version",
        "region",
        "basis",
        "two_missing",
        "thirteen",
        "tag_role",
        "order",
        "candidate",
        "fragment",
        "foreign_image",
        "foreign_page",
        "fragment_role",
        "fragment_order",
        "foreign_parent",
        "parent_cycle",
        "self_parent_without_evidence",
        "missing_candidate",
        "missing_fragment",
    ],
)
def test_canonical_recognition_persistence(operation_context, mutation):
    from contextlib import nullcontext
    from time import perf_counter_ns

    from powerforge_ai.extraction import ExecutionUsage
    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_extraction.errors import LeaseLost
    from powerforge_extraction.identities import identity_hash
    from powerforge_extraction.performance import AttemptPerformance, active_performance
    from powerforge_extraction.provider_body import dispatch_hash
    from powerforge_extraction.publication import build_publication
    from powerforge_extraction.publication_records import Candidate, Fragment, publish
    from powerforge_extraction.recognition import ImageRecognitionResult
    from powerforge_extraction.recognition_admission import admit_recognition
    from powerforge_extraction.response_audit import ResponseAudit, record_audit, retain_output
    from powerforge_extraction.stage_execution import StageResult, request_for

    ctx = operation_context
    if mutation in {"audit", "audit_missing", "audit_mismatch"}:
        ctx["settings"].extraction_use_fake_provider = False
    selected = new_source(ctx, "canonical-recognition.pdf")
    _, run_id, units = admitted_page(ctx, selected)
    unit_id = units["EQUIPMENT_RECOGNITION"]
    with ctx["factory"].begin() as session:
        claim = ExtractionCoordinator(session, ctx["settings"]).claim(unit_id)
        assert claim is not None

    wire, request, source = request_for(ctx["factory"], ctx["storage"], claim)
    with ctx["factory"].begin() as session:
        ExtractionCoordinator(session, ctx["settings"]).mark_provider_started(
            unit_id, claim.token, request, wire=wire
        )

    box = {
        "kind": "REGION",
        "region": {
            "x": "0.9999999999999999",
            "y": "0",
            "width": "0.0000000000000001",
            "height": "1",
        },
    }
    payload = {
        "equipment": []
        if mutation == "empty"
        else [
            {
                "type": "LV_BREAKER",
                "tag": "CB-01a",
                "type_locations": [box, {"kind": "PAGE", "basis": "Printed equipment schedule"}]
                + [None] * 10,
                "tag_locations": [],
            }
        ]
    }
    if mutation == "truncated":
        payload["equipment"] = [
            {
                "type": "LV_BREAKER",
                "tag": None,
                "type_locations": [None] if i % 2 else [],
                "tag_locations": [box],
            }
            for i in range(128)
        ]
    raw = json.dumps(payload).encode()
    admission = admit_recognition(wire, raw)
    result = admission.result
    expected = build_publication(wire, result)
    store = InMemoryObjectStorage()
    retained = retain_output(
        store,
        unit_id,
        claim.profile.response_audit_retention_days,
        raw,
        datetime.now(UTC),
        wire.stage,
    )
    audit = (wire, retained, None, request)
    if mutation == "audit_mismatch":
        audit = (wire, retained, None, request.model_copy(update={"instructions": "changed"}))

    success = mutation in {None, "empty", "audit", "truncated"}
    error = (
        LeaseLost
        if mutation == "stale"
        else ValueError
        if mutation == "audit_mismatch"
        else DBAPIError
    )
    perf = AttemptPerformance(
        recognition_occurrences=len(result.equipment),
        recognition_missing_locations=admission.missing_locations,
        recognition_invalid_locations=admission.invalid_locations,
        recognition_ineligible_locations=admission.ineligible_locations,
        recognition_diagnostics_omitted=admission.omitted_diagnostics,
    )
    token = active_performance.set(perf)
    try:
        with nullcontext() if success else pytest.raises(error), ctx["factory"].begin() as session:
            coordinator = ExtractionCoordinator(session, ctx["settings"])
            if mutation in {
                None,
                "empty",
                "audit",
                "truncated",
                "audit_missing",
                "audit_mismatch",
                "stale",
            }:
                coordinator.complete_stage(
                    unit_id,
                    uuid4() if mutation == "stale" else claim.token,
                    wire,
                    result,
                    ExecutionUsage(),
                    expected,
                    request=request,
                    audit=audit if mutation in {"audit", "audit_mismatch"} else None,
                    recognition_diagnostics=admission.diagnostics,
                    attempt_start=perf_counter_ns(),
                )
            else:
                # Bypass Python result validation to exercise PostgreSQL's own guards.
                _, unit, _ = coordinator._authorized(unit_id, claim.token, action="publication")
                record_audit(session, unit, *audit)
                body = result.model_dump(mode="json")
                item = body["equipment"][0]
                fragments = item["evidence"]
                if mutation == "type":
                    item["registry_type"] = "UNSUPPORTED"
                if mutation == "tag":
                    item["tag"] = "\u2000CB-01a"
                if mutation == "reference":
                    item["local_ref"] = "equipment-2"
                if mutation == "version":
                    body["version"] = "phase-6r-v1"
                if mutation == "region":
                    fragments[0]["region"]["width"] = "0.00000000000000001"
                if mutation == "basis":
                    fragments[1]["basis"] = "\u2000"
                if mutation == "two_missing":
                    fragments[0] = {
                        "kind": "UNRESOLVED",
                        "role": "EQUIPMENT",
                        "reason_code": "MISSING_TYPE_LOCATION",
                    }
                if mutation == "thirteen":
                    fragments[-1]["reason_code"] = "INVALID_RECOGNITION_LOCATOR"
                if mutation in {"foreign_parent", "parent_cycle", "self_parent_without_evidence"}:
                    item["parent_ref"] = (
                        "equipment-99" if mutation == "foreign_parent" else "equipment-1"
                    )
                    if mutation != "self_parent_without_evidence":
                        fragments[-2] = fragments[-1]
                        fragments[-1] = {
                            "kind": "PAGE",
                            "role": "PARENT",
                            "basis": "Printed relationship",
                        }
                if mutation == "tag_role":
                    item["tag"] = None
                if mutation == "order":
                    fragments.insert(0, fragments.pop())
                stage = StageResult(
                    work_unit_id=unit.id,
                    run_id=run_id,
                    document_page_id=uuid4()
                    if mutation == "foreign_page"
                    else wire.page.owner.document_page_id,
                    stage=wire.stage,
                    outcome="RESULT",
                    page_context_hash=wire.page_context_hash,
                    request_hash=dispatch_hash(request),
                    result_hash=identity_hash(body),
                    payload=body,
                    diagnostics=[],
                )
                session.add(stage)
                session.flush()
                if mutation == "candidate":
                    expected[0].fields["tag"] = "Wrong candidate tag"
                if mutation == "fragment":
                    expected[0].evidence[1]["page_basis"] = "Wrong evidence"
                if mutation == "fragment_role":
                    expected[0].evidence[0]["role"] = "TAG"
                if mutation == "fragment_order":
                    expected[0].evidence[0], expected[0].evidence[1] = (
                        expected[0].evidence[1],
                        expected[0].evidence[0],
                    )
                if mutation == "missing_fragment":
                    expected[0].evidence.pop()
                publish(
                    session,
                    stage,
                    uuid4() if mutation == "foreign_image" else wire.page.page_image_id,
                    [] if mutation == "missing_candidate" else expected,
                )
                unit.status, unit.finished_at = "COMPLETED", now(session)
                session.flush()
    finally:
        active_performance.reset(token)

    with ctx["factory"]() as session:
        stage = session.get(StageResult, unit_id)
        assert (stage is not None) == success
        assert (session.get(ResponseAudit, unit_id) is not None) == (mutation == "audit")
        candidates = list(
            session.scalars(select(Candidate).where(Candidate.work_unit_id == unit_id))
        )
        fragments = list(
            session.scalars(
                select(Fragment).where(Fragment.work_unit_id == unit_id).order_by(Fragment.ordinal)
            )
        )
        if mutation == "truncated":
            assert len(candidates) == len(fragments) == 128
            assert len(stage.diagnostics) == 128
            assert stage.diagnostics[-1] == {"code": "DIAGNOSTIC_LIMIT", "omitted": 129}
            counts = session.get(ExtractionWorkUnit, unit_id).performance
            assert counts["recognition_missing_locations"] == 64
            assert counts["recognition_invalid_locations"] == 64
            assert counts["recognition_ineligible_locations"] == 128
            return
        assert len(candidates) == int(success and mutation != "empty")
        assert len(fragments) == (13 if candidates else 0)
        if success:
            assert ImageRecognitionResult.model_validate_json(json.dumps(stage.payload)) == result
        if candidates:
            assert fragments[0].region == box["region"]
            assert fragments[1].page_basis == "Printed equipment schedule"
            assert fragments[12].reason_code == "MISSING_TAG_LOCATION"
            assert all(f.candidate_id == candidates[0].id for f in fragments)
            assert (
                session.get(ExtractionWorkUnit, unit_id).performance[
                    "recognition_invalid_locations"
                ]
                == 10
            )

    if mutation is None:
        root = ctx["operation_base"].removesuffix("/extraction")
        path = f"{root}/documents/{selected['revision_document_id']}/extraction"
        groups = client.get(
            f"{path}/runs/{run_id}/candidates", params={"view": "groups", "search": "cb-01a"}
        )
        assert groups.status_code == 200, groups.text
        (group,) = groups.json()["items"]
        assert group["tag"] == "CB-01a" and group["label"] == "CB-01a"
        page_evidence = client.get(f"{path}/evidence/{fragments[1].id}")
        assert page_evidence.status_code == 200, page_evidence.text
        evidence = page_evidence.json()
        assert evidence["localization"] == "PAGE_REPORTED"
        assert evidence["page_basis"] == "Printed equipment schedule"
        assert "region" not in evidence
        region_evidence = client.get(f"{path}/evidence/{fragments[0].id}")
        assert region_evidence.status_code == 200, region_evidence.text
        assert region_evidence.json()["region"] == box["region"]


def test_empty_reextraction_keeps_earlier_candidates_under_their_own_run(operation_context):
    from powerforge_extraction.stage_execution import FakeExtractionProvider

    ctx = operation_context
    source = new_source(ctx, "successful-empty-reextract.pdf")
    _, earlier, units = admitted_page(ctx, source)

    def finish(ids, scenario):
        for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
            unit_id = ids[stage]
            wait_for_availability(ctx, unit_id)
            assert execute_unit(
                unit_id,
                ctx["factory"],
                ctx["storage"],
                ctx["settings"],
                lambda _: FakeExtractionProvider(scenario),
            )

    finish(units, "success")
    _, body = reviewed(ctx, [source], mode="reextract")
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    operation = reply.json()["id"]
    advance(ctx, operation)
    latest = UUID(detail_operation(ctx, operation)["items"][0]["extraction"]["run_id"])
    assert latest != earlier
    with ctx["factory"]() as session:
        ids = {
            unit.stage: unit.id
            for unit in session.scalars(
                select(ExtractionWorkUnit).where(ExtractionWorkUnit.run_id == latest)
            )
        }
    finish(ids, "empty")
    register = client.get(
        ctx["operation_base"] + "/status",
        params={"revision_document_ids": source["revision_document_id"]},
    )
    assert register.status_code == 200, register.text
    (row,) = register.json()["items"]
    assert row["extraction"]["latest_attempt"]["id"] == str(latest)
    assert row["extraction"]["latest_attempt"]["recognition_empty"] is True
    assert row["extraction"]["effective_result"]["id"] == str(latest)
    assert row["extraction"]["previous_populated_result"]["id"] == str(earlier)
    base = ctx["operation_base"].removesuffix("/extraction")
    path = f"{base}/documents/{source['revision_document_id']}/extraction/runs"
    latest_reply = client.get(f"{path}/{latest}")
    assert latest_reply.status_code == 200
    assert not latest_reply.json()["can_browse_candidates"]
    assert {item["stage_outcome"] for item in latest_reply.json()["attempts"]} == {
        "RESULT",
        "NO_ELIGIBLE_ATTRIBUTES",
    }
    assert client.get(f"{path}/{latest}/candidates").json()["items"] == []
    assert client.get(f"{path}/{earlier}/candidates").json()["total"] == 1


@pytest.mark.parametrize("boundary", ["preview", "admission"])
def test_recognition_cutover_rejects_incompatible_database_before_admission(
    operation_context, boundary
):
    from powerforge_extraction.errors import ExtractionConflict
    from powerforge_extraction.operation_plan import OperationSelection, preview_operation
    from powerforge_extraction.operations import admit_operation

    ctx = operation_context
    source = new_source(ctx, "incompatible-database-head.pdf")
    _, body = reviewed(ctx, [source])
    selection = OperationSelection.model_validate(body["selection"])
    scope = (UUID(ctx["project_id"]), UUID(ctx["revision_id"]))
    with ctx["factory"]() as session:
        session.execute(
            text("UPDATE alembic_version SET version_num='6r_0014n_recognition_persistence'")
        )
        with pytest.raises(ExtractionConflict, match="canonical Stage 2 publication database head"):
            if boundary == "preview":
                preview_operation(session, ctx["settings"], *scope, selection)
            else:
                admit_operation(
                    session,
                    ctx["settings"],
                    *scope,
                    UUID(body["request_key"]),
                    body["review_hash"],
                    selection,
                )
        assert (
            session.scalar(
                select(ExtractionOperation.id).where(ExtractionOperation.revision_id == scope[1])
            )
            is None
        )
        session.rollback()


def test_recognition_cutover_requires_a_new_preview_after_profile_change(
    operation_context, monkeypatch
):
    from powerforge_extraction import extraction_profile

    ctx = operation_context
    source = new_source(ctx, "obsolete-recognition-preview.pdf")
    with monkeypatch.context() as outdated:
        outdated.setattr(extraction_profile, "OCCURRENCE_IDENTITY_POLICY", "retired-ordinal")
        _, obsolete = reviewed(ctx, [source])
    rejected = start_operation(ctx, obsolete)
    assert rejected.status_code == 409, rejected.text
    assert not ctx["delivery"].ids
    _, current = reviewed(ctx, [source])
    assert start_operation(ctx, current).status_code == 202


@pytest.mark.parametrize("incompatible", ["head", "profile"])
@pytest.mark.parametrize("boundary", ["claim", "retry", "retry_active", "dispatch", "publication"])
def test_recognition_cutover_rejects_incompatible_execution(
    operation_context, monkeypatch, incompatible, boundary
):
    from datetime import datetime

    from powerforge_ai.extraction import ErrorCode, ExecutionUsage
    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_extraction import extraction_profile
    from powerforge_extraction.errors import ExtractionConflict
    from powerforge_extraction.publication import build_publication
    from powerforge_extraction.publication_records import Candidate
    from powerforge_extraction.recognition_admission import admit_recognition
    from powerforge_extraction.response_audit import ResponseAudit, retain_output
    from powerforge_extraction.stage_execution import (
        FakeExtractionProvider,
        StageResult,
        request_for,
    )

    ctx = operation_context
    _, run_id, units = admitted_page(ctx, new_source(ctx, "incompatible-recognition.pdf"))
    unit_id = units["EQUIPMENT_RECOGNITION"]
    if boundary != "claim":
        with ctx["factory"].begin() as session:
            claim = ExtractionCoordinator(session, ctx["settings"]).claim(unit_id)
            assert claim is not None
    if boundary in {"dispatch", "publication"}:
        wire, request, source = request_for(ctx["factory"], ctx["storage"], claim)
        output = FakeExtractionProvider("success").execute(request)
        admitted = admit_recognition(wire, output.output_text)
        observations = build_publication(wire, admitted.result)
    if boundary == "publication":
        with ctx["factory"].begin() as session:
            ExtractionCoordinator(session, ctx["settings"]).mark_provider_started(
                unit_id, claim.token, request, wire=wire
            )
        retained = retain_output(
            InMemoryObjectStorage(),
            unit_id,
            claim.profile.response_audit_retention_days,
            output.output_text,
            datetime.now(UTC),
            wire.stage,
        )
        audit = (wire, retained, None, request)
    if boundary == "retry":
        with ctx["factory"].begin() as session:
            ExtractionCoordinator(session, ctx["settings"]).fail(
                unit_id, claim.token, ErrorCode.INVALID
            )

    with ctx["factory"]() as session:
        if incompatible == "head":
            session.execute(
                text("UPDATE alembic_version SET version_num='6r_0014n_recognition_persistence'")
            )
        else:
            # Simulate a binary upgrade from the previously pinned resource identity.
            monkeypatch.setattr(
                extraction_profile, "OCCURRENCE_IDENTITY_POLICY", "successor-ordinal"
            )
        coordinator = ExtractionCoordinator(session, ctx["settings"])
        expected = (
            "canonical Stage 2 publication database head"
            if incompatible == "head"
            else ("Pinned extraction resources")
        )
        if boundary == "claim":
            assert coordinator.claim(unit_id) is None
        elif boundary in {"retry", "retry_active"}:
            with pytest.raises(ExtractionConflict, match=expected):
                coordinator.retry(run_id)
        elif boundary == "dispatch":
            with pytest.raises(ValueError, match=expected):
                coordinator.mark_provider_started(unit_id, claim.token, request, wire=wire)
        else:
            with pytest.raises(ValueError, match=expected):
                coordinator.complete_stage(
                    unit_id,
                    claim.token,
                    wire,
                    admitted.result,
                    ExecutionUsage(),
                    observations,
                    audit=audit,
                    request=request,
                )
        assert session.get(StageResult, unit_id) is None
        assert session.get(ResponseAudit, unit_id) is None
        assert session.scalar(select(Candidate.id).where(Candidate.work_unit_id == unit_id)) is None
        if boundary != "publication":
            assert session.get(UnitExecution, unit_id).provider_started_at is None
        session.rollback()


@pytest.mark.parametrize("phase", ["queued", "preparing", "admitted"])
def test_cancel_document_in_batch_preserves_other_work(operation_context, phase):
    from powerforge_extraction.stage_execution import FakeExtractionProvider

    ctx = operation_context
    ctx["settings"].extraction_operation_max_concurrent_documents = 2
    first = new_source(ctx, f"{phase}-cancel.pdf")
    second = new_source(ctx, f"{phase}-keep.pdf", native_pdf().replace(b"%%EOF", b"% keep\n%%EOF"))
    preparation(ctx, second)
    if phase == "admitted":
        preparation(ctx, first)
    _, body = reviewed(ctx, [first, second])
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    operation_id = reply.json()["id"]
    if phase != "queued":
        advance(ctx, operation_id)
        advance(ctx, operation_id)

    selected = first["revision_document_id"]
    other = second["revision_document_id"]
    item_path = ctx["operation_base"] + f"/operations/{operation_id}/items/{selected}/cancel"

    def items():
        return {
            item["revision_document_id"]: item
            for item in detail_operation(ctx, operation_id)["items"]
        }

    foreign = ctx["operation_base"] + f"/operations/{operation_id}/items/{uuid4()}/cancel"
    assert client.post(foreign).status_code == 404
    original = items()[selected]
    child = original["extraction"]["run_id"]
    assert bool(child) is (phase == "admitted")
    layout_id = original["layout"]["run_id"]
    assert bool(layout_id) is (phase == "preparing")
    for _ in range(2):
        reply = client.post(item_path)
        assert reply.status_code == 200, reply.text
        assert not reply.json()["cancel_requested"]
    advance(ctx, operation_id)
    actual = items()
    assert actual[selected]["status"] == "CANCELLED"
    assert not actual[selected]["can_cancel"]
    assert actual[selected]["extraction"]["run_id"] == child
    assert actual[other]["status"] != "CANCELLED"
    assert actual[other]["extraction"]["run_id"]
    kept_run = UUID(actual[other]["extraction"]["run_id"])
    with ctx["factory"]() as session:
        if layout_id:
            assert session.get(ExtractionRun, UUID(layout_id)).status == "PENDING"
        if child:
            assert session.get(ExtractionRun, UUID(child)).status == "CANCELLED"
        units = list(
            session.scalars(
                select(ExtractionWorkUnit)
                .where(ExtractionWorkUnit.run_id == kept_run)
                .order_by(ExtractionWorkUnit.stage.desc())
            )
        )
    for unit in units:
        assert execute_unit(
            unit.id,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: FakeExtractionProvider("success"),
        )
    assert items()[other]["status"] == "COMPLETED"


def test_document_retry_resumes_failed_preparation_without_admitting_a_new_run(operation_context):
    from powerforge_ai.extraction import ErrorCode
    from powerforge_extraction.enrichment_profiles import PURPOSE

    ctx = operation_context
    source = new_source(ctx, "retry-preparation.pdf")
    _, body = reviewed(ctx, [source])
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    operation_id = reply.json()["id"]
    advance(ctx, operation_id)
    item = detail_operation(ctx, operation_id)["items"][0]
    layout_id = UUID(item["layout"]["run_id"])
    assert item["extraction"]["run_id"] is None
    with ctx["factory"]() as session:
        unit_id = session.scalar(
            select(ExtractionWorkUnit.id).where(ExtractionWorkUnit.run_id == layout_id)
        )
    wait_for_availability(ctx, unit_id)
    with ctx["factory"].begin() as session:
        coordinator = ExtractionCoordinator(session, ctx["settings"])
        claim = coordinator.claim(unit_id, purpose=PURPOSE)
        assert claim is not None
        coordinator.fail(unit_id, claim.token, ErrorCode.INVALID)
    detail = detail_operation(ctx, operation_id)["items"][0]
    assert detail["status"] == "FAILED"
    assert detail["layout"]["can_retry"]
    response = client.post(
        ctx["operation_base"] + f"/operations/{operation_id}/retry",
        json={"revision_document_id": source["revision_document_id"], "step": "auto"},
    )
    assert response.status_code == 202, response.text
    item = response.json()["items"][0]
    assert item["layout"]["run_id"] == str(layout_id)
    assert item["layout"]["attempts"] == detail["layout"]["attempts"] + 2
    assert item["extraction"]["run_id"] is None


def test_group_totals_count_shared_and_unassigned_assertions_once(operation_context):
    from dataclasses import replace

    from powerforge_extraction.stage_execution import FakeExtractionProvider

    ctx = operation_context
    source = new_source(ctx, "distinct-group-assertions.pdf")
    _, run_id, units = admitted_page(ctx, source)
    fake = FakeExtractionProvider("success")

    class Fixture:
        def execute(self, request):
            result = fake.execute(request)
            if request.stage == "EQUIPMENT_RECOGNITION":
                equipment = json.loads(result.output_text)["equipment"][0]
                payload = {"equipment": [equipment, equipment]}
            else:
                payload = {
                    "assertions": [
                        canonical_attribute(
                            owner_mode="SHARED", owner_refs=["equipment-1", "equipment-2"]
                        ),
                        canonical_attribute(owner_mode="UNASSIGNED", owner_refs=[]),
                        canonical_attribute(
                            attribute_key="secondary_voltage",
                            proposal={"value": "120", "unit": "V"},
                            source={"kind": "LITERAL", "expression": "120 V"},
                        ),
                        canonical_attribute(
                            attribute_key="secondary_voltage",
                            owner_mode="UNASSIGNED",
                            owner_refs=[],
                            proposal={"value": "240", "unit": "V"},
                            source={"kind": "LITERAL", "expression": "240 V"},
                        ),
                    ]
                }
            return replace(result, output_text=json.dumps(payload).encode())

    for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
        unit = units[stage]
        assert execute_unit(
            unit, ctx["factory"], ctx["storage"], ctx["settings"], lambda _: Fixture()
        )
    path = ctx["operation_base"].removesuffix("/extraction")
    url = f"{path}/documents/{source['revision_document_id']}/extraction/runs/{run_id}/candidates"

    def browse(**params):
        response = client.get(url, params={"view": "groups", "limit": 1, **params})
        assert response.status_code == 200, response.text
        return response.json()

    page = browse()
    assert page["total"] == 3
    assert page["equipment_total"] == page["matching_equipment_total"] == 2
    assert page["matching_attribute_total"] == 4
    assert page["matching_equipment_by_type"] == {"TWO_WINDING_TRANSFORMER": 2}
    next_page = browse(cursor=page["next_cursor"])
    assert next_page["matching_attribute_total"] == 4
    unassigned = browse(owner_mode="UNASSIGNED", origin="EXTRACTED", search="600 v")
    assert unassigned["matching_equipment_total"] == 0
    assert unassigned["matching_attribute_total"] == 1
    assert unassigned["items"][0]["group_id"] == "unassigned"
    shared = browse(owner_mode="SHARED")
    assert shared["matching_equipment_total"] == 2 and shared["matching_attribute_total"] == 1
    hits = browse(search="600 v")
    assert (hits["matching_equipment_total"], hits["matching_attribute_total"]) == (2, 3)
    assert browse(search="600 v", cursor=hits["next_cursor"])["matching_attribute_total"] == 3
    first, second = hits["items"][0], browse(search="600 v", cursor=hits["next_cursor"])["items"][0]
    group = next(row["group_id"] for row in (first, second) if row["matching_attribute_count"] == 2)

    def member_keys(**filters):
        reply = client.get(url, params={"view": "members", "group_id": group, **filters})
        assert reply.status_code == 200, reply.text
        return {row["attribute_key"] for row in reply.json()["items"] if row["kind"] == "ATTRIBUTE"}

    assert member_keys(search="600 v") == {"primary_voltage", "secondary_voltage"}
    assert member_keys(search="600 v", owner_mode="SHARED") == {"primary_voltage"}
    assert browse(search="600 v", owner_mode="SHARED")["matching_attribute_total"] == 1
    assert browse(search="600 v", owner_mode="INDIVIDUAL")["matching_attribute_total"] == 1


def test_batch_cancel_preserves_completed_reuse_review_in_run_logs(operation_context):
    from powerforge_extraction.stage_execution import FakeExtractionProvider

    ctx = operation_context
    completed, processing, waiting = sorted(
        (new_source(ctx, f"batch-{number}.pdf") for number in range(3)),
        key=lambda source: source["revision_document_id"],
    )
    _, completed_run, units = admitted_page(ctx, completed)
    for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
        assert execute_unit(
            units[stage],
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: FakeExtractionProvider("success"),
        )
    preparation(ctx, processing)
    preparation(ctx, waiting)
    _, body = reviewed(ctx, [completed, processing, waiting])
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    batch = reply.json()["id"]
    for _ in range(3):
        advance(ctx, batch)

    def items(detail):
        return {item["revision_document_id"]: item for item in detail["items"]}

    first, second, third = (
        source["revision_document_id"] for source in (completed, processing, waiting)
    )
    before = items(detail_operation(ctx, batch))
    assert before[first]["status"] == "COMPLETED"
    assert before[first]["extraction"]["run_id"] == str(completed_run)
    assert before[second]["extraction"]["status"] in ("PENDING", "RUNNING")
    assert before[third]["extraction"]["status"] == "WAITING"
    path = ctx["operation_base"].removesuffix("/extraction")
    history = f"{path}/documents/{first}/extraction/runs/{completed_run}"
    original_review = client.get(history).json()["reviewed_reuse"]
    assert original_review["operation_id"] == batch

    reply = client.post(ctx["operation_base"] + f"/operations/{batch}/cancel")
    assert reply.status_code == 200, reply.text
    after = items(reply.json())
    assert after[first]["status"] == "COMPLETED"
    assert after[second]["status"] == after[third]["status"] == "CANCELLED"
    history_response = client.get(history)
    assert history_response.status_code == 200, history_response.text
    assert history_response.json()["reviewed_reuse"] == original_review


@pytest.mark.parametrize("cancel_batch", [False, True])
def test_cancelling_reused_item_leaves_owning_operation_active(operation_context, cancel_batch):
    from powerforge_extraction.stage_execution import FakeExtractionProvider

    ctx = operation_context
    ctx["settings"].extraction_operation_max_concurrent_documents = 2
    original = new_source(ctx, "owned.pdf")
    second = new_source(ctx, "other.pdf", native_pdf().replace(b"%%EOF", b"% other\n%%EOF"))
    owner, owned_run, units = admitted_page(ctx, original)
    preparation(ctx, second)
    _, body = reviewed(ctx, [original, second])
    reply = start_operation(ctx, body)
    assert reply.status_code == 202, reply.text
    observer = reply.json()["id"]
    for _ in range(3):
        advance(ctx, observer)
    doc_id = original["revision_document_id"]
    with ctx["factory"]() as session:
        item = session.get(OperationItem, (UUID(observer), UUID(doc_id)))
        assert item.extraction_run_id == owned_run
        assert not item.owns_extraction

    def observed(detail):
        return next(item for item in detail["items"] if item["revision_document_id"] == doc_id)

    assert observed(detail_operation(ctx, observer))["can_cancel"]
    path = ctx["operation_base"].removesuffix("/extraction")
    history = f"{path}/documents/{doc_id}/extraction/runs/{owned_run}"
    assert client.get(history).json()["reviewed_reuse"]["operation_id"] == observer
    cancel_path = f"/operations/{observer}"
    if not cancel_batch:
        cancel_path += f"/items/{doc_id}"
    response = client.post(ctx["operation_base"] + cancel_path + "/cancel")
    assert response.status_code == 200, response.text
    item = observed(response.json())
    assert item["status"] == item["extraction"]["status"] == "CANCELLED"
    assert not item["can_cancel"] and not item["extraction"]["can_retry"]
    assert item["extraction"]["stage_progress"] == []
    retry = client.post(
        ctx["operation_base"] + f"/operations/{observer}/retry",
        json={"revision_document_id": doc_id, "step": "auto"},
    )
    assert retry.status_code == 409
    assert detail_operation(ctx, owner)["items"][0]["status"] in ("QUEUED", "RUNNING")
    for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
        unit = units[stage]
        wait_for_availability(ctx, unit)
        assert execute_unit(
            unit,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: FakeExtractionProvider("success"),
        )
    advance(ctx, owner)
    assert detail_operation(ctx, owner)["items"][0]["status"] == "COMPLETED"
    detached = observed(detail_operation(ctx, observer))
    assert detached["status"] == detached["extraction"]["status"] == "CANCELLED"
    assert detached["extraction"]["pages_succeeded"] == 0
    history_response = client.get(history)
    assert history_response.status_code == 200, history_response.text
    assert history_response.json()["reviewed_reuse"] is None
    other = next(
        item
        for item in detail_operation(ctx, observer)["items"]
        if item["revision_document_id"] == second["revision_document_id"]
    )
    assert other["status"] in ({"CANCELLED"} if cancel_batch else {"QUEUED", "RUNNING"})


def test_retry_older_run_keeps_latest_attempt_and_empty_result_distinct(operation_context):
    from powerforge_extraction.stage_execution import FakeExtractionProvider

    ctx = operation_context
    source = new_source(ctx, "historical-retry.pdf")
    _, older, units = admitted_page(ctx, source)

    def settle(unit_id, scenario):
        wait_for_availability(ctx, unit_id)
        assert execute_unit(
            unit_id,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: FakeExtractionProvider(scenario),
        )

    def reextract(*scenarios):
        _, body = reviewed(ctx, [source], mode="reextract")
        item_op = start_operation(ctx, body)
        assert item_op.status_code == 202, item_op.text
        op_id = item_op.json()["id"]
        advance(ctx, op_id)
        run_id = detail_operation(ctx, op_id)["items"][0]["extraction"]["run_id"]
        with ctx["factory"]() as session:
            new_units = list(
                session.scalars(
                    select(ExtractionWorkUnit)
                    .where(ExtractionWorkUnit.run_id == UUID(run_id))
                    .order_by(ExtractionWorkUnit.stage.desc())
                )
            )
        for unit, scenario in zip(new_units, scenarios, strict=False):
            settle(unit.id, scenario)
        advance(ctx, op_id)
        return run_id

    settle(units["EQUIPMENT_RECOGNITION"], "success")
    settle(units["ATTRIBUTE_EXTRACTION"], "permanent")
    successful_empty = reextract("empty", "empty")
    latest_failure = reextract("permanent")
    root = ctx["operation_base"].removesuffix("/extraction")
    retry = client.post(
        f"{root}/documents/{source['revision_document_id']}/extraction/runs/{older}/retry",
        json={},
    )
    assert retry.status_code == 202, retry.text
    response = client.get(
        ctx["operation_base"] + "/status",
        params={"revision_document_ids": source["revision_document_id"]},
    )
    assert response.status_code == 200, response.text
    runs = response.json()["items"][0]["extraction"]
    assert runs["latest_attempt"]["id"] == latest_failure
    assert runs["latest_attempt"]["status"] == "FAILED"
    assert [run["id"] for run in runs["active_runs"]] == [str(older)]
    assert runs["effective_result"]["id"] == successful_empty
    assert runs["effective_result"]["recognition_empty"]


@pytest.mark.parametrize("historical", [False, True])
def test_assembly_relationship_survives_dispatch_publication_and_signed_evidence(
    operation_context, monkeypatch, historical
):
    import httpx2
    import openai

    from extraction_worker.openai_extraction import OpenAIExtractionProvider
    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_extraction import extraction_profile
    from powerforge_extraction.audit_reader import read_audit
    from powerforge_extraction.stage_execution import StageResult, recognition_result

    ctx = operation_context
    ctx["settings"].extraction_use_fake_provider = False
    current_manifest = extraction_profile.manifest
    if historical:
        monkeypatch.setattr(
            extraction_profile, "manifest", lambda: historical_catalog_manifest(current_manifest)
        )
    source = new_source(ctx, "assembly.pdf")
    _, run_id, units = admitted_page(ctx, source)
    recognition, attributes = (
        units[stage] for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION")
    )
    audit = InMemoryObjectStorage()
    relationship = {"kind": "PAGE", "basis": "The printed schedule groups these devices."}
    row = dict(
        type="LV_BREAKER",
        tag=None,
        type_locations=[],
        tag_locations=[],
        parent_row=None,
        parent_tag=None,
        parent_locations=[],
    )
    raw = json.dumps(
        {
            "equipment": [
                row | dict(parent_row=4, parent_locations=[relationship]),
                row | dict(parent_row=4),
                row | dict(parent_tag="Other-Panel", parent_locations=[None]),
                row | dict(type="BUS"),
            ]
        }
    )
    bodies = []

    def respond(request):
        assert request.url.host == "offline.invalid"
        body = json.loads(request.content)
        bodies.append(body)
        output = raw if len(bodies) == 1 else json.dumps({"assertions": []})
        return httpx2.Response(
            200,
            json={
                "status": "completed",
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": output}]}
                ],
            },
        )

    with httpx2.Client(transport=httpx2.MockTransport(respond)) as http:
        sdk = openai.OpenAI(
            api_key="offline",
            max_retries=0,
            http_client=http,
            base_url="https://offline.invalid/v1",
        )
        for unit_id in (recognition, attributes):
            wait_for_availability(ctx, unit_id)
            assert execute_unit(
                unit_id,
                ctx["factory"],
                ctx["storage"],
                ctx["settings"],
                lambda claim: OpenAIExtractionProvider(ctx["settings"], claim.profile, sdk),
                audit_storage=audit,
            )
    if historical:
        monkeypatch.setattr(extraction_profile, "manifest", current_manifest)
    assert len(bodies) == 2
    assert "Do not invent parent relationships." in bodies[0]["instructions"]
    assert [entry["type"] for entry in bodies[0]["input"][0]["content"]] == ["input_image"]
    context = json.loads(bodies[1]["input"][0]["content"][0]["text"])["upstream"]["equipment"]
    assert [(entry["parent_ref"], entry["parent_tag"]) for entry in context] == [
        ("equipment-4", None),
        ("equipment-4", None),
        (None, "Other-Panel"),
        (None, None),
    ]
    with ctx["factory"]() as session:
        stored = session.get(StageResult, recognition)
        assert recognition_result(stored).equipment[0].parent_ref == "equipment-4"
        assert session.get(StageResult, attributes).upstream_hash == stored.result_hash
    assert read_audit(ctx["factory"].kw["bind"], audit, recognition) == raw.encode()

    base = ctx["operation_base"].removesuffix("/extraction")
    path = f"{base}/documents/{source['revision_document_id']}/extraction"
    response = client.get(f"{path}/runs/{run_id}/candidates")
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    breakers = [item for item in items if item["registry_type"] == "LV_BREAKER"]
    (parent,) = [item for item in items if item["registry_type"] == "BUS"]
    assert len(breakers) == 3
    assert sum((item["parent_equipment"] or {}).get("id") == parent["id"] for item in breakers) == 2
    (unresolved,) = [item for item in breakers if not item["parent_equipment"]]
    assert unresolved["parent_tag"] == "Other-Panel"
    assert sum(not breaker["parent_evidence_ids"] for breaker in breakers) == 2
    for breaker in breakers:
        if not breaker["parent_evidence_ids"]:
            continue
        (evidence_id,) = breaker["parent_evidence_ids"]
        evidence = client.get(f"{path}/evidence/{evidence_id}")
        assert evidence.status_code == 200, evidence.text
        result = evidence.json()
        assert (result["role"], result["page_basis"]) == ("PARENT", relationship["basis"])
        assert result["page_image"]["url"]
