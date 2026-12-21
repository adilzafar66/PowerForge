import json

import pytest
from evals.phase65r.direct_review import registry_guide
from evals.phase65r.inventory_refinement import (
    REPLACEMENTS,
    RefinedInventory,
    RefinedItem,
    RefinedSource,
    admit_refined,
    refined_instructions,
)
from evals.phase65r.inventory_refinement_score import summarize_pages
from evals.phase65r.inventory_trial import REGISTRY_HEADER, TERRA, Inventory, Item, instructions
from evals.phase65r.requests import sha

from powerforge_extraction.identities import canonical_json


def test_exact_prompt_changes_and_registry_bytes():
    before = instructions("historical" + REGISTRY_HEADER + canonical_json(registry_guide()))
    after = refined_instructions(before)
    assert sha(after.encode()) == "cd15ef2a7cbb9301c0775c499b2aad20795c4d337a308344aab4c17ca238d96f"
    for old, new in reversed(REPLACEMENTS):
        assert after.count(new) == 1
        after = after.replace(new, old)
    assert after == before
    with pytest.raises(ValueError, match="instruction"):
        refined_instructions(before.replace(REPLACEMENTS[0][0], "Changed baseline."))


def test_schema_removes_only_requested_fields():
    assert set(RefinedInventory.model_fields) == set(Inventory.model_fields)
    assert set(RefinedItem.model_fields) == set(Item.model_fields) - {
        "manufacturer",
        "model_or_code",
        "phase",
    }
    assert set(RefinedSource.model_fields) == {"page", "description"}


def test_page_bound_admission_keeps_siblings_and_quantity_groups():
    valid = {"page": 2, "description": "Item 12 lists three supplied 600 V fuses."}
    item = {
        "equipment_type": "FUSE",
        "kind": "group",
        "scope": "supplied",
        "tag": None,
        "position": "BOM item 12",
        "parent_assembly": None,
        "quantity": 3,
        "sources": [
            valid,
            {"page": 3, "description": "Outside document."},
            {"page": 1, "description": "See p. 1"},
            valid | {"role": "technical"},
        ],
        "uncertainties": ["Individual positions not established."],
    }
    raw = {
        "model": TERRA,
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps(
                            {"equipment": [item], "unresolved": ["Group remains unenumerated."]}
                        ),
                    }
                ],
            }
        ],
    }
    output = admit_refined(raw, 2)
    assert output["status"] == "partial"
    assert output["admitted"] == [item | {"ordinal": 1, "sources": [valid]}]
    assert len(output["diagnostics"]) == 3


def test_page_hits_do_not_grant_description_applicability_or_readiness():
    reference = {"identification": [1], "technical": [1, 2], "selection": [2]}
    row = {"sources": [{"page": 1}, {"page": 1}, {"page": 2}]}
    judgments = {
        "pages": {
            "1": {"outcome": "verified", "adequate_description": True},
            "2": {"outcome": "uncertain_applicability", "adequate_description": True},
        },
        "ready_pages": [],
        "reason": "Page 2 does not distinguish the selected variation.",
    }
    page = {"reference_patches": 100, "text_bytes": 100, "inline_bytes": 500}
    material = {"1": page, "2": page}
    result, bundle = summarize_pages(reference, row, judgments, material)
    assert (result["exact_pages"], result["verified"], result["ready"]) == (2, 1, False)
    assert bundle["input_token_sensitivity"] == [300, 500]
    with pytest.raises(ValueError, match="explicit applicability"):
        summarize_pages(reference, row, judgments | {"ready_pages": [2]}, material)
