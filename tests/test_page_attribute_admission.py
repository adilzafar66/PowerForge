import hashlib
import json
from decimal import localcontext

import pytest
from pydantic import ValidationError

from powerforge_engineering_model.enums import EquipmentType
from powerforge_extraction.attribute_admission import (
    BoundAttributeSupport,
    admit_page_attributes,
    assess_attribute_support,
    attribute_support_binding,
)
from powerforge_extraction.extraction_profile import structured_schema
from powerforge_extraction.recognition import (
    ImageRecognitionResult,
    RecognitionOccurrence,
    UnresolvedEvidence,
)
from powerforge_extraction.stage_contracts import (
    MAX_ATTRIBUTE_ASSERTIONS,
    MAX_RESPONSE_BYTES,
    PageAttributeProviderResponse,
    PageAttributeResult,
    contract_hash,
)

PAGE = "1" * 64
REGION = {
    "region": {"x": "0.1234567890123456", "y": "0.25", "width": "0.50", "height": "0.5"},
    "whole_page_basis": None,
}
WHOLE_PAGE = {"region": None, "whole_page_basis": "Specifications apply to the panel shown."}


def recognition(*types):
    return ImageRecognitionResult(
        page_context_hash=PAGE,
        equipment=tuple(
            RecognitionOccurrence(
                local_ref=f"equipment-{index}",
                registry_type=EquipmentType(kind),
                tag=None,
                parent_ref=None,
                parent_tag=None,
                evidence=(
                    UnresolvedEvidence(
                        kind="UNRESOLVED", role="EQUIPMENT", reason_code="MISSING_TYPE_LOCATION"
                    ),
                ),
            )
            for index, kind in enumerate(types, 1)
        ),
    )


def extracted(key="pole_count", value=3, unit=None, **change):
    return {
        "attribute_key": key,
        "owner_mode": "INDIVIDUAL",
        "owner_refs": ["equipment-1"],
        "origin": "EXTRACTED",
        "proposal": {"value": value, "unit": unit},
        "source": {"kind": "LITERAL", "expression": "100/3 under AMP/P"},
        "condition": None,
        "disposition": "SPECIFIED",
        "rationale": None,
        "inputs": [],
        "evidence": [REGION],
    } | change


def run(*claims, types=("LV_BREAKER",), raw=None, **binding):
    upstream = recognition(*types)
    assert isinstance(upstream, ImageRecognitionResult)
    if raw is None:
        raw = json.dumps({"assertions": claims}, indent=1).encode()
    return admit_page_attributes(
        raw,
        **(
            {
                "upstream": upstream,
                "upstream_hash": contract_hash(upstream),
                "page_context_hash": PAGE,
            }
            | binding
        ),
    )


def support(result, assertion, **change):
    verified = BoundAttributeSupport(
        **(
            {
                "binding_sha256": attribute_support_binding(result, assertion),
                "source_locators": (1,),
            }
            | change
        )
    )
    return assess_attribute_support(result, assertion, verified)


def test_provider_schema_projects_closed_objects_without_server_metadata():
    schema = structured_schema(
        PageAttributeProviderResponse.model_json_schema(), attribute_constraints=True
    )
    assert schema["required"] == ["assertions"]
    assert schema["additionalProperties"] is False
    branches = schema["$defs"]["AttributeProviderAssertion"]["anyOf"]
    assert len(branches) == 12
    for child in branches:
        assert set(child["required"]) == set(extracted())
        properties = child["properties"]
        matches = {
            "INDIVIDUAL": (1, 1),
            "SHARED": (2, 16),
            "UNCERTAIN": (1, 16),
            "UNASSIGNED": (0, 0),
        }
        cardinality = matches[properties["owner_mode"]["enum"][0]]
        assert tuple(properties["owner_refs"][k] for k in ("minItems", "maxItems")) == cardinality
        origin = properties["origin"]["enum"][0]
        assert ("anyOf" in properties["proposal"]) == (origin == "EXTRACTED")
        if origin == "CALCULATED":
            assert properties["inputs"]["minItems"] == 1
        else:
            assert properties["inputs"]["maxItems"] == 0
        if origin == "EXTRACTED" or properties["owner_mode"]["enum"] == ["UNASSIGNED"]:
            assert "anyOf" not in properties["source"]
    for child in [*branches, *(v for v in schema["$defs"].values() if v.get("type") == "object")]:
        assert child["additionalProperties"] is False
        assert set(child["required"]) == set(child["properties"])
    assert schema["$defs"]["RecognitionRegion"]["properties"]["x"]["type"] == "string"
    carriers = schema["$defs"]["ClaimProposal"]["properties"]["value"]["anyOf"]
    assert {carrier["type"] for carrier in carriers} == {"string", "integer", "boolean"}
    assert next(carrier for carrier in carriers if carrier["type"] == "string")["pattern"] == r"\S"


