import json
from decimal import localcontext
from pathlib import Path

import pytest
from pydantic import ValidationError

from powerforge_extraction.extraction_profile import image_recognition_manifest, structured_schema
from powerforge_extraction.identities import content_hash, identity_hash
from powerforge_extraction.publication import build_publication
from powerforge_extraction.recognition import (
    INPUT_VERSION,
    ImageRecognitionProviderResponse,
    ImageRecognitionResult,
    instructions,
)
from powerforge_extraction.recognition_admission import admit_recognition
from powerforge_extraction.stage_contracts import MAX_RESPONSE_BYTES, ImageRecognitionRequest

DOCS = Path(__file__).resolve().parents[1] / "docs" / "specs"
OBSERVATION = {
    "type": "LV_BREAKER",
    "tag": "CB-01a",
    "type_locations": [],
    "tag_locations": [],
}


def parse(*rows):
    return ImageRecognitionProviderResponse.model_validate_json(json.dumps({"equipment": rows}))


def test_canonical_resources_match_the_approved_contract():
    prompt = (DOCS / "phase-6r-equipment-recognition-prompt.txt").read_text().rstrip("\n")
    assert instructions() == prompt
    approved = json.loads((DOCS / "phase-6r-equipment-recognition-schema.json").read_text())
    assert approved["name"] == "equipment_recognition"
    schema = structured_schema(ImageRecognitionProviderResponse.model_json_schema())
    assert schema == approved["schema"]
    manifest = image_recognition_manifest()
    assert manifest["prompt_hash"] == content_hash(prompt)
    assert manifest["transport_schema_hash"] == identity_hash(schema)
    assert manifest["input_version"] == INPUT_VERSION
    assert manifest["request_digest_version"] == "responses-body-v1"
    assert manifest["occurrence_identity_policy"] == "response-ordinal-v1"
    assert manifest["admission_policy"] == "recognition-admission-v3"
    assert manifest["publication_policy"] == "recognition-publication-v3"


@pytest.mark.parametrize(
    "change",
    [
        {"type": None},
        {"type": "UNKNOWN"},
        {"tag": " CB-01a"},
        {"tag": "CB\x00"},
        {"type_locations": None},
        {"local_ref": "equipment-1"},
    ],
)
def test_equipment_identity_violations_fail_even_next_to_valid_ones(change):
    with pytest.raises(ValidationError):
        parse(OBSERVATION, OBSERVATION | change)


def test_locator_items_do_not_fail_identity_admission():
    questionable = [
        None,
        {"kind": "READING", "reading_ref": "r1"},
        {"kind": "REGION", "region": {"x": 0.25}},
    ]
    result = parse(OBSERVATION | {"type_locations": questionable})
    assert result.equipment[0].type_locations == tuple(questionable)
    assert result.equipment[0].tag == "CB-01a"


def test_recognition_locator_capacity_is_distinct_from_invalid_identity():
    with pytest.raises(ValidationError) as error:
        parse(OBSERVATION | {"type_locations": [None] * 12, "tag_locations": [None]})
    assert error.value.errors()[0]["type"] == "recognition_locator_capacity"


def test_server_refs_keep_same_tag_occurrences_distinct_and_ordered():
    result = admit(OBSERVATION, OBSERVATION).result
    first, second = result.equipment
    assert [item.local_ref for item in result.equipment] == ["equipment-1", "equipment-2"]
    assert first.tag == second.tag
    with pytest.raises(ValidationError, match="provider order"):
        ImageRecognitionResult(page_context_hash="0" * 64, equipment=(second, first))


def test_completed_empty_is_valid_and_equipment_is_bounded():
    assert parse().equipment == ()
    with pytest.raises(ValidationError) as error:
        parse(*([OBSERVATION] * 129))
    assert error.value.errors()[0]["type"] == "too_long"


WIRE = ImageRecognitionRequest.model_construct(page_context_hash="a" * 64)
BOX = {
    "kind": "REGION",
    "region": {"x": "0.25", "y": "0.10", "width": "0.5", "height": "0.15"},
}
PAGE = {"kind": "PAGE", "basis": "The printed legend identifies ratings across the page."}


def admit(*rows):
    return admit_recognition(WIRE, json.dumps({"equipment": rows}).encode())


