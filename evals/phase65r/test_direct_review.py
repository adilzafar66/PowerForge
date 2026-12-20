import base64
import json
from collections import Counter
from dataclasses import replace

import pytest
from evals.phase65r.direct_review import (
    ASTRA,
    LUNA,
    MINI,
    ReviewProfile,
    admit_response,
    build_preflight,
    preflight_profile,
    registry_guide,
    save_preflight,
    verify_preflight,
)
from evals.phase65r.direct_review_contract import DirectReview, verify_review
from evals.phase65r.direct_review_evaluation import evaluate, score_review
from evals.phase65r.ledger import publish
from evals.phase65r.requests import sha
from evals.phase65r.test_evidence_evaluation import reference_document
from evals.phase65r.test_offline import pdf_path
from jsonschema import Draft202012Validator

from powerforge_engineering_model.registry import list_equipment_definitions


def evidence(page):
    return {"page": page, "anchor": "Marked label", "reason": "Source-specific support"}


def subject(key, primary, *, scope="supplied", parent=None, equipment_type="LV_BREAKER"):
    return {
        "subject_id": key,
        "granularity": "occurrence",
        "equipment_type": equipment_type,
        "scope": scope,
        "description": "Test subject",
        "tag": None,
        "model": None,
        "distinguishing_identity": None,
        "parent_subject_id": parent,
        "primary_pages": [evidence(page) for page in primary],
        "supporting_pages": [evidence(4)],
        "selection_sources": [evidence(1)],
        "dependencies": [],
        "unresolved": [],
    }


def proposal(*subjects):
    return {
        "document_type": "SHOP_DRAWING",
        "overview": "Test material",
        "subjects": list(subjects),
        "unresolved": [],
    }


def receipt(manifest, result, *, status="completed", part="output_text", model=ASTRA):
    return {
        "request_identity": manifest["request_identity"],
        "latency_ms": 123,
        "response": {
            "status": status,
            "model": model,
            "usage": {"input_tokens": 300_000, "output_tokens": 500},
            "output": [
                {"type": "message", "content": [{"type": part, "text": json.dumps(result)}]}
            ],
        },
    }


@pytest.mark.parametrize("representation", ["hybrid", "images", "text", "pdf"])
def test_exact_request_contains_entire_document_in_original_order(tmp_path, representation):
    source = pdf_path(tmp_path, 4)
    profile = replace(ReviewProfile(), representation=representation, long_edge=600)
    wire, manifest = build_preflight(source, profile)
    body = json.loads(wire)
    parts = body["input"][0]["content"]
    assert len(body["input"]) == 1
    assert body["store"] is False and body["truncation"] == "disabled"
    assert body["prompt_cache_options"] == {"mode": "explicit"}
    assert "tools" not in body
    assert [page["page"] for page in manifest["pages"]] == [1, 2, 3, 4]
    assert manifest["pages"][1]["rotation"] == 90
    assert {
        item.key.value: [field.key for field in item.attributes]
        for item in list_equipment_definitions()
    } == {item["type"]: item["attributes"] for item in registry_guide()}
    assert all(
        marker not in wire
        for marker in (
            b"engineer_selected_pages",
            b"extraction_groups",
            b"frozen_reference",
        )
    )
    schema = body["text"]["format"]["schema"]
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(proposal(subject("one", [1])))
    if representation == "pdf":
        assert len(parts) == 2 and parts[-1]["detail"] == "high"
        assert base64.b64decode(parts[-1]["file_data"].split(",", 1)[1]) == source.read_bytes()
        assert manifest["fits_estimated_context"] is None
    else:
        headers = [part["text"] for part in parts[1:] if part["type"] == "input_text"]
        assert [text.splitlines()[0] for text in headers] == [
            f"Original PDF page {number} of 4." for number in range(1, 5)
        ]
        if representation in {"text", "hybrid"}:
            assert all(f"Synthetic page {idx}" in text for idx, text in enumerate(headers, 1))
        if representation in {"images", "hybrid"}:
            assert len(parts) == 9 and all(part["detail"] == "original" for part in parts[2::2])
            assert all(page["image_sha256"] for page in manifest["pages"])
        else:
            assert manifest["estimated_image_tokens"] == 0


