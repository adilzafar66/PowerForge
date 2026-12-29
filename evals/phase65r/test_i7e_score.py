import pytest
from evals.phase65r.i7e_score import evaluate

from powerforge_extraction.identities import identity_hash


def test_supplemental_support_is_separate_and_bound_to_the_attribute():
    assertion = {
        "ordinal": 1,
        "submitted": {"attribute": "sensor_rating", "origin": "EXTRACTED"},
    }
    owner = {
        "fields": [{"key": "trip_rating", "origin": "EXTRACTED"}],
        "supplemental_targets": [{"key": "sensor_rating", "id": "scheduled-sensor"}],
    }
    receipts = [
        {
            "key": arm,
            "arm": arm,
            "entry": {"case": "case", "members": [{"equipment_id": "E1"}]},
            "usage": {"input_tokens": 100, "output_tokens": 25},
            "cost_usd": "0.000225",
            "latency_seconds": 1,
        }
        for arm in ("individual", "batch")
    ]
    admissions = {
        arm: {
            "diagnostics": [],
            "incomplete_details": None,
            "owners": {
                "E1": {
                    "status": "completed",
                    "diagnostics": [],
                    "assertions": [assertion] if arm == "individual" else [],
                }
            },
        }
        for arm in ("individual", "batch")
    }
    vote = {
        "assertion_sha256": identity_hash(assertion),
        "status": "additional",
        "reason": "Independently checked the printed sensor rating",
        "supplements": ["scheduled-sensor"],
    }
    args = (
        {"cases": {"case": {"E1": owner}}},
        {"receipts": receipts, "admissions": admissions},
        {"assertions": {"individual/E1/1": vote}},
        1000,
    )
    result = evaluate(*args)["case"]
    individual = result["arms"]["individual"]
    assert individual["recall_numerator"] == 0
    assert individual["supplemental_numerator"] == 1
    assert individual["minimum_output_headroom"] == 975
    assert result["supplemental_lost"] == [("E1", "scheduled-sensor")]
    vote["status"] = "wrong_owner"
    with pytest.raises(ValueError, match="supported target assertion"):
        evaluate(*args)
