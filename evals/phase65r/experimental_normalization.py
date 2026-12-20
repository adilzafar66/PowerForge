"""Counterfactual labeled-quantity normalization through existing admission rules."""

import re
from decimal import Decimal

from powerforge_engineering_model.enums import EquipmentType
from powerforge_engineering_model.registry import get_attribute_definition
from powerforge_extraction.attribute_admission import AssertionRejected, _admit_claim
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.response_diagnostics import read_response_json
from powerforge_provenance.spatial_geometry import contained

from .hybrid_localization import atoms, locate
from .localization_replay import stage4_citations
from .requests import sha
from .stage4_contract import PageLocator

# An explicit phase count in a heading is distinguishable from a scalar.
# Leave all other numerical prefixes, ranges and compound pairs under the
# existing production ambiguity rules.
HEADING = re.compile(
    r"^\s*(?:(?:[123]\s*(?:[øφϕɸ∅׎]|-?\s*phases?))\s+)?"
    r"[^\W\d_]+(?:\s+[^\W\d_]+)*\s*\(([^()]+)\)\s*$",
    re.IGNORECASE,
)
QUANTITY = re.compile(r"^([+-]?\d+(?:\.\d+)?)(?:\s*(%))?\s+(.+)$")


def normalize_labeled_quantity(
    output,
    admission,
    equipment,
    citation,
    index,
    *,
    citation_source=stage4_citations,
    locator_type=PageLocator,
):
    """Propose a correction only from the assertion's own pinned source region.

    Recompute the witness at the point of use. A bare or stale text hit cannot
    authorize normalization, even if its spelling is an exact match.
    """
    if (
        not admission.get("source_sha256")
        or not admission.get("request_identity")
        or index.source_sha256 != admission["source_sha256"]
        or index.page != citation.page
        or citation.page not in admission["pages"]
        or citation.query_kind != "assertion_literal"
        or citation.box is None
        or sha(output) != admission["output_sha256"]
        or identity_hash(equipment) != admission["occurrence_identity"]
        or citation not in citation_source(admission)
    ):
        return None
    original = next(
        row["assertion"] for row in admission["accepted"] if row["index"] == citation.index
    )
    raw = read_response_json(output)["assertions"][citation.index]
    if raw.get("source") != original["source"] or raw.get("proposal") != original["proposal"]:
        return None
    try:
        reported = locator_type.model_validate(raw["evidence"][citation.path[-1]])
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    if reported.page != citation.page or not reported.region:
        return None
    if reported.region.model_dump(mode="json") != citation.box.model_dump(mode="json"):
        return None
    witness = locate(index, citation.expression, context=citation.distinguishing_context).selected
    if witness is None or not contained(witness.region, citation.box):
        return None
    correction = _normalize(raw, original, equipment, witness)
    if correction is None:
        return None
    return correction | {
        "source_sha256": index.source_sha256,
        "request_identity": admission["request_identity"],
        "output_sha256": admission["output_sha256"],
        "occurrence_identity": admission["occurrence_identity"],
        "assertion_identity": identity_hash(raw),
        "index": citation.index,
        "page": citation.page,
        "citation_path": citation.path,
        "citation_region": citation.box.model_dump(mode="json"),
        "witness_region": witness.region.model_dump(mode="json"),
    }


def _normalize(raw, original, equipment, witness):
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