def test_over_budget_preflight_preserves_scope_and_binding(tmp_path):
    source = pdf_path(tmp_path)
    profile = replace(ReviewProfile(), long_edge=400, reservation_input_limit=1)
    folder = tmp_path / "preflight"
    manifest = save_preflight(source, folder, profile)
    assert manifest["page_count"] == 3 and not manifest["fits_estimated_context"]
    assert manifest == verify_preflight(folder)
    assert ReviewProfile().cost(272_000, 1_000) == 2.216
    assert ReviewProfile().cost(272_001, 1_000) == 4.412016
    (folder / "request.json").write_text("{}")
    with pytest.raises(ValueError, match="binding mismatch"):
        verify_preflight(folder)


@pytest.mark.parametrize(
    "invalid",
    [
        proposal(subject("one", [5])),
        proposal(subject("one", [True])),
        proposal(subject("one", [2, 2])),
        proposal(subject("one", [1]), subject("one", [2])),
        proposal(subject("one", [1], scope="auxiliary")),
        proposal(subject("one", [1], scope="assembly_member", parent="absent")),
        proposal(
            subject("one", [1], scope="assembly_member", parent="two"),
            subject("two", [2], scope="assembly_member", parent="one"),
        ),
        proposal(
            subject("one", [1])
            | {
                "dependencies": [
                    {
                        "source": 1,
                        "target": 2,
                        "kind": "selection_to_reference",
                        "reason": "Outside evidence",
                    },
                ]
            }
        ),
    ],
)
def test_invalid_page_and_association_references_are_rejected(invalid):
    binding = {"request_identity": "fixture", "page_count": 4, "profile": {"model": ASTRA}}
    result = admit_response(binding, receipt(binding, invalid))
    assert result["status"] == "invalid"
    assert result["proposal"] is None


def test_incomplete_refused_or_wrong_model_do_not_receive_proposals():
    manifest = {"request_identity": "fixture", "page_count": 4, "profile": {"model": ASTRA}}
    draft = proposal(subject("one", [1]))
    assert admit_response(manifest, None)["status"] == "missing"
    cases = [
        (receipt(manifest, draft, status="incomplete"), "incomplete"),
        (receipt(manifest, draft, part="refusal"), "refused"),
        (receipt(manifest, draft, model=MINI), "invalid"),
    ]
    for raw, status in cases:
        result = admit_response(manifest, raw)
        assert result["status"] == status
        assert result["proposal"] is None
    accepted = admit_response(manifest, receipt(manifest, draft))
    assert accepted["status"] == "completed"
    assert accepted["proposal"] == draft
    assert accepted["uncached_cost_estimate_usd"] == 4.83
    with pytest.raises(ValueError, match="different request"):
        admit_response(manifest, receipt(manifest, draft) | {"request_identity": "other"})


