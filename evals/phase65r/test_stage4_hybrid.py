"""Regression coverage for the opt-in H.3E prompt, protocol and offline gate."""

import json

import pymupdf
import pytest
from evals.phase65r.attribute_engineering_review import EngineeringReview
from evals.phase65r.ledger import publish
from evals.phase65r.requests import sha
from evals.phase65r.stage4_hybrid_contract import HybridResponse, admit_output, provider_schema
from evals.phase65r.stage4_hybrid_evaluation import (
    HybridAssertionReview,
    HybridReview,
    compare_hybrid_with_h3c,
    score_recorded,
)
from evals.phase65r.stage4_hybrid_evidence import resolve_recorded
from evals.phase65r.stage4_hybrid_preview import PROMPT_PATH, build_request
from evals.phase65r.stage4_preview import PROMPT_PATH as BASELINE_PROMPT
from evals.phase65r.test_attribute_coverage import claim, occurrence, reference, route
from evals.phase65r.test_stage4_candidate import OWNER, assertion
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from powerforge_extraction.identities import canonical_json, identity_hash


def literal(role, quotation, *, page=2, table=None, axis=None, region=None, context=None):
    return {
        "page": page,
        "role": role,
        "representation": "LITERAL",
        "quotation": quotation,
        "context": context,
        "table_ref": table,
        "heading_axis": axis,
        "region": region,
        "whole_page_basis": None,
    }


def visual(role, *, page=2, region=None, basis="Highlighted occurrence on the page"):
    return literal(role, None, page=page, region=region) | {
        "representation": "VISUAL",
        "whole_page_basis": basis,
    }


def test_hybrid_changes_only_two_prompt_paragraphs_and_two_request_fields():
    old = BASELINE_PROMPT.read_text().split("\n\n")
    new = PROMPT_PATH.read_text().split("\n\n")
    assert [i for i, (a, b) in enumerate(zip(old, new, strict=True)) if a != b] == [1, 10]
    body = {
        "model": "gpt-6-luna",
        "reasoning": {"effort": "high"},
        "truncation": "disabled",
        "max_output_tokens": 32768,
        "input": [
            {
                "content": [
                    {"type": "input_text", "text": "Production registry and equipment context"},
                    {"type": "input_text", "text": "Original PDF page 2 of 4."},
                    {"type": "input_image", "image_url": "data:image/webp;base64,pinned"},
                ]
            }
        ],
        "instructions": "original",
        "text": {"format": {"name": "old"}},
    }
    entry = {
        "reference_32px_patches": 1008,
        "body_sha256": sha(canonical_json(body).encode()),
        "occurrence": OWNER,
        "subject_id": "one",
        "equipment_type": "LV_BREAKER",
        "original_pages": [2],
    }
    wire, revised = build_request(body, entry, "historical-response")

    request = json.loads(wire)
    assert request.pop("instructions") == PROMPT_PATH.read_text()
    assert request.pop("text")["format"]["schema"] == provider_schema()
    assert request == {k: v for k, v in body.items() if k not in ("instructions", "text")}
    assert revised["baseline_body_sha256"] == entry["body_sha256"]
    assert revised["baseline_response_sha256"] == "historical-response"