@pytest.mark.parametrize(
    "raw,category,error_type",
    [
        (b'{"equipment":[],"equipment":[]}', "JSON", "invalid_json_structure"),
        (
            b'{"equipment":[{"type":"LV_BREAKER","tag":null,"tag_locations":[],'
            b'"type_locations":[{"kind":"PAGE","basis":"test","basis":"duplicate"}]}]}',
            "JSON",
            "invalid_json_structure",
        ),
        (b'{"equipment":[', "JSON", "invalid_json_structure"),
        (b'{"equipment":[NaN]}', "JSON", "invalid_json_structure"),
        (b'{"equipment":[],"page_context_hash":"fake"}', "SCHEMA", "extra_forbidden"),
        (b'{"equipment":{}}', "SCHEMA", "tuple_type"),
        (b" " * (MAX_RESPONSE_BYTES + 1), "CAPACITY", "response_byte_limit"),
        (
            b'{"equipment":' + b"[" * 26 + b"0" + b"]" * 26 + b"}",
            "CAPACITY",
            "response_nesting_limit",
        ),
    ],
)
def test_fatal_envelope_with_safe_diagnostics(raw, category, error_type):
    admission = admit_recognition(WIRE, raw)
    assert admission.result is None
    (issue,) = admission.fatal
    assert (issue.category, issue.error_type) == (category, error_type)


@pytest.mark.parametrize(
    "patch",
    [
        {"type": "UNSUPPORTED-SOURCE-PRIVATE"},
        {"type": 1},
        {"tag": True},
        {"tag": " PRIVATE TAG "},
        {"tag": "private\x00tag"},
        {"tag": "\ud800"},
        {"type_locations": {}},
        {"tag_locations": "source string"},
        {"private_field": "private value"},
        {"local_ref": "equipment-1"},
    ],
)
def test_one_bad_identity_fails_page_and_redacts_provider_values(patch):
    admission = admit(OBSERVATION, OBSERVATION | patch)
    assert admission.result is None and admission.diagnostics == ()
    assert 0 < len(admission.fatal) <= 8
    assert all("private" not in issue.model_dump_json().lower() for issue in admission.fatal)


@pytest.mark.parametrize(
    "rows, error_type",
    [
        ([OBSERVATION] * 129, "recognition_occurrence_capacity"),
        (
            [OBSERVATION | {"type_locations": [BOX] * 12, "tag_locations": [BOX]}],
            "recognition_locator_capacity",
        ),
    ],
)
def test_capacity_failure_is_distinct_from_bad_identity(rows, error_type):
    admission = admit(*rows)
    (issue,) = admission.fatal
    assert (issue.category, issue.error_type) == ("CAPACITY", error_type)
    assert admission.result is None


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"kind": "READING", "reading_ref": "private"},
        BOX | {"role": "EQUIPMENT"},
        PAGE | {"basis": "   "},
        PAGE | {"basis": "a" * 513},
        PAGE | {"basis": "private\x00"},
        PAGE | {"basis": "\ud800"},
        *(
            BOX | {"region": BOX["region"] | {"x": x}}
            for x in (
                0.1,
                0,
                "0.00000000000000001",
                "1.1",
                "0.75",
                "0.25\n",
                "1e-1",
                " 0.1",
                "0" * 1000,
            )
        ),
        BOX | {"region": BOX["region"] | {"width": "0"}},
    ],
)
def test_recover_individual_locator_and_keep_valid_neighbors(bad):
    admission = admit(OBSERVATION | {"type_locations": [BOX, bad, PAGE]})
    assert not admission.fatal
    assert (admission.missing_locations, admission.invalid_locations) == (1, 1)
    assert admission.diagnostics[0] == {
        "ref": "equipment-1",
        "role": "EQUIPMENT",
        "locator": 1,
        "code": "INVALID_RECOGNITION_LOCATOR",
    }
    (occurrence,) = admission.result.equipment
    assert occurrence.tag == OBSERVATION["tag"]
    assert [fragment.kind for fragment in occurrence.evidence] == [
        "REGION",
        "UNRESOLVED",
        "PAGE",
        "UNRESOLVED",
    ]
    (observation,) = build_publication(WIRE, admission.result)
    assert observation.evidence[0]["region"] == BOX["region"]
    assert observation.evidence[1] == {
        "role": "EQUIPMENT",
        "localization": "UNRESOLVED",
        "reason_code": "INVALID_RECOGNITION_LOCATOR",
    }
    assert observation.evidence[2] == {
        "role": "EQUIPMENT",
        "localization": "PAGE_REPORTED",
        "page_basis": PAGE["basis"],
    }
    assert "source_description" not in observation.fields


def test_exact_coordinate_bounds_and_maximum_placeholders_survive_roundtrip():
    boundary = BOX | {
        "region": BOX["region"] | {"x": "0.9999999999999999", "width": "0.0000000000000001"}
    }
    with localcontext() as context:
        context.prec = 3
        result = admit(OBSERVATION | {"type_locations": [boundary] * 12}).result
    assert len(result.equipment[0].evidence) == 13
    assert result.equipment[0].evidence[-1].reason_code == "MISSING_TAG_LOCATION"
    assert ImageRecognitionResult.model_validate_json(result.model_dump_json()) == result
    assert result.equipment[0].evidence[0].region.width == "0.0000000000000001"


