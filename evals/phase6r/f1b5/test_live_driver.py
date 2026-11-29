"""Offline checks of the campaign ledger and production dispatch boundaries."""

import json
import os
import sqlite3
from pathlib import Path
from uuid import uuid4

import httpx2
import pytest
from live_driver import Campaign, digest

from test_extraction_operations import operation_context as operation_context

HERE = Path(__file__).resolve().parent
MATRIX = HERE / "live-matrix.json"


def campaign(tmp_path, approved=("D01", "A01")):
    return Campaign(MATRIX, tmp_path / "ledger.sqlite", digest(MATRIX.read_bytes()), approved)


def test_ledger_preserves_unknown_reservations_and_prevents_reuse(tmp_path):
    ledger = campaign(tmp_path)
    with pytest.raises(ValueError, match="explicit approval"):
        ledger.reserve("D02", uuid4(), "receipt", "wire")
    ledger.reserve("D01", uuid4(), "receipt", "wire")
    recovered = campaign(tmp_path)
    with pytest.raises(ValueError, match="stopped"):
        recovered.reserve("A01", uuid4(), "receipt", "wire")
    recovered.finish("D01")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint"):
        recovered.reserve("D01", uuid4(), "receipt", "wire")
    recovered.matrix["tariff"]["proposed_hard_cap_usd"] = "0.60"
    with pytest.raises(ValueError, match="budget exhausted"):
        recovered.reserve("A01", uuid4(), "receipt", "wire")


@pytest.mark.integration
@pytest.mark.parametrize("scenario", ["success", "source", "body", "unknown"])
def test_production_dispatch_with_no_network(tmp_path, request, scenario):
    source_dir = os.getenv("F1_B5_DEVELOPMENT_DIR")
    if not source_dir:
        pytest.skip("Set the approved local development corpus path")
    from test_offline import STAGE1, STAGE2, admit, output, stage2_fixture

    from powerforge_document_processing.storage import InMemoryObjectStorage
    from test_extraction_operations import new_source, preparation, wait_for_availability

    ctx = request.getfixturevalue("operation_context")
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.openai_api_key = "offline-fixture"
    settings.extraction_max_attempts = 1
    settings.extraction_attribute_prompt_variant = "core-catalog-v1"
    settings.extraction_attribute_output_version = "server-owned-assertions-v1"
    settings.extraction_attribute_input_version = "compact-page-v1"
    settings.extraction_attribute_reasoning_effort = "medium"

    path = Path(source_dir) / "delta-transformer-drawing.pdf"
    source = new_source(ctx, path.name, path.read_bytes())
    preparation(ctx, source)
    _, _, units = admit(ctx, source)
    ledger = campaign(tmp_path)
    audit = InMemoryObjectStorage()
    readback = {}
    if os.getenv("F1_B5_REAL_AUDIT") == "1":
        from sqlalchemy import create_engine

        from powerforge_document_processing.storage.s3 import S3ObjectStorage

        def storage(access, secret):
            return S3ObjectStorage(
                endpoint_url=os.environ["F1_B5_AUDIT_ENDPOINT"],
                public_endpoint_url=None,
                access_key=os.environ[access],
                secret_key=os.environ[secret],
                bucket=os.environ["F1_B5_AUDIT_BUCKET"],
                region=os.environ["F1_B5_AUDIT_REGION"],
                head_before_put=False,
            )

        audit = storage("F1_B5_WRITER", "F1_B5_WRITER_SECRET")
        readback = {
            "audit_reader": storage("F1_B5_READER", "F1_B5_READER_SECRET"),
            "audit_database": create_engine(
                os.environ["F1_B5_AUDIT_DATABASE_URL"], hide_parameters=True
            ),
        }
    calls = []

    def respond(req):
        body = json.loads(req.content)
        calls.append(body["text"]["format"]["name"])
        if scenario == "unknown":
            raise httpx2.ReadTimeout("Fixture timeout")
        result = (
            {
                "equipment": [
                    {
                        "type": "TWO_WINDING_TRANSFORMER",
                        "tag": "80T1",
                        "type_locations": [],
                        "tag_locations": [],
                    }
                ]
            }
            if len(calls) == 1
            else stage2_fixture()
        )
        return httpx2.Response(200, json=output(json.dumps(result)))

    def run(slot, stage):
        ledger.execute(
            slot,
            units[stage],
            ctx["factory"],
            ctx["storage"],
            settings,
            audit,
            api_key="offline-fixture",
            transport=httpx2.MockTransport(respond),
            **readback,
        )

    with pytest.raises(ValueError, match="committed parent"):
        run("A01", STAGE2)
    with pytest.raises(ValueError, match="Wrong stage"):
        run("D01", STAGE2)
    args = ("D01", units[STAGE1], ctx["factory"], ctx["storage"], settings, audit)
    with pytest.raises(ValueError, match="verified billing"):
        ledger.execute(*args, api_key="offline-fixture")
    if scenario != "success":
        wait_for_availability(ctx, units[STAGE1])
        if scenario == "source":
            ledger.slots["D01"]["source_pin"] = "0" * 64
            with pytest.raises(ValueError, match="Source PDF changed"):
                run("D01", STAGE1)
        else:
            if scenario == "body":
                ledger.slots["D01"]["body_pin"] = "0" * 64
            with pytest.raises(RuntimeError, match="retained audit"):
                run("D01", STAGE1)
        assert len(calls) == int(scenario == "unknown")
        if scenario == "unknown":
            with pytest.raises(ValueError, match="Campaign stopped"):
                run("D01", STAGE1)
        return
    for slot, stage in (("D01", STAGE1), ("A01", STAGE2)):
        wait_for_availability(ctx, units[stage])
        run(slot, stage)
    assert len(calls) == 2
    assert ledger.db.execute("SELECT count(*) FROM dispatch WHERE state='settled'").fetchone() == (
        2,
    )
