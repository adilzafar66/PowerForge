import json
from importlib.resources import files
from uuid import UUID

import pytest
from evals.phase65r.attribute_coverage import classify
from evals.phase65r.attribute_engineering_review import EngineeringReview
from evals.phase65r.attribute_supplement_preview import prepare_supplement_previews
from evals.phase65r.attribute_trial_admission import admit_preview_response
from evals.phase65r.direct_review import LUNA
from evals.phase65r.ledger import publish, read_json
from evals.phase65r.requests import sha
from evals.phase65r.stage4_contract import (
    MultiPageResponse,
    PageLocator,
    admit_output,
    provider_schema,
)
from evals.phase65r.stage4_evaluation import (
    AssertionReview,
    EvidenceReview,
    compare_stage4,
    compare_with_baseline,
)
from evals.phase65r.stage4_preview import (
    PROMPT_PATH,
    admit_recorded_receipt,
    page_crop,
    prepare_previews,
)
from evals.phase65r.test_attribute_coverage import claim, occurrence, reference, route
from evals.phase65r.test_attribute_supplement_preview import reviewed_trial as reviewed_trial
from evals.phase65r.test_direct_review import receipt
from jsonschema import Draft202012Validator

from powerforge_ai.extraction import ExtractionRequest
from powerforge_engineering_model.enums import EquipmentType
from powerforge_extraction.extraction_profile import STAGES, extraction_profile, manifest
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.provider_body import dispatch_hash
from powerforge_extraction.stage_contracts import (
    attribute_catalog_for_types,
    consolidated_catalog,
    stage_schema_version,
)
from powerforge_shared.config import Settings

OWNER = {"subject_id": "one", "equipment_type": "LV_BREAKER"}


def location(page, region=None):
    return {
        "page": page,
        "region": region,
        "whole_page_basis": None if region else "Selected occurrence and rating in schedule",
    }


def assertion(**overrides):
    return {
        "attribute_key": "rated_voltage",
        "owner_mode": "INDIVIDUAL",
        "owner_refs": ["one"],
        "origin": "EXTRACTED",
        "proposal": {"value": "600", "unit": "V"},
        "source": {"kind": "LITERAL", "expression": "600 V"},
        "condition": "AC on the selected variant",
        "disposition": "SPECIFIED",
        "rationale": None,
        "inputs": [],
        "evidence": [location(2)],
    } | overrides


def run(*items):
    return admit_output(json.dumps({"assertions": items}).encode(), OWNER, {2, 4})


def test_prompt_unchanged_except_four_architecture_paragraphs():
    production = files("powerforge_extraction").joinpath("prompts/attribute_engineering.txt")
    differences = [
        i
        for i, (old, new) in enumerate(
            zip(
                production.read_text().split("\n\n"),
                PROMPT_PATH.read_text().split("\n\n"),
                strict=True,
            )
        )
        if old != new
    ]
    assert differences == [0, 1, 9, 10]


def test_production_standard_profile_schema_and_body_pin():
    stage = STAGES[1]
    p = extraction_profile(Settings(_env_file=None, extraction_external_enabled=True))
    request = ExtractionRequest(
        work_unit_id=UUID(int=1),
        unit_key="ATTRIBUTE_EXTRACTION:page:000001",
        attempt_number=1,
        model=p.model,
        instructions=p.instructions_for(stage),
        schema_version=stage_schema_version(stage),
        timeout_seconds=p.timeout_seconds,
        max_output_tokens=p.max_output_tokens,
        text="Pinned synthetic Stage 2 context",
        input_version=p.manifest["attribute_input_version"],
        image=b"synthetic-png",
        image_mime_type="image/png",
        image_detail="high",
        stage=stage,
        response_model=p.response_model_for(stage),
        reasoning_effort=p.reasoning_effort_for(stage),
        request_digest_version=p.request_digest_for(stage),
    )
    assert p.identity_hash == "2c7fa0632b4b3cb334ba63a2c77bd4b55e8caa45bfe8062a9514a3c91b191a06"
    assert (
        dispatch_hash(request) == "a4c75357899b4b474931ddfc17cb128dd43ee9db4cd24755d8022c679ece40db"
    )
    assert manifest()["stages"][1]["transport_schema_hash"] == (
        "303e512a11819a80ad0cbc76d86321807371d403626a192929a255a2a79c0e38"
    )


