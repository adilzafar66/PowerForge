from dataclasses import replace
from decimal import Decimal

from evals.phase65r.h8_basis import BasisFact, BasisScope, resistance_matches, resolve_basis


def test_basis_composes_distinct_source_witnesses_for_one_operating_point():
    scope = BasisScope("pdf", "machine", "rotor", "site rating", "table group")
    facts = (
        BasisFact(scope, "apparent_power_va", Decimal("2000000"), "heading"),
        BasisFact(scope, "voltage_ll_v", Decimal("1000"), "voltage row"),
        BasisFact(scope, "impedance_ohm", Decimal("0.5"), "reference impedance row"),
    )
    assert resolve_basis(scope, facts, stated_power=Decimal("2000000")) == facts
    assert resolve_basis(scope, facts, stated_voltage=Decimal("1100")) is None
    assert resolve_basis(scope, facts + (replace(facts[1], quantity=Decimal("1100")),)) is None
    assert resolve_basis(scope, (*facts[:2], replace(facts[2], quantity=Decimal("0.4")))) is None

    for dimension in (
        "source_sha256",
        "occurrence",
        "component",
        "operating_point",
        "source_group",
    ):
        unrelated = replace(facts[1], scope=replace(scope, **{dimension: "unrelated"}))
        assert resolve_basis(scope, (facts[0], unrelated, facts[2])) is None

    assert resolve_basis(scope, (facts[0], replace(facts[1], witness=""), facts[2])) is None


def test_resistance_arithmetic_uses_independent_base_impedance():
    assert resistance_matches(Decimal("2.5"), Decimal("0.5"), Decimal("0.0125"))
    assert not resistance_matches(Decimal("2.5"), Decimal("0.5"), Decimal("0.025"))
    assert not resistance_matches(Decimal("2.5"), Decimal("NaN"), Decimal("0.0125"))
