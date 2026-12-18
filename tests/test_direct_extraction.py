"""Direct routing and ownership exercised by the reviewed operation and page worker."""

import json
from hashlib import sha256
from io import BytesIO
from uuid import UUID, uuid4

import httpx
import openai
import pymupdf
import pytest
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from documents_support import client, docs_url, make_revision
from extraction_worker.openai_extraction import OpenAIExtractionProvider
from powerforge_document_model import DEFAULT_PROFILE
from powerforge_document_processing.rendering import open_rendered_pages
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.direct_ownership import DirectRunOwner
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.layout_execution import execute_enrichment
from powerforge_extraction.models import ExtractionRun, ExtractionWorkUnit
from powerforge_extraction.operation_models import OperationRequest
from powerforge_extraction.publication_records import Candidate, DirectAttributeOwner
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult
from test_enrichment_native import native_pdf
from test_extraction_operations import (
    admitted_page,
    advance,
    canonical_attribute,
    detail_operation,
    new_source,
    preparation,
    reviewed,
    start_operation,
    wait_for_availability,
)
from test_extraction_operations import operation_context as operation_context


def document_url(ctx, source):
    return ctx["operation_base"].removesuffix("/extraction") + (
        f"/documents/{source['revision_document_id']}"
    )


def confirm(
    ctx,
    source,
    *,
    document_type="PRODUCT_CATALOGUE",
    tag="Confirmed TX",
    revision=0,
    scope="SINGLE",
    registry_type="TWO_WINDING_TRANSFORMER",
    subtype=None,
):
    topology = document_type == "SINGLE_LINE_DIAGRAM"
    response = client.patch(
        document_url(ctx, source),
        json={
            "classification_decision": {
                "expected_decision_revision": revision,
                "decision": {
                    "document_type": document_type,
                    "equipment": {"general": "NOT_APPLICABLE"}
                    if topology
                    else {
                        "registry_type": registry_type,
                        "subtype": subtype,
                    },
                    "equipment_scope": "NOT_APPLICABLE" if topology else scope,
                    "equipment_tag": None if topology else tag,
                },
            }
        },
    )
    assert response.status_code == 200, response.text