def test_null_tag_rejects_locator_without_creating_tag_evidence():
    admission = admit(OBSERVATION | {"tag": None, "tag_locations": [BOX]})
    (occurrence,) = admission.result.equipment
    assert occurrence.tag is None
    assert [fragment.role for fragment in occurrence.evidence] == ["EQUIPMENT"]
    assert [item["code"] for item in admission.diagnostics] == [
        "MISSING_TYPE_LOCATION",
        "INELIGIBLE_TAG_LOCATION",
    ]


def test_exact_repeat_is_diagnostic_only_with_valid_nonempty_locators():
    row = OBSERVATION | {"type_locations": [BOX]}
    invalid = OBSERVATION | {"type_locations": [{}]}
    admission = admit(row, row, OBSERVATION, OBSERVATION, invalid, invalid)
    assert len(admission.result.equipment) == 6
    assert [d for d in admission.diagnostics if d["code"] == "EXACT_REPEATED_ROW"] == [
        {"ref": "equipment-2", "related_ref": "equipment-1", "code": "EXACT_REPEATED_ROW"},
    ]


def test_successful_empty_and_diagnostic_truncation():
    empty = admit()
    assert empty.result.equipment == () and empty.fatal == ()
    full = admit(*[OBSERVATION] * 128)
    assert full.missing_locations == 256 and full.omitted_diagnostics == 129
    assert len(full.diagnostics) == 128
    assert full.diagnostics[-1] == {"code": "DIAGNOSTIC_LIMIT", "omitted": 129}


@pytest.mark.parametrize("change", ["tag", "role", "order", "basis", "region", "placeholder"])
def test_reconstructed_result_cannot_bypass_evidence_invariants(change):
    accepted = admit(OBSERVATION | {"type_locations": [BOX, PAGE]}).result
    payload = json.loads(accepted.model_dump_json())
    occurrence = payload["equipment"][0]
    regions, page, missing_tag = occurrence["evidence"]
    if change == "tag":
        occurrence["tag"] = " PADDED "
    elif change == "role":
        occurrence["tag"] = None
    elif change == "order":
        occurrence["evidence"] = [missing_tag, regions, page]
    elif change == "basis":
        page["basis"] = "   "
    elif change == "region":
        regions["region"]["height"] = "0.12345678901234567"
    else:
        missing_tag["reason_code"] = "MISSING_TYPE_LOCATION"
    with pytest.raises(ValidationError):
        ImageRecognitionResult.model_validate_json(json.dumps(payload))
    unchecked = accepted.model_copy(
        update={"equipment": (accepted.equipment[0].model_copy(update={"evidence": ()}),)}
    )
    with pytest.raises(ValidationError):
        build_publication(WIRE, unchecked)
    with pytest.raises(ValueError, match="pinned page"):
        build_publication(WIRE.model_copy(update={"page_context_hash": "9" * 64}), accepted)


def test_retained_recoverable_response_reports_admission_counts():
    from types import SimpleNamespace
    from uuid import uuid4

    from powerforge_ai.extraction import ExecutionUsage, RecognitionOutput
    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_extraction.execution import _admit_recognition_output
    from powerforge_extraction.performance import AttemptPerformance, active_performance

    unit_id = uuid4()
    request = SimpleNamespace(work_unit_id=unit_id, stage=WIRE.stage, max_output_tokens=1000)
    claim = SimpleNamespace(
        unit_id=unit_id, profile=SimpleNamespace(response_audit_retention_days=30)
    )
    raw = json.dumps({"equipment": [OBSERVATION | {"type_locations": [BOX, None]}]}).encode()
    store = InMemoryObjectStorage()
    usage = ExecutionUsage(output_tokens=200)
    perf = AttemptPerformance()
    token = active_performance.set(perf)
    try:
        admission, audit = _admit_recognition_output(
            WIRE, request, RecognitionOutput(raw, usage, request), usage, store, claim
        )
    finally:
        active_performance.reset(token)
    assert admission.result is not None and admission.fatal == ()
    assert audit[-1] == () and store.objects[audit[1].key].data == raw
    assert perf.recognition_occurrences == 1
    assert perf.recognition_missing_locations == 1
    assert perf.recognition_invalid_locations == 1
    assert perf.recognition_diagnostics_omitted == 0


