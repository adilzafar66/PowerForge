"""Evaluate hand-authored architecture examples. No provider or production admission."""

import argparse
import json
import re
from decimal import Decimal, DecimalException
from fractions import Fraction
from pathlib import Path

from powerforge_engineering_model.errors import EngineeringModelError
from powerforge_engineering_model.registry import (
    exact_attribute_quantity,
    get_attribute_definition,
    normalize_attribute_value,
    supported_input_units,
)

HERE = Path(__file__).resolve().parent
DECIMAL = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?", re.ASCII)
OWNER_COUNTS = {"INDIVIDUAL": (1, 1), "SHARED": (2, 16), "UNCERTAIN": (1, 16), "UNASSIGNED": (0, 0)}
ORIGINS = {"EXTRACTED", "CALCULATED", "INFERRED"}


def verify_scalar(typ, key, proposal):
    definition = get_attribute_definition(typ, key)
    kind = definition.value_type
    value, unit = proposal["value"], proposal["unit"]
    numeric = kind in {"NUMBER", "INTEGER"}
    valid = {
        "NUMBER": type(value) is str and len(value) <= 128 and DECIMAL.fullmatch(value),
        "INTEGER": type(value) is int,
        "TEXT": type(value) is str and bool(value.strip()),
        "BOOLEAN": type(value) is bool,
        "ENUM": type(value) is str and value in definition.allowed_values,
    }[kind]
    if not valid:
        return "REJECT", "REGISTRY_VALUE_TYPE", None
    if definition.canonical_unit is not None and unit is None:
        return "REVIEW", "MISSING_OR_AMBIGUOUS_UNIT", None
    if unit is not None and unit not in supported_input_units(typ, key):
        return "REJECT", "INCOMPATIBLE_UNIT", None
    number = Decimal(value) if kind == "NUMBER" else value
    try:
        normalized = normalize_attribute_value(typ, key, number, unit)
        if numeric and Fraction(normalized) != exact_attribute_quantity(typ, key, number, unit):
            return "REVIEW", "INEXACT_CANONICAL_CONVERSION", None
    except (EngineeringModelError, DecimalException, OverflowError):
        return "REJECT", "REGISTRY_CONSTRAINT", None
    return "NORMALIZED", None, str(normalized) if isinstance(normalized, Decimal) else normalized


def valid_region(box):
    if (
        not isinstance(box, list)
        or len(box) != 4
        or any(type(v) is not str or len(v) > 64 or not DECIMAL.fullmatch(v) for v in box)
    ):
        return False
    x, y, w, h = map(Fraction, box)
    return x >= 0 and y >= 0 and w > 0 and h > 0 and x + w <= 1 and y + h <= 1


def decide(claim, subjects, *, confirmed_explicit=False):
    owners = claim["ownership"]
    refs = owners["refs"]
    low, high = OWNER_COUNTS[owners["mode"]]
    if (
        not low <= len(refs) <= high
        or len(set(refs)) != len(refs)
        or not set(refs) <= subjects.keys()
    ):
        return "REJECT", "OWNER_REFERENCE", None
    # Vacant ownership can be reviewed only when the attribute is in the recognized catalog.
    # The fixture supplies the source-scope and ownership judgments.
    types = {subjects[ref] for ref in refs} if refs else set(subjects.values())
    key = claim["attribute"]
    applicable = set()
    for typ in types:
        try:
            get_attribute_definition(typ, key)
        except EngineeringModelError:
            continue
        applicable.add(typ)
    if not applicable or (refs and applicable != types):
        return "REJECT", "REGISTRY_ATTRIBUTE", None
    origin = claim["origin"]
    basis = claim["basis"]
    if origin not in ORIGINS:
        return "REJECT", "ORIGIN", None
    if origin == "EXTRACTED" and (
        not (claim["source_expression"] or "").strip()
        or claim["source_kind"] not in {"LITERAL", "DEPICTED"}
    ):
        return "REJECT", "MISSING_SOURCE_EXPRESSION", None
    if origin != "EXTRACTED":
        if confirmed_explicit:
            return "REJECT", "EXPLICIT_VALUE_PRECEDENCE", None
        if not basis or not basis["explanation"].strip():
            return "REJECT", "MISSING_DERIVATION_RATIONALE", None
        if origin == "CALCULATED" and (
            not basis["inputs"]
            or any(
                item["value"] is None
                or item["origin"] not in ORIGINS
                or type(item.get("uncertain")) is not bool
                for item in basis["inputs"]
            )
        ):
            return "REJECT", "MISSING_CALCULATION_INPUT", None
    proposal = claim["proposal"]
    if proposal is None:
        if origin != "EXTRACTED":
            return "REJECT", "MISSING_DERIVED_PROPOSAL", None
        return "REVIEW", "SOURCE_EXPRESSION_WITHOUT_SCALAR", None
    if not isinstance(proposal, dict) or proposal.keys() != {"value", "unit"}:
        return "REJECT", "PROPOSAL_SHAPE", None
    if len(applicable) > 1:
        # The fixture supplies no registry-backed definition equivalence relation.
        # Identical unit conversion for different types cannot establish it.
        return "REVIEW", "REGISTRY_DEFINITION_UNRESOLVED", None
    return verify_scalar(next(iter(applicable)), key, proposal)