def test_scoring_keeps_shared_pages_identity_and_equivalence_separate():
    draft = proposal(subject("one", [1, 2]), subject("two", [2, 3]), subject("extra", []))
    verify_review(DirectReview.model_validate(draft), 4)
    gold = reference_document()
    evidence_only = score_review(draft, gold)
    assert evidence_only["attribute_selection"]["recall"] == 1
    assert evidence_only["attribute_selection"]["precision"] == pytest.approx(2 / 3)
    assert evidence_only["equipment_subjects"] is None
    assert evidence_only["equipment_to_page_association"] is None
    assert evidence_only["downstream_workload"]["shared_primary_pages"] == [2]
    assert evidence_only["downstream_workload"]["reviewed_redundant_primary_assignments"] is None

    reviewed = score_review(
        draft,
        gold,
        {
            "subject_matches": {"one": "first", "two": "second", "extra": None},
            "equivalent_support_reviews": [
                {
                    "group": "second",
                    "reference_page": 2,
                    "candidate_page": 3,
                    "decision": "equivalent",
                    "reason": "Independent engineering review",
                },
            ],
            "redundant_primary_assignments": [
                {
                    "subject_id": "one",
                    "page": 2,
                    "reason": "Review confirmed duplicate for this subject",
                },
            ],
        },
    )
    assert reviewed["equipment_subjects"]["precision"] == pytest.approx(2 / 3)
    assert reviewed["equipment_to_page_association"]["precision"] == 0.5
    assert reviewed["attribute_selection"]["precision"] == pytest.approx(2 / 3)
    assert len(reviewed["attribute_selection"]["equivalent_support_reviews"]) == 1
    assert len(reviewed["downstream_workload"]["reviewed_redundant_primary_assignments"]) == 1
    mismatch = proposal(subject("one", [1], equipment_type="DOUBLE_THROW_SWITCH"))
    assert score_review(mismatch, gold, {"subject_matches": {"one": "first"}})[
        "equipment_subjects"
    ]["type_mismatch_subject_ids"] == ["one"]


def test_comparison_validates_frozen_reference_and_rebuilds_admission(tmp_path):
    folder = tmp_path / "preflight"
    manifest = save_preflight(
        pdf_path(tmp_path, 4), folder, replace(ReviewProfile(), representation="text")
    )
    gold = reference_document() | {
        "source_sha256": manifest["source_sha256"],
        "subject_labels": {"first": "Test one", "second": "Test two"},
        "relationship_evidence": [],
        "review_items": [],
        "attribute_checks": [],
    }
    for row in gold["pages"]:
        row["engineer_selected"] = row["page"] in gold["engineer_selected_pages"]
        row["route"] = "extract" if row["engineer_selected"] else "context"
    gold["counts"] = {
        "route": Counter(row["route"] for row in gold["pages"]),
        "relevance": Counter(row["relevance"] for row in gold["pages"]),
        "role": Counter(role for row in gold["pages"] for role in row["roles"]),
    }
    reference = tmp_path / "frozen.json"
    publish(reference, {"documents": [gold]})
    frozen = sha(reference.read_bytes())
    e = tmp_path / "recorded.json"
    r = tmp_path / "routing.json"
    publish(
        e,
        {
            "source_sha256": manifest["source_sha256"],
            "supplementary_sha256": frozen,
            "attribute_routing_trial": {"attribute_selection": {"proposed": 3}},
        },
    )
    publish(
        r,
        {
            "source_sha256": manifest["source_sha256"],
            "reference_sha256": frozen,
            "recorded_results": {
                "attribute_trace_metrics": {"stage_zero_applicable_union": {}},
                "identification_or_applicable_hint": {},
            },
        },
    )
    comparison = evaluate(folder, reference, e, r, tmp_path / "baseline")
    assert comparison["direct_review_scores"] is None
    archive = tmp_path / "admission"
    archive.mkdir()
    raw_receipt = receipt(manifest, proposal(subject("one", [1])))
    publish(archive / "receipt.json", raw_receipt)
    admission = admit_response(manifest, raw_receipt)
    publish(archive / "admission.json", admission)
    scored = evaluate(folder, reference, e, r, tmp_path / "scored", archive)
    assert scored["direct_review_scores"]["attribute_selection"]["matched_pages"] == [1]
    publish(archive / "admission.json", admission | {"proposal": proposal(subject("two", [2]))})
    with pytest.raises(ValueError, match="Stored admission differs"):
        evaluate(folder, reference, e, r, tmp_path / "forged", archive)
    reference.write_text("{}")
    with pytest.raises(ValueError, match="frozen reference"):
        evaluate(folder, reference, e, r, tmp_path / "changed")


