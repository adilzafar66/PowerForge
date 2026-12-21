"""Admit offline multi-page trial outputs without rewriting provider assertions."""

import re
from decimal import DecimalException
from typing import Annotated, Literal

from pydantic import Field, ValidationError, field_validator

from powerforge_engineering_model.errors import EngineeringModelError
from powerforge_engineering_model.registry import get_equipment_definition
from powerforge_engineering_model.units import UNITS
from powerforge_extraction.identities import identity_hash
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

from .attribute_coverage import Record
from .direct_review import LUNA, private_destination
from .ledger import locked_run, publish, read_json
from .requests import sha

Note = Annotated[str, Field(min_length=3, max_length=600)]
Numeric = Annotated[str, Field(pattern=rf"^{CANONICAL_NUMBER_PATTERN.pattern}$", max_length=128)]
WireInteger = Annotated[int, Field(ge=-(2**63), le=2**63 - 1)]
Scalar = Annotated[str, Field(min_length=1, max_length=600)] | bool | WireInteger
EvidenceUnit = Literal[tuple(UNITS) + ("cycles",)]


def meaningful(value):
    words = " ".join(value.casefold().split())
    if (
        sum(character.isalnum() for character in words) < 3
        or not any(character.isalpha() for character in words)
        or re.fullmatch(
            r"(?:n/?a|unknown|none|no evidence|not specified|see (?:page|table|document|evidence)|"
            r"(?:page|p\.?|table|figure|document|source|drawing|evidence)(?:\s*[\d.]+)?)",
            words.rstrip("."),
        )
    ):
        raise ValueError("Describe a specific source location or engineering basis")
    return value


class Citation(Record):
    page: int = Field(ge=1)
    anchor: Note

    @field_validator("anchor")
    @classmethod
    def specific_anchor(cls, value):
        words = " ".join(value.casefold().split()).strip(" .:;!()[]")
        if re.fullmatch(
            r"(?:see\s+)?(?:(?:original|pdf)\s+)*(?:pages?|pp?\.?)"
            r"\s*#?\s*\d+(?:\s*[-–/]\s*\d+|\s+of\s+\d+)?",
            words,
        ):
            raise ValueError("Cite a source detail within the page")
        return meaningful(value)


class CalculationInput(Record):
    name: Note
    value: Numeric | WireInteger
    unit: EvidenceUnit | None
    evidence: list[Citation] = Field(min_length=1, max_length=MAX_CITATIONS)

    _named_input = field_validator("name")(meaningful)


class BaseAssertion(Record):
    attribute: str = Field(min_length=1, max_length=128)
    conditions: Note | None
    evidence: list[Citation] = Field(min_length=1, max_length=MAX_CITATIONS)


class EstablishedAssertion(BaseAssertion):
    origin: Literal["EXTRACTED", "INFERRED"]
    value: Scalar
    unit: str | None
    reason: Note

    _specific_reason = field_validator("reason")(meaningful)


class CalculatedAssertion(BaseAssertion):
    origin: Literal["CALCULATED"]
    value: Numeric | WireInteger
    unit: str | None
    reason: Note
    relationship: Note
    inputs: list[CalculationInput] = Field(min_length=1, max_length=8)

    _specific_reason = field_validator("reason", "relationship")(meaningful)


class UnresolvedAssertion(BaseAssertion):
    origin: Literal["UNRESOLVED"]
    value: None
    unit: None
    reason: Note
    needed_evidence: Note

    _specific_reason = field_validator("reason", "needed_evidence")(meaningful)


class AttributeResult(Record):
    assertions: list[EstablishedAssertion | CalculatedAssertion | UnresolvedAssertion] = Field(
        max_length=MAX_ATTRIBUTE_ASSERTIONS
    )


class Envelope(Record):
    assertions: list[object] = Field(max_length=MAX_ATTRIBUTE_ASSERTIONS)


ASSERTION_TYPES = {
    "EXTRACTED": EstablishedAssertion,
    "INFERRED": EstablishedAssertion,
    "CALCULATED": CalculatedAssertion,
    "UNRESOLVED": UnresolvedAssertion,
}


def validate_assertion(assertion, definition, pages):
    evidence = list(assertion.evidence)
    if isinstance(assertion, EstablishedAssertion) and assertion.origin == "INFERRED":
        if assertion.reason.strip().casefold() in {
            loc.anchor.strip().casefold() for loc in evidence
        }:
            return "inference_requires_engineering_basis"
    if isinstance(assertion, CalculatedAssertion):
        if definition.value_type not in {"NUMBER", "INTEGER"}:
            return "calculation_requires_numeric_attribute"
        names = [item.name.strip().casefold() for item in assertion.inputs]
        if len(names) != len(set(names)):
            return "duplicate_calculation_inputs"
        evidence.extend(loc for item in assertion.inputs for loc in item.evidence)
    if any(loc.page not in pages for loc in evidence):
        return "evidence_outside_occurrence_pages"
    if isinstance(assertion, UnresolvedAssertion):
        return None
    if definition.canonical_unit is not None and assertion.unit is None:
        return "registry_proposal_unit_required"
    if isinstance(assertion.value, str) and not assertion.value.strip():
        return "registry_proposal_blank_value"
    return None


