"""Exercise the canonical scalar/unit witness and registry spelling checks."""

from decimal import Decimal

import pytest

from powerforge_engineering_model.registry_v1 import REGISTRY
from powerforge_engineering_model.units import UNITS
from powerforge_extraction.validation.unit_notation import (
    matches_proposal,
    simple_unit_quantity,
)

CATALOG_UNITS = sorted(
    {unit for family in REGISTRY.unit_families for unit in family.supported_input_units}
)


@pytest.mark.parametrize("unit", CATALOG_UNITS)
def test_catalog_units_read_complete_quantities_and_require_exact_proposals(unit):
    assert simple_unit_quantity(f"12.50 {unit}") == (Decimal("12.50"), unit)
    assert matches_proposal(unit, unit, tuple(UNITS))
    assert not any(matches_proposal(unit, other, tuple(UNITS)) for other in UNITS if other != unit)


@pytest.mark.parametrize(
    "source",
    [
        "Width in:",
        "Width (in)",
        "12 in the drawing",
        '"12"',
        "12’",
        "12° 5″",
        "12′-5″",
        "65 kA or A",
        "65 kA at 40 °C",
        "65 Ω / 1000 ft; 1000 ft",
        "Ω / 1000 ft",
        "1e3 V",
    ],
)
def test_ambiguous_and_compound_expressions_do_not_produce_scalar_witnesses(source):
    assert simple_unit_quantity(source) is None


@pytest.mark.parametrize(
    "literal,canonical",
    [("HP", "hp"), ("RPM", "rpm"), ("″", "in"), ("′", "ft"), ("Ω / 1000 ft", "Ω/1000 ft")],
)
def test_general_spelling_and_numeric_denominator(literal, canonical):
    assert simple_unit_quantity(f"65 {literal}") == (Decimal(65), literal)
    assert matches_proposal(literal, canonical, (canonical,))
    assert not matches_proposal(literal, canonical, ())


@pytest.mark.parametrize(
    ("proposal", "allowed", "expected"),
    [
        ("Hp", ("hp", "kW"), "hp"),
        ("KV", ("V", "kV"), "kV"),
        ("uF", ("µF",), "µF"),
        ("μF", ("µF",), "µF"),
        ("Ω / 1000 ft", ("Ω/1000 ft",), "Ω/1000 ft"),
        ("MV", ("mV",), None),
        ("mW", ("MW",), None),
        ("Hp", ("kVA",), None),
        ("V/A", ("V", "A"), None),
        ("", ("V",), None),
    ],
)
def test_registry_aware_proposal_aliases(proposal, allowed, expected):
    from powerforge_extraction.validation.unit_notation import resolve_proposed_unit

    assert resolve_proposed_unit(proposal, allowed) == expected
