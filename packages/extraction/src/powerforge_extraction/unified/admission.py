"""Request-bound structural admission. Admitted data is still unverified source evidence."""

import re
from dataclasses import dataclass, field
from decimal import DecimalException
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from powerforge_engineering_model.errors import EngineeringModelError
from powerforge_engineering_model.registry import get_equipment_definition
from powerforge_engineering_model.units import UNITS
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.response_diagnostics import read_response_json, validation_issues
from powerforge_extraction.stage_contracts import (
    CANONICAL_NUMBER_PATTERN,
    MAX_ATTRIBUTE_ASSERTIONS,
    MAX_CITATIONS,
    MAX_RESPONSE_BYTES,
)
from powerforge_extraction.value_proposal import (
    canonical_registry_scalar,
    normalize_canonical_scalar,
)

from .profile import PROFILE, is_equipment_type
from .source import digest

if TYPE_CHECKING:
    from .requests import UnifiedRequest

Status = Literal["completed", "partial", "invalid"]
_PAGE_ONLY = re.compile(
    r"(?:see\s+)?(?:(?:original|pdf)\s+)*(?:pages?|pp?\.?|pgs?\.?)"
    r"\s*#?\s*\d+(?:\s*[-–/]\s*\d+|\s+of\s+\d+)?"
)
_GENERIC = re.compile(
    r"n/?a|unknown|none|no evidence|not specified|"
    r"(?:see\s+)?(?:page|table|figure|document|source|drawing|evidence)(?:\s*[\d.]+)?"
)


def _safe_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Invalid persisted text")
    value.encode("utf-8")
    return value


def meaningful(value: str) -> str:
    words = " ".join(_safe_text(value).casefold().split()).strip(" .:;!()[]")
    if (
        sum(char.isalnum() for char in words) < 3
        or not any(char.isalpha() for char in words)
        or _PAGE_ONLY.fullmatch(words)
        or _GENERIC.fullmatch(words)
    ):
        raise ValueError("Expected a source detail or a specific engineering basis")
    return value


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str
    ordinal: int | None = None
    source_ordinal: int | None = None
    issues: tuple = ()


class EnvelopeError(ValueError):
    pass


def _payload(raw: bytes, model: str, collection: str, *, inventory=False):
    # The cap bounds decoding only. The profile's output token gate is separate.
    if len(raw) > MAX_RESPONSE_BYTES:
        raise EnvelopeError("response_capacity")
    try:
        envelope = read_response_json(raw)
        if not isinstance(envelope, dict):
            raise EnvelopeError("invalid_provider_envelope")
        if envelope.get("model") != model:
            raise EnvelopeError("unexpected_model")
        if (
            envelope.get("status") != "completed"
            or envelope.get("incomplete_details") is not None
            or envelope.get("error") is not None
        ):
            raise EnvelopeError("provider_response_not_completed")
        output = envelope["output"]
        if not isinstance(output, list):
            raise EnvelopeError("invalid_provider_output")
        messages = []
        for item in output:
            if item["type"] == "reasoning":
                continue
            if (
                item["type"] != "message"
                or item.get("role") != "assistant"
                or item.get("status") != "completed"
            ):
                raise EnvelopeError("invalid_provider_message")
            messages.append(item)
        if len(messages) != 1:
            raise EnvelopeError("invalid_provider_output")
        parts = messages[0]["content"]
        if not isinstance(parts, list):
            raise EnvelopeError("invalid_provider_output")
        if any(part["type"] == "refusal" for part in parts):
            raise EnvelopeError("provider_refusal")
        if len(parts) != 1 or parts[0]["type"] != "output_text":
            raise EnvelopeError("invalid_provider_output")
        payload = read_response_json(parts[0]["text"].encode("utf-8"))
    except EnvelopeError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise EnvelopeError("invalid_provider_output") from None
    keys = {collection, "unresolved"} if inventory else {collection}
    if (
        not isinstance(payload, dict)
        or set(payload) != keys
        or not all(isinstance(payload[key], list) for key in keys)
    ):
        raise EnvelopeError("invalid_output_envelope")
    return payload


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class _Source(_Record):
    page: int = Field(ge=1)
    description: str
    _description = field_validator("description")(meaningful)


class _InventoryRow(_Record):
    equipment_type: str
    kind: Literal["individual", "group", "context"]
    scope: Literal["supplied", "reference", "auxiliary", "unresolved"]
    tag: str | None
    position: str | None
    parent_assembly: str | None
    quantity: int | None = Field(ge=1)
    sources: list[object]
    uncertainties: list[str]

    @field_validator("tag", "position", "parent_assembly")
    @classmethod
    def nullable_text(cls, value):
        if value is not None and not _safe_text(value).strip():
            raise ValueError("Use null for a missing identity observation")
        return value

    @field_validator("uncertainties")
    @classmethod
    def nonempty_notes(cls, notes):
        if any(not _safe_text(note).strip() for note in notes):
            raise ValueError("Empty recognition uncertainty")
        return notes


@dataclass(frozen=True, slots=True)
class SourceDescription:
    page: int
    description: str


