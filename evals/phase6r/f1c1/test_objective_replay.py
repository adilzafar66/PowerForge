import os
from pathlib import Path

import pytest
from objective_replay import HERE, origin_verdict, score
from replay import load


def test_existing_origin_cannot_count_as_calculated():
    assert origin_verdict("CALCULATED", "INFERRED", True) == (
        "ORIGIN_UNAVAILABLE_IN_LEGACY_CONTRACT"
    )
    assert origin_verdict("EXTRACTED", "EXTRACTED", False) == ("ORIGIN_MATCH_VALUE_NOT_CONFIRMED")
    assert origin_verdict("EXTRACTED", "INFERRED", True) == "ORIGIN_MISMATCH"
    with pytest.raises(ValueError, match="historical two-origin contract"):
        origin_verdict("CALCULATED", "CALCULATED", True)


def test_frozen_overlay_preserves_coverage_and_unexecuted_denominators():
    result = load(HERE / "objective-results-v1.json")
    metrics = result["historical_end_to_end"]
    assert sum(row.get("opportunities", 0) for row in metrics.values()) == 44
    assert sum(row.get("engineering_correct", 0) for row in metrics.values()) == 36
    assert metrics["CALCULATED"] == {}
    assert result["unexecuted_opportunities"]["CALCULATED"] == 1
    delta = [
        row
        for row in result["opportunities"]
        if row["case"] == "delta" and row["key"].endswith("_connection")
    ]
    assert len(delta) == 2
    assert all(row["expected_origin"] == "EXTRACTED" for row in delta)
    assert all(row["claims"][0]["origin_verdict"] == "ORIGIN_MATCH" for row in delta)


def test_objective_replay_against_restricted_export():
    archive = os.environ.get("F1C_ARCHIVE")
    if not archive:
        pytest.skip("Requires the restricted historical export")
    assert score(Path(archive)) == load(HERE / "objective-results-v1.json")