@pytest.mark.parametrize(
    ("raw", "value", "unit", "canonical", "reason"),
    [
        ("90%", "90", "%", "0.90", None),
        ("Power Factor: 90 percent", "90", "percent", "0.90", None),
        ("Power Factor (%) 90", "90", "%", "0.90", None),
        ("-0.900", "-0.900", None, "-0.900", None),
        ("90", "90", None, None, "NUMERIC_OUT_OF_BOUNDS"),
        ("90", "90", "%", None, "SCALE_UNVERIFIED"),
        ("90", "0.9", None, None, "UNIT_AMBIGUOUS"),
        ("Power Factor: 90 (typical)", "0.9", None, None, "UNIT_AMBIGUOUS"),
        ("0.8 to 0.9", "0.8", None, None, "UNIT_AMBIGUOUS"),
        ("0.900 (typical)", "0.900", None, "0.900", None),
        ("90%", "0.9", None, None, "UNIT_AMBIGUOUS"),
        ("90%", "0.9", "%", None, "UNIT_AMBIGUOUS"),
        ("105%", "105", "%", None, "NUMERIC_OUT_OF_BOUNDS"),
        ("90% / 95%", "90", "%", None, "UNIT_AMBIGUOUS"),
    ],
)
def test_ratio_projection_requires_explicit_scale_and_preserves_source(
    raw, value, unit, canonical, reason
):
    original = extracted("power_factor", value, unit, source={"kind": "LITERAL", "expression": raw})
    result = run(original, types=("INDUCTION_MOTOR",))
    assert not result.rejected
    (claim,) = result.result.assertions
    assert claim.source.expression == raw
    assert claim.proposal.value == value and claim.proposal.unit == unit
    if canonical is None:
        assert claim.canonical_value is None and reason in claim.review_reasons
    else:
        assert (claim.canonical_value.value, claim.canonical_value.unit) == (canonical, None)


def test_partial_quarantine_preserves_bytes_positions_and_sanitizes_errors():
    confidential = "SECRET ENGINEERING LABEL"
    raw = json.dumps(
        {
            "assertions": [
                extracted(),
                extracted(**{confidential: "private"}),
                extracted(value=False),
                extracted(owner_refs=["PRIVATE WRONG OWNER"]),
                extracted(value=4),
            ]
        },
        indent=2,
    ).encode()
    admission = run(raw=raw)
    assert (admission.received, admission.accepted, len(admission.rejected)) == (5, 2, 3)
    assert admission.partial and not admission.fatal
    assert [row.local_ref for row in admission.result.assertions] == ["attribute-1", "attribute-5"]
    assert admission.output_text == raw
    assert admission.output_sha256 == hashlib.sha256(raw).hexdigest()
    assert confidential not in repr(admission)
    assert [row.issues[0].path for row in admission.rejected] == [
        ("assertions", 1, "*"),
        ("assertions", 2, "proposal", "value"),
        ("assertions", 3, "owner_refs"),
    ]
    assert PageAttributeResult.model_validate_json(admission.result.model_dump_json()) == (
        admission.result
    )


@pytest.mark.parametrize(
    ("raw", "category"),
    [
        (b'{"assertions":[', "JSON"),
        (b'{"assertions":[],"assertions":[]}', "JSON"),
        (b'{"assertions":[{"proposal":{"value":1,"value":2}}]}', "JSON"),
        (b'{"assertions":[],"page_context_hash":"injected"}', "SCHEMA"),
        (b'{"assertions":{}}', "SCHEMA"),
        (json.dumps({"assertions": [None] * (MAX_ATTRIBUTE_ASSERTIONS + 1)}).encode(), "CAPACITY"),
        (b'{"assertions":[' + b"[" * 26 + b"]" * 26 + b"]}", "CAPACITY"),
        (b" " * (MAX_RESPONSE_BYTES + 1), "CAPACITY"),
    ],
)
def test_fatal_envelopes(raw, category):
    result = run(raw=raw)
    assert result.result is None and not result.partial
    assert result.fatal[0].category == category
    assert result.output_text == (raw if len(raw) <= MAX_RESPONSE_BYTES else None)


