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


def test_fresh_validation_opportunities_use_the_installed_registry():
    import json
    from pathlib import Path

    from powerforge_engineering_model.enums import EquipmentType
    from powerforge_engineering_model.registry import get_attribute_definition
    from powerforge_extraction.stage_contracts import ClaimProposal
    from powerforge_extraction.value_proposal import canonical_registry_scalar

    path = Path(__file__).with_name("fresh-holdout-annotations.json")
    pages = json.loads(path.read_bytes())["pages"]
    assert [(len(p["owners"]), len(p["opportunities"])) for p in pages.values()] == [
        (1, 10),
        (1, 14),
        (1, 10),
        (2, 14),
        (0, 0),
    ]
    for page in pages.values():
        seen = set()
        assert page["owner_basis"] and page["negative_controls"]
        for row in page["opportunities"]:
            key = (row["owner"], row["attribute"], row["value"], row["unit"], row["condition"])
            assert key not in seen and row["location"]
            seen.add(key)
            kind = EquipmentType(page["owners"][row["owner"]]["registry_type"])
            definition = get_attribute_definition(kind, row["attribute"])
            proposal = ClaimProposal.model_validate({"value": row["value"], "unit": row["unit"]})
            assert (
                canonical_registry_scalar(proposal, kind, definition, allow_unit_alias=False)[1]
                is None
            )
            assert bool(row["rationale"]) == (row["origin"] in {"CALCULATED", "INFERRED"})