@pytest.mark.integration
@pytest.mark.parametrize("empty", [False, True])
def test_direct_publication_is_page_bound_and_distinct_from_recognition(operation_context, empty):
    ctx = operation_context
    ctx["settings"].extraction_use_fake_provider = False
    source = new_source(ctx, "selected-catalogue.pdf")
    confirm(ctx, source, tag=None if empty else "Confirmed TX")
    _, run, units = admitted_page(ctx, source)
    assert set(units) == {"ATTRIBUTE_EXTRACTION"}
    unit_id = units["ATTRIBUTE_EXTRACTION"]
    captured = {}
    audit = InMemoryObjectStorage()

    def provider(request):
        assert request.url.path == "/v1/responses"
        captured["hash"] = sha256(request.content).hexdigest()
        body = json.loads(request.content)
        assert body["text"]["format"]["name"] == "direct_attribute_assertions_v1"
        context, image = body["input"][0]["content"]
        assert image["type"] == "input_image" and image["detail"] == "high"
        inputs = json.loads(context["text"])
        assert "upstream" not in inputs
        confirmed = inputs["confirmed_equipment"]
        assert confirmed["document_type"] == "PRODUCT_CATALOGUE"
        assert confirmed["tag"] == (None if empty else "Confirmed TX")
        asserted = canonical_attribute(
            owner_refs=[confirmed["local_ref"]],
            source={"kind": "LITERAL", "expression": "Different source tag TX-01: 600 V"},
        )
        response = {
            "equipment_tag": {
                "tag": "TX-01",
                "evidence": [
                    {
                        "region": {"x": "0.1", "y": "0.1", "width": "0.2", "height": "0.2"},
                        "whole_page_basis": None,
                    },
                    None,
                ],
            },
            "assertions": []
            if empty
            else [
                asserted,
                asserted | {"owner_refs": ["foreign"]},
                asserted | {"owner_mode": "UNCERTAIN"},
                asserted | {"owner_mode": "UNASSIGNED", "owner_refs": []},
            ],
            "discrepancies": []
            if empty
            else [
                {
                    "kind": "SECONDARY_EQUIPMENT",
                    "detail": "Independent auxiliary unit",
                    "evidence": [{"region": None, "whole_page_basis": "Separate schedule"}, None],
                },
            ],
        }
        return httpx.Response(
            200,
            json={
                "id": "resp_direct_fixture",
                "object": "response",
                "created_at": 1,
                "model": body["model"],
                "status": "completed",
                "output": [
                    {
                        "id": "msg_direct_fixture",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": json.dumps(response), "annotations": []}
                        ],
                    }
                ],
                "usage": {"input_tokens": 120, "output_tokens": 40, "total_tokens": 160},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(provider)) as http:
        sdk = openai.OpenAI(api_key="test-only", max_retries=0, http_client=http)
        assert execute_unit(
            unit_id,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda claim: OpenAIExtractionProvider(ctx["settings"], claim.profile, sdk),
            audit_storage=audit,
        )
    with ctx["factory"]() as session:
        owner = session.get(DirectRunOwner, run)
        stage = session.get(StageResult, unit_id)
        assert stage is not None, session.get(ExtractionWorkUnit, unit_id).error_code
        assert stage.direct_owner_id == owner.id and stage.upstream_work_unit_id is None
        assert stage.upstream_hash == owner.snapshot_hash
        assert stage.request_hash == captured["hash"]
        assert session.get(ResponseAudit, unit_id).request_hash == captured["hash"]
        assert session.get(ExtractionRun, run).status == "COMPLETED"
        assert not list(
            session.scalars(
                select(Candidate.id).where(Candidate.run_id == run, Candidate.kind == "EQUIPMENT")
            )
        )
        if not empty:
            assert len(stage.payload["assertions"]) == 3
            assert stage.payload["discrepancies"][0]["evidence"][1]["locator"] is None
            assert (
                len(
                    session.scalars(
                        select(DirectAttributeOwner).where(DirectAttributeOwner.run_id == run)
                    ).all()
                )
                == 2
            )
        owner_id = owner.id
    base = f"{document_url(ctx, source)}/extraction/runs/{run}"
    report = client.get(base + "/sources").json()
    assert report["route"] == "DIRECT"
    assert len(report["discrepancies"]) == (0 if empty else 1)
    identity = report["direct_identity"]
    assert identity["owner_id"] == str(owner_id)
    assert identity["status"] == ("EXTRACTED" if empty else "CONFIRMED")
    assert identity["tag"] == ("TX-01" if empty else "Confirmed TX")
    (group,) = identity["tag_groups"]
    assert group["tag"] == "TX-01"
    (observation,) = group["observations"]
    assert observation["page_number"] == 1
    assert observation["evidence"][1]["locator"] is None
    assert report["items"][0]["extraction_state"] == "EXTRACTED"
    groups = client.get(base + "/candidates?view=groups")
    assert groups.status_code == 200, groups.text
    assert groups.json()["equipment_total"] == 1
    group = next(item for item in groups.json()["items"] if item["group_id"] == str(owner_id))
    assert group["confirmed"] and group["matching_identification_count"] == 0
    members = client.get(base + f"/candidates?view=members&group_id={owner_id}")
    assert members.status_code == 200, members.text
    assert members.json()["identification"] is None
    assert len(members.json()["items"]) == (0 if empty else 1)
    if not empty:
        assert members.json()["items"][0]["proposed_owners"][0]["equipment_id"] == str(owner_id)
    with ctx["factory"].begin() as session, pytest.raises(DBAPIError, match="immutable"):
        session.execute(
            text("UPDATE extraction_direct_run_owners SET id=:id WHERE run_id=:run"),
            {"id": uuid4(), "run": run},
        )


