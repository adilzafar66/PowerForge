import json
import os
from pathlib import Path

import pytest
from replay import HERE, evaluate, identity, precedence


def test_frozen_automatic_decisions_match_results():
    private = os.getenv("F1C_PRIVATE")
    if not private:
        pytest.skip("Restricted historical archive required")
    assert evaluate(Path(private)) == json.loads((HERE / "results.json").read_bytes())


def test_reference_format_does_not_override_ambiguous_identity():
    source = {
        "document": "D",
        "page": "S01",
        "type": "LV_BREAKER",
        "tag": "M1",
        "bound_text": ["See sheet S02, equipment M1."],
    }
    target = source | {"page": "S02", "printed_ids": ["M1", "M1"]}
    assert identity(source, target, exact_tag_only=True) == "SAME"
    assert identity(source, target) == "ABSTAIN"
    assert identity(source, target | {"printed_ids": ["M1"]}) == "SAME"
    assert identity(source, target | {"document": "Other"}) == "DISTINCT"


def test_precedence_does_not_promote_derived_over_unresolved_explicit():
    explicit = {
        "owner": "INDIVIDUAL",
        "disposition": "SPECIFIED",
        "origin": "EXTRACTED",
        "anchor": "table-scope",
        "condition": "Supplied",
        "proposal": None,
    }
    calculated = explicit | {"origin": "CALCULATED", "proposal": {"value": "600", "unit": "A"}}
    assert precedence("LV_BREAKER", "trip_rating", explicit, calculated) == "ABSTAIN"
    assert precedence("LV_BREAKER", "trip_rating", calculated, explicit) == "ABSTAIN"
