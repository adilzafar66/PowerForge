"""Request-bound structural admission. Admitted data is still unverified source evidence."""

from dataclasses import dataclass, field
from decimal import DecimalException
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field, ValidationError, field_validator

from powerforge_ai.serialization import canonical_json, read_response_json
from powerforge_ai.transport.errors import EnvelopeError
from powerforge_engineering_model.errors import EngineeringModelError
from powerforge_engineering_model.registry import get_equipment_definition
from powerforge_engineering_model.units import UNITS
from powerforge_extraction.validation.diagnostics import validation_issues
from powerforge_extraction.validation.limits import (
    CANONICAL_NUMBER_PATTERN,
    MAX_ATTRIBUTE_ASSERTIONS,
    MAX_CITATIONS,
)
from powerforge_extraction.validation.values import (
    canonical_registry_scalar,
    normalize_canonical_scalar,
)

if TYPE_CHECKING:
    from powerforge_extraction.orchestration.requests import ExtractionRequest

from powerforge_extraction.validation.admission import (
    Diagnostic,
    Status,
    _Record,
    _response_collections,
    _safe_text,
    meaningful,
)

_Note = Annotated[str, Field(min_length=3, max_length=600)]
_Numeric = Annotated[str, Field(pattern=rf"^{CANONICAL_NUMBER_PATTERN.pattern}$", max_length=128)]
_Int = Annotated[int, Field(ge=-(2**63), le=2**63 - 1)]
_Scalar = Annotated[str, Field(min_length=1, max_length=600)] | bool | _Int
_EvidenceUnit = Literal[tuple(UNITS) + ("cycles",)]


class _Citation(_Record):
    page: int = Field(ge=1)
    anchor: _Note
    _anchor = field_validator("anchor")(meaningful)


class _CalculationInput(_Record):
    name: _Note
    value: _Numeric | _Int
    unit: _EvidenceUnit | None
    evidence: list[_Citation] = Field(min_length=1, max_length=MAX_CITATIONS)
    _name = field_validator("name")(meaningful)


class _Assertion(_Record):
    attribute: str = Field(min_length=1, max_length=128)
    conditions: _Note | None
    evidence: list[_Citation] = Field(min_length=1, max_length=MAX_CITATIONS)

    @field_validator("conditions")
    @classmethod
    def condition_text(cls, value):
        if value is not None and not _safe_text(value).strip():
            raise ValueError("Empty condition")
        return value


class _Established(_Assertion):
    origin: Literal["EXTRACTED"]
    reason: None
    value: _Scalar
    unit: str | None


class _Inferred(_Assertion):
    origin: Literal["INFERRED"]
    value: _Scalar
    unit: str | None
    reason: _Note
    _reason = field_validator("reason")(meaningful)


class _Calculated(_Assertion):
    origin: Literal["CALCULATED"]
    reason: None
    value: _Numeric | _Int
    unit: str | None
    relationship: _Note
    inputs: list[_CalculationInput] = Field(min_length=1, max_length=8)
    _relationship = field_validator("relationship")(meaningful)


class _Unresolved(_Assertion):
    origin: Literal["UNRESOLVED"]
    reason: _Note
    _reason = field_validator("reason")(meaningful)
    value: None
    unit: None


_ASSERTIONS = {
    "EXTRACTED": _Established,
    "INFERRED": _Inferred,
    "CALCULATED": _Calculated,
    "UNRESOLVED": _Unresolved,
}


@dataclass(frozen=True, slots=True)
class AdmittedAssertion:
    ordinal: int
    _submitted: str = field(repr=False)
    canonical_value: str | bool | int | None
    canonical_unit: str | None

    @property
    def submitted(self) -> dict:
        return read_response_json(self._submitted.encode("utf-8"))


