import json
import os
from decimal import Decimal
from pathlib import Path

import pytest
from check_examples import HERE, decide, replay, valid_region, verify_scalar


def test_offline_results_reproduce():
    actual = replay()
    assert actual == json.loads((HERE / "example-results-v1.json").read_bytes())
    rows = actual["examples"]
    risky = [
        *rows["uncertain-owner"],
        *rows["unassigned"],
        *rows["source-conflict"],
        *rows["rounded-dimension"],
        rows["explicit-precedence"][1],
    ]
    assert all(not row["eligible_owner_links"] for row in risky)
    assert len(rows["uncertain-owner"]) == 1
    assert rows["shared-owner"][0]["eligible_owner_links"] == ["equipment-1", "equipment-2"]
    assert all(row["source_support"] == "UNVERIFIED" for group in rows.values() for row in group)
    assert rows["synchronous-speed"][0]["normalized_value"] == "1800"
    assert rows["schneider-amp-pole"][0]["normalized_value"] == 3


def test_wrong_registry_type_and_wire_numbers_are_rejected():
    assert verify_scalar("LV_BREAKER", "pole_count", {"value": True, "unit": None})[0] == "REJECT"
    assert verify_scalar("BUS", "enclosure_height", {"value": 1.25, "unit": "in"})[0] == "REJECT"


def test_regions_are_mechanical_checks_only():
    assert valid_region(["0.9", "0.9", "0.1", "0.1"])
    for box in (["0.9", "0.9", "0.11", "0.1"], [0.1, "0", "0.1", "0.1"]):
        assert not valid_region(box)


def test_missing_calculation_input_cannot_normalize():
    corpus = json.loads((HERE / "examples-v1.json").read_bytes())
    example = next(case for case in corpus["examples"] if case["id"] == "synchronous-speed")
    claim = example["response"]["assertions"][0]
    frequency, poles = claim["basis"]["inputs"]
    assert Decimal(claim["proposal"]["value"]) == (
        120 * Decimal(frequency["value"]) / poles["value"]
    )
    claim["basis"]["inputs"][1]["value"] = None
    assert decide(claim, example["subjects"])[1] == "MISSING_CALCULATION_INPUT"


def test_retained_baseline_dispositions():
    archive = os.getenv("F1C_ARCHIVE")
    if not archive:
        pytest.skip("Restricted historical archive is required")
    from replay import verified_stage

    pins = json.loads((HERE.parent / "f1c1/adjudication.json").read_bytes())["audit_sha256"]
    for slot, checks in {
        "A01": {"attr-1": "UNREPRESENTABLE_VALUE_FORM", "attr-4": "PROPOSAL_TYPE_MISMATCH"},
        "A03": {"attr-4": "SOURCE_VALUE_MISMATCH", "attr-15": "SOURCE_VALUE_MISMATCH"},
        "A04": {"attr-14": "UNREPRESENTABLE_VALUE_FORM", "attr-26": None},
        "A07": {"attr-16": "UNIT_MISSING_OR_AMBIGUOUS"},
    }.items():
        _, _, candidates, _ = verified_stage(Path(archive), slot, pins[slot])
        assert {ref: candidates[ref]["reason_code"] for ref in checks} == checks
