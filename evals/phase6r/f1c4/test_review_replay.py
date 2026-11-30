import hashlib
import json
import os
from pathlib import Path

import pytest
from review_replay import HERE, effective, group, replay

FIXTURES = json.loads((HERE / "fixtures.json").read_bytes())


def test_frozen_cases():
    assert replay(FIXTURES) == json.loads((HERE / "results.json").read_bytes())


def test_precedence_and_grouping_do_not_depend_on_completion_order():
    case = FIXTURES["precedence"][0]
    result = effective(case["type"], case["key"], list(reversed(case["assertions"])))
    expected = case["expected"]
    assert (result["state"], result["value"], result["support"]) == (
        expected["state"],
        expected["value"],
        expected["support"],
    )
    assert sorted(result["precedence_alternatives"]) == sorted(expected["precedence_alternatives"])
    assert sorted(result["retained"], key=lambda x: x["id"]) == sorted(
        expected["retained"], key=lambda x: x["id"]
    )
    pairs = {frozenset(("a", "b")), frozenset(("b", "c"))}
    assert (
        group(["c", "b", "a"], pairs)
        == group(["a", "c", "b"], pairs)
        == [
            ["a"],
            ["b"],
            ["c"],
        ]
    )


def test_source_review_and_exact_retained_simson_audit():
    baseline = HERE.parent / "f1c4p1"
    reviews = json.loads((baseline / "p2-r-adjudication.json").read_bytes())["probes"]
    matched = [
        p
        for p in reviews
        if p["workload"] == "Simson" and p["arm"] == "A" and p["attribute"] == "xd"
    ]
    assert [(p["slot"], p["assertion_ordinal"], p["evidence_verdict"]) for p in matched] == [
        (2, 6, "SUFFICIENT"),
        (2, 13, "SUFFICIENT"),
    ]
    private = os.getenv("F1C_PRIVATE")
    if not private:
        pytest.skip("Restricted P2 response archive required")
    pin = json.loads((baseline / "p2-results.json").read_bytes())["slots"][1]
    raw = (Path(private) / "f1c4-p2" / "02.response").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == pin["output_sha256"]
    actual = json.loads(raw)["assertions"]
    for case, review in zip(FIXTURES["precedence"][-2:], matched, strict=True):
        original = actual[review["assertion_ordinal"] - 1]
        assert original["attribute"] == case["key"]
        assert original["proposal"] == case["assertions"][0]["proposal"]
        assert original["origin"] == "EXTRACTED"
        assert all(loc["page"] == "D06" for loc in original["evidence"])
    assert "saturated" in actual[5]["condition"].lower()
    assert "unsaturated" in actual[12]["condition"].lower()
