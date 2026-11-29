"""Explicitly gated campaign runner using the ordinary operation and worker entry points."""

import json
import os
from pathlib import Path

import pytest
from live_driver import Campaign, digest
from sqlalchemy import create_engine, select
from test_offline import STAGE1, admit, prepare

from extraction_worker.tesseract import TesseractProvider
from powerforge_document_processing.storage.s3 import S3ObjectStorage
from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.orchestration import ExtractionCoordinator
from powerforge_extraction.publication_records import Candidate, Fragment
from powerforge_extraction.stage_execution import StageResult, validate_plan
from powerforge_shared.config import get_settings
from test_extraction_operations import advance, new_source, wait_for_availability
from test_extraction_operations import operation_context as operation_context

HERE = Path(__file__).resolve().parent


@pytest.mark.integration
def test_execute_authorized_campaign(operation_context):
    if os.getenv("F1_B5_EXECUTE") != "APPROVED_POWERFORGE_STANDARD_16_50":
        pytest.skip("Live execution requires an explicitly enabled isolated environment")
    ctx = operation_context
    runtime = get_settings()
    if not runtime.database_url.endswith("/milestone_b5_linux"):
        pytest.fail("Expected isolated F1-B5 database")
    secrets = os.environ
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.openai_api_key = secrets["F1_B5_OPENAI_API_KEY"]
    settings.extraction_max_attempts = 1
    settings.extraction_attribute_prompt_variant = "core-catalog-v1"
    settings.extraction_attribute_output_version = "server-owned-assertions-v1"
    settings.extraction_response_audit_endpoint_url = secrets["F1_B5_AUDIT_ENDPOINT"]
    settings.extraction_response_audit_bucket = secrets["F1_B5_AUDIT_BUCKET"]
    settings.extraction_response_audit_write_access_key = secrets["F1_B5_WRITER"]
    settings.extraction_response_audit_write_secret_key = secrets["F1_B5_WRITER_SECRET"]
    settings.s3_region = secrets["F1_B5_AUDIT_REGION"]
    engine = TesseractProvider(
        runtime.enrichment_tesseract_binary, runtime.enrichment_tessdata_directory
    )
    settings.enrichment_ocr_configuration = json.dumps(
        {
            "identity": engine.identity.model_dump(mode="json"),
            "settings": engine.settings.model_dump(mode="json"),
        }
    )
    reader = S3ObjectStorage(
        endpoint_url=settings.extraction_response_audit_endpoint_url,
        public_endpoint_url=None,
        access_key=secrets["F1_B5_READER"],
        secret_key=secrets["F1_B5_READER_SECRET"],
        bucket=settings.extraction_response_audit_bucket,
        region=settings.s3_region,
    )
    audit_db = create_engine(secrets["F1_B5_AUDIT_DATABASE_URL"], hide_parameters=True)
    destination = Path(secrets["F1_B5_PRIVATE_DIR"])
    if destination.is_symlink() or destination.stat().st_mode & 0o077:
        pytest.fail("Expected private campaign destination")
    campaign = Campaign(
        HERE / "live-matrix.json",
        destination / "ledger.sqlite",
        secrets["F1_B5_APPROVED_MATRIX_SHA"],
        secrets["F1_B5_APPROVED_SLOTS"].split(","),
    )
    profile = extraction_profile(settings)
    assert profile.identity_hash == campaign.matrix["execution_profile_sha256"]
    assert set(campaign.slots) == campaign.approved
    from powerforge_extraction.response_audit import response_audit_writer

    for stage in profile.stages:
        response_audit_writer(settings, profile.response_audit_retention_days, stage)

    dev = json.loads((HERE / "development-results.json").read_bytes())
    holdout = json.loads((HERE / "holdout-preflight.json").read_bytes())
    pages = {
        f"D{i:02}": (secrets["F1_B5_DEVELOPMENT_DIR"], row)
        for i, row in enumerate((r for r in dev["rows"] if r["scenario"] == "success"), 1)
    }
    pages.update({r["id"]: (secrets["F1_B5_HOLDOUT_DIR"], r) for r in holdout["pages"]})
    uploads = {}
    selected = {}
    for name, (directory, row) in pages.items():
        path = Path(directory) / row["pdf"]
        if path not in uploads:
            original = path.read_bytes()
            assert digest(original) == row["pdf_sha256"]
            uploads[path] = new_source(ctx, path.name, original)
        selected[name] = {**uploads[path], "pages": [row["page"]]}
        prepare(ctx, selected[name], engine)
        op, run, units = admit(ctx, selected[name])
        with ctx["factory"].begin() as session:
            unit = session.get(ExtractionWorkUnit, units[STAGE1])
            expected = row.get("image_sha256") or row["analysis_image_sha256"]
            assert validate_plan(session, unit, profile).image.sha256 == expected
            ExtractionCoordinator(session, settings).cancel(run)
        advance(ctx, op)

    def execute(slot, unit_id):
        wait_for_availability(ctx, unit_id)
        campaign.execute(
            slot,
            unit_id,
            ctx["factory"],
            ctx["storage"],
            settings,
            None,
            api_key=settings.openai_api_key,
            audit_reader=reader,
            audit_database=audit_db,
            verified_billing_basis=secrets["F1_B5_BILLING_BASIS"],
        )
        from powerforge_extraction.audit_reader import read_audit

        raw = read_audit(audit_db, reader, unit_id)
        with ctx["factory"]() as session:
            unit = session.get(ExtractionWorkUnit, unit_id)
            result = session.get(StageResult, unit_id)
            record = {
                "stage": unit.stage,
                "status": str(unit.status),
                "error": unit.error_code,
                "performance": unit.performance,
                "result": result.payload if result else None,
                "audit_sha256": digest(raw),
            }
            for relation in (Candidate, Fragment):
                rows = session.execute(
                    select(relation.__table__).where(relation.work_unit_id == unit_id)
                ).mappings()
                record[relation.__tablename__] = [dict(row) for row in rows]
        with (destination / f"{slot}.response").open("xb") as stream:
            stream.write(raw)
        with (destination / f"{slot}.json").open("x") as stream:
            json.dump(record, stream, default=str)
        print(slot, record["status"], flush=True)
        return record["result"]

    children = {s["prerequisite_slot"]: s for s in campaign.matrix["slots"] if s["stage"] != STAGE1}
    for spec in campaign.matrix["slots"]:
        if spec["stage"] != STAGE1:
            continue
        slot = spec["slot"]
        op, run, units = admit(ctx, selected[slot.split("-")[0]])
        recognized = execute(slot, units[STAGE1])
        child = children.get(slot)
        if child and recognized and recognized.get("equipment"):
            execute(child["slot"], units[child["stage"]])
        else:
            with ctx["factory"].begin() as session:
                from powerforge_extraction.models import ExtractionRun

                if session.get(ExtractionRun, run).status in {"PENDING", "RUNNING"}:
                    ExtractionCoordinator(session, settings).cancel(run)
        advance(ctx, op)
