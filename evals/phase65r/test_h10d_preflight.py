import json
import tomllib

import pytest
from evals.phase65r.attribute_trial_preview import INSTRUCTIONS
from evals.phase65r.h10d_equivalence import (
    condition_key,
    exact_prefixed_model,
    manufacturer_key,
    series_review_candidate,
)
from evals.phase65r.h10d_preflight import FIELDS, GUIDANCE, OVERRIDES, PROMPT, variants
from evals.phase65r.requests import sha

from powerforge_engineering_model.registry import get_equipment_definition
from powerforge_extraction.identities import canonical_json


def test_approved_text_is_pinned_and_only_overrides_intended_fields():
    assert (
        sha(PROMPT.read_bytes())
        == "a98add47b809adddaecc0f2b10a5c0d450d8ee7b36b62c3686afb2dd28da7c0e"
    )
    assert (
        sha(OVERRIDES.read_bytes())
        == "b61c411a8e8bad4015ca324ed8c1595efb861b145b0b46712c3fe7c77db9ead2"
    )
    overrides = tomllib.loads(OVERRIDES.read_text())
    assert sum("replace_guidance" in s or "append_guidance" in s for s in overrides.values()) == 4
    assert sum(len(s.get("notes", {})) for s in overrides.values()) == 17
    prompt = PROMPT.read_text()
    for kind, spec in overrides.items():
        fields = [
            {"key": row.key, "notes": row.notes, "unit": row.canonical_unit, "type": row.value_type}
            for row in get_equipment_definition(kind).attributes
        ]
        sections = GUIDANCE + "original guidance" + FIELDS + canonical_json(fields)
        original = {"instructions": INSTRUCTIONS + sections, "input": ["frozen"], "text": {}}
        arms = variants(original, kind, prompt, overrides)
        assert arms["B"]["instructions"] == prompt + sections
        assert all(
            body | {"instructions": original["instructions"]} == original for body in arms.values()
        )
        guidance, _, registry = (
            arms["C"]["instructions"].removeprefix(prompt + GUIDANCE).partition(FIELDS)
        )
        wanted = spec.get("replace_guidance", "original guidance")
        if "append_guidance" in spec:
            wanted += "\n" + spec["append_guidance"]
        assert guidance == wanted
        assert json.loads(registry) == [
            row | {"notes": spec.get("notes", {}).get(row["key"], row["notes"])} for row in fields
        ]


def test_no_redundant_registry_arm_and_unknown_keys_are_rejected():
    body = {"instructions": INSTRUCTIONS + GUIDANCE + "original" + FIELDS + "[]"}
    assert list(variants(body, "UPS", "refined", {})) == ["B"]
    with pytest.raises(ValueError, match="unknown registry attribute"):
        variants(body, "UPS", "refined", {"UPS": {"notes": {"invalid": "text"}}})


def test_supplemental_equivalence_preserves_codes_and_qualifiers():
    assert manufacturer_key("Example, INC.") == manufacturer_key("example inc")
    assert exact_prefixed_model("ABB XT5N-A", "XT5N-A", "ABB")
    assert not exact_prefixed_model("ABB XT5N-B", "XT5N-A", "ABB")
    assert not exact_prefixed_model("ABB XT5N-LSIG", "XT5N", "ABB")
    assert not exact_prefixed_model("ABB XT5N-A", "XT5N-A", "Schneider")
    assert condition_key("600 V standby, 50 kVA") == condition_key("0.6 kV standby, 0.05 MVA")
    assert condition_key("600 V standby") != condition_key("600 V base")
    assert condition_key("10 MV") != condition_key("10 mV")
    assert series_review_candidate("XT5N -A", "XT5N")
