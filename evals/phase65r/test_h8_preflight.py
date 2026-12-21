import json

import pymupdf
import pytest
from evals.phase65r.h8_comparison import admit_standard, production_projection
from evals.phase65r.h8_preflight import production_page, text_variants
from evals.phase65r.h8_text_contract import admit_output, instructions, provider_schema
from evals.phase65r.stage4_preview import PROMPT_PATH
from evals.phase65r.test_stage4_candidate import assertion
from jsonschema import Draft202012Validator

from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.identities import canonical_json
from powerforge_shared.config import Settings


def test_text_arms_change_only_evidence_paragraph_and_context():
    before = PROMPT_PATH.read_text().split("\n\n")
    after = instructions().split("\n\n")
    assert [i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b] == [10]
    first = {"type": "input_text", "text": '{"upstream":{"equipment":[]}}'}
    source = {"type": "input_image", "image_url": "kept-exact"}
    baseline = canonical_json({"input": [{"role": "user", "content": [first, source]}]}).encode()
    c, d = map(json.loads, text_variants(baseline, {"authority": "review_proposal"}))
    context = json.loads(d["input"][0]["content"][0]["text"])
    assert context.pop("upstream_document_review") == {"authority": "review_proposal"}
    d["input"][0]["content"][0]["text"] = canonical_json(context)
    assert c == d
    assert c["input"][0]["content"][1] == source


def test_text_contract_preserves_types_and_quarantines_unavailable_pages():
    good = assertion(
        evidence=[
            {"page": 2, "anchor": "Bus nameplate", "source_expression": "600 V", "context": "AC"}
        ]
    )
    other_page = assertion(
        evidence=[
            {"page": 4, "anchor": "Copied schedule", "source_expression": "600 V", "context": None}
        ]
    )
    schema = Draft202012Validator(provider_schema())
    assert schema.is_valid({"assertions": [good]})
    outcome = admit_output(
        json.dumps({"assertions": [good, other_page]}).encode(),
        {"subject_id": "one", "equipment_type": "LV_BREAKER"},
        {2},
    )
    assert outcome["status"] == "partial"
    assert outcome["accepted"][0]["locators"][0]["status"] == "text_pending"
    assert outcome["accepted"][1]["locators"][0]["status"] == "page_out_of_scope"
    assert production_projection(outcome["accepted"][0])["evidence"] == [
        {"page": 2, "anchor": "Bus nameplate"}
    ]


def test_standard_arm_uses_production_contract_with_no_fabricated_locator():
    pdf = pymupdf.open()
    pdf.new_page(width=300, height=300)
    profile = extraction_profile(Settings.model_construct())
    wire, context = production_page(
        pdf.tobytes(), 1, {"equipment_type": "LV_BREAKER", "tag": "B1"}, profile
    )
    body = json.loads(wire)
    assert body["instructions"] == profile.instructions_for("ATTRIBUTE_EXTRACTION")
    assert body["max_output_tokens"] == profile.max_output_tokens
    assert body["reasoning"]["effort"] == profile.reasoning_effort_for("ATTRIBUTE_EXTRACTION")
    header, image = body["input"][0]["content"]
    upstream = json.loads(header["text"])["upstream"]["equipment"][0]
    assert upstream["type_locations"] == upstream["tag_locations"] == []
    assert image["image_url"].startswith("data:image/png;base64,")
    item = assertion(
        owner_refs=["equipment-1"], evidence=[{"region": None, "whole_page_basis": "Nameplate"}]
    )
    result = admit_standard(json.dumps({"assertions": [item]}).encode(), context)
    assert result["status"] == "completed"
    assert result["page"] == 1
    projected = production_projection(result["accepted"][0], page=1)
    assert projected["value"] == "600" and projected["evidence"][0]["page"] == 1


def test_comparison_keeps_conflicts_and_duplicate_corroboration():
    from evals.phase65r.h8_comparison import adjudicate
    from evals.phase65r.multidocument_scoring import ExpectedOccurrence

    from powerforge_extraction.identities import identity_hash

    loc = {"page": 1, "anchor": "Voltage table"}
    occurrence = ExpectedOccurrence.model_validate(
        {
            "id": "x",
            "equipment_type": "LV_BREAKER",
            "tag": None,
            "model": None,
            "parent_id": None,
            "identification": [loc],
            "primary": [loc],
            "selection": [],
            "fields": [
                {
                    "key": "rated_voltage",
                    "value": 600,
                    "unit": "V",
                    "condition": "",
                    "paths": [
                        {
                            "basis": "explicit",
                            "facts": [loc],
                            "prerequisites": [],
                            "rationale": "Exact selected row",
                        }
                    ],
                    "incomplete_evidence": [],
                    "origin": "EXTRACTED",
                }
            ],
            "unresolved": {},
        }
    )
    results, reviews = {}, {}
    for label, value in [("1", 600), ("2", 600), ("3", 480)]:
        row = {
            "attribute": "rated_voltage",
            "value": value,
            "unit": "V",
            "origin": "EXTRACTED",
            "conditions": None,
            "evidence": [loc],
        }
        results[label] = {"status": "completed", "accepted": [{"index": 0, "assertion": row}]}
        reviews[label] = {
            "admission_sha256": identity_hash(results[label]),
            "assertions": [
                {
                    "index": 0,
                    "assertion_sha256": identity_hash(row),
                    "field_index": 0,
                    "evidence": "valid",
                    "conditions_correct": True,
                    "rationale": "Reviewed independent row",
                }
            ],
        }
    scored = adjudicate(occurrence, results, reviews, {1})
    assert scored["counts"]["duplicate_valid"] == 1
    assert scored["counts"]["incorrect_value"] == 1
    assert len(scored["page_outcomes"]) == 3 and len(scored["competing_values"]) == 1
    with pytest.raises(ValueError, match="every planned outcome"):
        adjudicate(occurrence, results, {}, {1})