def evaluate(example):
    rows = example["response"]["assertions"]
    result = []
    decisions = []
    for index, claim in enumerate(rows):
        status, warning, value = decide(
            claim,
            example["subjects"],
            # Explicit precedence is a frozen engineering judgment in this fixture.
            confirmed_explicit=example["id"] == "explicit-precedence" and index == 1,
        )
        mode = claim["ownership"]["mode"]
        context = claim["context"]
        disposition = context["disposition"] if context else "SPECIFIED"
        decisions.append(status)
        regions = claim["regions"]
        reported = sum(valid_region(box) for box in regions)
        invalid = len(regions) - reported
        page_context = bool((claim["page_basis"] or "").strip())
        reasons = [warning] if warning else []
        if invalid:
            reasons.append("INVALID_REGION")
        if not reported and not page_context and claim["origin"] == "EXTRACTED":
            reasons.append("MISSING_SUPPORTING_LOCATION")
        if mode in {"UNCERTAIN", "UNASSIGNED"}:
            reasons.append("OWNERSHIP_REVIEW")
        if any(item["uncertain"] for item in (claim["basis"] or {}).get("inputs", [])):
            reasons.append("UNCERTAIN_CALCULATION_INPUT")
        result.append(
            {
                "ordinal": index + 1,
                "admitted": status != "REJECT",
                "definition_compatible": (
                    None
                    if warning in {"OWNER_REFERENCE", "REGISTRY_DEFINITION_UNRESOLVED"}
                    else warning != "REGISTRY_ATTRIBUTE"
                ),
                "normalized_value": value,
                "source_support": "UNVERIFIED",
                "origin": claim["origin"],
                "ownership": mode,
                "condition": context["condition"] if context else None,
                "disposition": disposition,
                "reported_locations": reported,
                "reported_whole_page": page_context,
                "review_reasons": reasons,
                "eligible_owner_links": (
                    list(claim["ownership"]["refs"])
                    if status == "NORMALIZED"
                    and mode in {"INDIVIDUAL", "SHARED"}
                    and disposition == "SPECIFIED"
                    else []
                ),
            }
        )
    # A frozen source verdict identifies comparable conflicting specifications.
    # This demonstration has no deterministic natural-language condition comparison.
    if example["id"] == "source-conflict":
        for row in result[:2]:
            row["eligible_owner_links"] = []
            row["review_reasons"].append("UNRESOLVED_SOURCE_CONFLICT")
    if decisions != example["expected"]:
        raise ValueError(f"Unexpected fixture result: {example['id']}: {result}")
    return result


def replay():
    corpus = json.loads((HERE / "examples-v2.json").read_bytes())
    return {
        "version": "f1-c3-example-evaluation-v2",
        "examples": {case["id"]: evaluate(case) for case in corpus["examples"]},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(replay(), indent=2) + "\n")
