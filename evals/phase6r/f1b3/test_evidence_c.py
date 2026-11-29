import json

import pytest
from evidence_c import coordinates, evaluate_evidence, exposed_readings
from investigation_a import digest

HEADER = "Positioned readings. Coordinates are normalized page x, y, width, height."
REGION = {"kind": "REGION", "region": {"x": "0.1", "y": "0.2", "width": "0.3", "height": "0.4"}}
READING = {"kind": "READING", "reading_ref": "q1"}
PAGE = {"kind": "PAGE", "basis": "Information is distributed across the sheet."}


@pytest.mark.parametrize(
    ("key", "bad"), [("x", 0.1), ("width", "0"), ("height", "1"), ("y", "NaN")]
)
def test_normalized_wire_boxes(key, bad):
    assert coordinates(REGION["region"]) is not None
    assert coordinates(REGION["region"] | {key: bad}) is None


def test_frozen_reading_ids_and_geometry():
    text = HEADER + '\nq1 [0.1,0.2,0.3,0.4] "bus"\nq2 [unpositioned] "tag"'
    assert exposed_readings(text, digest(text.encode())) == {"q1": True, "q2": False}
    with pytest.raises(ValueError, match="frozen projection"):
        exposed_readings(text, "different")


def score(types, tags, type_verdicts, tag_verdicts, *, arm="C3", readings=None):
    raw = json.dumps(
        {
            "equipment": [
                {
                    "type": "BUS",
                    "tag": "P1",
                    "type_locations": types,
                    "tag_locations": tags,
                }
            ]
        }
    ).encode()
    sha = digest(raw)
    review = {
        "output_sha256": sha,
        "observations": [
            {
                "anchor": "panel",
                "semantic_classification": "CORRECT",
                "type_locations": type_verdicts,
                "tag_locations": tag_verdicts,
            }
        ],
    }
    return evaluate_evidence(
        raw,
        review,
        {"panel": ("BUS", "P1"), "breaker": ("LV_BREAKER", None)},
        {},
        {"BUS", "LV_BREAKER"},
        readings or {},
        sha,
        arm=arm,
    )


def test_evidence_quality_does_not_change_semantic_recall():
    actual = score([READING, REGION, PAGE], [], ["OCCURRENCE", "WRONG_OCCURRENCE", "CONTEXT"], [])
    assert actual["quality"]["supplied_detected"] == 1
    assert actual["registry_type_correct_supplied"] == 1
    evidence = actual["evidence"]
    assert evidence["type_locations"] == {
        "expected_occurrences": 1,
        "invalid_reference": 1,
        "wrong_occurrence": 1,
        "justified_page": 1,
        "supported_occurrences": 1,
        "occurrence_specific": 0,
        "missed_occurrences": 1,
    }
    assert evidence["tag_locations"]["missing"] == 1


def test_only_positioned_exposed_c4_readings_can_localize():
    actual = score(
        [READING], [REGION], ["OCCURRENCE"], ["UNSUPPORTED"], arm="C4", readings={"q1": True}
    )
    assert actual["evidence"]["type_locations"]["occurrence_specific"] == 1
    assert actual["evidence"]["tag_locations"]["supported_occurrences"] == 0
    with pytest.raises(ValueError, match="Unpositioned"):
        score([READING], [], ["OCCURRENCE"], [], arm="C4", readings={"q1": False})
    with pytest.raises(ValueError, match="Whole-page"):
        score([PAGE], [], ["OCCURRENCE"], [])
