"""Regression for owner-specific credit and assertion audit coverage."""

import pytest
from evals.phase65r.i7b_score import score

from powerforge_extraction.identities import identity_hash


def test_comparison_tracks_source_review_and_preserves_owner_specific_recall():
    assertion = {
        "ordinal": 1,
        "canonical_value": "500",
        "canonical_unit": "A",
        "submitted": {"attribute": "trip_rating", "origin": "EXTRACTED"},
    }
    reference = {
        "cases": {
            "demo": {
                owner: {"fields": [{"key": "trip_rating", "origin": "EXTRACTED"}]}
                for owner in ("E1", "E2")
            }
        },
    }
    receipts = [
        {
            "key": arm,
            "arm": arm,
            "entry": {"case": "demo", "members": [{"equipment_id": "E1"}, {"equipment_id": "E2"}]},
            "usage": {"input_tokens": 100, "output_tokens": 50},
            "cost_usd": "0.00035",
            "latency_seconds": 1.0,
        }
        for arm in ("individual", "batch")
    ]
    admissions = {
        arm: {
            "diagnostics": [],
            "incomplete_details": None,
            "owners": {
                owner: {"status": "completed", "diagnostics": [], "assertions": [assertion]}
                for owner in ("E1", "E2")
            },
        }
        for arm in ("individual", "batch")
    }
    votes = {
        f"{arm}/{owner}/1": {
            "assertion_sha256": identity_hash(assertion),
            "status": "wrong_owner" if (arm, owner) == ("batch", "E2") else "supported",
            "reason": "Checked the member's separate schedule row",
        }
        for arm in ("individual", "batch")
        for owner in ("E1", "E2")
    }
    result = score(reference, receipts, admissions, votes)["demo"]
    assert result["lost"] == [("E2", "trip_rating")]
    assert result["gained"] == []
    assert result["arms"]["batch"]["precision_numerator"] == 1
    assert result["arms"]["batch"]["precision_denominator"] == 2
    votes["batch/E2/1"]["assertion_sha256"] = "modified"
    with pytest.raises(ValueError, match="Invalid assertion adjudication"):
        score(reference, receipts, admissions, votes)