@pytest.mark.integration
def test_mixed_operation_retains_scope_and_stale_classification_blocks_admission(operation_context):
    ctx = operation_context
    direct, standard, topology = [
        new_source(ctx, name) for name in ("catalogue.pdf", "drawing.pdf", "sld.pdf")
    ]
    confirm(ctx, direct)
    confirm(ctx, standard, scope="UNKNOWN", tag="Original panel")
    confirm(ctx, topology, document_type="SINGLE_LINE_DIAGRAM")
    plan, _ = reviewed(ctx, [topology])
    assert plan["review_hash"] is None and plan["items"][0]["route"] == "TOPOLOGY_DEFERRED"
    plan, stale = reviewed(ctx, [standard, direct])
    assert plan["first_pass_calls"] == 3
    assert plan["provider_admissions"] == 3 * ctx["settings"].extraction_max_attempts
    by_route = {item["route"]: item for item in plan["items"]}
    assert by_route["DIRECT"]["first_pass_calls"] == 1
    assert by_route["DIRECT"]["routing_reason"] == "CONFIRMED_SINGLE"
    assert by_route["STANDARD"]["first_pass_calls"] == 2
    assert by_route["STANDARD"]["routing_reason"] == "UNKNOWN_SCOPE"
    assert {item["route"] for item in plan["items"]} == {"STANDARD", "DIRECT"}
    confirm(ctx, direct, revision=1, tag="New tag")
    assert start_operation(ctx, stale).status_code == 409
    with ctx["factory"]() as session:
        assert (
            session.get(OperationRequest, (UUID(ctx["revision_id"]), UUID(stale["request_key"])))
            is None
        )
    plan, reviewed_body = reviewed(ctx, [standard, direct])
    assert (
        start_operation(ctx, reviewed_body | {"external_processing_consent": False}).status_code
        == 422
    )
    response = start_operation(ctx, reviewed_body)
    assert response.status_code == 202, response.text
    operation_id = response.json()["id"]
    assert start_operation(ctx, reviewed_body).json()["id"] == operation_id

    advance(ctx, operation_id)
    pending = detail_operation(ctx, operation_id)["items"]
    assert any(item["layout"]["run_id"] and not item["extraction"]["run_id"] for item in pending)
    confirm(ctx, direct, revision=2, document_type="SINGLE_LINE_DIAGRAM")
    confirm(ctx, standard, revision=1, scope="MULTIPLE", tag="Later panel")
    # A duplicate submission after either decision changes resolves to the same approved batch.
    assert start_operation(ctx, reviewed_body).json()["id"] == operation_id

    routes = {}
    run_ids = {}
    completed_layouts = set()
    for _ in range(8):
        advance(ctx, operation_id)
        for item in detail_operation(ctx, operation_id)["items"]:
            layout = item["layout"]["run_id"]
            if layout and layout not in completed_layouts:
                with ctx["factory"]() as session:
                    ordered = list(
                        session.scalars(
                            select(ExtractionWorkUnit.id)
                            .where(ExtractionWorkUnit.run_id == UUID(layout))
                            .order_by(ExtractionWorkUnit.stage)
                        )
                    )
                for unit_id in ordered:
                    wait_for_availability(ctx, unit_id)
                    assert execute_enrichment(
                        unit_id,
                        ctx["factory"],
                        ctx["storage"],
                        ctx["settings"],
                        lambda: pytest.fail("Native fixture should not need OCR"),
                    )
                completed_layouts.add(layout)
            if not item["extraction"]["run_id"] or item["route"] in routes:
                continue
            run_id = UUID(item["extraction"]["run_id"])
            run_ids[item["route"]] = run_id
            with ctx["factory"]() as session:
                units = session.scalars(
                    select(ExtractionWorkUnit)
                    .where(ExtractionWorkUnit.run_id == run_id)
                    .order_by(ExtractionWorkUnit.stage.desc())
                ).all()
            routes[item["route"]] = [unit.stage for unit in units]
            for unit in units:
                wait_for_availability(ctx, unit.id)
                assert execute_unit(
                    unit.id,
                    ctx["factory"],
                    ctx["storage"],
                    ctx["settings"],
                    lambda _: FakeExtractionProvider("empty"),
                )
        if len(routes) == 2:
            break
    assert routes == {
        "DIRECT": ["ATTRIBUTE_EXTRACTION"],
        "STANDARD": ["EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"],
    }
    for route, source in (("DIRECT", direct), ("STANDARD", standard)):
        report = client.get(f"{document_url(ctx, source)}/extraction/runs/{run_ids[route]}")
        assert report.status_code == 200, report.text
        info = report.json()
        expected_tag = "New tag" if route == "DIRECT" else "Original panel"
        assert info["reviewed_classification"]["tag"] == expected_tag
        if route == "DIRECT":
            assert info["confirmed_equipment"]["decision"]["tag"] == expected_tag

    with ctx["factory"].begin() as session, pytest.raises(DBAPIError, match="scope is immutable"):
        session.execute(
            text("""
            UPDATE extraction_operation_items SET selection = selection - 'reviewed_classification'
            WHERE operation_id = :id
        """),
            {"id": UUID(operation_id)},
        )

    # A later confirmed Multiple decision can review the same Standard result for reuse.
    _, again = reviewed(ctx, [standard])
    reuse = start_operation(ctx, again)
    assert reuse.status_code == 202, reuse.text
    advance(ctx, reuse.json()["id"])
    reused = detail_operation(ctx, reuse.json()["id"])["items"][0]
    assert reused["extraction"]["run_id"] == str(run_ids["STANDARD"])
    assert reused["reviewed_classification"]["scope"] == "MULTIPLE"
    historical = client.get(
        f"{document_url(ctx, standard)}/extraction/runs/{run_ids['STANDARD']}"
    ).json()
    assert reused["reviewed_classification"]["tag"] == "Later panel"
    assert historical["reviewed_classification"]["scope"] == "UNKNOWN"
    assert historical["reviewed_classification"]["tag"] == "Original panel"
    assert historical["reviewed_reuse"]["classification"]["scope"] == "MULTIPLE"


