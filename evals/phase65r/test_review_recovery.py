import json

from evals.phase65r.multidocument import admit_review
from evals.phase65r.review_recovery import recover_review

MANIFEST = {
    "profile": {"model": "gpt-6-luna"},
    "request_identity": "review",
    "page_count": 3,
}


def locator(page=1, anchor="Main bus nameplate"):
    return {"page": page, "anchor": anchor, "reason": "Identifies and rates the supplied equipment"}


def subject(identifier, **changes):
    return {
        "subject_id": identifier,
        "scope": "supplied",
        "equipment_type": "BUS",
        "granularity": "occurrence",
        "tag": identifier,
        "model": None,
        "description": "Supplied main bus",
        "distinguishing_identity": identifier,
        "parent_subject_id": None,
        "primary_pages": [locator()],
        "selection_sources": [],
        "supporting_pages": [],
        "dependencies": [],
        "unresolved": [],
    } | changes


def response(*subjects):
    return {
        "status": "completed",
        "model": "gpt-6-luna",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps(
                            {
                                "document_type": "UNKNOWN",
                                "overview": "Study packet",
                                "subjects": subjects,
                                "unresolved": [],
                            }
                        ),
                    }
                ],
            }
        ],
    }


def test_original_admission_is_returned_exactly_when_valid():
    raw = response(subject("M"))
    assert recover_review(MANIFEST, raw, 1) == admit_review(MANIFEST, raw, 1)


def test_recovery_keeps_anchors_and_contains_faults_to_affected_route():
    raw = response(
        subject("A", primary_pages=[locator(), locator(anchor="Selected terminal ratings")]),
        subject("B", primary_pages=[locator(2), locator(100)]),
        subject("C", scope="reference", primary_pages=[locator(3)], supporting_pages=[locator(2)]),
        subject("D", scope="assembly_member", parent_subject_id="missing"),
        subject("E"),
    )
    result = recover_review(MANIFEST, raw, 1)
    assert result["status"] == "partial"
    assert len(result["evidence_anchors"]["A"]["primary_pages"]) == 2
    assert len(result["proposal"]["subjects"][0]["primary_pages"]) == 1
    assert result["proposal"]["subjects"][2]["primary_pages"] == []
    assert result["proposal"]["subjects"][3]["parent_subject_id"] is None
    assert set(result["extraction_holds"]) == {"B", "D"}
    assert raw["output"][0]["status"] == "completed"


def test_duplicate_id_and_nonfinal_message_do_not_gain_authority():
    raw = response(subject("OK"), subject("D"), subject("D"))
    result = recover_review(MANIFEST, raw, 1)
    assert [item["subject_id"] for item in result["proposal"]["subjects"]] == ["OK"]
    raw["output"][0]["status"] = "in_progress"
    assert recover_review(MANIFEST, raw, 1)["status"] == "invalid"


def test_unrouted_conflict_isolated_but_selected_conflict_and_prerequisite_hold():
    conflict = {"source": 1, "target": 2, "kind": "conflict", "reason": "Different configuration"}
    dependency = conflict | {"source": 2, "target": 1, "kind": "selection_to_reference"}
    raw = response(
        subject(
            "A",
            primary_pages=[locator(), locator()],
            supporting_pages=[locator(2)],
            dependencies=[conflict],
        ),
        subject("B", selection_sources=[locator(2)], dependencies=[conflict]),
        subject("C", supporting_pages=[locator(2)], dependencies=[dependency]),
        subject("D", equipment_type="LV_BREAKER", primary_pages=[locator(anchor="4-pole breaker")]),
    )
    result = recover_review(MANIFEST, raw, 1)
    assert set(result["extraction_holds"]) == {"B", "C", "D"}
    assert any(
        item["reason"] == "conflict_outside_extraction_bundle"
        for item in result["recovery_diagnostics"]
    )
