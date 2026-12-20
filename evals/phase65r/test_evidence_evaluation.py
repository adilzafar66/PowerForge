import pytest
from evals.phase65r.evidence_evaluation import (
    attribute_selection,
    equipment_association,
    evaluate,
)
from evals.phase65r.offline import preview_row


def reference_document():
    return {
        "source_sha256": "source",
        "page_count": 4,
        "document_type": "SHOP_DRAWING",
        "engineering_review_alternatives": [],
        "engineer_selected_pages": [1, 2],
        "critical_pages": [1, 2],
        "scorable_relationships": [],
        "scorable_equipment": [],
        "extraction_groups": [
            {"id": "first", "type": "LV_BREAKER", "pages": [1]},
            {"id": "second", "type": "LV_BREAKER", "pages": [2]},
        ],
        "pages": [
            {
                "page": page,
                "section": "Drawings",
                "relevance": relevance,
                "roles": roles,
                "subjects": subjects,
                "critical": page < 3,
                "reason": "Synthetic",
            }
            for page, relevance, roles, subjects in [
                (1, "relevant", ["equipment_identification"], ["first"]),
                (2, "relevant", ["supporting_engineering"], ["second"]),
                (3, "relevant", ["supporting_engineering"], ["second"]),
                (4, "unresolved", ["uncertain"], []),
            ]
        ],
    }


def test_attribute_page_metrics_keep_equivalent_support_separate():
    gold = reference_document()
    selection = {"pages": [1, 3], "equipment_pages": {"first": [1], "second": [3]}}
    review = {
        "group": "second",
        "reference_page": 2,
        "candidate_page": 3,
        "decision": "equivalent",
        "reason": "Engineer reviewed the alternate sheet",
    }
    exact = attribute_selection(gold, selection)
    reviewed = attribute_selection(gold, selection | {"equivalent_support_reviews": [review]})
    assert exact["recall"] == exact["precision"] == 0.5
    assert exact["missed_pages"] == [2] and exact["additional_pages"] == [3]
    assert reviewed == exact | {"equivalent_support_reviews": [review]}
    assert reviewed["equipment_specific"]["second"]["attributed"]["recall"] == 0


def test_exact_pages_cannot_prove_breaker_association():
    gold = reference_document()
    selection = {"pages": [1, 2], "equipment_pages": {"first": [2], "second": [1]}}
    result = attribute_selection(gold, selection)
    assert result["recall"] == 1
    assert all(
        group["attributed"]["recall"] == 0 for group in result["equipment_specific"].values()
    )
    association = equipment_association(gold, selection["equipment_pages"])
    assert all(group["confirmed_attribute_page_recall"] == 0 for group in association.values())
    with pytest.raises(ValueError, match="map occurrence"):
        equipment_association(gold, {"LV_BREAKER": [1, 2]})


def test_historical_roles_are_diagnostics_with_no_attribute_shortlist():
    gold = reference_document()
    reference = {"status": "synthetic", "documents": [gold]}
    plan = {
        "source_sha256": "source",
        "page_count": 4,
        "document_type": "UNKNOWN",
        "whole_document_result": None,
        "pages": [
            {
                "page": page,
                "status": "completed",
                "analysis": preview_row(page),
                "advisory_equipment": [],
                "uses": ["support"],
                "retained": True,
            }
            for page in range(1, 5)
        ],
    }
    scores = evaluate(plan, reference, gold)
    assert scores["evidence_retention"]["recall"] == 1
    assert scores["attribute_selection"] is None
    assert scores["equipment_to_page_association"] is None
    assert scores["routing_proxies_not_attribute_selection"]["support"]["precision"] == 0.5
    assert scores["proposed_typed_page_relationships"] is None
    trial = evaluate(plan | {"attribute_selection": {"pages": [2]}}, reference, gold)
    assert trial["attribute_selection"]["matched_pages"] == [2]
    assert trial["attribute_selection"]["recall"] == 0.5
    assert (
        trial["routing_proxies_not_attribute_selection"]
        == (scores["routing_proxies_not_attribute_selection"])
    )


def test_attribute_selection_rejects_unknown_or_repeated_pages():
    gold = reference_document()
    for pages in ([1, 1], [True], [5]):
        with pytest.raises(ValueError, match="distinct original PDF page"):
            attribute_selection(gold, {"pages": pages})