def test_visible_annotation_reaches_both_analysis_raster_and_thumbnail(tmp_path):
    with pymupdf.open(stream=native_pdf(), filetype="pdf") as document:
        page = document[0]
        baseline = document.tobytes()
        page.add_highlight_annot(pymupdf.Rect(30, 40, 130, 60))
        marked = document.tobytes()
    rasters = []
    for index, pdf in enumerate((baseline, marked)):
        path = tmp_path / f"catalogue-{index}.pdf"
        path.write_bytes(pdf)
        with open_rendered_pages(path, ".pdf", DEFAULT_PROFILE, 20_000_000, 10) as pages:
            rasters.append(next(iter(pages)))
    original, annotated = rasters
    for name in ("analysis_png", "thumbnail"):
        with Image.open(BytesIO(getattr(original, name))) as before:
            with Image.open(BytesIO(getattr(annotated, name))) as after:
                assert before.size == after.size
                assert before.tobytes() != after.tobytes()


@pytest.mark.integration
def test_direct_retry_preserves_15_page_run_snapshot_and_prior_publication(operation_context):
    ctx = operation_context
    with pymupdf.open(stream=native_pdf(), filetype="pdf") as single, pymupdf.open() as multi:
        for _ in range(15):
            multi.insert_pdf(single)
        pdf = multi.tobytes()
    source = new_source(ctx, "transformer-multi-page.pdf", pdf)
    source["pages"] = list(range(1, 16))
    confirm(ctx, source, document_type="SHOP_DRAWING", tag=None)
    preparation(ctx, source)
    _, body = reviewed(ctx, [source])
    response = start_operation(ctx, body)
    assert response.status_code == 202, response.text
    operation = response.json()["id"]
    advance(ctx, operation)
    run = UUID(detail_operation(ctx, operation)["items"][0]["extraction"]["run_id"])
    with ctx["factory"]() as session:
        units = session.scalars(
            select(ExtractionWorkUnit).where(ExtractionWorkUnit.run_id == run)
        ).all()
        owner = session.get(DirectRunOwner, run).equipment()
        assert len(units) == 15
        assert {unit.stage for unit in units} == {"ATTRIBUTE_EXTRACTION"}
    # Edits after admission leave the original confirmed owner intact.
    confirm(ctx, source, document_type="SHOP_DRAWING", tag="New tag", revision=1)
    units.sort(key=lambda unit: -unit.page_numbers[0])
    for unit in units:
        wait_for_availability(ctx, unit.id)
        assert execute_unit(
            unit.id,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _, failed=unit.page_numbers == [8]: FakeExtractionProvider(
                "invalid" if failed else "empty"
            ),
        )
    with ctx["factory"]() as session:
        assert session.get(ExtractionRun, run).status == "PARTIALLY_COMPLETED"
        results = dict(
            session.execute(
                select(StageResult.work_unit_id, StageResult.result_hash).where(
                    StageResult.run_id == run
                )
            ).all()
        )
        assert len(results) == 14

    url = f"{document_url(ctx, source)}/extraction/runs/{run}/retry"
    response = client.post(url, json={})
    assert response.status_code == 202, response.text
    assert response.json()["run"]["id"] == str(run)
    with ctx["factory"]() as session:
        retry = session.scalar(
            select(ExtractionWorkUnit).where(
                ExtractionWorkUnit.run_id == run, ExtractionWorkUnit.attempt_number == 2
            )
        )
        assert retry.page_numbers == [8] and retry.stage == "ATTRIBUTE_EXTRACTION"
    wait_for_availability(ctx, retry.id)
    assert execute_unit(
        retry.id,
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: FakeExtractionProvider("empty"),
    )
    sources = client.get(url.removesuffix("/retry") + "/sources").json()
    assert sources["direct_identity"]["status"] == "UNTAGGED"
    assert sources["direct_identity"]["tag"] is None
    with ctx["factory"]() as session:
        assert session.get(ExtractionRun, run).status == "COMPLETED"
        assert session.get(DirectRunOwner, run).equipment() == owner
        assert session.get(StageResult, retry.id).direct_owner_id == owner.id
        for unit_id, digest in results.items():
            assert session.get(StageResult, unit_id).result_hash == digest


