"""Translate model validation failures without carrying provider-controlled strings."""

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ValidationCategory = Literal[
    "INCOMPLETE",
    "REFUSAL",
    "TRANSPORT",
    "ENVELOPE",
    "JSON",
    "SCHEMA",
    "FIELD_CONSTRAINT",
    "CROSS_FIELD",
    "CAPACITY",
]
ValidationType = Literal[
    "incomplete",
    "max_output_tokens",
    "content_filter",
    "refusal",
    "invalid_envelope",
    "invalid_usage",
    "http_rejection",
    "connection_error",
    "upstream_http_error",
    "invalid_json_schema",
    "json_invalid",
    "schema_invalid",
    "missing",
    "extra_forbidden",
    "model_type",
    "tuple_type",
    "string_type",
    "int_type",
    "bool_type",
    "decimal_type",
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
    "duplicate_reference",
    "page_identity_mismatch",
    "upstream_identity_mismatch",
    "request_binding_mismatch",
    "response_byte_limit",
    "response_nesting_limit",
    "recognition_locator_capacity",
    "recognition_occurrence_capacity",
    "invalid_equipment_tag",
    "output_token_limit",
    "invalid_json_structure",
    "all_assertions_quarantined",
    "attribute_assertion_capacity",
    "invalid_origin_shape",
    "invalid_owner_cardinality",
    "foreign_owner_reference",
    "registry_attribute_inapplicable",
    "registry_proposal_value",
    "registry_proposal_unit",
    "invalid_attribute_locator",
]
ValidationField = Literal[
    "version",
    "stage",
    "page_context_hash",
    "upstream_hash",
    "equipment",
    "type",
    "type_locations",
    "tag_locations",
    "equipment_tag",
    "assertions",
    "discrepancies",
    "detail",
    "owner_mode",
    "owner_refs",
    "proposal",
    "source",
    "expression",
    "condition",
    "disposition",
    "rationale",
    "inputs",
    "name",
    "uncertain",
    "whole_page_basis",
    "local_ref",
    "registry_type",
    "tag",
    "evidence",
    "kind",
    "role",
    "region",
    "x",
    "y",
    "width",
    "height",
    "attribute_key",
    "origin",
    "value",
    "unit",
    "output",
    "status",
    "usage",
    "*",
]
MAX_VALIDATION_ISSUES = 8


class ValidationIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    category: ValidationCategory
    error_type: ValidationType
    path: tuple[ValidationField | int, ...] = Field(default=(), max_length=8)

    @model_validator(mode="after")
    def bounded_indexes(self):
        if any(isinstance(part, int) and not 0 <= part < 1024 for part in self.path):
            raise ValueError("Invalid diagnostic path index")
        return self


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
