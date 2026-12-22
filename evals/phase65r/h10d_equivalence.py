"""Narrow supplemental equivalence checks for engineering review."""

import re
from decimal import Decimal

_QUANTITY = re.compile(
    r"(?<![\w.,])([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(kVA|MVA|kV|mV|MV|kA|mA|V|A|%)"
    r"(?![\w])"
)
_UNITS = {
    "kVA": (1000, "VA"),
    "MVA": (1_000_000, "VA"),
    "kV": (1000, "V"),
    "mV": (Decimal("0.001"), "V"),
    "MV": (1_000_000, "V"),
    "V": (1, "V"),
    "kA": (1000, "A"),
    "mA": (Decimal("0.001"), "A"),
    "A": (1, "A"),
    "%": (1, "%"),
}


def manufacturer_key(value):
    return " ".join(value.casefold().translate(str.maketrans("", "", ".,")).split())


def exact_prefixed_model(value, expected, manufacturer):
    """Match only an exact unchanged identifier following the established manufacturer."""
    if not manufacturer:
        return False
    prefix = value.removesuffix(" " + expected)
    return prefix != value and manufacturer_key(prefix) == manufacturer_key(manufacturer)


def condition_key(condition):
    def scale(match):
        quantity, unit = match.groups()
        multiplier, canonical = _UNITS[unit]
        return f"{(Decimal(quantity) * multiplier).normalize():f} {canonical}"

    return " ".join(_QUANTITY.sub(scale, condition or "").split())


def series_review_candidate(value, series):
    """Identify a literal series prefix for review, with no equivalence credit."""
    return bool(series and value != series and re.match(rf"^{re.escape(series)}(?:[ -])", value))
