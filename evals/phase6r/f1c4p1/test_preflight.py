import os
from pathlib import Path

import pytest
from preflight import HERE, body, check_references, digest, freeze, read, schema


def test_frozen_matrix_budget_and_matched_sources():
    matrix = read(HERE / "preflight.json")
    assert matrix["golden_sha256"] == digest((HERE / "benchmark.json").read_bytes())
    assert matrix["counts_by_arm"] == {"A": 12, "B": 6, "C": 8, "D": 4}
    assert len(matrix["slots"]) == 30
    assert sum(s["reservation_microusd"] for s in matrix["slots"]) == 16_192_368
    assert sum(s["binding"] == "CONDITIONAL_SAMPLE" for s in matrix["slots"]) == 10
    for arm in "ABCD":
        assert {p for s in matrix["slots"] if s["arm"] == arm for p in s["pages"]} == (
            matrix["source_pins"].keys()
        )


def test_schema_and_request_image_order():
    cases = ("p1", "p2")
    request = body("combined", cases, {p: f"image-{p}" for p in cases})
    assert [i.get("image_url") for i in request["input"][0]["content"][1:]] == (
        [None, "image-p1", None, "image-p2"]
    )
    assert request["max_output_tokens"] == 32768
    assert schema("combined", cases)["required"] == ["equipment", "assertions"]
    assert schema("recognition", cases)["required"] == ["equipment"]
    assert schema("attributes", cases)["required"] == ["assertions"]


def test_references_are_bound_to_the_response_and_page_scope():
    equipment = {
        "ref": "draft",
        "type": "BUS",
        "tag": None,
        "type_locations": [{"page": "p1", "region": None, "whole_page_basis": "Sheet"}],
        "tag_locations": [],
    }
    attr = {"owner_mode": "UNCERTAIN", "owner_refs": ["draft"], "evidence": [], "inputs": []}
    assert check_references({"equipment": [equipment], "assertions": [attr]}, ("p1",)) == {
        "draft": "equipment-1"
    }
    with pytest.raises(ValueError, match="Duplicate"):
        check_references({"equipment": [equipment, equipment]}, ("p1",))
    with pytest.raises(ValueError, match="Invalid owner"):
        check_references({"assertions": [attr]}, ("p1",))
    with pytest.raises(ValueError, match="Foreign evidence"):
        check_references({"equipment": [equipment]}, ("p2",))
    foreign = {"page": "p2", "region": None, "whole_page_basis": "Wrong page"}
    with pytest.raises(ValueError, match="Foreign evidence"):
        check_references(
            {"assertions": [attr | {"inputs": [{"evidence": [foreign]}]}]}, ("p1",), (equipment,)
        )


def test_private_source_replay():
    base = os.environ.get("F1C_PRIVATE")
    sources = os.environ.get("F1C_SOURCES")
    if not base or not sources:
        pytest.skip("Private source directories required")
    private = Path(base)
    assert freeze(
        private,
        private.parent / ".f1b3-c-c-private",
        [Path(p) for p in sources.split(os.pathsep)],
    ) == read(HERE / "preflight.json")
