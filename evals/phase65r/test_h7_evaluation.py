from types import SimpleNamespace

from evals.phase65r.h7_evaluation import ParentFinding, SourceIdentity, evaluate_assertions
from evals.phase65r.multidocument_scoring import AssertionReview

from powerforge_extraction.identities import identity_hash


def test_schedule_position_and_physical_parent_are_independent():
    evidence = {"page": 8, "anchor": "Circuit 4 in the panel schedule"}
    identity = SourceIdentity(tag=None, basis="schedule_position", evidence=evidence)
    assert identity.evaluate(None) == "correct_null"
    assert identity.evaluate("Circuit 4") == "spurious_tag"
    parent = ParentFinding(
        physical_parent="cabinet", system="ups", evidence=evidence, rationale="Drawing boundary"
    )
    assert parent.evaluate("ups", "ups") == ("incorrect", "correct")
    assert parent.evaluate(None, None) == ("missing", "missing")
    assert parent.evaluate("cabinet", "ups") == ("correct", "correct")


def test_valid_additional_duplicates_do_not_increase_engineering_precision():
    assertion = {
        "attribute": "enclosure_type",
        "value": "Type 2",
        "unit": None,
        "origin": "EXTRACTED",
        "evidence": [{"page": 1, "anchor": "Enclosure Type 2"}],
    }
    wrong = dict(assertion, value="Type 3")
    accepted = {0: assertion, 1: assertion, 2: wrong}
    judgments = [
        AssertionReview(
            index=index,
            assertion_sha256=identity_hash(item),
            field_index=None,
            evidence="valid" if index < 2 else "misleading",
            conditions_correct=index < 2,
            additional_valid=index < 2,
            rationale="Verified enclosure label",
        )
        for index, item in accepted.items()
    ]
    counts, fields, _ = evaluate_assertions(
        SimpleNamespace(equipment_type="BUS", fields=[]), accepted, judgments, {1}
    )
    assert counts["engineering_valid_unique"] == 1
    assert counts["engineering_unique_submissions"] == 2
    assert counts["duplicate_valid"] == 1
    assert counts["unsupported_additional"] == 1
    assert fields == []
