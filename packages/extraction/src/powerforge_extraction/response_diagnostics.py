"""Translate model validation failures without carrying provider-controlled strings."""

import json
from typing import get_args

from pydantic import ValidationError

from powerforge_ai.extraction import (
    MAX_VALIDATION_ISSUES,
    ValidationField,
    ValidationIssue,
    ValidationType,
)

_FIELDS = frozenset(get_args(ValidationField))
_TYPES = frozenset(get_args(ValidationType))
_CONSTRAINTS = frozenset(
    {
        "string_pattern_mismatch",
        "string_too_short",
        "string_too_long",
        "enum",
        "literal_error",
        "too_short",
        "too_long",
        "greater_than",
        "greater_than_equal",
        "less_than",
        "less_than_equal",
    }
)


def validation_issues(
    error: ValidationError, *, recognition=False, attributes=False
) -> tuple[ValidationIssue, ...]:
    issues = []
    for entry in error.errors(include_input=False, include_context=False, include_url=False):
        error_type = entry["type"]
        # Pydantic extra-field locations contain arbitrary keys, even when the key
        # happens to look like a trusted field name.
        parts = entry["loc"]
        if error_type == "extra_forbidden":
            parts = (*parts[:-1], "*")
        path = tuple(
            part if (type(part) is int and 0 <= part < 1024) or part in _FIELDS else "*"
            for part in parts[:8]
        )
        if recognition and error_type == "too_long" and parts == ("equipment",):
            error_type = "recognition_occurrence_capacity"
        if attributes and error_type == "too_long" and parts == ("assertions",):
            error_type = "attribute_assertion_capacity"
        category = (
            "JSON"
            if error_type == "json_invalid"
            else "CAPACITY"
            if error_type
            in {
                "recognition_locator_capacity",
                "recognition_occurrence_capacity",
                "attribute_assertion_capacity",
            }
            else "FIELD_CONSTRAINT"
            if error_type in _CONSTRAINTS or error_type == "invalid_equipment_tag"
            else "CROSS_FIELD"
            if error_type == "alternate_representations_mismatch"
            else "SCHEMA"
        )
        issue = ValidationIssue(
            category=category,
            error_type=error_type if error_type in _TYPES else "schema_invalid",
            path=path,
        )
        if issue not in issues:
            issues.append(issue)
            if len(issues) == MAX_VALIDATION_ISSUES:
                break
    return tuple(issues)


class ResponseNestingLimit(ValueError):
    pass


def read_response_json(raw: bytes):
    """Decode bounded provider JSON with unique object members."""

    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("Duplicate JSON object member")
            obj[key] = value
        return obj

    def reject_constant(_):
        raise ValueError("Non-finite JSON constant")

    value = json.loads(
        raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant
    )
    pending = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if depth > 24:
            raise ResponseNestingLimit("Response nesting exceeds the contract")
        if isinstance(item, dict):
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
    return value