def test_hybrid_wire_contract_and_local_quarantine():
    term = {
        "name": "Test voltage input",
        "value": "600",
        "unit": "V",
        "origin": "EXTRACTED",
        "uncertain": True,
        "evidence": [literal("CALCULATION_INPUT", "Rated voltage 600 V", page=4)],
    }
    valid = assertion(
        evidence=[
            literal("VALUE", "Usable 600 V"),
            literal("HEADING", "Voltage axis", axis="COLUMN", table="ratings"),
            visual("SELECTION"),
        ],
        origin="CALCULATED",
        inputs=[term],
        rationale="Checked calculation relationship",
    )
    schema = provider_schema()
    assert (
        identity_hash(schema) == "cac984ff517c35963d832c7a33cb71d42c691c3e44311c8f094d992d713a039e"
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate({"assertions": [valid]})
    assert len(schema["$defs"]["HybridAssertion"]["anyOf"]) == 9
    model = HybridResponse.model_validate_json(canonical_json({"assertions": [valid]}))
    assert model.assertions[0].inputs[0].uncertain
    assert model.assertions[0].inputs[0].evidence[0].page == 4
    malformed = assertion(
        evidence=[
            visual("SELECTION", basis=None),
            literal("OWNERSHIP", "Wrong page", page=3),
            literal("CALCULATION_INPUT", "Wrong path"),
            literal("VALUE", "Correct sibling"),
        ]
    )
    with pytest.raises(ValidationError):
        HybridResponse.model_validate_json(canonical_json({"assertions": [malformed]}))
    result = admit_output(
        canonical_json({"assertions": [malformed, valid]}).encode(), OWNER, {2, 4}
    )
    assert result["status"] == "partial"
    assert not result["rejected"]
    assert [item["status"] for item in result["accepted"][0]["locators"]] == [
        "invalid_hybrid_evidence",
        "page_out_of_scope",
        "role_path_mismatch",
        "text_pending",
    ]
    assert result["accepted"][1]["locators"][-1]["path"] == ["inputs", 0, "evidence", 0]


def test_literal_evidence_counts_towards_production_capacity():
    value = assertion(evidence=[literal("VALUE", "600 V")] * 13)
    result = admit_output(canonical_json({"assertions": [value]}).encode(), OWNER, {2})
    [row] = result["accepted"]
    assert row["assertion"]["locator_overflow"]
    assert {item["status"] for item in row["locators"]} == {"locator_overflow"}


def recorded(tmp_path, raw_claim, pages, owner=OWNER):
    with pymupdf.open() as doc:
        for items in pages:
            page = doc.new_page(width=420, height=200)
            for x, y, text in items:
                page.insert_text((x, y), text)
        pdf = doc.tobytes()
    baseline = {
        "model": "gpt-6-luna",
        "reasoning": {"effort": "high"},
        "truncation": "disabled",
        "max_output_tokens": 32768,
        "input": [
            {
                "content": [
                    {
                        "type": "input_text",
                        "text": canonical_json(
                            {
                                "upstream": {
                                    "equipment": [
                                        {
                                            "local_ref": owner["subject_id"],
                                            "registry_type": owner["equipment_type"],
                                        }
                                    ]
                                }
                            }
                        ),
                    }
                ]
                + [
                    part
                    for number in range(1, len(pages) + 1)
                    for part in [
                        {
                            "type": "input_text",
                            "text": f"Original PDF page {number} of {len(pages)}.",
                        },
                        {"type": "input_image", "image_url": "data:image/webp;base64,pinned"},
                    ]
                ]
            }
        ],
    }
    old = {
        "reference_32px_patches": 1008 * len(pages),
        "body_sha256": "test-baseline",
        "occurrence": owner,
        "subject_id": owner["subject_id"],
        "equipment_type": owner["equipment_type"],
        "original_pages": list(range(1, len(pages) + 1)),
    }
    wire, current = build_request(baseline, old, "test-baseline-response")
    (tmp_path / "request-01.json").write_bytes(wire)
    publish(
        tmp_path / "manifest.json",
        {
            "requests": [current],
            "request_batch_identity": identity_hash([current]),
            "source_sha256": sha(pdf),
        },
    )
    receipt = tmp_path / "receipt.json"
    publish(
        receipt,
        {
            "request_identity": current["body_sha256"],
            "latency_ms": 100,
            "response": {
                "model": "gpt-6-luna",
                "status": "completed",
                "service_tier": "default",
                "usage": {"input_tokens": 1000, "output_tokens": 200},
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {
                                "type": "output_text",
                                "text": canonical_json({"assertions": [raw_claim]}),
                            }
                        ],
                    }
                ],
            },
        },
    )
    return pdf, receipt