@pytest.mark.integration
def test_database_rejects_corrupted_direct_owner_link(operation_context, monkeypatch):
    from dataclasses import replace

    from powerforge_ai.extraction import AttributeOutput, ExecutionUsage
    from powerforge_extraction import publication_records

    ctx = operation_context
    first, second = [new_source(ctx, name) for name in ("one.pdf", "two.pdf")]
    confirm(ctx, first)
    confirm(ctx, second)
    _, first_run, first_units = admitted_page(ctx, first)
    # Release the operation slot using successful empty publication.
    assert execute_unit(
        first_units["ATTRIBUTE_EXTRACTION"],
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: FakeExtractionProvider("empty"),
    )
    _, second_run, second_units = admitted_page(ctx, second)
    with ctx["factory"]() as session:
        foreign = session.get(DirectRunOwner, first_run).id
    owner_model = publication_records.DirectAttributeOwner
    monkeypatch.setattr(
        publication_records,
        "DirectAttributeOwner",
        lambda **values: owner_model(**(values | {"equipment_id": foreign})),
    )

    class Provider(FakeExtractionProvider):
        def execute(self, request):
            response = super().execute(request)
            ref = json.loads(request.text)["confirmed_equipment"]["local_ref"]
            assert isinstance(response, AttributeOutput)
            raw = json.dumps(
                {
                    "assertions": [canonical_attribute(owner_refs=[ref])],
                    "discrepancies": [],
                    "equipment_tag": None,
                }
            ).encode()
            return replace(response, output_text=raw, usage=ExecutionUsage())

    unit = second_units["ATTRIBUTE_EXTRACTION"]
    assert execute_unit(
        unit, ctx["factory"], ctx["storage"], ctx["settings"], lambda _: Provider("empty")
    )
    with ctx["factory"]() as session:
        assert session.get(StageResult, unit) is None
        assert session.get(ExtractionRun, second_run).status == "FAILED"
        assert not session.scalars(select(Candidate.id).where(Candidate.run_id == second_run)).all()
        assert not session.scalars(
            select(owner_model).where(owner_model.run_id == second_run)
        ).all()


