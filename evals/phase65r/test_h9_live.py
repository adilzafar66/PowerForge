import json
from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace

import pytest
from evals.phase65r import h6_batch
from evals.phase65r.h9_engineering_score import check_review, parent_metrics
from evals.phase65r.h9_live import check_schema, gate
from evals.phase65r.h9_qualification import operating


@dataclass(frozen=True)
class Trial:
    key: str
    arm: str
    gate: int

    @property
    def entry(self):
        return {}

    @property
    def wire(self):
        return self.key.encode()

    @property
    def count_wire(self):
        return self.wire

    def reserve(self, tokens):
        return Decimal(tokens) / 1000


def test_mixed_family_gates_hold_only_out_of_bounds_body(tmp_path, monkeypatch):
    monkeypatch.setattr(h6_batch, "private_destination", lambda path: path)
    calls = []
    rows = h6_batch.run_batch(
        [Trial("big", "review", 15), Trial("small", "focus", 5)],
        tmp_path,
        lambda wire: json.dumps({"input_tokens": 10}).encode(),
        lambda wire: calls.append(wire) or b"original output",
        limits={"review": (1, 8), "focus": (1, 8)},
        count_limit=2,
        input_limit=gate,
        ceiling=Decimal("0.1"),
        settle=lambda item, data, exact: (
            {"input_tokens": exact, "output_tokens": 2},
            Decimal("0.004"),
            {"status": "admitted"},
        ),
    )
    assert calls == [b"big"]
    assert [row["status"] for row in rows] == ["admitted", "input_capacity"]
    assert not (tmp_path / "small" / "provider-response.bin").exists()
    report = operating(rows)
    assert report["focus"]["capacity_holds"] == 1
    assert report["review"]["usd"] == "0.004"


def test_live_schema_check_preserves_closed_wire_contract():
    check_schema(
        {
            "type": "object",
            "properties": {"ref": {"type": "string"}},
            "required": ["ref"],
            "additionalProperties": False,
        }
    )
    with pytest.raises(ValueError, match="fully required"):
        check_schema({"type": "object", "properties": {"ref": {"type": "string"}}})


def test_occurrence_review_rejects_changed_admitted_claim():
    from powerforge_extraction.identities import identity_hash

    receipt = {"request_sha256": "request", "response_sha256": "response"}
    member = SimpleNamespace(equipment_type="PANEL", individual=True)
    row = {"registry_type": "PANEL", "tag": "P1"}
    review = receipt | {
        "rows": {
            "n1": {
                "row_sha256": identity_hash(row),
                "disposition": "match",
                "occurrence_id": "panel",
                "rationale": "Printed title and bus position identify the panel.",
            }
        }
    }
    assert check_review(receipt, {"n1": row}, review, "fixture", {"panel": member})
    with pytest.raises(ValueError, match="Unbound"):
        check_review(receipt, {"n1": row | {"tag": "P2"}}, review, "fixture", {"panel": member})


def test_system_membership_cannot_substitute_for_its_immediate_parent():
    members = {
        "breaker": SimpleNamespace(individual=True, parent_id="cubicle"),
        "cubicle": SimpleNamespace(individual=True, parent_id=None),
        "system": SimpleNamespace(individual=False, parent_id=None),
    }
    handoffs = [
        {"id": "child", "observations": [{"id": "b"}], "physical_parent": "overall"},
        {"id": "enclosure", "observations": [{"id": "c"}], "physical_parent": None},
        {"id": "overall", "observations": [{"id": "s"}], "physical_parent": None},
    ]
    matches = {"b": "breaker", "c": "cubicle", "s": "system"}
    assert parent_metrics(members, handoffs, matches)["physical_parent_verified_exact"] == 0
    handoffs[0]["physical_parent"] = "enclosure"
    assert parent_metrics(members, handoffs, matches)["physical_parent_verified_exact"] == 1