@dataclass(frozen=True, slots=True)
class AttributeAdmission:
    request_identity: str
    unit_id: str
    member_ids: tuple[str, ...]
    status: Status
    assertions: tuple[AdmittedAssertion, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    raw_response: bytes = field(default=b"", repr=False, compare=False)


def _normalize(assertion, equipment_type, definition, pages):
    evidence = list(assertion.evidence)
    if isinstance(assertion, _Calculated):
        if definition.value_type not in {"NUMBER", "INTEGER"}:
            raise ValueError("calculation_requires_numeric_attribute")
        names = [" ".join(item.name.casefold().split()) for item in assertion.inputs]
        if len(set(names)) != len(names):
            raise ValueError("duplicate_calculation_inputs")
        evidence.extend(loc for item in assertion.inputs for loc in item.evidence)
    if any(loc.page not in pages for loc in evidence):
        raise ValueError("evidence_outside_request")
    if assertion.origin == "INFERRED":
        reason = " ".join(assertion.reason.casefold().split())
        if any(reason == " ".join(loc.anchor.casefold().split()) for loc in evidence):
            raise ValueError("inference_requires_engineering_basis")
    if isinstance(assertion, _Unresolved):
        return None, None
    if definition.canonical_unit is not None and assertion.unit is None:
        raise ValueError("registry_proposal_unit_required")
    if isinstance(assertion.value, str) and not _safe_text(assertion.value).strip():
        raise ValueError("registry_proposal_blank_value")
    checked, problem = canonical_registry_scalar(assertion, equipment_type, definition)
    if problem:
        raise ValueError(problem)
    try:
        normalized = normalize_canonical_scalar(equipment_type, definition, *checked)
    except (EngineeringModelError, DecimalException, ValueError, OverflowError):
        raise ValueError("registry_proposal_normalization_failed") from None
    if normalized is None:
        raise ValueError("registry_proposal_inexact_normalization")
    return normalized, definition.canonical_unit


def admit_attributes(request: "ExtractionRequest", raw: bytes) -> AttributeAdmission:
    unit = request.unit
    if request.stage != "attributes" or unit is None:
        raise ValueError("Expected an attribute request with bound occurrence membership")
    common = (request.identity, unit.unit_id, unit.member_ids)
    try:
        payload = _response_collections(request, raw, "assertions")
    except EnvelopeError as exc:
        return AttributeAdmission(
            *common, "invalid", diagnostics=(Diagnostic(str(exc)),), raw_response=raw
        )
    status, accepted, diagnostics = _admit_assertions(
        payload["assertions"], unit.equipment_type, set(request.pages)
    )
    return AttributeAdmission(*common, status, accepted, diagnostics, raw)


@dataclass(frozen=True, slots=True)
class AttributeRejection(Diagnostic):
    attribute: str | None = None
    rejected_value: str | None = None
    rejected_unit: str | None = None


def _rejection_preview(value, limit):
    if type(value) not in {str, int, float, bool}:
        return None
    text = str(value).strip()
    preview = text if len(text) <= limit else text[: limit - 1] + "…"
    return "".join(char if char.isprintable() else " " for char in preview)


def _attribute_rejection(diagnostic, item, fields):
    item = item if isinstance(item, dict) else {}
    name = item.get("attribute")
    if not isinstance(name, str) or name not in fields:
        return diagnostic
    return AttributeRejection(
        diagnostic.code,
        diagnostic.ordinal,
        diagnostic.source_ordinal,
        diagnostic.issues,
        attribute=name,
        rejected_value=_rejection_preview(item.get("value"), 160),
        rejected_unit=_rejection_preview(item.get("unit"), 32),
    )


def _admit_assertions(items, equipment_type, pages):
    if len(items) > MAX_ATTRIBUTE_ASSERTIONS:
        return "invalid", (), (Diagnostic("assertion_capacity"),)
    fields = {item.key: item for item in get_equipment_definition(equipment_type).attributes}
    accepted, diagnostics = [], []
    for ordinal, item in enumerate(items, 1):
        origin = item.get("origin") if isinstance(item, dict) else None
        schema = _ASSERTIONS.get(origin) if isinstance(origin, str) else None
        if schema is None:
            diagnostics.append(Diagnostic("invalid_assertion_origin", ordinal))
            continue
        try:
            assertion = schema.model_validate(item)
        except ValidationError as exc:
            diagnostics.append(
                Diagnostic(
                    "invalid_assertion_shape",
                    ordinal,
                    issues=validation_issues(exc, attributes=True),
                )
            )
            continue
        definition = fields.get(assertion.attribute)
        if definition is None:
            diagnostics.append(Diagnostic("attribute_outside_equipment_registry", ordinal))
            continue
        try:
            value, unit_name = _normalize(assertion, equipment_type, definition, pages)
        except UnicodeError:
            diagnostics.append(Diagnostic("invalid_assertion_text", ordinal))
            continue
        except ValueError as exc:
            diagnostics.append(Diagnostic(str(exc), ordinal))
            continue
        accepted.append(AdmittedAssertion(ordinal, canonical_json(item), value, unit_name))
    status = ("partial" if accepted else "invalid") if diagnostics else "completed"
    return (
        status,
        tuple(accepted),
        tuple(
            _attribute_rejection(issue, items[issue.ordinal - 1], fields)
            if issue.ordinal is not None
            else issue
            for issue in diagnostics
        ),
    )
