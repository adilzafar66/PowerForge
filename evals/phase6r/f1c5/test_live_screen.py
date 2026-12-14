"""Opt-in execution of the approved F1-C5 initial validation only."""

import json
import os
from contextlib import closing
from functools import partial
from io import BytesIO
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest
from live_driver import digest
from screen_dispatch import ATTRIBUTES, RECOGNITION
from sqlalchemy import create_engine, text
from test_screen_rehearsal import KEPT, configure, frozen_sources, make_screen

from powerforge_document_processing.storage.base import StorageError
from powerforge_document_processing.storage.s3 import S3ObjectStorage
from powerforge_extraction.audit_reader import read_audit
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.response_audit import audit_prefix, response_audit_writer
from powerforge_extraction.stage_execution import StageResult
from test_extraction_operations import (
    operation_context as operation_context,
)
from test_extraction_operations import wait_for_availability


def verify_audits(
    ctx,
    *,
    prefix="F1C5_AUDIT_",
    database="pf_f1c5_screen",
    role="screen_audit_operator",
    database_url=None,
):
    settings = ctx["settings"]
    settings.extraction_response_audit_endpoint_url = os.environ[prefix + "ENDPOINT"]
    settings.extraction_response_audit_bucket = os.environ[prefix + "BUCKET"]
    settings.extraction_response_audit_write_access_key = os.environ[prefix + "WRITER"]
    settings.extraction_response_audit_write_secret_key = os.environ[prefix + "WRITER_SECRET"]
    assert settings.extraction_response_audit_write_access_key != os.environ[prefix + "READER"]
    reader = S3ObjectStorage(
        endpoint_url=settings.extraction_response_audit_endpoint_url,
        public_endpoint_url=None,
        bucket=settings.extraction_response_audit_bucket,
        region=settings.s3_region,
        access_key=os.environ[prefix + "READER"],
        secret_key=os.environ[prefix + "READER_SECRET"],
        head_before_put=False,
    )
    operator = create_engine(
        database_url or os.environ[prefix + "DATABASE_URL"], hide_parameters=True
    )
    with operator.connect() as conn:
        assert conn.execute(
            text("""
            SELECT current_database(), current_user,
                   has_table_privilege('extraction_response_audits', 'SELECT'),
                   has_column_privilege('extraction_response_audit_reads',
                       'work_unit_id', 'INSERT'),
                   has_table_privilege('extraction_response_audits', 'INSERT'),
                   has_table_privilege('extraction_response_audit_reads', 'INSERT')
        """)
        ).one() == (database, role, True, True, False, False)
    probe = b'{"rehearsal":"audit permissions"}'
    for stage in (RECOGNITION, ATTRIBUTES):
        writer = response_audit_writer(
            settings, settings.extraction_response_audit_retention_days, stage
        )
        key = f"{audit_prefix(30, stage)}{uuid4()}/{digest(probe)}.json"
        writer.put(key, BytesIO(probe), len(probe), "application/json")
        with closing(reader.get(key)) as stream:
            assert stream.read() == probe
        with pytest.raises(StorageError):
            reader.put(key + ".denied", BytesIO(probe), len(probe), "application/json")
        with pytest.raises(StorageError):
            writer.get(key)
    return partial(read_audit, operator, reader)


@pytest.mark.integration
def test_authorized_f1c5_screen(operation_context):
    if os.environ.get("F1C5_LIVE_EXECUTE") != "AUTHORIZED_REVISED_H04_LUNA_STANDARD_12_00":
        pytest.skip("Live campaign requires explicit one-shot launch")
    root = Path(os.environ["F1C5_REHEARSAL_DIR"])
    archive = root / "live"
    archive.mkdir(mode=0o700, exist_ok=False)
    ctx = operation_context
    engine = configure(ctx)
    screen = make_screen(ctx, root, archive)
    audit_reader = verify_audits(ctx)
    settings = ctx["settings"]
    api_key = os.environ["F1C5_OPENAI_API_KEY"]
    assert api_key and api_key != "offline-fixture"
    print("Both-stage restricted audit preflight verified", flush=True)
    units, _ = frozen_sources(ctx, root, engine)
    assert list(units) == KEPT

    def run(stage, unit, slot):
        wait_for_availability(ctx, unit)
        result = screen.execute(slot, unit, api_key=api_key, audit_reader=audit_reader)
        print(slot, stage, result["status"], result["error"], flush=True)
        return result

    for case in KEPT:
        start = monotonic()
        r = run(RECOGNITION, units[case][RECOGNITION], case + "R")
        outcome = "recognition_failed"
        if r["result"] and r["result"]["equipment"]:
            a = run(ATTRIBUTES, units[case][ATTRIBUTES], case + "A")
            outcome = "published" if a["result"] else "attributes_failed"
        elif r["result"] is not None:
            # Settle the ordinary worker skip. A provider factory must never be called here.
            unit = units[case][ATTRIBUTES]
            wait_for_availability(ctx, unit)
            assert execute_unit(
                unit,
                ctx["factory"],
                ctx["storage"],
                settings,
                lambda _: pytest.fail("Empty recognition unexpectedly requested a provider"),
            )
            with ctx["factory"]() as session:
                assert session.get(StageResult, unit) is not None
            outcome = "no_equipment"
        with (archive / f"{case}.page.json").open("x") as stream:
            json.dump({"outcome": outcome, "extraction_seconds": monotonic() - start}, stream)