def test_stale_page_and_prerequisite_are_fatal():
    assert run(extracted(), page_context_hash="3" * 64).fatal[0].error_type == (
        "page_identity_mismatch"
    )
    assert run(extracted(), upstream_hash="3" * 64).fatal[0].error_type == (
        "upstream_identity_mismatch"
    )


def test_empty_and_all_quarantined_results_distinguished():
    empty = run()
    rejected = run(extracted(source=None))
    assert empty.received == empty.accepted == 0 and not empty.partial
    assert rejected.received == 1 and rejected.accepted == 0 and rejected.partial
    assert rejected.result.assertions == () and not rejected.fatal


@pytest.mark.parametrize(
    "change",
    [
        {"owner_refs": []},
        {"owner_mode": "SHARED"},
        {"owner_mode": "SHARED", "owner_refs": ["equipment-1", "equipment-1"]},
        {"owner_mode": "UNASSIGNED", "owner_refs": ["equipment-1"]},
        {"origin": "INFERRED", "rationale": None},
        {"origin": "CALCULATED", "rationale": "Traceable relationship", "inputs": []},
        {"source": {"kind": "LITERAL", "expression": "  \t"}},
        {"source": {"kind": "LITERAL", "expression": "private\x00"}},
        {"local_ref": "attribute-1"},
        {"proposal": {"value": ""}},
        {"evidence": None},
        {"inputs": [None] * 9},
        {"condition": "x" * 513},
    ],
)
def test_assertion_shape_quarantine(change):
    assert run(extracted(**change)).partial


@pytest.mark.parametrize(
    ("key", "value", "unit"),
    [
        ("rating_plug", 1.5, "A"),
        ("rating_plug", True, "A"),
        ("rating_plug", "1e3", "A"),
        ("rating_plug", "01", "A"),
        ("rating_plug", "1." + "0" * 128, "A"),
        ("rating_plug", 10**128, "A"),
        ("rating_plug", "3", "V"),
        ("rated_active_power", "3", "kW"),
        ("pole_count", "3", None),
        ("pole_count", 2**63, None),
        ("trip_unit_type", "electronic", None),
        ("trip_unit_type", "invented", None),
        ("model", True, None),
    ],
)
def test_invalid_registry_proposals_are_quarantined(key, value, unit):
    assert run(extracted(key, value, unit)).partial


def test_strict_boolean_and_outer_whitespace_normalization():
    result = run(
        extracted("series_rating_applicable", True),
        extracted("series_rating_applicable", "true"),
        extracted("model", "  00-AB 75  "),
        types=("BUS", "LV_BREAKER"),
    )
    assert result.accepted == 2
    assert result.result.assertions[0].canonical_value.value is True
    model = result.result.assertions[1]
    assert model.canonical_value.value == "00-AB 75"
    assert model.proposal.value == "  00-AB 75  "


def test_region_failures_recover_without_clipping_or_leaking_values():
    out_of_bounds = {"region": REGION["region"] | {"x": "0.75"}, "whole_page_basis": None}
    fractional_json = {"region": REGION["region"] | {"x": 0.123}, "whole_page_basis": None}
    too_precise = {
        "region": REGION["region"] | {"x": "0.12345678901234567"},
        "whole_page_basis": None,
    }
    assertion = run(
        extracted(
            evidence=[
                out_of_bounds,
                fractional_json,
                too_precise,
                None,
                REGION,
                WHOLE_PAGE,
            ]
        )
    ).result.assertions[0]
    assert assertion.locator_count == 6 and not assertion.locator_overflow
    assert [item.ordinal for item in assertion.evidence if item.issue] == [1, 2, 3, 4]
    assert assertion.evidence[4].locator.region.x == REGION["region"]["x"]
    assert assertion.evidence[5].locator.whole_page_basis == WHOLE_PAGE["whole_page_basis"]


def test_p2r_lossless_integer_and_recoverable_invalid_locator():
    result = run(
        extracted(
            "rating_plug",
            4000,
            "A",
            evidence=[
                {"region": REGION["region"] | {"x": "0.75"}, "whole_page_basis": None},
                REGION,
            ],
        )
    ).result
    claim = result.assertions[0]
    assert type(claim.proposal.value) is int and claim.proposal.value == 4000
    assert claim.canonical_value.value == "4000"
    assert "UNIT_UNVERIFIED" in claim.review_reasons
    with pytest.raises(ValueError, match="ineligible"):
        support(result, claim, literal_units=("A",))
    checked = support(result, claim, source_locators=(2,), literal_units=("A",))
    assert checked.canonical_value.value == "4000"
    assert checked.canonical_value.unit == "A"
    assert checked.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"
    assert checked.source_support == "UNVERIFIED"


