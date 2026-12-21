import json
from decimal import Decimal

import pytest
from evals.phase65r.inventory_refinement_live import Pinned, settle
from evals.phase65r.inventory_refinement_qualification import evaluate_document
from evals.phase65r.inventory_trial import TERRA

from powerforge_extraction.identities import identity_hash


def test_refined_live_settlement_and_unexpected_writes():
    item = Pinned({"pages": [1], "document": "test"}, b"wire", b"count")
    raw = {
        "model": TERRA,
        "status": "incomplete",
        "usage": {
            "input_tokens": 30,
            "output_tokens": 100,
            "input_tokens_details": {"cached_tokens": 10},
        },
    }
    assert settle(item, json.dumps(raw).encode(), 31)[1] == Decimal("0.0005205")
    raw["usage"]["input_tokens_details"]["cache_write_tokens_details"] = {"ttl_30m_tokens": 1}
    with pytest.raises(ValueError, match="billing"):
        settle(item, json.dumps(raw).encode(), 31)


def test_quantity_group_cannot_credit_an_individual():
    row = {
        "kind": "group",
        "scope": "supplied",
        "equipment_type": "FUSE",
        "quantity": 3,
        "sources": [{"page": 1, "description": "A three-unit group."}],
    }
    admitted = row | {"ordinal": 1}
    case = {"submitted": [row], "admitted": [admitted], "material": {}}
    reference = {
        "individuals": {},
        "groups": {"group-1": {"equipment_type": "FUSE", "quantity": 3}},
        "configurations": {},
    }
    review = {
        "1": {
            "disposition": "group",
            "identity": "group-1",
            "reason": "BOM states quantity three.",
            "submitted_sha256": identity_hash(row),
            "admitted_sha256": identity_hash(admitted),
        }
    }
    metrics = evaluate_document(case, reference, {}, review)["metrics"]
    assert metrics["group_matches"] == metrics["group_quantities_correct"] == 1
    assert metrics["matched_individuals"] == metrics["admitted_individual_claims"] == 0