def test_production_branches_and_page_aware_calculation_inputs():
    calculation = assertion(
        proposal={"value": "600", "unit": "V"},
        origin="CALCULATED",
        rationale="600000 mV is the stated input; divide by 1000 mV per volt",
        inputs=[
            {
                "name": "Voltage in mV",
                "unit": "mV",
                "value": 600000,
                "origin": "EXTRACTED",
                "uncertain": True,
                "evidence": [location(4)],
            }
        ],
    )
    null = assertion(
        owner_mode="UNASSIGNED",
        owner_refs=[],
        disposition="REVIEW_COMMENT",
        source={"kind": "LITERAL", "expression": "range 480–600 V"},
        proposal=None,
    )
    items = [
        assertion(),
        calculation,
        null,
        assertion(disposition="ALTERNATIVE", owner_mode="UNCERTAIN"),
    ]
    schema = provider_schema()
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate({"assertions": items})
    result = run(*items)
    assert result["status"] == "completed"
    assert result["accepted"][0]["assertion"]["canonical_value"]["value"] == "0.6"
    assert result["accepted"][1]["assertion"]["inputs"][0]["uncertain"] is True
    assert result["accepted"][1]["locators"][1]["page"] == 4
    assert result["accepted"][2]["assertion"]["proposal"] is None
    assert result["accepted"][3]["assertion"]["disposition"] == "ALTERNATIVE"
    for bad in (
        assertion(owner_mode="SHARED", owner_refs=["one", "other"]),
        assertion(owner_mode="UNCERTAIN", owner_refs=["one", "other"]),
        assertion(evidence=[{"region": None, "whole_page_basis": "Schedule"}]),
        calculation | {"inputs": []},
    ):
        assert not Draft202012Validator(schema).is_valid({"assertions": [bad]})
    assert MultiPageResponse.model_json_schema()["properties"]["assertions"]["maxItems"] == 512


def test_out_of_scope_and_bad_geometry_quarantine_locators_only():
    input_row = {
        "name": "Source voltage",
        "unit": "V",
        "value": 600,
        "origin": "EXTRACTED",
        "uncertain": False,
        "evidence": [location(3), location(4)],
    }
    calc = assertion(
        origin="CALCULATED",
        rationale="Use stated source voltage and units",
        inputs=[input_row],
        evidence=[
            location(2, {"x": "0.9", "y": "0.2", "width": "0.2", "height": "0.2"}),
            location(True),
            location(2),
        ],
    )
    result = run(
        calc,
        assertion(owner_mode="SHARED", owner_refs=["one", "another"]),
        assertion(proposal={"value": True, "unit": "V"}),
        assertion(evidence=[location(2)] * 13),
        assertion(),
    )
    assert result["status"] == "partial"
    assert [row["index"] for row in result["rejected"]] == [1, 2]
    first, overflow, sibling = result["accepted"]
    assert [row["status"] for row in first["locators"]] == [
        "invalid_page_locator",
        "invalid_page_locator",
        "bound",
        "page_out_of_scope",
        "bound",
    ]
    assert overflow["assertion"]["locator_overflow"]
    assert {row["status"] for row in overflow["locators"]} == {"locator_overflow"}
    assert sibling["assertion"]["canonical_value"]["unit"] == "kV"


def test_stage4_review_requires_bound_citation_and_keeps_reference_denominator():
    expected = claim(route(2, 4), key="rated_voltage").model_copy(
        update={"value": 0.6, "unit": "kV"}
    )
    item = occurrence("sample", expected)
    ref = reference(item)
    interpretation = EngineeringReview(
        frozen_identity=identity_hash(ref.model_dump()), lookups=[], decodings=[], provenance=[]
    )
    unbound = assertion(evidence=[location(3)])
    applicable_after_link = assertion(evidence=[location(2), location(4)])
    admitted = run(unbound, applicable_after_link, applicable_after_link) | {
        "request_identity": "x"
    }
    request = {
        "body_sha256": "x",
        "occurrence": OWNER,
        "equipment_type": "LV_BREAKER",
        "original_pages": [2, 4],
    }
    locators = ["1.evidence.0", "1.evidence.1", "2.evidence.0", "2.evidence.1"]
    reviews = [
        AssertionReview(
            index=i,
            evidence=[token for token in locators if token.startswith(f"{i}.")],
            applicable=True,
            conditions_supported=True,
            rationale="Reviewed explicit source and project linkage",
        )
        for i in range(3)
    ]
    sheet = EvidenceReview(
        admission_identity=identity_hash(admitted),
        reference_occurrence="sample",
        accurate_locators=locators,
        assertions=reviews,
    )
    crosswalk = {"sample": OWNER}
    result = compare_stage4(ref, interpretation, crosswalk, request, admitted, sheet)
    assert classify(expected, {2, 4})["status"] == "explicit"
    assert result["frozen"]["supported_recall"] == 1
    assert result["frozen"]["supported_precision"] == 0.5
    assert result["frozen"]["fields"]["0"]["status"] == "value_only"
    assert result["alternative"]["supported_proposals"] == 1
    assert result["evidence_quality"] == {
        "reported_locators": 5,
        "bound_locators": 4,
        "verified_accurate_locators": 4,
    }
    bad = sheet.model_copy(update={"accurate_locators": locators + ["0.evidence.0"]})
    with pytest.raises(ValueError, match="unbound"):
        compare_stage4(ref, interpretation, crosswalk, request, admitted, bad)


