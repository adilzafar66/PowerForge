"""Offline engineering-basis composition from independently verified facts."""

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Literal

BasisKind = Literal["apparent_power_va", "voltage_ll_v", "impedance_ohm"]


@dataclass(frozen=True)
class BasisScope:
    """Engineering identity established by review, before evaluating any values."""

    source_sha256: str
    occurrence: str
    component: str
    operating_point: str
    source_group: str


@dataclass(frozen=True)
class BasisFact:
    scope: BasisScope
    kind: BasisKind
    quantity: Decimal
    witness: str


def resolve_basis(scope, facts, *, stated_power=None, stated_voltage=None):
    """Compose verified witnesses for the same basis, failing closed on conflicts.

    A numerically consistent tuple is a check on an already adjudicated source
    grouping. It is insufficient to establish ownership, grouping or applicability.
    """
    matching = [fact for fact in facts if fact.scope == scope]
    if any(
        not fact.witness or not fact.quantity.is_finite() or fact.quantity <= 0 for fact in matching
    ):
        return None
    quantities = {}
    for fact in matching:
        if quantities.setdefault(fact.kind, fact.quantity) != fact.quantity:
            return None
    power = quantities.get("apparent_power_va")
    voltage = quantities.get("voltage_ll_v")
    impedance = quantities.get("impedance_ohm")
    if (
        power is None
        or voltage is None
        or impedance is None
        or (stated_power is not None and stated_power != power)
        or (stated_voltage is not None and stated_voltage != voltage)
        or Fraction(voltage) ** 2 != Fraction(impedance) * Fraction(power)
    ):
        return None
    return tuple(matching)


def resistance_matches(percent, impedance, proposed_ohms):
    """Check a resistance derivation after both named inputs are source verified."""
    return (
        all(value.is_finite() for value in (percent, impedance, proposed_ohms))
        and percent >= 0
        and impedance > 0
        and Fraction(percent) * Fraction(impedance) / 100 == Fraction(proposed_ohms)
    )