def test_luna_preflight_distinguishes_exact_wire_body_from_vision_scenarios(tmp_path):
    profile = preflight_profile()
    source = pdf_path(tmp_path, 4)
    wire, manifest = build_preflight(source, profile)
    body = json.loads(wire)
    assert body["model"] == LUNA
    assert body["reasoning"] == {"effort": "high"}
    assert body["max_output_tokens"] == 32_768
    assert body["prompt_cache_options"] == {"mode": "explicit"}
    assert body["store"] is False and body["truncation"] == "disabled"
    parts = body["input"][0]["content"]
    assert all(part["detail"] == "original" for part in parts[2::2])
    assert len(parts) == 9 and len(body["input"]) == 1
    assert all("Native PDF text follows:\n" in part["text"] for part in parts[1::2])
    assert [page["page"] for page in manifest["pages"]] == [1, 2, 3, 4]
    assert all(max(page["width"], page["height"]) == 1152 for page in manifest["pages"])
    assert manifest["estimated_image_tokens"] is None
    assert manifest["estimated_input_tokens"] is None
    assert manifest["fits_estimated_context"] is None
    assert manifest["context_gate"] == 1_017_232
    assert manifest["reference_grid_32px_patch_count"] == sum(
        page["reference_32px_patches"] for page in manifest["pages"]
    )
    assert [row["image_tokens"] for row in manifest["vision_sensitivity_scenarios"]] == [
        manifest["reference_grid_32px_patch_count"],
        2 * manifest["reference_grid_32px_patch_count"],
    ]
    assert manifest["estimated_text_and_framing_tokens"] == sum(
        manifest[field]
        for field in (
            "estimated_native_text_tokens",
            "estimated_instruction_tokens",
            "estimated_schema_and_format_tokens",
            "estimated_text_framing_tokens",
        )
    )
    assert all(
        marker not in wire
        for marker in (
            b"engineer_selected_pages",
            b"extraction_groups",
            b"frozen_reference",
        )
    )

    # A locally blocked estimate must not sample, change detail, or drop the native text.
    limited_wire, limited = build_preflight(source, replace(profile, reservation_input_limit=1))
    assert limited["fits_estimated_context"] is False
    assert limited_wire == wire
    assert all(
        not row["fits_model_context_reservation"] for row in limited["vision_sensitivity_scenarios"]
    )
    assert limited["page_count"] == 4


def test_luna_standard_pricing_boundary_and_cache_accounting():
    profile = preflight_profile()
    assert profile.pricing_tier(272_000) == "short"
    assert profile.cost(272_000, 32_768) == 0.043584
    assert profile.pricing_tier(272_001) == "long"
    assert profile.cost(272_001, 32_768) == 0.0789762
    assert profile.cost(profile.context_gate, profile.output_limit) == 0.2280224
    assert (
        profile.cost(
            300_000,
            10_000,
            cached_input=50_000,
            cache_write_30m=100_000,
            cache_write_12h=50_000,
        )
        == 0.0785
    )
    with pytest.raises(ValueError, match="exceed total input"):
        profile.cost(1000, 10, cached_input=1001)
    with pytest.raises(ValueError, match="exceeds the model capacity"):
        replace(profile, reservation_input_limit=1_017_233)

    # Selecting Luna in the CLI does not change the historical comparison profiles.
    assert preflight_profile(ASTRA) == ReviewProfile()
    assert preflight_profile(MINI) == ReviewProfile(
        model=MINI,
        long_edge=1500,
        reservation_input_limit=360_000,
    )


def test_luna_admission_uses_luna_prices_and_rejects_mismatched_model():
    from dataclasses import asdict

    manifest = {
        "request_identity": "luna-fixture",
        "page_count": 4,
        "profile": asdict(preflight_profile()),
    }
    draft = proposal(subject("one", [1]))
    admitted = admit_response(manifest, receipt(manifest, draft, model=LUNA))
    assert admitted["status"] == "completed" and admitted["proposal"] == draft
    assert admitted["uncached_cost_estimate_usd"] == 0.060375
    incomplete = admit_response(manifest, receipt(manifest, draft, status="incomplete", model=LUNA))
    assert incomplete["status"] == "incomplete" and incomplete["proposal"] is None
    assert admit_response(manifest, receipt(manifest, draft, model=ASTRA))["status"] == "invalid"