@pytest.mark.integration
@pytest.mark.parametrize("reuse", [False, True], ids=["inherited", "reused"])
def test_inherited_source_does_not_inherit_direct_run_owner(operation_context, reuse):
    ctx = operation_context
    source = new_source(ctx, "transformer.pdf")
    confirm(ctx, source)
    _, original_run, units = admitted_page(ctx, source)
    assert execute_unit(
        units["ATTRIBUTE_EXTRACTION"],
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: FakeExtractionProvider("empty"),
    )
    child = make_revision(
        ctx["project_id"], "1", **({"based_on_revision_id": None} if reuse else {})
    )
    assert child.status_code == 201, child.text
    child_id = child.json()["id"]
    child_base = docs_url(ctx["project_id"], child_id)
    assert client.post(child_base.removesuffix("/documents") + "/activate").status_code == 200
    if reuse:
        copied = client.post(
            child_base + "/reuse",
            json={
                "source_revision_document_id": source["revision_document_id"],
            },
        )
        assert copied.status_code == 201, copied.text
    (inherited,) = client.get(child_base).json()["items"]
    assert inherited["decision_revision"] == 0
    child_ctx = ctx | {
        "revision_id": child_id,
        "operation_base": child_base.removesuffix("/documents") + "/extraction",
    }
    next_source = source | {"revision_document_id": inherited["id"]}
    run_path = f"{document_url(child_ctx, next_source)}/extraction/runs/{original_run}"
    for resource in ("sources", "attribute-groups", "review-issues"):
        assert client.get(f"{run_path}/{resource}").status_code == 404
    _, reviewed_body = reviewed(child_ctx, [next_source])
    response = start_operation(child_ctx, reviewed_body)
    assert response.status_code == 202, response.text
    operation = response.json()["id"]
    advance(child_ctx, operation)
    detail = detail_operation(child_ctx, operation)["items"][0]
    child_run = UUID(detail["extraction"]["run_id"])
    assert child_run != original_run
    with ctx["factory"]() as session:
        first = session.get(DirectRunOwner, original_run).equipment()
        second = session.get(DirectRunOwner, child_run).equipment()
        assert first.id != second.id and first.decision.document_id == second.decision.document_id
        assert first.decision.tag == second.decision.tag == "Confirmed TX"
        assert second.decision.decision_revision == 0
        assert detail["reviewed_classification"]["inherited_from_revision_id"] == ctx["revision_id"]
        assert detail["reviewed_classification"]["manually_confirmed"]
        unit = session.scalar(
            select(ExtractionWorkUnit.id).where(ExtractionWorkUnit.run_id == child_run)
        )
    wait_for_availability(ctx, unit)
    assert execute_unit(
        unit,
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: FakeExtractionProvider("empty"),
    )


@pytest.mark.integration
def test_database_rejects_direct_owner_outside_approved_snapshot(operation_context, monkeypatch):
    from powerforge_extraction.operations import (
        OperationAdmission,
        reconcile_operation,
        verify_ready_document,
    )

    ctx = operation_context
    source = new_source(ctx, "reviewed-owner.pdf")
    confirm(ctx, source, tag="Approved TX")
    preparation(ctx, source)
    _, body = reviewed(ctx, [source])
    response = start_operation(ctx, body)
    assert response.status_code == 202, response.text
    operation_id = UUID(response.json()["id"])
    start = OperationAdmission.start

    def substitute_owner(self, document_id, *, confirmed_equipment, **options):
        return start(
            self,
            document_id,
            confirmed_equipment=confirmed_equipment.model_copy(update={"tag": "Forged TX"}),
            **options,
        )

    verification = verify_ready_document(
        ctx["factory"], ctx["settings"], ctx["storage"], operation_id
    )
    assert verification is not None and verification.error is None
    with monkeypatch.context() as corrupted:
        corrupted.setattr(OperationAdmission, "start", substitute_owner)
        with pytest.raises(DBAPIError, match="Direct owner must come from a consented operation"):
            with ctx["factory"].begin() as session:
                reconcile_operation(
                    session,
                    ctx["settings"],
                    operation_id,
                    UUID(ctx["project_id"]),
                    UUID(ctx["revision_id"]),
                    verification,
                )
    item = detail_operation(ctx, operation_id)["items"][0]
    assert item["extraction"]["run_id"] is None
    with ctx["factory"].begin() as session:
        reconcile_operation(
            session,
            ctx["settings"],
            operation_id,
            UUID(ctx["project_id"]),
            UUID(ctx["revision_id"]),
            verification,
        )
    item = detail_operation(ctx, operation_id)["items"][0]
    with ctx["factory"]() as session:
        owner = session.get(DirectRunOwner, UUID(item["extraction"]["run_id"])).equipment()
        assert owner.decision.tag == "Approved TX"
