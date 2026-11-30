from copy import deepcopy

import pytest
from preflight import schema
from replay_admission import alternative

PAGE = "page-1"


def locate(page=PAGE, x="0.25"):
    return {
        "page": page,
        "region": {"x": x, "y": "0.25", "width": "0.5", "height": "0.5"},
        "whole_page_basis": None,
    }


def equipment(ref="device"):
    return {
        "ref": ref,
        "type": "LV_BREAKER",
        "tag": None,
        "type_locations": [locate()],
        "tag_locations": [],
    }


def rating(value=4000, unit="A", owner="device"):
    return {
        "attribute": "rating_plug",
        "origin": "EXTRACTED",
        "owner_mode": "INDIVIDUAL",
        "owner_refs": [owner],
        "proposal": {"value": value, "unit": unit},
        "source": {"kind": "LITERAL", "expression": "4000 A"},
        "condition": None,
        "disposition": "SPECIFIED",
        "evidence": [locate()],
        "rationale": None,
        "inputs": [],
    }


def replay(reply):
    return alternative(reply, schema("combined", (PAGE,)), (PAGE,), [])


def test_invalid_evidence_never_contributes_and_integer_is_preserved():
    subject = equipment()
    subject["type_locations"] = [locate(x="0.75"), locate("foreign")]
    claim = rating()
    claim["evidence"] = [locate(), locate(x="0.75"), None]
    reply = {"equipment": [subject], "assertions": [claim]}
    original = deepcopy(reply)
    result, errors, ints = replay(reply)
    assert reply == original
    assert result["equipment"][0]["type_locations"] == []
    accepted = result["assertions"][0]
    assert accepted["evidence"] == [locate()]
    assert accepted["normalized"] == "4000"
    assert type(accepted["proposal"]["value"]) is int
    assert not accepted["source_verified"]
    assert ints == [1]
    assert [e["path"] for e in errors] == [
        ["equipment", 1, "type_locations", 1],
        ["equipment", 1, "type_locations", 2],
        ["assertions", 1, "evidence", 2],
        ["assertions", 1, "evidence", 3],
    ]


@pytest.mark.parametrize(
    "claim",
    [rating(True), rating(1.5), rating(4000, "V"), rating(4000, owner="foreign")],
)
def test_integer_replay_preserves_type_dimension_and_ownership_guards(claim):
    result, _, ints = replay({"equipment": [equipment()], "assertions": [claim, rating()]})
    assert result["quarantined_indices"] == [0]
    assert ints == [2]


def test_duplicate_identities_remain_fatal():
    with pytest.raises(ValueError, match="Duplicate"):
        replay({"equipment": [equipment(), equipment()], "assertions": [rating()]})


def test_exact_conversion_and_large_integer_remain_subject_to_registry_validation():
    result, _, ints = replay(
        {
            "equipment": [equipment()],
            "assertions": [rating(4, "kA"), rating(10**128)],
        }
    )
    assert result["assertions"][0]["normalized"] == "4000"
    assert result["assertions"][0]["proposal"] == {"value": 4, "unit": "kA"}
    assert result["quarantined_indices"] == [1]
    assert ints == [1]


def test_frozen_archive_replay():
    import os
    from pathlib import Path

    from preflight import HERE, read
    from replay_admission import replay as replay_archive

    private = os.environ.get("F1C_PRIVATE")
    sources = os.environ.get("F1C_SOURCES")
    if not private or not sources:
        pytest.skip("Private source directories required")
    private = Path(private)
    directory = private / "f1c4-p2"
    if not directory.is_dir():
        pytest.skip("Private completed campaign archive required")
    assert replay_archive(
        [
            str(directory),
            str(private),
            str(private.parent / ".f1b3-c-c-private"),
            *sources.split(os.pathsep),
        ]
    ) == read(HERE / "p2-r-results.json")