def validate_registry_value(assertion, equipment_type, definition):
    if isinstance(assertion, UnresolvedAssertion):
        return None
    checked, problem = canonical_registry_scalar(
        assertion, equipment_type, definition, allow_unit_alias=False
    )
    if problem is not None:
        return problem
    try:
        canonical = normalize_canonical_scalar(equipment_type, definition, *checked)
    except (EngineeringModelError, DecimalException, ValueError, OverflowError):
        return "registry_proposal_normalization_failed"
    return "registry_proposal_inexact_normalization" if canonical is None else None


def rejected(index, reason, *, issues=()):
    return {"index": index, "reason": reason, "issues": list(issues)}


def admit_output(raw: bytes, equipment_type, pages):
    """Keep valid siblings and return diagnostics indexed into the exact decoded output."""
    result = {"output_sha256": sha(raw), "accepted": [], "rejected": [], "fatal": None}
    if len(raw) > MAX_RESPONSE_BYTES:
        return result | {"status": "invalid", "fatal": "output_capacity"}
    try:
        assertions = Envelope.model_validate(read_response_json(raw)).assertions
    except (ValueError, RecursionError):
        return result | {"status": "invalid", "fatal": "invalid_output_envelope"}

    definitions = {
        field.key: field for field in get_equipment_definition(equipment_type).attributes
    }
    for index, item in enumerate(assertions):
        origin = item.get("origin") if isinstance(item, dict) else None
        model = ASSERTION_TYPES.get(origin) if isinstance(origin, str) else None
        if model is None:
            result["rejected"].append(rejected(index, "invalid_assertion_origin"))
            continue
        try:
            assertion = model.model_validate(item)
        except ValidationError as exc:
            issues = [issue.model_dump(mode="json") for issue in validation_issues(exc)]
            result["rejected"].append(rejected(index, "invalid_assertion_shape", issues=issues))
            continue
        definition = definitions.get(assertion.attribute)
        if definition is None:
            problem = "attribute_outside_equipment_registry"
        else:
            problem = validate_assertion(assertion, definition, pages) or validate_registry_value(
                assertion, equipment_type, definition
            )
        if problem:
            result["rejected"].append(rejected(index, problem))
        else:
            result["accepted"].append({"index": index, "assertion": item})

    if result["rejected"]:
        status = "partial" if result["accepted"] else "invalid"
    else:
        status = "completed"
    return result | {"status": status}


def admit_preview_response(previews, number, receipt, directory):
    """Record one exact private response and its admission, bound to a generated preview."""
    manifest = read_json(previews / "manifest.json")
    if type(number) is not int or not 1 <= number <= len(manifest["requests"]):
        raise ValueError("Unknown request preview")
    if identity_hash(manifest["requests"]) != manifest["request_batch_identity"]:
        raise ValueError("Preview batch binding mismatch")
    entry = manifest["requests"][number - 1]
    body = (previews / f"request-{number:02}.json").read_bytes()
    if sha(body) != entry["body_sha256"]:
        raise ValueError("Preview body digest mismatch")
    trusted_request = read_response_json(body)
    content = trusted_request["input"][0]["content"]
    subject = read_response_json(content[0]["text"].split("\n", 1)[1].encode())
    pages = {
        int(part["text"].splitlines()[0].split()[3])
        for part in content[1::2]
        if part["type"] == "input_text"
    }
    if (
        pages != set(entry["original_pages"])
        or subject["equipment_type"] != entry["equipment_type"]
        or subject["subject_id"] != entry["subject_id"]
    ):
        raise ValueError("Preview scope differs from bound request")
    wire = receipt.read_bytes()
    envelope = read_response_json(wire)
    if envelope["request_identity"] != entry["body_sha256"]:
        raise ValueError("Receipt does not bind this preview")
    admitted = admit_provider_response(
        envelope.get("response"), trusted_request["model"], subject, pages
    )
    target = private_destination(directory)
    with locked_run(target):
        if any(item.name != ".lock" for item in target.iterdir()):
            raise ValueError("Response settlement already exists")
        (target / "receipt.json").write_bytes(wire)
        result = admitted | {"request_identity": entry["body_sha256"], "receipt_sha256": sha(wire)}
        publish(target / "admission.json", result)
    return result


def admit_provider_response(response, model, subject, pages, *, allowed_models=(LUNA,)):
    unavailable = {"status": "unavailable", "accepted": [], "rejected": []}
    if not isinstance(response, dict):
        return unavailable | {"fatal": "invalid_provider_response"}
    if response.get("model") != model or model not in allowed_models:
        return unavailable | {"fatal": "unexpected_model"}
    if response.get("status") != "completed":
        return unavailable | {"fatal": "provider_response_not_completed"}
    try:
        parts = []
        for item in response["output"]:
            if item["type"] != "message":
                continue
            if item.get("role") != "assistant":
                return unavailable | {"fatal": "unexpected_message_role"}
            if item.get("status") != "completed":
                return unavailable | {"fatal": "provider_message_not_completed"}
            parts.extend(item["content"])
        texts = [part.get("text") for part in parts if part["type"] == "output_text"]
        if any(part["type"] == "refusal" for part in parts):
            return unavailable | {"fatal": "refusal"}
    except (KeyError, TypeError):
        return unavailable | {"fatal": "invalid_provider_output"}
    if len(texts) == 1 and isinstance(texts[0], str):
        return admit_output(texts[0].encode(), subject["equipment_type"], pages)
    return unavailable | {"fatal": "invalid_provider_output"}
