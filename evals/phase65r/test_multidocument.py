import json
from decimal import Decimal

import pymupdf
import pytest
from evals.phase65r.attribute_trial_preview import INSTRUCTIONS
from evals.phase65r.direct_review import build_preflight
from evals.phase65r.multidocument import (
    ATTRIBUTE_INPUT_GATE,
    DOCUMENTS,
    MAX_ATTRIBUTE_GENERATIONS,
    PROPOSED_CEILING,
    REVIEW_PROFILE,
    Budget,
    Request,
    admit_review,
    extraction_requests,
    review_input_gate,
)
from evals.phase65r.multidocument_scoring import (
    DocumentReference,
    OccurrenceReview,
    score_document,
    summarize,
    validate_reference,
    verified_attempt,
)
from evals.phase65r.requests import sha

from powerforge_extraction.identities import canonical_json, identity_hash


def subject(subject_id="one", **changes):
    return {
        "subject_id": subject_id,
        "granularity": "occurrence",
        "scope": "supplied",
        "equipment_type": "FUSE",
        "tag": "F1",
        "model": "CODE-1",
        "distinguishing_identity": "Unique branch",
        "primary_pages": [{"page": 3}],
        "selection_sources": [{"page": 1}],
        "supporting_pages": [{"page": 2}],
    } | changes


@pytest.fixture
def pdf(tmp_path):
    file = tmp_path / "test.pdf"
    with pymupdf.open() as doc:
        for i in range(1, 4):
            doc.new_page().insert_text((50, 50), f"Test PDF original page {i}")
        doc.save(file)
    return file


def test_reference_free_request_reuses_exact_original_page_parts(pdf):
    wire, manifest = build_preflight(pdf, REVIEW_PROFILE)
    admitted = {
        "status": "completed",
        "proposal": {
            "subjects": [
                subject(),
                subject("group", granularity="group"),
                subject("unresolved", scope="unresolved"),
                subject("reference", scope="reference"),
                subject("empty", primary_pages=[]),
            ]
        },
    }
    rows = extraction_requests(Request(wire, 272_000), manifest, admitted)
    assert [row[2] for row in rows] == [
        None,
        "unresolved_group",
        "unresolved_scope",
        "outside_scope",
        "no_applicable_primary_pages",
    ]
    body = json.loads(rows[0][3].wire)
    old = json.loads(wire)
    assert body["instructions"].startswith(INSTRUCTIONS)
    assert body["model"] == "gpt-6-luna"
    assert body["reasoning"] == {"effort": "high"}
    assert body["max_output_tokens"] == 32_768
    assert body["input"][0]["content"][1:] == [old["input"][0]["content"][i] for i in (1, 2, 5, 6)]
    assert b"benchmark" not in rows[0][3].wire


def test_budget_pricing_and_no_generation_when_count_exceeds_gate(tmp_path):
    body = dict.fromkeys(("model", "input", "instructions", "reasoning", "text", "truncation"))
    request = Request(canonical_json(body).encode(), ATTRIBUTE_INPUT_GATE)
    budget = Budget(1, 2, Decimal("0.03"))
    reserve = sum(
        request.reserve(review_input_gate(doc)) for doc in DOCUMENTS
    ) + MAX_ATTRIBUTE_GENERATIONS * request.reserve(ATTRIBUTE_INPUT_GATE)
    assert reserve == Decimal("5.816768") < PROPOSED_CEILING
    recorded = []

    def generate(wire):
        recorded.append(wire)
        return b'{"usage":{"input_tokens":48000,"output_tokens":100}}'

    failed = budget.dispatch(
        tmp_path / "too-large",
        request,
        lambda _: b'{"input_tokens":48001}',
        generate,
        lambda *_: {},
    )
    assert failed["status"] == "input_capacity"
    assert not recorded
    allowed = budget.dispatch(
        tmp_path / "generate",
        request,
        lambda _: b'{"input_tokens":48000}',
        generate,
        lambda *_: {"status": "completed"},
    )
    assert recorded == [request.wire]
    assert allowed["settled_usd"] == "0.00485"
    assert (
        verified_attempt(tmp_path / "generate", request, allowed)["usage"]["output_tokens"] == 100
    )
    (tmp_path / "generate" / "provider-response.bin").write_bytes(b"{}")
    with pytest.raises(ValueError, match="response digest"):
        verified_attempt(tmp_path / "generate", request, allowed)
    assert (budget.generations, budget.counts) == (1, 2)
    with pytest.raises(ValueError, match="Existing attempt"):
        budget.dispatch(tmp_path / "generate", request, None, None, None)


def test_nonfinal_review_message_cannot_route():
    raw = {
        "status": "completed",
        "output": [{"type": "message", "status": "in_progress", "role": "assistant"}],
    }
    assert admit_review({}, raw, 1)["status"] == "invalid"


def loc(page):
    return {"page": page, "anchor": "Named fuse row"}