@dataclass(frozen=True, slots=True)
class Occurrence:
    occurrence_id: str
    ordinal: int
    equipment_type: str
    kind: Literal["individual", "group", "context"]
    scope: Literal["supplied", "reference", "auxiliary", "unresolved"]
    tag: str | None
    position: str | None
    parent_assembly: str | None
    quantity: int | None
    sources: tuple[SourceDescription, ...]
    uncertainties: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RecognitionAdmission:
    request_identity: str
    source_identity: str
    pages: tuple[int, ...]
    page_digests: tuple[str, ...]
    result_identity: str
    status: Status
    occurrences: tuple[Occurrence, ...] = ()
    unresolved: tuple[str, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    raw_response: bytes = field(default=b"", repr=False, compare=False)


def admit_recognition(
    request: "UnifiedRequest", raw: bytes, *, result_id: str
) -> RecognitionAdmission:
    """Keep supplier observations and late-bound decisions distinct from provider structure."""
    if request.stage != "recognition" or not result_id:
        raise ValueError("Expected a bound recognition request and immutable result ID")
    binding = identity_hash([request.identity, result_id, digest(raw), PROFILE.admission_version])
    common = (
        request.identity,
        request.source_identity,
        request.pages,
        request.page_digests,
        binding,
    )
    try:
        payload = _payload(raw, PROFILE.model, "equipment", inventory=True)
    except EnvelopeError as exc:
        return RecognitionAdmission(
            *common, "invalid", diagnostics=(Diagnostic(str(exc)),), raw_response=raw
        )

    occurrences, diagnostics, unresolved = [], [], []
    pages = set(request.pages)
    for ordinal, item in enumerate(payload["equipment"], 1):
        try:
            row = _InventoryRow.model_validate(item)
        except (ValidationError, UnicodeError):
            diagnostics.append(Diagnostic("invalid_inventory_row", ordinal))
            continue
        if row.equipment_type != "OTHER" and not is_equipment_type(row.equipment_type):
            diagnostics.append(Diagnostic("unknown_equipment_type", ordinal))
            continue
        if row.kind == "individual" and row.quantity not in (None, 1):
            diagnostics.append(Diagnostic("invalid_individual_quantity", ordinal))
            continue
        if row.kind == "group" and row.quantity is None:
            diagnostics.append(Diagnostic("missing_group_quantity", ordinal))
        sources = []
        for source_ordinal, item in enumerate(row.sources, 1):
            try:
                loc = _Source.model_validate(item)
            except (ValidationError, UnicodeError):
                diagnostics.append(Diagnostic("invalid_source", ordinal, source_ordinal))
                continue
            if loc.page not in pages:
                diagnostics.append(Diagnostic("source_outside_request", ordinal, source_ordinal))
                continue
            sources.append(SourceDescription(loc.page, loc.description))
        if not sources:
            diagnostics.append(Diagnostic("no_usable_sources", ordinal))
        occurrence_id = identity_hash([binding, ordinal])
        occurrences.append(
            Occurrence(
                occurrence_id,
                ordinal,
                row.equipment_type,
                row.kind,
                row.scope,
                row.tag,
                row.position,
                row.parent_assembly,
                row.quantity,
                tuple(sources),
                tuple(row.uncertainties),
            )
        )
    for ordinal, note in enumerate(payload["unresolved"], 1):
        try:
            useful = isinstance(note, str) and _safe_text(note).strip()
        except ValueError:
            useful = False
        if useful:
            unresolved.append(note)
        else:
            diagnostics.append(Diagnostic("invalid_unresolved_note", ordinal))
    status = ("partial" if occurrences or unresolved else "invalid") if diagnostics else "completed"
    return RecognitionAdmission(
        *common, status, tuple(occurrences), tuple(unresolved), tuple(diagnostics), raw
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
    reason: _Note
    _reason = field_validator("reason")(meaningful)

    @field_validator("conditions")
    @classmethod
    def condition_text(cls, value):
        if value is not None and not _safe_text(value).strip():
            raise ValueError("Empty condition")
        return value


class _Established(_Assertion):
    origin: Literal["EXTRACTED", "INFERRED"]
    value: _Scalar
    unit: str | None


class _Calculated(_Assertion):
    origin: Literal["CALCULATED"]
    value: _Numeric | _Int
    unit: str | None
    relationship: _Note
    inputs: list[_CalculationInput] = Field(min_length=1, max_length=8)
    _relationship = field_validator("relationship")(meaningful)


class _Unresolved(_Assertion):
    origin: Literal["UNRESOLVED"]
    value: None
    unit: None
    needed_evidence: _Note
    _needed = field_validator("needed_evidence")(meaningful)


_ASSERTIONS = {
    "EXTRACTED": _Established,
    "INFERRED": _Established,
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
    checked, problem = canonical_registry_scalar(
        assertion, equipment_type, definition, allow_unit_alias=False
    )
    if problem:
        raise ValueError(problem)
    try:
        normalized = normalize_canonical_scalar(equipment_type, definition, *checked)
    except (EngineeringModelError, DecimalException, ValueError, OverflowError):
        raise ValueError("registry_proposal_normalization_failed") from None
    if normalized is None:
        raise ValueError("registry_proposal_inexact_normalization")
    return normalized, definition.canonical_unit


def admit_attributes(request: "UnifiedRequest", raw: bytes) -> AttributeAdmission:
    unit = request.unit
    if request.stage != "attributes" or unit is None:
        raise ValueError("Expected an attribute request with bound occurrence membership")
    common = (request.identity, unit.unit_id, unit.member_ids)
    try:
        payload = _payload(raw, PROFILE.model, "assertions")
    except EnvelopeError as exc:
        return AttributeAdmission(
            *common, "invalid", diagnostics=(Diagnostic(str(exc)),), raw_response=raw
        )
    status, accepted, diagnostics = _admit_assertions(
        payload["assertions"], unit.equipment_type, set(request.pages)
    )
    return AttributeAdmission(*common, status, accepted, diagnostics, raw)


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
    return status, tuple(accepted), tuple(diagnostics)