def test_repeated_table_cell_needs_correct_axes_and_cross_page_selection(tmp_path):
    pdf, receipt = recorded(
        tmp_path,
        assertion(
            evidence=[
                literal("VALUE", "600 V", table="ratings"),
                literal("HEADING", "Rated voltage", table="ratings", axis="ROW"),
                literal("HEADING", "Selected", table="ratings", axis="COLUMN"),
                literal("HEADING", "Other", table="ratings", axis="COLUMN"),
                literal("SELECTION", "Main breaker ABC-001", page=1),
                literal("CONDITION", "AC supply", page=1),
            ]
        ),
        [
            [(40, 65, "Main breaker ABC-001"), (40, 95, "AC supply")],
            [
                (185, 30, "Selected"),
                (280, 30, "Other"),
                (40, 75, "Rated voltage"),
                (190, 75, "600 V"),
                (285, 75, "600 V"),
            ],
        ],
    )
    replay = resolve_recorded(tmp_path, 1, receipt, pdf)
    assert replay["admission"]["status"] == "completed"
    assert replay["diagnostics"]["0.evidence.0"]["status"] == "ambiguous"
    assert replay["diagnostics"]["0.evidence.0"]["table_candidates"] == 2
    options = replay["candidates"]
    cells = sorted(
        (key for key, item in options.items() if item["evidence_key"] == "0.evidence.0"),
        key=lambda key: float(options[key]["location"]["region"]["x"]),
    )
    assert len(cells) == 2
    chosen = [cells[0], *(key for key, item in options.items() if item["path"][-1] in (1, 2, 4, 5))]
    field = claim(route(2, 1), key="rated_voltage").model_copy(update={"value": 0.6, "unit": "kV"})
    frozen = reference(occurrence("R", field), source=sha(pdf))
    overlay = EngineeringReview(
        frozen_identity=identity_hash(frozen.model_dump()), lookups=[], decodings=[], provenance=[]
    )
    reviewed = HybridReview(
        replay_identity=identity_hash(replay),
        reference_occurrence="R",
        locations={key: "ACCURATE" for key in options},
        assertions=[
            HybridAssertionReview(
                index=0,
                evidence=chosen,
                applicable=True,
                conditions_supported=True,
                rationale="Selected cell, axes, project identity and AC condition verified",
                tabular=True,
                table_selection_supported=True,
            )
        ],
    )

    def score(review):
        return score_recorded(tmp_path, 1, receipt, pdf, review, frozen, overlay, {"R": OWNER})

    positive = score(reviewed)
    assert (
        positive["frozen"]["supported_keys"]
        == positive["alternative"]["supported_keys"]
        == ["rated_voltage"]
    )
    assert positive["accounting"]["standard_usage_cost_estimate_usd"] == 0.0002
    assert positive["evidence_quality"]["automatic_engineering_verifications"] == 0
    baseline = {
        "stage4": positive | {"request_identity": "test-baseline"},
        "attempt": {
            "response_sha256": "test-baseline-response",
            "latency_ms": 90,
            "usage": {},
            "price_estimate_usd": 0.001,
        },
    }
    assert not compare_hybrid_with_h3c(positive, baseline)["frozen"]["gains"]
    for revised_keys in (
        [cells[1], *chosen[1:]],  # Wrong column.
        [key for key in chosen if options[key]["role"] != "SELECTION"],
        [key for key in chosen if options[key]["role"] != "CONDITION"],
        [key for key in chosen if options[key]["heading_axis"] != "ROW"],
    ):
        negative = reviewed.model_copy(
            update={
                "assertions": [reviewed.assertions[0].model_copy(update={"evidence": revised_keys})]
            }
        )
        assert score(negative)["frozen"]["supported_keys"] == []
        assert score(negative)["frozen"]["correct_value_keys"] == ["rated_voltage"]
    invalid = reviewed.model_copy(
        update={"locations": reviewed.locations | {cells[0]: "INCORRECT"}}
    )
    with pytest.raises(ValueError, match="unverified"):
        score(invalid)


