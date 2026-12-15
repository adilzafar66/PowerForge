"""Regression tests for E3 denominators, uncertainty and publication checks."""

from copy import deepcopy

import pytest
from engineering_evaluation import (
    claim_metrics,
    gate,
    grade,
    opportunity_metrics,
    validate_case,
    verify_projection,
)


def claim(*, ordinal=1, verdict="correct", owners=None):
    return {
        "ordinal": ordinal,
        "attribute": "trip_rating",
        "origin": "EXTRACTED",
        "dimensions": {"value": verdict},
        "unsupported": "no",
        "owner_links": {"equipment-1": verdict} if owners is None else owners,
        "evidence": {
            "sufficiency": "correct",
            "locator_verdict": "correct",
            "eligible": True,
            "localized": True,
        },
        "normalization": "NORMALIZED",
        "source_support": "UNVERIFIED",
        "publication": "published",
    }


def test_unresolved_gates_use_bounds_and_zero_denominator_cannot_pass():
    assert gate(grade(["correct"] * 7 + ["unresolved"] * 3), 0.8) == "unevaluable"
    assert gate(grade(["correct"] * 8 + ["unresolved"] * 2), 0.8) == "pass"
    assert gate(grade(["correct"] * 7 + ["incorrect"] * 3), 0.8) == "fail"
    assert (
        gate(grade(["yes", "unresolved"] + ["no"] * 18, positive="yes"), 0.05, maximum=True)
        == "unevaluable"
    )
    assert gate(grade([]), 0.8) == "unevaluable"


def test_multiowner_claim_counts_once_and_owner_links_count_separately():
    shared = claim(
        verdict="incorrect", owners={"equipment-1": "correct", "equipment-2": "incorrect"}
    )
    shared["unsupported"] = "yes"
    metrics = claim_metrics([shared, claim(owners={})])
    assert metrics["ownership"] == grade(["correct", "incorrect"])
    assert metrics["correctness"] == grade(["correct", "incorrect"])
    assert metrics["unsupported"] == grade(["yes", "no"], positive="yes")
    assert metrics["ownerless_assertions"] == 1


def test_repeated_assertions_and_unsettled_or_missed_opportunities():
    opportunities = [
        (
            "D01",
            {
                "recognized": True,
                "covered": True,
                "recall": "correct",
                "failure": None,
                "claims": [1, 2],
                "claim_verdicts": {"1": "correct", "2": "correct"},
            },
        ),
        (
            "D01",
            {
                "recognized": False,
                "covered": False,
                "recall": "incorrect",
                "failure": "recognition_miss",
                "claims": [],
                "claim_verdicts": {},
            },
        ),
        (
            "E02",
            {
                "recognized": True,
                "covered": False,
                "recall": "incorrect",
                "failure": "execution_unsettled",
                "claims": [],
                "claim_verdicts": {},
            },
        ),
    ]
    scores = opportunity_metrics(
        opportunities, {"D01": {1: claim(), 2: claim(ordinal=2)}, "E02": {}}
    )
    assert scores["completeness"] == grade(["correct", "incorrect"])
    assert scores["recall"] == grade(["correct", "incorrect", "incorrect"])
    assert scores["recall_given_recognition"] == grade(["correct", "incorrect"])
    assert scores["failure_categories"]["execution_unsettled"] == 1


def test_validation_refuses_missing_reviews_or_fabricated_opportunity_links():
    row = claim()
    basis = {
        "source_sha256": "source",
        "engineering_reference": {"opportunities": [{"id": "op"}]},
        "claims": {
            "X": {
                "claims": [
                    {
                        "ordinal": 1,
                        "admitted": {
                            "attribute_key": "trip_rating",
                            "origin": "EXTRACTED",
                            "owner_refs": ["equipment-1"],
                        },
                    }
                ]
            },
            "Y": {},
        },
    }
    page = {
        "source_sha256": "source",
        "recognition": [{}],
        "arms": {
            "X": {
                "claims": [row],
                "opportunities": [
                    {
                        "id": "op",
                        "claims": [1],
                        "claim_verdicts": {"1": "correct"},
                        "recall": "correct",
                        "recognized": True,
                        "covered": True,
                    }
                ],
            },
            "Y": {
                "claims": [],
                "claim_verdicts": {},
                "opportunities": [
                    {"id": "op", "claims": [], "claim_verdicts": {}, "recall": "incorrect"}
                ],
            },
        },
    }
    operational = {
        "opportunities": 1,
        "stages": {
            "R": {"recognized": 1},
            "A": {"counts": {"accepted": 1}},
            "B": {},
        },
    }
    key = {"A": "X", "B": "Y"}
    validate_case("D01", basis, page, key, operational)
    edited = deepcopy(page)
    edited["arms"]["X"]["claims"].clear()
    with pytest.raises(ValueError, match="claim judgments"):
        validate_case("D01", basis, edited, key, operational)
    edited = deepcopy(page)
    edited["arms"]["X"]["opportunities"][0]["claims"] = [2]
    with pytest.raises(ValueError, match="missing reviewed assertion"):
        validate_case("D01", basis, edited, key, operational)


def test_publication_verification_rejects_quantity_rewrite_and_foreign_image():
    assertion = {
        "local_ref": "attribute-1",
        "attribute_key": "trip_rating",
        "origin": "EXTRACTED",
        "normalization": "NORMALIZED",
        "proposal": {"value": "50", "unit": "A"},
        "canonical_value": {"value": "50", "unit": "A", "value_type": "NUMBER"},
    }
    context = {"run_id": "run", "document_page_id": "page", "work_unit_id": "work"}
    row = {
        **context,
        "id": "candidate",
        "local_ref": "attribute-1",
        "attribute_key": "trip_rating",
        "attribute_origin": "EXTRACTED",
        "normalized_type": "NUMBER",
        "normalization": "NORMALIZED",
        "normalized_unit": "A",
        "proposed_value": "50",
        "proposed_unit": "A",
        "value_number": "50",
    }
    recognition = {"extraction_evidence": [{"page_image_id": "image"}]}
    evidence = {**context, "candidate_id": "candidate", "page_image_id": "image"}
    record = {
        "result": {"assertions": [assertion]},
        "candidates": [row],
        "extraction_evidence": [evidence],
    }
    verify_projection(record, recognition)
    row["value_number"] = "51"
    with pytest.raises(ValueError, match="canonical value"):
        verify_projection(record, recognition)
    row["value_number"] = "50"
    evidence["page_image_id"] = "foreign"
    with pytest.raises(ValueError, match="Foreign published evidence"):
        verify_projection(record, recognition)


def test_evidence_from_an_incorrect_candidate_cannot_credit_the_correct_one():
    good_value = claim()
    good_value["evidence"]["sufficiency"] = "incorrect"
    good_evidence = claim(ordinal=2, verdict="incorrect")
    opportunity = {
        "recognized": True,
        "covered": True,
        "recall": "correct",
        "failure": None,
        "claims": [1, 2],
        "claim_verdicts": {"1": "correct", "2": "incorrect"},
    }
    scores = opportunity_metrics([("E02", opportunity)], {"E02": {1: good_value, 2: good_evidence}})
    assert scores["recall"] == grade(["correct"])
    assert scores["engineering_recall_with_sufficient_evidence"] == grade(["incorrect"])