def test_paired_comparison_rejects_another_baseline_and_preserves_denominator():
    before = {"denominator": 2, "supported_keys": ["old"], "origin_aligned_keys": []}
    after = {"expected_fields": 2, "supported_keys": ["new"], "origin_aligned_keys": ["new"]}
    request = {
        "body_sha256": "stage4",
        "baseline_body_sha256": "base",
        "baseline_response_sha256": "result",
        "original_pages": [2, 4],
    }
    baseline = {
        "scope": [2, 4],
        "ledger": {"request_body_sha256": "base", "response_sha256": "result"},
        "scores": {"frozen": before, "alternative": before},
    }
    candidate = {"request_identity": "stage4", "frozen": after, "alternative": after}
    result = compare_with_baseline(request, baseline, candidate)
    assert result["frozen"]["newly_supported_keys"] == ["new"]
    assert result["frozen"]["support_regressions"] == ["old"]
    with pytest.raises(ValueError, match="paired settled"):
        compare_with_baseline(request, baseline | {"scope": [2, 3]}, candidate)


def test_unrepresentable_proposal_keeps_a_valid_sibling_and_precision_denominator():
    payload = json.dumps(
        {"assertions": [assertion(proposal={"value": "test_scalar", "unit": "V"}), assertion()]}
    )
    response = admit_output(payload.replace('"test_scalar"', "1e500").encode(), OWNER, {2})
    assert response["status"] == "partial"
    assert [x["index"] for x in response["accepted"]] == [1]
    assert len(response["value_proposals"]) == 2


def test_preview_reuses_bound_images_page_selection_model_and_registry(reviewed_trial, tmp_path):
    preflight, archive, _, _, spec = reviewed_trial
    baseline = tmp_path / "supplement"
    prepare_supplement_previews(preflight, archive, [spec], baseline)
    raw = receipt(
        {"request_identity": sha((baseline / "request-01.json").read_bytes())},
        {"assertions": []},
        model=LUNA,
    )
    raw["response"]["output"][0].update(role="assistant", status="completed")
    result_folder = tmp_path / "supplement-result"
    result_folder.mkdir()
    raw_path = result_folder / "provider-response.bin"
    publish(raw_path, raw["response"])
    publish(
        result_folder / "attempt.json",
        {
            "state": "recorded",
            "request_body_sha256": raw["request_identity"],
            "response_sha256": sha(raw_path.read_bytes()),
            "usage": raw["response"]["usage"],
        },
    )
    envelope = result_folder / "envelope.json"
    publish(envelope, raw)
    admit_preview_response(baseline, 1, envelope, result_folder / "settlement")

    target = tmp_path / "stage4"
    result = prepare_previews(preflight, archive, baseline, [(1, result_folder)], target)
    previous = read_json(baseline / "request-01.json")
    new = read_json(target / "request-01.json")
    assert previous["input"][0]["content"][1:] == new["input"][0]["content"][1:]
    assert {key for key in new if new[key] != previous[key]} == {"instructions", "input", "text"}
    ctx = json.loads(new["input"][0]["content"][0]["text"])
    catalog = consolidated_catalog(attribute_catalog_for_types({EquipmentType.LV_BREAKER}))
    assert {key: ctx[key] for key in catalog} == catalog
    assert ctx["upstream"]["equipment"][0]["local_ref"] == "one"
    assert "engineer_selected_pages" not in new["instructions"]
    assert page_crop(new, PageLocator.model_validate(location(2))).width > 0
    with pytest.raises(ValueError, match="outside"):
        page_crop(new, PageLocator.model_validate(location(5)))

    updated = receipt(
        {"request_identity": result["requests"][0]["body_sha256"]},
        {"assertions": [assertion()]},
        model=LUNA,
    )
    updated["response"]["output"][0].update(role="assistant", status="completed")
    publish(envelope, updated)
    settled = admit_recorded_receipt(target, 1, envelope, tmp_path / "stage4-result")
    assert settled["status"] == "completed"
    assert settled["accepted"][0]["locators"][0]["page"] == 2
