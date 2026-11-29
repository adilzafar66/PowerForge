"""Offline equipment equivalence over reviewed, registry-associated values."""

from dataclasses import dataclass, field
from decimal import Decimal

from powerforge_engineering_model.registry import (
    exact_attribute_quantity,
    get_attribute_definition,
    normalize_attribute_value,
    supported_input_units,
)


@dataclass(frozen=True)
class Claim:
    value: str | bool | int | Decimal
    unit: str | None = None


@dataclass(frozen=True)
class Member:
    document: str
    ref: str
    registry_type: str
    tag: str | None
    # A key with None identifies a known unresolved or invalid registry-associated value.
    attributes: dict[str, Claim | None]
    coverage_established: bool = False
    evidence: tuple[str, ...] = ()
    raw_unmapped: tuple[str, ...] = field(default=(), compare=False)


def canonical(member):
    """Use the engineering registry over already established values, never raw assertions."""
    result = {}
    for key, claim in member.attributes.items():
        definition = get_attribute_definition(member.registry_type, key)
        if claim is None:
            result[key] = None
            continue
        if definition.canonical_unit is not None and claim.unit is None:
            raise ValueError("Established quantity requires a verified unit")
        if claim.unit is not None and claim.unit not in supported_input_units(
            member.registry_type, key
        ):
            raise ValueError("Unit is not supported for the registry attribute")
        value = normalize_attribute_value(member.registry_type, key, claim.value, claim.unit)
        exact = (
            exact_attribute_quantity(
                member.registry_type, key, Decimal(str(claim.value)), claim.unit
            )
            if definition.value_type in {"NUMBER", "INTEGER"}
            else value
        )
        if definition.value_type in {"NUMBER", "INTEGER"} and exact != value:
            raise ValueError("Established numeric value requires exact normalization")
        result[key] = (definition.value_type, exact)
    return result


def compare(left, right):
    if left.document != right.document or left.registry_type != right.registry_type:
        return "DISTINCT"
    if left.tag != right.tag:
        return "DISTINCT"
    a, b = canonical(left), canonical(right)
    if any(a[k] is not None and b[k] is not None and a[k] != b[k] for k in a.keys() & b.keys()):
        return "CONFLICT"
    if (
        not left.coverage_established
        or not right.coverage_established
        or not a
        or a != b
        or any(value is None for value in a.values())
    ):
        return "POSSIBLE"
    return "ESTABLISHED"


def same_subject_union(members, *, reviewed_identity):
    """Continuation union uses separately reviewed identity, never equal-looking partial sets."""
    if not members or not reviewed_identity:
        raise ValueError("Continuation requires independently established source identity")
    identities = {(m.document, m.registry_type, m.tag) for m in members}
    if len(identities) != 1 or len({m.ref for m in members}) != len(members):
        raise ValueError("Continuation members must be distinct anchors with one identity")
    values = {}
    for member in members:
        for key, value in canonical(member).items():
            if value is None:
                raise ValueError("Unresolved continuation assertion requires review")
            if key in values and values[key] != value:
                raise ValueError("Conflicting continuation assertions")
            values[key] = value
    # Retain original members rather than copying values into individual occurrences.
    return values, tuple(members)


def partition(members, proposals):
    """Split speculative groups and consolidate only pairwise established matches."""
    by_ref = {member.ref: member for member in members}
    if len(by_ref) != len(members):
        raise ValueError("Duplicate occurrence reference")
    proposed = [ref for group in proposals for ref in group]
    if len(set(proposed)) != len(proposed) or not set(proposed) <= by_ref.keys():
        raise ValueError("Group proposals must be disjoint and source-bound")
    groups = []
    # Final E1 and reversible E3 use the same deterministic equivalence policy.
    for ref in sorted(by_ref):
        member = by_ref[ref]
        for group in groups:
            if all(compare(member, existing) == "ESTABLISHED" for existing in group):
                group.append(member)
                break
        else:
            groups.append([member])
    return tuple(tuple(group) for group in groups)


def grouping_metrics(expected, predicted, unresolved=()):
    """Score pairs while keeping unresolved possible equivalence visible and unsafe to merge."""
    from itertools import combinations

    def pairs(groups):
        return {tuple(sorted(pair)) for group in groups for pair in combinations(group, 2)}

    target, actual, possible = map(pairs, (expected, predicted, unresolved))
    if target & possible:
        raise ValueError("Established and unresolved expectations overlap")
    return {
        "established_pairs_recovered": len(target & actual),
        "missed_established_pairs": len(target - actual),
        "incorrect_merge_pairs": len(actual - target - possible),
        "unresolved_merge_pairs": len(actual & possible),
    }
