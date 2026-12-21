import json
from decimal import Decimal

import pytest
from evals.phase65r.inventory_admission import candidate, project
from evals.phase65r.inventory_trial import GATE, LUNA, OUTPUT, TERRA, arm_bodies, full_output_cost


def envelope(payload, model=LUNA):
    return {
        "model": model,
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": json.dumps(payload)}],
            }
        ],
    }


def test_arm_factors_keep_source_and_control_bytes():
    guide = '[{"type":"BUS","description":"Bus assembly","attributes":["voltage"]}]'
    body = {
        "model": LUNA,
        "instructions": "Pinned control\n\nRegistry guidance:\n" + guide,
        "input": [{"role": "user", "content": [{"type": "input_text", "text": "source"}]}],
        "reasoning": {"effort": "high"},
        "max_output_tokens": OUTPUT,
        "text": {"format": {"schema": {"title": "existing"}}},
    }
    original = json.dumps(body).encode()
    earlier = json.dumps(
        body | {"instructions": "Earlier review\n\nRegistry guidance:\n" + guide}
    ).encode()
    arms = arm_bodies(original, earlier)
    converted = {arm: json.loads(wire) for arm, wire in arms.items()}
    assert arms["A"] == original
    assert arms["B"] == earlier
    assert converted["D"] == converted["C"] | {"model": TERRA}
    assert converted["C"]["input"] == body["input"]
    assert "BUS: Bus assembly" in converted["C"]["instructions"]
    assert "voltage" not in converted["C"]["instructions"]
    changed = json.dumps(body | {"input": []}).encode()
    with pytest.raises(ValueError, match="Historical controls differ"):
        arm_bodies(original, changed)


def test_partial_inventory_preserves_valid_citations_without_expanding_group():
    sources = [
        {"page": 1, "role": "identification", "description": "Panel name on drawing title"},
        {"page": 1, "role": "technical", "description": "Top-left occupied three-pole block"},
        {"page": 2, "role": "parent", "description": "See p. 2"},
        {"page": 5, "role": "selection", "description": "Marked order"},
    ]
    row = {
        "equipment_type": "LV_BREAKER",
        "kind": "individual",
        "scope": "supplied",
        "tag": None,
        "manufacturer": None,
        "model_or_code": "C123",
        "position": "Panel C, circuit 1",
        "phase": None,
        "parent_assembly": "Panel C",
        "quantity": None,
        "sources": sources,
        "uncertainties": [],
    }
    group = row | {"kind": "group", "quantity": 3}
    raw = envelope({"equipment": [row, row | {"quantity": 3}, group], "unresolved": []})
    seen = project(raw, 2, model=LUNA, simplified=True)
    assert len(seen["submitted"]) == 3
    assert [item["ordinal"] for item in seen["admitted"]] == [1, 3]
    assert [item["sources"] for item in seen["admitted"]] == [sources[:2], sources[:2]]
    assert candidate(seen["admitted"][0])
    assert not candidate(seen["admitted"][1])
    assert not candidate(seen["admitted"][0] | {"position": None})
    assert seen["status"] == "partial"


def test_graph_admission_uses_explicit_expected_model():
    payload = {
        "document_kind": "drawing",
        "nodes": [],
        "evidence": [],
        "associations": [],
        "relationships": [],
        "coverage": [],
        "unresolved": [],
    }
    raw = envelope(payload, TERRA)
    assert project(raw, 1, model=TERRA, simplified=False)["status"] == "partial"
    assert project(raw, 1, model=LUNA, simplified=False)["status"] == "unavailable"


def test_reservation_uses_model_rates_and_hold():
    assert 3 * full_output_cost(LUNA, GATE) + 3 * full_output_cost(TERRA, GATE) == Decimal(
        "1.200672"
    )
    with pytest.raises(ValueError, match="trial gate"):
        full_output_cost(TERRA, GATE + 1)
