import json
from pathlib import Path

from scope_adjusted import BASELINE, summarize


def test_scope_view_retains_negative_control_and_preserves_historical_counts():
    result = summarize(BASELINE)
    cohorts = result["cohorts"]
    scope = cohorts["acceptance_scope_holdout_and_negative_control"]
    positive = cohorts["in_scope_positive_holdout_diagnostic"]
    negative = cohorts["negative_control"]
    excluded = cohorts["excluded_historical_system_drawing"]
    assert scope["pages"] == ("H02", "H03", "H04")
    assert scope["end_to_end_correct"] == [13, 16]
    assert scope["unsupported"] == [5, 23]
    assert positive["unsupported"] == [3, 21]
    assert negative["end_to_end_correct"] == [0, 0]
    assert negative["unsupported"] == [2, 2]
    assert excluded["end_to_end_correct"] == [5, 14]
    assert scope["provider_calls"] + excluded["provider_calls"] == 8
    archived = sum(
        page["engineering_review"]["correct_opportunities"]
        for case, page in json.loads(BASELINE.read_bytes())["pages"].items()
        if case.startswith("H")
    )
    assert archived == scope["end_to_end_correct"][0] + excluded["end_to_end_correct"][0] == 18


def test_adjudication_covers_each_pending_in_scope_ordinal_once():
    baseline = json.loads(BASELINE.read_bytes())["pages"]
    followup = json.loads(Path(__file__).with_name("second-pass-adjudication.json").read_bytes())
    assert followup["historical_scores_modified"] is False
    assert set(followup["pages"]) == set(baseline) - {"H01"}
    for case, groups in followup["pages"].items():
        current = baseline[case]["engineering_review"]
        expected = set(
            current["wrong_claim_ordinals"]
            + current["unsupported_claim_ordinals"]
            + current["uncertain_claim_ordinals"]
        )
        reviewed = [ordinal for group in groups for ordinal in group["ordinals"]]
        assert len(set(reviewed)) == len(reviewed)
        assert set(reviewed) == expected
