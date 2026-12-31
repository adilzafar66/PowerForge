"""Validate typed proposals and their lexical source fidelity before normalization."""

from decimal import Decimal
from fractions import Fraction

from powerforge_engineering_model.registry import (
    exact_attribute_quantity,
    normalize_attribute_value,
    supported_input_units,
)
from powerforge_extraction.validation.limits import CANONICAL_NUMBER_PATTERN
from powerforge_extraction.validation.unit_notation import resolve_proposed_unit

# The canonical wire format accepts decimal strings and lossless JSON integers.
_CANONICAL_NUMBER_LENGTH = 128


def canonical_registry_scalar(proposal, equipment_type, definition, *, allow_unit_alias):
    """Return a typed scalar and effective unit, or a sanitized quarantine reason."""
    value = proposal.value
    kind = definition.value_type
    if kind == "NUMBER":
        if type(value) is int:
            value = str(value) if abs(value) < 10**_CANONICAL_NUMBER_LENGTH else None
        if (
            not isinstance(value, str)
            or len(value) > _CANONICAL_NUMBER_LENGTH
            or not CANONICAL_NUMBER_PATTERN.fullmatch(value)
        ):
            return None, "registry_proposal_value"
        value = Decimal(value)
    elif kind == "INTEGER":
        if type(value) is not int or not -(2**63) <= value < 2**63:
            return None, "registry_proposal_value"
    elif kind == "BOOLEAN":
        if type(value) is not bool:
            return None, "registry_proposal_value"
    elif kind == "ENUM":
        if not isinstance(value, str) or value not in definition.allowed_values:
            return None, "registry_proposal_value"
    elif kind == "TEXT":
        if not isinstance(value, str):
            return None, "registry_proposal_value"
        value = value.strip()
    unit = proposal.unit
    if unit is not None:
        supported = supported_input_units(equipment_type, definition.key)
        if unit not in supported:
            unit = resolve_proposed_unit(unit, supported) if allow_unit_alias else None
        if unit is None:
            return None, "registry_proposal_unit"
    return (value, unit), None


def normalize_canonical_scalar(equipment_type, definition, value, unit):
    """Normalize a checked scalar without introducing numerical rounding."""
    scope = (equipment_type, definition.key)
    normalized = normalize_attribute_value(*scope, value, unit)
    if definition.value_type in {"NUMBER", "INTEGER"}:
        if Fraction(normalized) != exact_attribute_quantity(*scope, value, unit):
            return None
    if definition.value_type == "INTEGER" and not -(2**63) <= normalized < 2**63:
        raise ValueError("Converted integer exceeds storage bounds")
    return format(normalized, "f") if definition.value_type == "NUMBER" else normalized