def test_visual_support_does_not_require_exact_text_or_manual_approval():
    result = run(extracted(source={"kind": "DEPICTED", "expression": "Three linked poles"})).result
    claim = result.assertions[0]
    assert claim.normalization == "NORMALIZED" and claim.source_support == "UNVERIFIED"
    assert claim.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"
    assert "UNRESOLVED_OWNER" in claim.review_reasons
    matched = support(result, claim, source_support="TEXT_MATCH")
    assert matched.review_reasons == ("UNRESOLVED_OWNER",)
    assert matched.reconciliation_eligibility == claim.reconciliation_eligibility
    mismatch = support(result, claim, source_support="TEXT_MISMATCH")
    assert mismatch.canonical_value.value == 3
    assert "SOURCE_MISMATCH" in mismatch.review_reasons
    assert mismatch.reconciliation_eligibility == claim.reconciliation_eligibility
    with pytest.raises(ValueError, match="does not bind"):
        support(result, claim, binding_sha256="0" * 64)
    with pytest.raises(ValidationError):
        PageAttributeResult.model_validate_json(
            result.model_dump_json().replace(
                '"local_ref":"attribute-1"', '"local_ref":"attribute-2"'
            )
        )


def test_exact_notation_missing_ambiguous_and_inexact_units():
    result = run(
        extracted("short_circuit_current_rating", "14", "kA"),
        extracted("short_circuit_current_rating", "14", None),
        extracted(
            "enclosure_height",
            "73",
            "in",
            source={"kind": "LITERAL", "expression": "73 in / 1854 mm"},
        ),
        extracted("enclosure_height", "0.12345678901234567890123456789012345", "in"),
        types=("BUS",),
    ).result
    first, missing, dimension, inexact = result.assertions
    assert support(result, first, literal_units=("KA",)).canonical_value.value == ("14")
    ambiguous = support(result, first, literal_units=("MA",))
    assert ambiguous.canonical_value is None and "UNIT_AMBIGUOUS" in ambiguous.review_reasons
    assert "UNIT_MISSING" in support(result, missing, literal_units=("kA",)).review_reasons
    with localcontext() as context:
        context.prec = 3
        normalized = support(result, dimension, literal_units=("in",))
    assert normalized.canonical_value.value == "1854.2"
    assert normalized.source == dimension.source
    assert "INEXACT_CONVERSION" in inexact.review_reasons and inexact.canonical_value is None


def test_shared_unassigned_uncertain_and_cross_type_ownership():
    shared = extracted(owner_mode="SHARED", owner_refs=["equipment-1", "equipment-2"])
    unsure = extracted(owner_mode="UNCERTAIN")
    unassigned = extracted(owner_mode="UNASSIGNED", owner_refs=[])
    result = run(shared, unsure, unassigned, types=("LV_BREAKER", "LV_BREAKER")).result
    for row in result.assertions:
        assert row.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"
        assert "UNRESOLVED_OWNER" in row.review_reasons
    assert run(shared, types=("LV_BREAKER", "BUS")).partial
    assert run(
        extracted("model", "X", owner_mode="SHARED", owner_refs=shared["owner_refs"]),
        types=("LV_BREAKER", "BUS"),
    ).result.assertions[0].definition_compatibility == ("UNRESOLVED")


def test_calculation_input_provenance_and_combined_locator_budget():
    input_ = {
        "name": "Frequency",
        "origin": "INFERRED",
        "value": "60",
        "unit": "Hz",
        "uncertain": True,
        "evidence": [REGION],
    }
    row = extracted(
        "rated_speed",
        1800,
        "rpm",
        origin="CALCULATED",
        source=None,
        rationale="Synchronous speed formula",
        inputs=[input_],
    )
    result = run(row, types=("SYNCHRONOUS_GENERATOR",)).result
    claim = result.assertions[0]
    assert claim.canonical_value.value == "1800"
    assert claim.inputs[0].origin == "INFERRED" and claim.inputs[0].uncertain
    assert claim.inputs[0].evidence[0].locator is not None
    assert "UNCERTAIN_DERIVATION" in claim.review_reasons
    assert claim.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"
    result = run(row | {"evidence": [REGION] * 12}, types=("SYNCHRONOUS_GENERATOR",)).result
    claim = result.assertions[0]
    assert claim.locator_count == 13 and claim.locator_overflow
    assert claim.evidence == claim.inputs[0].evidence == ()
    assert "INSUFFICIENT_LOCATOR" in claim.review_reasons
    with pytest.raises(ValueError, match="ineligible"):
        support(result, claim, literal_units=("A",))


