"""Counterfactual labeled-quantity normalization through existing admission rules."""

import re
from decimal import Decimal

from powerforge_engineering_model.enums import EquipmentType
from powerforge_engineering_model.registry import get_attribute_definition
from powerforge_extraction.attribute_admission import AssertionRejected, _admit_claim

from .hybrid_localization import atoms

# An explicit phase count in a heading is distinguishable from a scalar.
# Leave all other numerical prefixes, ranges and compound pairs under the
# existing production ambiguity rules.
HEADING = re.compile(
    r"^\s*(?:(?:[123]\s*(?:[øφϕɸ∅׎]|-?\s*phases?))\s+)?"
    r"[^\W\d_]+(?:\s+[^\W\d_]+)*\s*\(([^()]+)\)\s*$",
    re.IGNORECASE,
)
QUANTITY = re.compile(r"^([+-]?\d+(?:\.\d+)?)(?:\s*(%))?\s+(.+)$")


def normalize_labeled_quantity(raw, original, equipment, witness):
    """Return a separate proposed canonical value or abstain.

    The witness must be the complete independently located literal. Neither
    provider output nor original admission is modified.
    """
    if (
        original.get("normalization") != "UNRESOLVED"
        or "UNIT_AMBIGUOUS" not in original["review_reasons"]
        or raw.get("origin") != "EXTRACTED"
        or raw.get("source", {}).get("kind") != "LITERAL"
    ):
        return None
    expression = raw["source"]["expression"]
    if atoms(expression) != atoms(witness.text):
        return None
    clause = HEADING.fullmatch(expression)
    quantity = QUANTITY.fullmatch(clause[1].strip()) if clause else None
    observed = HEADING.fullmatch(witness.text)
    observed_quantity = QUANTITY.fullmatch(observed[1].strip()) if observed else None
    if not quantity or not observed_quantity:
        return None
    magnitude, scale, label = quantity.groups()
    observed_magnitude, observed_scale, observed_label = observed_quantity.groups()
    if (magnitude, scale, label.casefold()) != (
        observed_magnitude,
        observed_scale,
        observed_label.casefold(),
    ):
        return None
    kind = EquipmentType(equipment["equipment_type"])
    definition = get_attribute_definition(kind, raw["attribute_key"])
    field_name = definition.display_name.casefold()
    labels = {field_name, field_name.removeprefix("rated "), definition.key.replace("_", " ")}
    if (
        label.casefold().strip() not in labels
        or definition.canonical_unit is not None
        or not definition.numeric_constraints
        or not definition.numeric_constraints.source_representations
        or Decimal(str(raw["proposal"]["value"])) != Decimal(magnitude)
        or (scale is None and raw["proposal"]["unit"] is not None)
        or (scale is not None and raw["proposal"]["unit"] != scale)
    ):
        return None
    # Rerun complete production claim admission for the isolated source clause.
    # Use no evidence here: these are original multi-page locators and the
    # independently matched witness is recorded separately by the caller.
    shadow = raw | {
        "source": raw["source"] | {"expression": magnitude + (scale or "")},
        "evidence": [],
    }
    try:
        result = _admit_claim(shadow, 1, {equipment["subject_id"]: kind}, direct=True)
    except (AssertionRejected, ValueError):
        return None
    if result.canonical_value is None:
        return None
    return {
        "canonical_value": result.canonical_value.model_dump(mode="json"),
        "isolated_source": shadow["source"]["expression"],
        "reading_refs": witness.refs,
        "original_reasons": original["review_reasons"],
    }
