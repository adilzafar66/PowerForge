import json
from pathlib import Path

from replay_milestone_a import replay


def test_fixture_replay_is_repeatable_under_revised_policy():
    results = replay()
    assert results == json.loads(
        Path(__file__).with_name("milestone-b-review-results.json").read_text()
    )
    rows = [row for case in results["cases"].values() for row in case["results"]]
    assert len(rows) == 36
    assert sum(row.get("eligibility") == "RECONCILIATION_ELIGIBLE" for row in rows) == 31
    assert sum(row.get("eligibility") == "REVIEW_ONLY" for row in rows) == 1
    assert results["cases"]["recoverable-invalid-region"]["results"][0]["invalid_locators"] == 1
    assert results["cases"]["explicit-precedence"]["results"][1]["normalization"] == "NORMALIZED"