def test_hybrid_normalization_reuses_original_region_and_bound_output(tmp_path):
    owner = OWNER | {"equipment_type": "SYNCHRONOUS_GENERATOR"}
    source = "3 Phase Ratings (0.8 power factor)"
    region = {"x": "0.02", "y": "0.04", "width": "0.85", "height": "0.35"}
    raw = assertion(
        attribute_key="rated_power_factor",
        proposal={"value": "0.8", "unit": None},
        source={"kind": "LITERAL", "expression": source},
        condition=None,
        evidence=[
            literal("VALUE", source, page=1, region=region),
            literal("OWNERSHIP", "Generator XYZ-100", page=1),
        ],
    )
    pdf, receipt = recorded(
        tmp_path, raw, [[(40, 30, source), (40, 95, "Generator XYZ-100")]], owner=owner
    )
    replay = resolve_recorded(tmp_path, 1, receipt, pdf)
    assert replay["admission"]["accepted"][0]["assertion"]["canonical_value"] is None
    [proposal] = replay["normalization"]
    assert proposal["canonical_value"]["value"] == "0.8"
    assert proposal["evidence_key"] == "0.evidence.0"
    assert proposal["source_sha256"] == sha(pdf)
    with pytest.raises(ValueError, match="source document"):
        resolve_recorded(tmp_path, 1, receipt, pdf + b" ")

    candidates = replay["candidates"]
    verified = [key for key, item in candidates.items() if item["provenance"] == "DERIVED"]
    field = claim(route(1), key="rated_power_factor").model_copy(
        update={"value": 0.8, "condition": None}
    )
    generator = occurrence("R", field).model_copy(
        update={"equipment_type": "SYNCHRONOUS_GENERATOR"}
    )
    frozen = reference(generator, source=sha(pdf))
    overlay = EngineeringReview(
        frozen_identity=identity_hash(frozen.model_dump()), lookups=[], decodings=[], provenance=[]
    )
    review = HybridReview(
        replay_identity=identity_hash(replay),
        reference_occurrence="R",
        locations={key: "ACCURATE" for key in candidates},
        assertions=[
            HybridAssertionReview(
                index=0,
                evidence=verified,
                applicable=True,
                conditions_supported=True,
                rationale="Selected generator and literal verified",
            )
        ],
    )
    result = score_recorded(tmp_path, 1, receipt, pdf, review, frozen, overlay, {"R": owner})
    assert result["normalization_applied"] == [0]
    assert result["frozen"]["supported_keys"] == ["rated_power_factor"]
    no_witness = [
        key
        for key, item in candidates.items()
        if item["role"] == "OWNERSHIP" or item["provenance"] == "REPORTED"
    ]
    revised = review.model_copy(
        update={"assertions": [review.assertions[0].model_copy(update={"evidence": no_witness})]}
    )
    result = score_recorded(tmp_path, 1, receipt, pdf, revised, frozen, overlay, {"R": owner})
    assert result["normalization_applied"] == []
    assert result["frozen"]["supported_keys"] == []


def test_context_conflict_does_not_produce_a_derived_location(tmp_path):
    pdf, receipt = recorded(
        tmp_path,
        assertion(
            evidence=[
                literal(
                    "VALUE", "Rated voltage 600 V", page=1, context="Standby rated voltage 600 V"
                )
            ]
        ),
        [[(40, 30, "Prime rated voltage 600 V")]],
    )
    replay = resolve_recorded(tmp_path, 1, receipt, pdf)
    assert replay["candidates"] == {}
    assert replay["diagnostics"]["0.evidence.0"]["status"] == "unresolved"
