import json

from investigation_a import build_body
from investigation_c import build as build_c
from investigation_e import build


def test_grouping_probe_uses_source_observations_without_gold_or_invented_attributes():
    c3 = build_c(build_body("A3", b"pinned"), "C3")
    items = [{"type": "LV_BREAKER", "tag": None, "type_locations": [], "tag_locations": []}]
    probe = build(c3, items)
    content = probe["input"][0]["content"]
    assert content[0] == c3["input"][0]["content"][0]
    assert json.loads(content[1]["text"]) == [{"occurrence_id": "o1", **items[0]}]
    assert probe | {key: c3[key] for key in ("instructions", "text", "input")} == c3


def test_group_reply_does_not_lose_or_invent_members():
    import pytest
    from replay_e import proposal_groups

    refs = {"o1": "1/panel", "o2": "1/left", "o3": "1/right", "o4": "1/other"}
    proposal = {"members": ["o2", "o3"], "source_basis": "shared schedule"}
    assert proposal_groups(json.dumps({"groups": [proposal]}).encode(), refs) == [
        ["1/left", "1/right"]
    ]
    for bad in (
        [proposal | {"members": ["o2", "unknown"]}],
        [proposal, proposal | {"members": ["o3", "o4"]}],
        [proposal | {"members": ["o2", "o2"]}],
    ):
        with pytest.raises(ValueError, match="group membership"):
            proposal_groups(json.dumps({"groups": bad}).encode(), refs)


def test_group_campaign_has_only_two_approved_page_slots():
    from investigation_a import HERE
    from live_b import trial_slots

    manifest = json.loads((HERE / "e-b-group-preflight.json").read_bytes())
    actual = dict(trial_slots(manifest))
    assert actual == {
        f"{page['pdf'].removesuffix('.pdf')}/1/GROUP": page["group_body_sha256"]
        for page in manifest["pages"]
    }
    assert len(actual) == manifest["max_calls"] == 2