def test_inference_literal_only_dispositions_and_competing_claims_survive():
    inferred = extracted(
        "trip_unit_type",
        "ELECTRONIC",
        origin="INFERRED",
        source=None,
        rationale="Device family and model shown",
        evidence=[WHOLE_PAGE],
    )
    literal = extracted("trip_unit_type", proposal=None)
    alternative = extracted("trip_unit_type", "ELECTRONIC", disposition="ALTERNATIVE")
    result = run(inferred, literal, alternative).result
    first, second, third = result.assertions
    assert first.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"
    assert first.rationale == inferred["rationale"]
    assert second.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"
    assert "LITERAL_ONLY" in second.review_reasons
    assert third.reconciliation_eligibility == "REVIEW_ONLY"
    assert "UNSUPPORTED_DISPOSITION" in third.review_reasons
    assert all(row.condition is None for row in result.assertions)


@pytest.mark.parametrize("carrier", [b"4000.0", b"4e3", b"4.000e3"])
def test_integral_valued_fractional_json_carriers_are_not_integers(carrier):
    row = json.dumps(extracted("rating_plug", 4000, "A")).encode()
    raw = b'{"assertions":[' + row.replace(b"4000", carrier) + b"," + row + b"]}"
    admission = run(raw=raw)
    assert admission.accepted == 1 and admission.partial
    assert admission.result.assertions[0].local_ref == "attribute-2"
    assert admission.output_text == raw


def test_lower_precision_context_does_not_change_page_bounds():
    edge = {"x": "0.8765432109876544", "width": "0.1234567890123456"}
    beyond = edge | {"width": "0.1234567890123457"}
    with localcontext() as context:
        context.prec = 3
        result = run(
            extracted(
                evidence=[
                    {"region": REGION["region"] | edge, "whole_page_basis": None},
                    {"region": REGION["region"] | beyond, "whole_page_basis": None},
                ]
            )
        ).result
    valid, invalid = result.assertions[0].evidence
    assert valid.locator.region.x == edge["x"]
    assert invalid.issue.error_type == "invalid_attribute_locator"


def test_reported_unit_contradiction_is_reviewable_even_without_a_text_witness():
    claim = run(
        extracted(
            "short_circuit_current_rating",
            "14",
            "kA",
            source={"kind": "LITERAL", "expression": "14 mA"},
            evidence=[],
        ),
        types=("BUS",),
    ).result.assertions[0]
    assert claim.canonical_value is None
    assert claim.source.expression == "14 mA" and claim.proposal.unit == "kA"
    assert claim.source_support == "UNVERIFIED"
    assert "UNIT_AMBIGUOUS" in claim.review_reasons
    assert claim.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"


def test_conditional_and_provisional_claims_stay_available_without_corroboration():
    claim = run(
        extracted(
            "rating_plug",
            "400",
            "A",
            condition="At the continuous duty setting",
            disposition="PROVISIONAL",
            evidence=[],
        )
    ).result.assertions[0]
    assert claim.condition == "At the continuous duty setting"
    assert claim.canonical_value.value == "400"
    assert claim.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"
    assert {"UNRESOLVED_CONDITION", "UNRESOLVED_OWNER", "UNIT_UNVERIFIED"} <= set(
        claim.review_reasons
    )


@pytest.mark.parametrize(
    ("kind", "key", "proposal_unit", "literal", "canonical_unit"),
    [
        ("INDUCTION_MOTOR", "rated_active_power", "Hp", "3 HP", "kW"),
        ("TWO_WINDING_TRANSFORMER", "primary_voltage", "KV", "3 kV", "kV"),
        ("LV_BREAKER", "interrupting_rating", "KA", "3 KA", "kA"),
    ],
)
def test_registry_alias_is_mechanical_and_preserves_original_proposal(
    kind, key, proposal_unit, literal, canonical_unit
):
    result = run(
        extracted(key, "3", proposal_unit, source={"kind": "LITERAL", "expression": literal}),
        types=(kind,),
    )
    assert not result.rejected
    (claim,) = result.result.assertions
    assert claim.proposal.unit == proposal_unit
    assert claim.source.expression == literal
    assert claim.canonical_value.unit == canonical_unit
    assert claim.source_support == "UNVERIFIED"
