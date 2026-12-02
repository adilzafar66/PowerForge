"""One-shot execution of the approved F1-C8 validation and first-call schema gate."""

import json
import os
from pathlib import Path
from time import monotonic

import openai
import pytest
from live_driver import Campaign, digest
from screen_dispatch import ATTRIBUTES, RECOGNITION, Screen
from test_live_screen import verify_audits
from test_preflight import ROOT, prepare_campaign

from powerforge_extraction.execution import execute_unit
from powerforge_extraction.stage_execution import StageResult
from test_extraction_operations import operation_context as operation_context
from test_extraction_operations import wait_for_availability

MATRIX_SHA256 = "6c78fa78afe361883eb64d741804c8acf1e7863e591c8c3acde06f35e591b5eb"
DATABASE = "pf_f1c8_live"


@pytest.mark.integration
def test_authorized_f1c8_validation(operation_context):
    if os.environ.get("F1C8_EXECUTE") != "AUTHORIZED_F1C8_LUNA_STANDARD_13_00":
        pytest.skip("F1-C8 requires campaign-specific authorization")
    private = Path(os.environ["F1C8_PRIVATE"])
    api_key = os.environ["F1C8_OPENAI_API_KEY"]
    assert api_key and api_key != "offline-fixture"
    assert digest((ROOT / "validation-matrix.json").read_bytes()) == MATRIX_SHA256
    archive = private / "f1c8/live"
    archive.mkdir(mode=0o700, exist_ok=False)
    ctx = operation_context
    path, matrix, units, _ = prepare_campaign(ctx, archive, private, DATABASE)
    audit_reader = verify_audits(
        ctx, prefix="F1C8_AUDIT_", database=DATABASE, role="f1c8_audit_operator"
    )
    with openai.OpenAI(api_key=api_key, max_retries=0, timeout=20) as client:
        assert client.models.retrieve(matrix["model"]).id == matrix["model"]
    campaign = Campaign(
        path, archive / "dispatch.sqlite", MATRIX_SHA256, [s["slot"] for s in matrix["slots"]]
    )
    screen = Screen(campaign, ctx, archive, expected_profile=matrix["profile_sha256"])

    def run(slot, unit):
        wait_for_availability(ctx, unit)
        settled = screen.execute(slot, unit, api_key=api_key, audit_reader=audit_reader)
        print(slot, settled["status"], settled["error"], flush=True)
        return settled

    for case, stage_units in units.items():
        started = monotonic()
        r = run(case + "R", stage_units[RECOGNITION])
        outcome = "recognition_failed"
        if r["result"] and r["result"]["equipment"]:
            a = run(case + "A", stage_units[ATTRIBUTES])
            outcome = "published" if a["result"] else "attributes_failed"
            if case == "F03":
                assert a["status"] == "COMPLETED" and a["accepted"], (
                    "First Stage 2 response failed the schema, admission or publication gate"
                )
                (archive / "first-stage2-gate.json").write_text(
                    json.dumps(
                        {
                            "slot": "F03A",
                            "accepted": a["accepted"],
                            "quarantined": a["quarantined"],
                            "audit_sha256": a["audit_sha256"],
                        }
                    )
                )
                print("F03A schema, exact audit and publication gate passed", flush=True)
        elif r["result"] is not None:
            assert case != "F03", "First Stage 2 gate has no eligible recognition prerequisite"
            unit = stage_units[ATTRIBUTES]
            wait_for_availability(ctx, unit)
            assert execute_unit(
                unit,
                ctx["factory"],
                ctx["storage"],
                ctx["settings"],
                lambda _: pytest.fail("Empty recognition must skip the provider"),
            )
            with ctx["factory"]() as session:
                assert session.get(StageResult, unit).outcome == "NO_ELIGIBLE_ATTRIBUTES"
            outcome = "no_equipment"
        else:
            assert case != "F03", "First Stage 2 gate requires successful recognition"
        with (archive / f"{case}.page.json").open("x") as stream:
            json.dump({"outcome": outcome, "extraction_seconds": monotonic() - started}, stream)
