import base64

import pytest
from inventory import admit_inventory, page_parent, page_request, recognition_body
from preflight import digest
from replay_admission import alternative

IMAGE = b"fixture-image"
URL = "data:image/png;base64," + base64.b64encode(IMAGE).decode()
MANIFEST = {page: digest(IMAGE) for page in ("p1", "p2")}


def occurrence(pages, tag=None, locators=()):
    return {
        "type": "LV_BREAKER",
        "tag": tag,
        "relevant_pages": pages,
        "type_locations": list(locators),
        "tag_locations": [],
    }


def test_complete_ordered_request_and_minimal_wire_schema():
    request = recognition_body(MANIFEST, dict.fromkeys(MANIFEST, URL), global_scope=True)
    content = request["input"][0]["content"]
    assert [item["text"] for item in content[1::2]] == ["p1", "p2"]
    assert [item["detail"] for item in content[2::2]] == ["high", "high"]
    fields = request["text"]["format"]["schema"]["properties"]["equipment"]["items"]["required"]
    assert fields == ["type", "tag", "type_locations", "tag_locations", "relevant_pages"]
    with pytest.raises(ValueError, match="scope"):
        recognition_body(MANIFEST, {}, global_scope=False)


def test_distinct_untagged_occurrences_and_complementary_page_handoff():
    locators = [
        {"page": "p1", "region": None, "whole_page_basis": "Schedule"},
        {"page": "p2", "region": None, "whole_page_basis": "Sheet title"},
    ]
    inv = admit_inventory(
        {
            "equipment": [
                occurrence(["p2", "p1"], locators=locators),
                occurrence(["p1"], locators=locators),
            ]
        },
        MANIFEST,
    )
    assert [row["ref"] for row in page_parent(inv, "p1")] == ["equipment-1", "equipment-2"]
    receipt, request = page_request(inv, "p2", URL)
    assert [row["ref"] for row in page_parent(inv, "p2")] == ["equipment-1"]
    assert inv["equipment"][1]["type_locations"] == locators[:1]
    assert inv["diagnostics"] == [
        {
            "path": ["equipment", 2, "type_locations", 2],
            "reason": "Page not associated",
        }
    ]
    with pytest.raises(ValueError, match="pinned page"):
        page_request(inv, "p2", "data:image/png;base64,eA==")
    assert receipt["inventory_hash"] == page_request(inv, "p1", URL)[0]["inventory_hash"]
    assert receipt["projection_hash"] != page_request(inv, "p1", URL)[0]["projection_hash"]
    claim = {
        "attribute": "rating_plug",
        "origin": "EXTRACTED",
        "owner_mode": "INDIVIDUAL",
        "owner_refs": ["equipment-2"],
        "proposal": {"value": 4000, "unit": "A"},
        "source": {"kind": "LITERAL", "expression": "4000 A"},
        "condition": None,
        "disposition": "SPECIFIED",
        "evidence": [],
        "rationale": None,
        "inputs": [],
    }
    result, _, integers = alternative(
        {"assertions": [claim, claim | {"owner_refs": ["equipment-1"]}]},
        request["text"]["format"]["schema"],
        ["p2"],
        page_parent(inv, "p2"),
    )
    assert result["quarantined_indices"] == [0]
    assert integers == [2]
    assert result["assertions"][0]["normalized"] == "4000"


def test_association_without_any_valid_evidence_and_empty_page():
    inv = admit_inventory(
        {"equipment": [occurrence(["p1"], locators=[{"page": "foreign"}])]},
        MANIFEST,
    )
    assert page_parent(inv, "p1")[0]["type_locations"] == []
    assert len(inv["diagnostics"]) == 2
    assert page_request(inv, "p2", URL)[1] is None
    with pytest.raises(ValueError, match="Foreign"):
        page_parent(inv, "foreign")


@pytest.mark.parametrize("pages", [[], ["foreign"], ["p1", "p1"]])
def test_invalid_scope_is_fatal(pages):
    with pytest.raises(ValueError, match="association"):
        admit_inventory({"equipment": [occurrence(pages)]}, MANIFEST)


def test_null_tag_location_is_diagnosed_and_never_projected():
    row = occurrence(["p1"])
    row["tag_locations"] = [{"page": "p1", "region": None, "whole_page_basis": "Schedule"}]
    inventory = admit_inventory({"equipment": [row]}, MANIFEST)
    assert {"path": ["equipment", 1, "tag_locations", 1], "reason": "Null tag"} in (
        inventory["diagnostics"]
    )
    assert page_parent(inventory, "p1")[0]["tag_locations"] == []
