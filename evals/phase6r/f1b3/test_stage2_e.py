import json

import pytest
from investigation_a import build_body
from investigation_e import build
from stage2_e import assert_covered_members, paired_requests


def test_matched_requests_differ_only_by_proposal():
    frozen = build(
        build_body("A3", b"same image"),
        [{"type": "LV_BREAKER", "tag": None, "type_locations": [], "tag_locations": []}] * 2,
    )
    e1, e3 = paired_requests(frozen, [["o1", "o2"]]).values()
    first = json.loads(e1["input"][0]["content"][0]["text"])
    second = json.loads(e3["input"][0]["content"][0]["text"])
    assert first.pop("preliminary_groups") == []
    assert second.pop("preliminary_groups") == [["o1", "o2"]]
    assert first == second
    assert e1["input"][0]["content"][1:] == e3["input"][0]["content"][1:]
    assert e1 | {"input": e3["input"]} == e3
    assert len(first["equipment"]) == 2
    assert len({item["occurrence_id"] for item in first["equipment"]}) == 2
    assert "trip_rating" in {item["key"] for item in first["attribute_catalog"]}


def test_group_scope_never_overrides_member_identity_or_creates_members():
    members = {"a": ("LV_BREAKER", None), "b": ("LV_BREAKER", None), "c": ("LV_BREAKER", "T")}
    assert assert_covered_members("a", ["b"], members, [["a", "b"]]) == ("a", "b")
    assert assert_covered_members("a", [], members, [["a", "b"]]) == ("a",)
    for additional, groups in (
        (["b"], []),
        (["c"], [["a", "c"]]),
        (["missing"], [["a", "missing"]]),
    ):
        with pytest.raises(ValueError):
            assert_covered_members("a", additional, members, groups)


def test_replay_preserves_differing_members_and_rejects_invalid_sharing():
    from replay_stage2_e import score_assertions

    class Localizer:
        def locate(self, citations, _role):
            return [
                {"localization": "RESOLVED", "role": c.role, "quote": c.quote} for c in citations
            ]

    members = [
        {"occurrence_id": "o1", "type": "LV_BREAKER", "tag": None},
        {"occurrence_id": "o2", "type": "LV_BREAKER", "tag": None},
    ]
    request = {"equipment": members, "preliminary_groups": [["o1", "o2"]]}

    def claim(ref, value, shared):
        return {
            "assertion": {
                "origin": "EXTRACTED",
                "equipment_ref": ref,
                "association": "ASSERTED",
                "attribute_key": "model",
                "raw_label": None,
                "raw_value": value,
                "raw_unit": None,
                "qualifiers": [],
                "value_form": "SINGLE",
                "proposed_value": value,
                "proposed_unit": None,
                "alternate_representations": [],
                "evidence": [{"kind": "QUOTE", "role": "VALUE", "quote": value}],
            },
            "other_member_refs": shared,
        }

    payload = {
        "attributes": [claim("o1", "A", []), claim("o2", "B", []), claim("o1", "A", ["outside"])],
        "raw_unmapped": [],
        "unresolved": [],
    }
    scored = score_assertions(json.dumps(payload), request, Localizer())["attributes"]
    assert [row["mapping_status"] for row in scored] == ["MAPPED", "MAPPED", "ADMISSION_FAILED"]
    assert [row["normalized"]["value_text"] for row in scored[:2]] == ["A", "B"]
