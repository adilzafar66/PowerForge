"""One-shot launcher for the frozen F1-C6 campaign on disposable services."""

import json
import os
from pathlib import Path
from time import monotonic

import pytest
from live_driver import Campaign, digest
from screen_dispatch import ATTRIBUTES, RECOGNITION, Screen
from sqlalchemy import text
from test_live_screen import verify_audits
from test_validation_rehearsal import ROOT, configure, freeze

from powerforge_api.db import get_engine
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.stage_execution import StageResult
from powerforge_shared.config import get_settings
from test_extraction_operations import operation_context as operation_context
from test_extraction_operations import wait_for_availability

MATRIX_SHA256 = "9452bd9b56381f69aac8db834b854300f0454496e113e50bc5d0fc24d8a08f1c"


@pytest.mark.integration
def test_authorized_f1c6_validation(request):
    if os.environ.get("F1C6_LIVE_EXECUTE") != "AUTHORIZED_F1C6_LUNA_STANDARD_15_50":
        pytest.skip("Live campaign requires explicit one-shot launch")
    root = Path(os.environ["F1C6_REHEARSAL_DIR"])
    reviewed = Path(os.environ["F1C6_REPEAT_DIR"])
    api_key = os.environ["F1C6_OPENAI_API_KEY"]
    assert api_key and api_key != "offline-fixture"
    assert digest((ROOT / "validation-matrix.json").read_bytes()) == MATRIX_SHA256

    database = "pf_f1c6_live"
    assert get_settings().database_url.endswith("/" + database)
    with get_engine().connect() as connection:
        assert connection.scalar(text("SELECT current_database()")) == database
    ctx = request.getfixturevalue("operation_context")
    engine = configure(ctx, database)
    archive = root / "live"
    archive.mkdir(mode=0o700, exist_ok=False)
    audit_reader = verify_audits(ctx, prefix="F1C6_AUDIT_", database=database)
    matrix, units, _ = freeze(ctx, reviewed, root, engine, archive)
    spec = json.loads(matrix.read_bytes())
    campaign = Campaign(
        matrix, archive / "dispatch.sqlite", MATRIX_SHA256, [s["slot"] for s in spec["slots"]]
    )
    screen = Screen(campaign, ctx, archive, expected_profile=spec["profile_sha256"])

    def run(unit, slot):
        wait_for_availability(ctx, unit)
        result = screen.execute(slot, unit, api_key=api_key, audit_reader=audit_reader)
        print(slot, result["status"], result["error"], flush=True)
        return result

    for case, page_units in units.items():
        start = monotonic()
        r = run(page_units[RECOGNITION], case + "R")
        outcome = "recognition_failed"
        if r["result"] and r["result"]["equipment"]:
            a = run(page_units[ATTRIBUTES], case + "A")
            outcome = "published" if a["result"] else "attributes_failed"
        elif r["result"] is not None:
            unit = page_units[ATTRIBUTES]
            wait_for_availability(ctx, unit)
            assert execute_unit(
                unit,
                ctx["factory"],
                ctx["storage"],
                ctx["settings"],
                lambda _: pytest.fail("Empty recognition unexpectedly requested a provider"),
            )
            with ctx["factory"]() as session:
                assert session.get(StageResult, unit).outcome == "NO_ELIGIBLE_ATTRIBUTES"
            outcome = "no_equipment"
        with (archive / f"{case}.page.json").open("x") as stream:
            json.dump({"outcome": outcome, "extraction_seconds": monotonic() - start}, stream)
