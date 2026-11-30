"""Offline policy demonstration using review-supplied identity and condition findings."""

import json
from collections import Counter
from itertools import combinations
from pathlib import Path

from check_examples import verify_scalar

from powerforge_engineering_model.registry import get_attribute_definition

HERE = Path(__file__).resolve().parent


def physical(left, right, source_finding):
    if left["document"] != right["document"] or source_finding == "distinct":
        return "DISTINCT"
    if left["type"] != right["type"]:
        return "REVIEW"
    # The source finding must establish identity independently of values and tags.
    return "SAME" if source_finding == "affirmative" else "REVIEW"


def effective(equipment_type, key, assertions):
    """Caller supplies one established subject, definition and comparable condition."""
    eligible = []
    for a in assertions:
        if (
            not a["established"]
            or a["owner"] not in {"INDIVIDUAL", "SHARED"}
            or a["disposition"] != "SUPPLIED"
            or a["proposal"] is None
        ):
            continue
        status, _, normalized = verify_scalar(equipment_type, key, a["proposal"])
        if status == "NORMALIZED":
            # Decimal-string spelling does not distinguish exact quantities.
            if get_attribute_definition(equipment_type, key).value_type == "NUMBER":
                from decimal import Decimal

                num, den = Decimal(normalized).as_integer_ratio()
                normalized = f"{num}/{den}"
            eligible.append((a, normalized))
    explicit = [pair for pair in eligible if pair[0]["origin"] == "EXTRACTED"]
    contenders = explicit or eligible
    ids = [a["id"] for a, _ in contenders]
    suppressed = [a["id"] for a, _ in eligible if a["id"] not in ids]
    values = {value for _, value in contenders}
    state = "ESTABLISHED" if len(values) == 1 else "CONFLICT" if values else "UNRESOLVED"
    return {
        "state": state,
        "value": next(iter(values)) if state == "ESTABLISHED" else None,
        "support": ids,
        "precedence_alternatives": suppressed,
        "retained": [{"id": a["id"], "evidence": a["evidence"]} for a in assertions],
    }


def equivalent(left, right):
    if (left["document"], left["type"], left["tag"]) != (
        right["document"],
        right["type"],
        right["tag"],
    ):
        return "DISTINCT"
    keys = left["coverage"].keys() | right["coverage"].keys()
    if any(
        left["coverage"].get(k) == right["coverage"].get(k) == "ESTABLISHED"
        and left["values"][k] != right["values"][k]
        for k in keys
    ):
        return "DISTINCT"
    if not keys or not left["coverage_reviewed"] or not right["coverage_reviewed"]:
        return "REVIEW"
    if not left["values"]:
        return "REVIEW"
    if any(
        left["coverage"].get(k) != right["coverage"].get(k)
        or left["coverage"].get(k) not in {"ESTABLISHED", "INAPPLICABLE"}
        for k in keys
    ):
        return "REVIEW"
    return "EQUIVALENT"


def group(members, approved_pairs):
    """Withhold overlapping incomplete components instead of choosing an arbitrary union."""
    remaining = set(members)
    groups = []
    while remaining:
        component = {min(remaining)}
        while True:
            expanded = component | {
                m for pair in approved_pairs if component.intersection(pair) for m in pair
            }
            if expanded == component:
                break
            component = expanded
        remaining -= component
        if all(frozenset(pair) in approved_pairs for pair in combinations(component, 2)):
            groups.append(sorted(component))
        else:
            groups.extend([m] for m in sorted(component))
    return sorted(groups)


def replay(fixtures):
    output = {}
    for name, evaluator in (
        ("physical", lambda c: physical(c["left"], c["right"], c["source_finding"])),
        ("precedence", lambda c: effective(c["type"], c["key"], c["assertions"])),
        ("equivalence", lambda c: equivalent(c["left"], c["right"])),
        ("groups", lambda c: group(c["members"], {frozenset(p) for p in c["approved_pairs"]})),
    ):
        rows = []
        for case in fixtures[name]:
            actual = evaluator(case)
            if actual != case["expected"]:
                raise ValueError(f"Unexpected outcome for {case['id']}: {actual}")
            rows.append({"id": case["id"], "outcome": actual})
        output[name] = {"cases": rows, "basis": dict(Counter(c["basis"] for c in fixtures[name]))}
    return {"version": "f1-c4-offline-policy-v1", "results": output}


if __name__ == "__main__":
    print(json.dumps(replay(json.loads((HERE / "fixtures.json").read_bytes())), indent=2))
