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
    with pytest.raises(ValueError, match="trial"):
        evaluate(plan | {"attribute_selection": {"pages": [2]}}, reference, gold)


def test_attribute_selection_rejects_unknown_or_repeated_pages():
    gold = reference_document()
    for pages in ([1, 1], [True], [5]):
        with pytest.raises(ValueError, match="distinct original PDF page"):
            attribute_selection(gold, {"pages": pages})


def test_trial_score_is_reconstructed_from_archived_admissions(tmp_path):
    from copy import deepcopy

    from evals.phase65r.evidence_evaluation import evaluate_trial
    from evals.phase65r.ledger import publish, read_json
    from evals.phase65r.offline import OfflineRunner
    from evals.phase65r.requests import DOCUMENT_CONSOLIDATION, PAGE_ANALYSIS, Profile
    from evals.phase65r.test_attribute_routing import candidate, cue
    from evals.phase65r.test_offline import pdf_path, proposal

    source = pdf_path(tmp_path, 4)
    archive = tmp_path / "archive"

    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            return {
                "status": "completed",
                "output": {
                    "pages": [
                        preview_row(page, attribute_routing=True)
                        | {
                            "attribute_evidence": [
                                cue("direct") if page == 2 else cue("corroborating")
                            ]
                        }
                        for page in request.pages
                    ]
                },
            }
        return proposal(attribute_candidates=[candidate(2), candidate(3)])

    summary, _ = OfflineRunner(Profile(attribute_routing=True)).run(source, archive, reply)
    gold = reference_document() | {"source_sha256": summary["source_sha256"]}
    reference = {"status": "synthetic", "documents": [gold]}
    path = archive / "plan.json"
    scores = evaluate_trial(source, path, reference, gold)
    assert scores["attribute_selection"]["matched_pages"] == [2]
    assert scores["attribute_selection"]["recall"] == 0.5
    assert scores["attribute_selection"]["additional_pages"] == []
    assert scores["routing_proxies_not_attribute_selection"]["support"]["additional_pages"] == [
        3,
        4,
    ]

    original = read_json(path)
    for altered in (
        original | {"attribute_selection": {"pages": [2]}},
        original | {"attribute_selection": None},
        original | {"whole_document_result": None},
        original | {"completed_windows": []},
    ):
        publish(path, altered)
        with pytest.raises(ValueError, match="Inconsistent trial plan"):
            evaluate_trial(source, path, reference, gold)

    altered = deepcopy(original)
    altered["attribute_selection"]["pages"] = [2, 3]
    altered["attribute_selection"]["proposals"][1].update(
        decision="candidate", evidence=cue("direct")
    )
    altered["pages"][2]["analysis"]["attribute_evidence"] = [cue("direct")]
    altered["pages"][2].update(uses=["attribute_candidate", "support"], review_reasons=[])
    publish(path, altered)
    with pytest.raises(ValueError, match="Stored plan differs from the archived admissions"):
        evaluate_trial(source, path, reference, gold)

    publish(path, original)
    attempt_dir = (
        archive
        / "units"
        / next(
            item["identity"]
            for item in summary["requests"]
            if item["stage"] == DOCUMENT_CONSOLIDATION
        )
    )
    attempt = read_json(attempt_dir / "latest.json")
    attempt["output"]["attribute_candidates"][0]["reason"] = "Modified archived decision"
    publish(attempt_dir / "latest.json", attempt)
    publish(attempt_dir / f"attempt-{attempt['attempt_id']}.json", attempt)
    with pytest.raises(ValueError, match="Local settlement integrity check failed"):
        evaluate_trial(source, path, reference, gold)