def reference(pdf):
    from evals.phase65r.attribute_coverage import registry_fingerprint

    occurrence = {
        "id": "f1",
        "equipment_type": "FUSE",
        "tag": "F1",
        "model": "CODE-1",
        "parent_id": None,
        "identification": [loc(1)],
        "primary": [loc(3)],
        "selection": [loc(1)],
        "fields": [
            {
                "key": "current_rating",
                "value": 40,
                "unit": "A",
                "origin": "EXTRACTED",
                "condition": "selected configuration",
                "paths": [
                    {
                        "basis": "explicit",
                        "facts": [loc(3)],
                        "prerequisites": [loc(1)],
                        "rationale": "The listed rating belongs to the selected order code",
                    },
                ],
                "incomplete_evidence": [],
            }
        ],
        "unresolved": {
            key: "Absent from the source"
            for key in (
                "manufacturer",
                "model",
                "catalog_number",
                "rated_voltage",
                "interrupting_rating",
                "fuse_class",
                "fuse_speed",
                "current_limiting",
            )
        },
    }
    return DocumentReference.model_validate(
        {
            "source_sha256": sha(pdf.read_bytes()),
            "page_count": 3,
            "registry_sha256": registry_fingerprint(["FUSE"]),
            "occurrences": [occurrence, occurrence | {"id": "f2", "tag": "F2"}],
            "exclusions_and_conflicts": [],
        }
    )


def test_scoring_conditions_end_to_end_misses_and_review_binding(pdf):
    benchmark = reference(pdf)
    validate_reference(benchmark, pdf)
    trial = {"subject": subject(), "pages": [1, 3], "status": "completed"}
    assertion = {
        "value": "40",
        "unit": "A",
        "attribute": "current_rating",
        "origin": "EXTRACTED",
        "evidence": [loc(3), loc(1)],
        "conditions": "selected configuration",
    }
    admission = {"one": {"accepted": [{"index": 0, "assertion": assertion}]}}
    review = OccurrenceReview.model_validate(
        {
            "subject_id": "one",
            "occurrence_id": "f1",
            "association_rationale": "Exact tag",
            "request_sha256": None,
            "response_sha256": None,
            "assertions": [
                {
                    "index": 0,
                    "assertion_sha256": identity_hash(assertion),
                    "field_index": 0,
                    "evidence": "valid",
                    "conditions_correct": True,
                    "rationale": "Checked source",
                }
            ],
        }
    )
    result = score_document(benchmark, [trial], admission, [review])
    metrics = summarize({"test": result})["overall"]["metrics"]
    assert metrics["end_to_end_supported_recall"]["pooled"] == 0.5
    assert metrics["conditional_supported_recall"]["pooled"] == 1
    assert metrics["supported_precision"]["pooled"] == 1
    trial["pages"] = [3]
    insufficient = score_document(benchmark, [trial], admission, [review])
    assert insufficient["FUSE"].get("supported", 0) == 0
    assertion["value"] = "45"
    with pytest.raises(ValueError, match="another assertion"):
        score_document(benchmark, [trial], admission, [review])
    trial["subject"]["granularity"] = "group"
    with pytest.raises(ValueError, match="individual occurrence"):
        score_document(benchmark, [trial], admission, [review])


def test_selected_configuration_and_unresolved_group_do_not_gain_individual_credit(pdf):
    from evals.phase65r.multidocument_scoring import checked_reviews

    baseline = reference(pdf)
    grouped = {"subject": subject("g", granularity="group"), "pages": [1], "status": "unresolved"}
    group_review = OccurrenceReview.model_validate(
        {
            "subject_id": "g",
            "occurrence_id": None,
            "association_rationale": "Schedule group covers two distinct positions",
            "grouped_occurrences": ["f1", "f2"],
            "request_sha256": None,
            "response_sha256": None,
            "assertions": [],
        }
    )
    result = score_document(baseline, [grouped], {}, [group_review])
    assert result["FUSE"]["reference_occurrences_in_reported_groups"] == 2
    assert result["FUSE"].get("matched_occurrences", 0) == 0
    assert summarize({"a": result})["overall"]["metrics"]["recognition_recall"]["pooled"] == 0

    configured = baseline.model_copy(
        update={"occurrences": [baseline.occurrences[0].model_copy(update={"individual": False})]}
    )
    configuration = grouped | {"subject": subject("g")}
    identified = group_review.model_copy(update={"occurrence_id": "f1", "grouped_occurrences": []})
    counts = score_document(configured, [configuration], {}, [identified])["FUSE"]
    assert counts["matched_occurrences"] == 0
    assert counts["matched_configurations"] == 1
    assert counts["reported_individuals"] == 0
    inconsistent = identified.model_copy(update={"response_sha256": "different"})
    with pytest.raises(ValueError, match="another request or response"):
        checked_reviews(configured, [configuration], {}, [inconsistent])


def test_alternative_evidence_requires_exact_original_anchor_binding(pdf):
    kind = "FUSE"
    benchmark = reference(pdf)
    trial = {"subject": subject(), "pages": [1], "status": "completed"}
    assertion = {
        "value": 40,
        "unit": "A",
        "attribute": "current_rating",
        "origin": "EXTRACTED",
        "evidence": [loc(1)],
    }
    admission = {"one": {"accepted": [{"index": 0, "assertion": assertion}]}}
    review = OccurrenceReview.model_validate(
        {
            "subject_id": "one",
            "occurrence_id": "f1",
            "association_rationale": "Exact tag",
            "request_sha256": None,
            "response_sha256": None,
            "assertions": [
                {
                    "index": 0,
                    "assertion_sha256": identity_hash(assertion),
                    "field_index": 0,
                    "evidence": "valid",
                    "conditions_correct": True,
                    "equivalent_evidence": [loc(1)],
                    "rationale": "Reviewed equivalent BOM rating with same selection",
                }
            ],
        }
    )
    assert score_document(benchmark, [trial], admission, [review])[kind]["supported"] == 1
    review.assertions[0].equivalent_evidence[0].anchor = "Another table row"
    with pytest.raises(ValueError, match="exact admitted citation anchors"):
        score_document(benchmark, [trial], admission, [review])
