"""Frozen Phase 4 provider vocabulary, independent of the document storage enum."""

from __future__ import annotations

TAXONOMY_VERSION = "document-taxonomy-v2"
MIXED_DOCUMENT = "MIXED_DOCUMENT"

# UNKNOWN: not enough evidence to choose a class.
# OTHER: the document is understood, and no defined class fits it well.
# MIXED_DOCUMENT: several substantive sections belong to different classes.
# A cover, title, contents, or notes page plus one substantive class is not mixed.
TYPE_DEFINITIONS: dict[str, str] = {
    "UNKNOWN": "There is not enough evidence to confidently determine the class.",
    "OTHER": (
        "There is enough evidence to understand the document, but no defined class fits it well."
    ),
    "MIXED_DOCUMENT": (
        "The document contains multiple substantive sections belonging to different classes."
    ),
}

DOCUMENT_TYPES: tuple[str, ...] = (
    "SINGLE_LINE_DIAGRAM",
    "ELECTRICAL_DRAWING",
    "PANEL_SCHEDULE",
    "EQUIPMENT_SCHEDULE",
    "CABLE_SCHEDULE",
    "TRANSFORMER_SHOP_DRAWING",
    "SWITCHGEAR_SHOP_DRAWING",
    "BREAKER_DOCUMENT",
    "MOTOR_DATA",
    "FAULT_DATA",
    "SPECIFICATION",
    "EQUIPMENT_PHOTO",
    "NAMEPLATE_PHOTO",
    "STUDY_DOCUMENT",
    "MIXED_DOCUMENT",
    "OTHER",
    "UNKNOWN",
)
PAGE_TYPES: tuple[str, ...] = tuple(value for value in DOCUMENT_TYPES if value != MIXED_DOCUMENT)


class InvalidPageType(ValueError):
    """A page prediction used a class that is not in the page taxonomy."""


def require_page_type(value: str) -> str:
    """Return ``value`` when it is a page class. MIXED_DOCUMENT is rejected."""
    if value not in PAGE_TYPES:
        raise InvalidPageType(f"{value} is not a page classification")
    return value
