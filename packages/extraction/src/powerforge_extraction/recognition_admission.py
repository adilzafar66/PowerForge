"""Admit equipment identities atomically and recover individual evidence locators."""

from dataclasses import dataclass

from pydantic import TypeAdapter, ValidationError

from powerforge_ai.extraction import ValidationIssue
from powerforge_extraction.identities import canonical_json
from powerforge_extraction.recognition import (
    MISSING_LOCATIONS,
    ImageRecognitionProviderResponse,
    ImageRecognitionRequest,
    ImageRecognitionResult,
    RecognitionEvidence,
    RecognitionOccurrence,
    UnresolvedEvidence,
)
from powerforge_extraction.response_diagnostics import (
    ResponseNestingLimit,
    read_response_json,
    validation_issues,
)
from powerforge_extraction.stage_contracts import MAX_RESPONSE_BYTES

_LOCATOR = TypeAdapter(RecognitionEvidence)
MAX_RECOGNITION_DIAGNOSTICS = 128


@dataclass(frozen=True)
class RecognitionAdmission:
    result: ImageRecognitionResult | None = None
    fatal: tuple[ValidationIssue, ...] = ()
    diagnostics: tuple[dict, ...] = ()
    missing_locations: int = 0
    invalid_locations: int = 0
    ineligible_locations: int = 0
    omitted_diagnostics: int = 0


def _locator(value, role):
    if (
        not isinstance(value, dict)
        or value.get("kind") not in ("REGION", "PAGE")
        or "role" in value
    ):
        return None
    try:
        return _LOCATOR.validate_python({**value, "role": role})
    except (ValidationError, UnicodeError):
        return None


def admit_recognition(wire: ImageRecognitionRequest, raw: bytes) -> RecognitionAdmission:
    if len(raw) > MAX_RESPONSE_BYTES:
        return RecognitionAdmission(
            fatal=(ValidationIssue(category="CAPACITY", error_type="response_byte_limit"),)
        )
    try:
        body = read_response_json(raw)
    except (ResponseNestingLimit, RecursionError):
        return RecognitionAdmission(
            fatal=(ValidationIssue(category="CAPACITY", error_type="response_nesting_limit"),)
        )
    except ValueError:
        return RecognitionAdmission(
            fatal=(ValidationIssue(category="JSON", error_type="invalid_json_structure"),)
        )
    try:
        # The decoded JSON contains lists and string enum keys. The shallow
        # identity model leaves their locator items untouched for recovery.
        payload = ImageRecognitionProviderResponse.model_validate(body, strict=False)
    except ValidationError as exc:
        return RecognitionAdmission(fatal=validation_issues(exc, recognition=True))

    occurrences, diagnostics = [], []
    exact_rows = {}
    missing = invalid = ineligible = 0
    for ordinal, identity in enumerate(payload.equipment):
        ref = f"equipment-{ordinal + 1}"
        evidence = []
        invalid_before = invalid + ineligible
        for role, locations in (
            ("EQUIPMENT", identity.type_locations),
            ("TAG", identity.tag_locations),
        ):
            if role == "TAG" and identity.tag is None:
                ineligible += len(locations)
                diagnostics.extend(
                    dict(ref=ref, role=role, locator=index, code="INELIGIBLE_TAG_LOCATION")
                    for index in range(len(locations))
                )
                continue
            if not locations:
                code = MISSING_LOCATIONS[role]
                missing += 1
                evidence.append(UnresolvedEvidence(kind="UNRESOLVED", role=role, reason_code=code))
                diagnostics.append(dict(ref=ref, role=role, code=code))
                continue
            for index, value in enumerate(locations):
                locator = _locator(value, role)
                if locator is None:
                    code = "INVALID_RECOGNITION_LOCATOR"
                    invalid += 1
                    locator = UnresolvedEvidence(kind="UNRESOLVED", role=role, reason_code=code)
                    diagnostics.append(dict(ref=ref, role=role, locator=index, code=code))
                evidence.append(locator)

        occurrence = RecognitionOccurrence.from_identity(ordinal, identity, evidence)
        occurrences.append(occurrence)
        if invalid + ineligible == invalid_before and (
            identity.type_locations or identity.tag_locations
        ):
            key = canonical_json(identity.model_dump(mode="json"))
            earlier = exact_rows.setdefault(key, ref)
            if earlier != ref:
                diagnostics.append(dict(ref=ref, related_ref=earlier, code="EXACT_REPEATED_ROW"))

    omitted = 0
    if len(diagnostics) > MAX_RECOGNITION_DIAGNOSTICS:
        kept = MAX_RECOGNITION_DIAGNOSTICS - 1
        omitted = len(diagnostics) - kept
        diagnostics = [*diagnostics[:kept], dict(code="DIAGNOSTIC_LIMIT", omitted=omitted)]
    return RecognitionAdmission(
        result=ImageRecognitionResult(
            page_context_hash=wire.page_context_hash, equipment=tuple(occurrences)
        ),
        diagnostics=tuple(diagnostics),
        missing_locations=missing,
        invalid_locations=invalid,
        ineligible_locations=ineligible,
        omitted_diagnostics=omitted,
    )
