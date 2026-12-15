"""Qualification fixtures using the canonical provider adapter and publication path."""

import json
import os
from hashlib import sha256
from uuid import uuid4

import httpx2
import openai
import pymupdf
import pytest

from documents_support import client
from extraction_worker.openai_extraction import OpenAIExtractionProvider
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.audit_reader import read_audit
from powerforge_extraction.controls import UnitExecution
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.orchestration import ExtractionCoordinator
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_execution import StageResult, recognition_result
from test_extraction_operations import (
    admitted_page,
    advance,
    canonical_attribute,
    new_source,
    wait_for_availability,
)
from test_extraction_operations import operation_context as operation_context


@pytest.mark.integration
@pytest.mark.parametrize("recognition_only", [False, True])
def test_assembly_collisions_and_calculation(operation_context, recognition_only):
    ctx = operation_context
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_max_attempts = 1
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((50, 80), "PANEL-A: BRANCH\nPANEL-B: BRANCH\nREMOTE: SPARE")
        page.insert_text((50, 205), "Utility fault data: R1 0.30 ohm, X1 3.00 ohm")
        source = new_source(ctx, "two-assembly-qualification.pdf", document.tobytes())
    operation, run, units = admitted_page(ctx, source)
    recognition = units["EQUIPMENT_RECOGNITION"]
    attributes = units["ATTRIBUTE_EXTRACTION"]
    audit = InMemoryObjectStorage()

    def equipment(kind, tag, **parent):
        return {"type": kind, "tag": tag, "type_locations": [], "tag_locations": []} | parent

    recognition_raw = json.dumps(
        {
            "equipment": [
                equipment("BUS", "PANEL-A"),
                equipment("BUS", "PANEL-B"),
                equipment("LV_BREAKER", "BRANCH", parent_row=1),
                equipment("LV_BREAKER", "BRANCH", parent_row=2),
                equipment("LV_BREAKER", "SPARE", parent_tag="REMOTE"),
                equipment("UTILITY_SOURCE", None),
            ]
        }
    )
    input_evidence = {
        "region": {"x": "0.08", "y": "0.22", "width": "0.7", "height": "0.05"},
        "whole_page_basis": None,
    }
    calculation = canonical_attribute(
        attribute_key="three_phase_x_r",
        owner_refs=["equipment-6"],
        origin="CALCULATED",
        proposal={"value": "10", "unit": None},
        source=None,
        rationale="X/R = positive-sequence reactance divided by positive-sequence resistance.",
        inputs=[
            {
                "name": name,
                "value": value,
                "unit": "Ω",
                "origin": "EXTRACTED",
                "uncertain": False,
                "evidence": [input_evidence],
            }
            for name, value in (("X1", "3.00"), ("R1", "0.30"))
        ],
        evidence=[],
    )
    attribute_raw = json.dumps({"assertions": [calculation]})
    bodies = []

    def respond(request):
        assert request.url.host == "offline.invalid"
        body = json.loads(request.content)
        bodies.append((body, sha256(request.content).hexdigest()))
        raw = recognition_raw if len(bodies) == 1 else attribute_raw
        return httpx2.Response(
            200,
            json={
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": raw}]}],
            },
        )

    with httpx2.Client(transport=httpx2.MockTransport(respond)) as http:
        sdk = openai.OpenAI(
            api_key="offline",
            max_retries=0,
            http_client=http,
            base_url="https://offline.invalid/v1",
        )

        def run_unit(unit):
            return execute_unit(
                unit,
                ctx["factory"],
                ctx["storage"],
                settings,
                lambda claim: OpenAIExtractionProvider(settings, claim.profile, sdk),
                audit_storage=audit,
            )

        assert run_unit(recognition)
        if recognition_only:
            with ctx["factory"]() as session, session.begin():
                pending = session.get(ExtractionWorkUnit, attributes)
                assert (pending.status, pending.attempt_number) == ("PENDING", 1)
                ExtractionCoordinator(session, settings).cancel(run)
            advance(ctx, operation)
            assert not run_unit(attributes)
            assert len(bodies) == 1
        else:
            wait_for_availability(ctx, attributes)
            assert run_unit(attributes)
            assert len(bodies) == 2

    with ctx["factory"]() as session:
        stored = session.get(StageResult, recognition)
        assert [item["type"] for item in bodies[0][0]["input"][0]["content"]] == ["input_image"]
        rows = recognition_result(stored).equipment
        assert [(row.parent_ref, row.parent_tag) for row in rows[2:5]] == [
            ("equipment-1", None),
            ("equipment-2", None),
            (None, "REMOTE"),
        ]
        assert stored.request_hash == bodies[0][1]
        assert read_audit(ctx["factory"].kw["bind"], audit, recognition) == recognition_raw.encode()
        result = session.get(StageResult, attributes)
        if recognition_only:
            assert result is None
            assert session.get(ResponseAudit, attributes) is None
            assert session.get(UnitExecution, attributes).provider_started_at is None
            return
        assert result.upstream_hash == stored.result_hash
        assert result.request_hash == bodies[1][1]
        (claim,) = result.payload["assertions"]
        assert claim["origin"] == "CALCULATED"
        assert claim["canonical_value"]["value"] == "10"
        assert claim["owner_refs"] == ["equipment-6"]
        for original, saved in zip(calculation["inputs"], claim["inputs"], strict=True):
            assert (saved["name"], saved["value"], saved["unit"], saved["origin"]) == (
                original["name"],
                original["value"],
                original["unit"],
                original["origin"],
            )
            assert saved["evidence"][0]["locator"]["region"] == input_evidence["region"]

    assert read_audit(ctx["factory"].kw["bind"], audit, attributes) == attribute_raw.encode()
    parsed = json.loads(bodies[1][0]["input"][0]["content"][0]["text"])["upstream"]["equipment"]
    assert [item["parent_ref"] for item in parsed[2:5]] == ["equipment-1", "equipment-2", None]
    base = ctx["operation_base"].removesuffix("/extraction")
    path = f"{base}/documents/{source['revision_document_id']}/extraction"
    items = client.get(f"{path}/runs/{run}/candidates", params={"kind": "EQUIPMENT"}).json()[
        "items"
    ]
    breakers = [item for item in items if item["registry_type"] == "LV_BREAKER"]
    assert sorted(
        item["parent_equipment"]["tag"] for item in breakers if item["parent_equipment"]
    ) == ["PANEL-A", "PANEL-B"]
    assert [item["parent_tag"] for item in breakers if not item["parent_equipment"]] == ["REMOTE"]
    projected = client.get(
        f"{path}/runs/{run}/candidates", params={"kind": "ATTRIBUTE", "origin": "CALCULATED"}
    )
    assert projected.status_code == 200
    (assertion,) = projected.json()["items"]
    assert assertion["attribute_key"] == "three_phase_x_r"
    assert assertion["origin"] == "CALCULATED"


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("PF_M2_PRIOR_HEAD_REFUSAL") != "1",
    reason="Requires the dedicated N-head refusal database",
)
def test_prior_head_refuses_incompatible_preview(operation_context):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    ctx = operation_context
    engine = ctx["factory"].kw["bind"]
    assert engine.url.host == "127.0.0.1"
    assert engine.url.database == "f1c5c_prior_m2_blocked"
    preview_id = sha256(uuid4().bytes).hexdigest()
    with engine.begin() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
            "6r_0014n_recognition_persistence"
        )
        connection.execute(
            text(
                "INSERT INTO extraction_operation_previews "
                "(id, revision_id, plan_hash, expires_at) "
                "VALUES (:id, :rev, :hash, now() + interval '1 hour')"
            ),
            {"id": preview_id, "rev": ctx["revision_id"], "hash": "b" * 64},
        )
    with pytest.raises(DBAPIError, match="clear incompatible extraction history"):
        command.upgrade(Config("database/alembic.ini"), "head")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
            "6r_0014n_recognition_persistence"
        )
        assert (
            connection.scalar(
                text("SELECT id FROM extraction_operation_previews WHERE id=:id"),
                {"id": preview_id},
            )
            == preview_id
        )
