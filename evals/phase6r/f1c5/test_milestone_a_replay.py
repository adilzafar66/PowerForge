import json
from pathlib import Path

from replay_milestone_a import replay


def test_fixture_replay_is_repeatable_and_review_only():
    results = replay()
    assert results == json.loads(Path(__file__).with_name("milestone-a-results.json").read_text())
    rows = [row for case in results["cases"].values() for row in case["results"]]
    assert len(rows) == 36
    assert {row["eligibility"] for row in rows if "eligibility" in row} == {"REVIEW_ONLY"}
    assert results["cases"]["recoverable-invalid-region"]["results"][0]["invalid_locators"] == 1
    assert results["cases"]["explicit-precedence"]["results"][1]["normalization"] == "UNRESOLVED"