def test_assembly_relationships_preserve_multiplicity_and_nested_forward_references():
    child = OBSERVATION | {"tag": None, "parent_row": 3, "parent_locations": [BOX, None]}
    panel = OBSERVATION | {"type": "BUS", "tag": None, "parent_row": 4, "parent_locations": [PAGE]}
    switchboard = OBSERVATION | {"type": "BUS", "tag": "SWBD"}
    remote = OBSERVATION | {"parent_tag": "SWBD", "parent_locations": [BOX]}
    admission = admit(child, child, panel, switchboard, remote)
    assert admission.result is not None
    assert [(row.parent_ref, row.parent_tag) for row in admission.result.equipment] == [
        ("equipment-3", None),
        ("equipment-3", None),
        ("equipment-4", None),
        (None, None),
        (None, "SWBD"),
    ]
    assert [(item.role, item.kind) for item in admission.result.equipment[0].evidence] == [
        ("EQUIPMENT", "UNRESOLVED"),
        ("PARENT", "REGION"),
        ("PARENT", "UNRESOLVED"),
    ]
    assert admission.invalid_locations == 2


@pytest.mark.parametrize(
    "proposal, code",
    [
        ({"parent_row": 1}, "SELF_PARENT"),
        ({"parent_row": 0}, "INVALID_PARENT_ROW"),
        ({"parent_row": 3}, "INVALID_PARENT_ROW"),
        ({"parent_row": True}, "INVALID_PARENT_ROW"),
        ({"parent_row": "2"}, "INVALID_PARENT_ROW"),
        ({"parent_row": 2.0}, "INVALID_PARENT_ROW"),
        ({"parent_row": 2, "parent_tag": "TX"}, "CONFLICTING_PARENT_FIELDS"),
        ({"parent_tag": ["TX"]}, "INVALID_PARENT_TAG"),
        ({"parent_tag": " TX"}, "INVALID_PARENT_TAG"),
        ({"parent_tag": "\ud800"}, "INVALID_PARENT_TAG"),
        ({}, "INELIGIBLE_PARENT_LOCATION"),
    ],
)
def test_invalid_parent_proposal_is_recoverable(proposal, code):
    admission = admit(OBSERVATION | {"parent_locations": [BOX]} | proposal, OBSERVATION)
    assert admission.result and len(admission.result.equipment) == 2
    child = admission.result.equipment[0]
    assert child.parent_ref is None and child.parent_tag is None
    assert all(item.role != "PARENT" for item in child.evidence)
    assert code in {item["code"] for item in admission.diagnostics}
    assert admission.rejected_relationships == int(bool(proposal))


def test_only_edges_in_the_cycle_are_removed():
    rows = [OBSERVATION | {"parent_row": target, "parent_locations": []} for target in (2, 1, 1)]
    admission = admit(*rows)
    assert [row.parent_ref for row in admission.result.equipment] == [None, None, "equipment-1"]
    assert [d["ref"] for d in admission.diagnostics if d["code"] == "CYCLIC_PARENT"] == [
        "equipment-1",
        "equipment-2",
    ]
    pinned = admission.result.model_dump()
    pinned["equipment"][0]["parent_ref"] = "equipment-3"
    with pytest.raises(ValidationError, match="same result"):
        ImageRecognitionResult.model_validate(pinned)
    pinned["equipment"][0]["parent_ref"] = "equipment-128"
    with pytest.raises(ValidationError, match="same result"):
        ImageRecognitionResult.model_validate(pinned)


def test_parent_locators_leave_room_for_both_missing_identity_roles():
    accepted = admit(OBSERVATION | {"parent_tag": "Panel", "parent_locations": [BOX] * 11})
    assert accepted.result.equipment[0].parent_tag == "Panel"
    assert len(accepted.result.equipment[0].evidence) == 13
    over_budget = admit(OBSERVATION | {"parent_tag": "Panel", "parent_locations": [BOX] * 12})
    assert over_budget.result.equipment[0].parent_tag == "Panel"
    assert len(over_budget.result.equipment[0].evidence) == 2
    assert over_budget.rejected_relationships == 0
    assert over_budget.ineligible_locations == 12


@pytest.mark.parametrize(
    "locations, diagnostic",
    [
        ([], None),
        ([None], "INVALID_RECOGNITION_LOCATOR"),
        ({}, "INVALID_PARENT_LOCATIONS"),
        ([BOX] * 13, "PARENT_LOCATOR_CAPACITY"),
    ],
)
def test_local_parent_survives_unavailable_association_evidence(locations, diagnostic):
    admission = admit(OBSERVATION | {"parent_row": 2, "parent_locations": locations}, OBSERVATION)
    child = admission.result.equipment[0]
    assert child.parent_ref == "equipment-2"
    assert not any(item.role == "PARENT" for item in child.evidence)
    assert admission.rejected_relationships == 0
    assert [item["code"] for item in admission.diagnostics if item.get("role") == "PARENT"] == (
        [diagnostic] if diagnostic else []
    )
