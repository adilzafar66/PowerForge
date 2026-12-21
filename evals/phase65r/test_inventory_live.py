import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from evals.phase65r.inventory_live import Pinned, settle
from evals.phase65r.inventory_replay import contextualize
from evals.phase65r.inventory_score import score_trial
from evals.phase65r.inventory_trial import TERRA

from powerforge_extraction.identities import identity_hash


def test_terra_settlement_uses_terra_rate_and_checks_cache_writes():
    trial = Pinned({"arm": "D", "model": TERRA, "pages": 1}, b"wire", b"count")
    raw = {
        "model": TERRA,
        "status": "incomplete",
        "usage": {
            "input_tokens": 1000,
            "output_tokens": 200,
            "input_tokens_details": {"cached_tokens": 100},
        },
    }
    assert settle(trial, json.dumps(raw).encode(), 1000)[1:] == (
        Decimal("0.001905"),
        {"status": "unavailable", "submitted": None, "admitted": [], "diagnostics": []},
    )
    raw["usage"]["input_tokens_details"]["cache_write_tokens"] = 1
    with pytest.raises(ValueError, match="billing"):
        settle(trial, json.dumps(raw).encode(), 1000)


def test_archived_recovery_projection_does_not_restore_rejected_rows():
    parent = {"subject_id": "cabinet", "tag": "Cabinet-1"}
    child = {"subject_id": "breaker", "parent_subject_id": "cabinet", "scope": "assembly_member"}
    submitted, admitted = contextualize("B", {"submitted": [parent, child], "admitted": [parent]})
    assert submitted[1]["parents"] == ["Cabinet-1"]
    assert set(admitted) == {"1"}


def test_usable_credit_needs_a_verified_admitted_technical_page():
    raw = {
        "ordinal": 1,
        "kind": "individual",
        "scope": "supplied",
        "equipment_type": "BUS",
        "tags": [],
        "models": [],
        "manufacturers": [],
        "parents": [],
        "pages": {"technical": [1], "selection": []},
    }
    occurrence = SimpleNamespace(
        id="bus",
        individual=True,
        equipment_type="BUS",
        model=None,
        parent_id=None,
        primary=[SimpleNamespace(page=1)],
        selection=[],
        fields=[],
    )
    decision = {
        "row_sha256": identity_hash(raw),
        "disposition": "match",
        "occurrence": "bus",
        "reason": "Drawing title names the single project bus.",
        "usable": True,
        "verified_pages": {"technical": [1], "selection": []},
        "parent": "missing",
        "position": "correct",
    }
    case = {"submitted": [raw], "admitted": {"1": raw}}
    assert (
        score_trial(case, SimpleNamespace(occurrences=[occurrence]), {"bus": {}}, {"1": decision})[
            "usable"
        ]["matched"]
        == 1
    )
    case["admitted"]["1"] = raw | {"pages": {"technical": [], "selection": []}}
    with pytest.raises(ValueError, match="Usable row lacks"):
        score_trial(case, SimpleNamespace(occurrences=[occurrence]), {"bus": {}}, {"1": decision})
