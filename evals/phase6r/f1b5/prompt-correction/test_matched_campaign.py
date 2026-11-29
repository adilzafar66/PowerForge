"""Offline and explicitly authorized live entry points for the F1-B5-D campaign."""

import json
import os
from pathlib import Path
from uuid import uuid4

import httpx2
import pytest
from live_driver import Campaign, digest
from matched_campaign import MATRIX, arm_scope, configure, execution_matrix, load, run
from sqlalchemy import create_engine
from test_offline import output

from extraction_worker.tesseract import TesseractProvider
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_document_processing.storage.s3 import S3ObjectStorage
from powerforge_extraction.extraction_profile import extraction_profile, require_profile
from powerforge_extraction.response_audit import response_audit_writer
from powerforge_shared.config import Settings, get_settings
from test_extraction_operations import operation_context as operation_context


def test_execution_pins_match_frozen_matrix():
    matrix = execution_matrix()
    assert matrix == load(MATRIX)
    assert len({slot["body_pin"] for slot in matrix["slots"]}) == 12
    assert len({slot["execution_profile_sha256"] for slot in matrix["slots"]}) == 2


def test_candidate_profile_cannot_execute_outside_experimental_scope():
    settings = configure(Settings(_env_file=None))
    baseline = extraction_profile(settings)
    with arm_scope("candidate"):
        candidate = extraction_profile(settings)
        require_profile(candidate)
        with pytest.raises(ValueError, match="Pinned extraction resources"):
            require_profile(baseline)
    require_profile(baseline)
    with pytest.raises(ValueError, match="Pinned extraction resources"):
        require_profile(candidate)


def test_out_of_order_slot_cannot_reserve(tmp_path):
    ledger = Campaign(MATRIX, tmp_path / "ledger.sqlite", digest(MATRIX.read_bytes()), ("01", "02"))
    with pytest.raises(ValueError, match="frozen dispatch order"):
        ledger.reserve("02", uuid4(), "receipt", "wire")
    assert not ledger.db.execute("SELECT 1 FROM dispatch").fetchone()


@pytest.mark.integration
@pytest.mark.parametrize("live", [False, True], ids=["mock-wire", "explicit-live"])
def test_matched_campaign(operation_context, tmp_path, live):
    env = os.environ
    if live and env.get("F1_B5D_EXECUTE") != "APPROVED_MATCHED_24_LUNA_STANDARD_13_00":
        pytest.skip("Matched paid execution requires a separate explicit authorization")
    runtime = get_settings()
    assert runtime.database_url.endswith("/milestone_b5d")
    if not all(env.get(f"F1_B5_{name}_DIR") for name in ("DEVELOPMENT", "HOLDOUT")):
        pytest.skip("Frozen original corpus directories are required")
    engine = TesseractProvider(
        runtime.enrichment_tesseract_binary, runtime.enrichment_tessdata_directory
    )
    settings = operation_context["settings"]
    settings.enrichment_ocr_configuration = json.dumps(
        {
            "identity": engine.identity.model_dump(mode="json"),
            "settings": engine.settings.model_dump(mode="json"),
        }
    )
    destination = tmp_path
    approved_digest = digest(MATRIX.read_bytes())
    approved_slots = [slot["slot"] for slot in load(MATRIX)["slots"]]
    if live:
        destination = Path(env["F1_B5D_PRIVATE_DIR"])
        assert destination.is_dir() and not destination.is_symlink()
        assert destination.stat().st_mode & 0o077 == 0
        approved_digest = env["F1_B5D_APPROVED_MATRIX_SHA"]
        approved_slots = env["F1_B5D_APPROVED_SLOTS"].split(",")
        settings.openai_api_key = env["F1_B5_OPENAI_API_KEY"]
        settings.extraction_response_audit_endpoint_url = env["F1_B5_AUDIT_ENDPOINT"]
        settings.extraction_response_audit_bucket = env["F1_B5_AUDIT_BUCKET"]
        settings.extraction_response_audit_write_access_key = env["F1_B5_WRITER"]
        settings.extraction_response_audit_write_secret_key = env["F1_B5_WRITER_SECRET"]
        settings.s3_region = env["F1_B5_AUDIT_REGION"]
        response_audit_writer(
            settings, settings.extraction_response_audit_retention_days, "EQUIPMENT_RECOGNITION"
        )
        reader = S3ObjectStorage(
            endpoint_url=settings.extraction_response_audit_endpoint_url,
            public_endpoint_url=None,
            access_key=env["F1_B5_READER"],
            secret_key=env["F1_B5_READER_SECRET"],
            bucket=settings.extraction_response_audit_bucket,
            region=settings.s3_region,
        )
        audit_db = create_engine(env["F1_B5_AUDIT_DATABASE_URL"], hide_parameters=True)
        assert audit_db.url.database == "milestone_b5d"
        provider = {
            "api_key": settings.openai_api_key,
            "audit_reader": reader,
            "audit_database": audit_db,
            "audit_store": None,
            "verified_billing_basis": env["F1_B5D_BILLING_BASIS"],
        }
    else:
        settings.openai_api_key = "offline-test-key"
        calls = []

        def respond(req):
            assert str(req.url) == "https://offline.invalid/v1/responses"
            calls.append(digest(req.content))
            envelope = output(
                json.dumps(
                    {
                        "equipment": [
                            {"type": "BUS", "tag": None, "type_locations": [], "tag_locations": []}
                        ]
                    }
                )
            )
            envelope.update(id=f"resp_mock_{len(calls)}", service_tier="default")
            headers = {
                "x-request-id": f"req_mock_{len(calls)}",
                "x-client-request-id": req.headers["x-client-request-id"],
            }
            return httpx2.Response(200, json=envelope, headers=headers)

        provider = {
            "api_key": settings.openai_api_key,
            "transport": httpx2.MockTransport(respond),
            "audit_store": InMemoryObjectStorage(),
        }
    ledger = run(
        operation_context,
        engine,
        {
            "development": Path(env["F1_B5_DEVELOPMENT_DIR"]),
            "holdout": Path(env["F1_B5_HOLDOUT_DIR"]),
        },
        destination,
        approved_digest,
        approved_slots,
        **provider,
    )
    rows = ledger.db.execute("SELECT state, wire_hash, reservation FROM dispatch ORDER BY slot")
    assert list(rows) == [("settled", slot["body_pin"], 537288) for slot in ledger.slots.values()]
    if not live:
        assert calls == [slot["body_pin"] for slot in ledger.slots.values()]
        for slot in ledger.slots:
            record = load(destination / f"{slot}.json")
            assert record["status"] == "COMPLETED"
            assert len(record["result"]["equipment"]) == 1
            assert len(record["extraction_candidates"]) == 1
            assert len(record["extraction_evidence"]) == 1
            assert record["audit_sha256"] == digest((destination / f"{slot}.response").read_bytes())
