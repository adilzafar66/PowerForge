import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from powerforge_extraction.extraction_profile import image_recognition_manifest, structured_schema
from powerforge_extraction.identities import content_hash, identity_hash
from powerforge_extraction.recognition import (
    INPUT_VERSION,
    ImageRecognitionProviderResponse,
    ImageRecognitionResult,
    RecognitionOccurrence,
    UnresolvedEvidence,
    instructions,
)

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
    one, two = parse(OBSERVATION, OBSERVATION).equipment
    fragment = UnresolvedEvidence(kind="UNRESOLVED", role="TAG", reason_code="MISSING_TAG_LOCATION")
    first = RecognitionOccurrence.from_identity(0, one, [fragment])
    second = RecognitionOccurrence.from_identity(1, two, [])
    result = ImageRecognitionResult(page_context_hash="0" * 64, equipment=(first, second))
    assert [item.local_ref for item in result.equipment] == ["equipment-1", "equipment-2"]
    assert first.tag == second.tag
    with pytest.raises(ValidationError, match="provider order"):
        ImageRecognitionResult(page_context_hash="0" * 64, equipment=(second, first))


def test_completed_empty_is_valid_and_equipment_is_bounded():
    assert parse().equipment == ()
    with pytest.raises(ValidationError) as error:
        parse(*([OBSERVATION] * 129))
    assert error.value.errors()[0]["type"] == "too_long"
