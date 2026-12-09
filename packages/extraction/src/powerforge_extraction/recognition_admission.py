"""Admit equipment identities atomically and recover individual evidence locators."""

from dataclasses import dataclass

from pydantic import TypeAdapter, ValidationError

from powerforge_ai.extraction import ValidationIssue
from powerforge_extraction.identities import canonical_json
from powerforge_extraction.recognition import (
    MAX_LOCATORS,
    MISSING_LOCATIONS,
    ImageRecognitionProviderResponse,
    ImageRecognitionResult,
    RecognitionEvidence,
    RecognitionOccurrence,
    Tag,
    UnresolvedEvidence,
    _validate_tag,
    cyclic_children,
)
from powerforge_extraction.response_diagnostics import (
    ResponseNestingLimit,
    read_response_json,
    validation_issues,
)
from powerforge_extraction.stage_contracts import MAX_RESPONSE_BYTES, ImageRecognitionRequest

_LOCATOR = TypeAdapter(RecognitionEvidence)
_TAG = TypeAdapter(Tag)
MAX_RECOGNITION_DIAGNOSTICS = 128


@dataclass(frozen=True)
class RecognitionAdmission:
    result: ImageRecognitionResult | None = None
    fatal: tuple[ValidationIssue, ...] = ()
    diagnostics: tuple[dict, ...] = ()
    missing_locations: int = 0
    invalid_locations: int = 0
    ineligible_locations: int = 0
    rejected_relationships: int = 0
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


def _parent_proposal(identity, ordinal, count):
    """Return validated endpoints independently of the equipment identity."""
    row, tag = identity.parent_row, identity.parent_tag
    if row is not None and tag is not None:
        return None, None, "CONFLICTING_PARENT_FIELDS"
    if row is not None:
        if type(row) is not int or not 1 <= row <= count:
            return None, None, "INVALID_PARENT_ROW"
        if row == ordinal + 1:
            return None, None, "SELF_PARENT"
        return f"equipment-{row}", None, None
    if tag is not None:
        try:
            return None, _validate_tag(_TAG.validate_python(tag, strict=True)), None
        except (ValueError, UnicodeError):
            return None, None, "INVALID_PARENT_TAG"
    return None, None, None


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

    rows, diagnostics, parents, rejected = [], [], {}, set()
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

        parent_ref, parent_tag, issue = _parent_proposal(identity, ordinal, len(payload.equipment))
        parent_evidence = []
        locations = identity.parent_locations
        if locations is None and "parent_locations" not in identity.model_fields_set:
            locations = []
        if not isinstance(locations, list):
            invalid += 1
            diagnostics.append(dict(ref=ref, role="PARENT", code="INVALID_PARENT_LOCATIONS"))
            locations = []
        # Preserve both missing-role placeholders when they are needed, while
        # keeping the canonical result inside its existing overall ceiling.
        remaining = min(
            MAX_LOCATORS - len(identity.type_locations) - len(identity.tag_locations),
            MAX_LOCATORS + 1 - len(evidence),
        )
        if len(locations) > remaining:
            ineligible += len(locations)
            diagnostics.append(dict(ref=ref, role="PARENT", code="PARENT_LOCATOR_CAPACITY"))
            locations = []
        if issue:
            rejected.add(ref)
            diagnostics.append(dict(ref=ref, role="PARENT", code=issue))
        if parent_ref is None and parent_tag is None:
            if locations:
                ineligible += len(locations)
                diagnostics.append(dict(ref=ref, role="PARENT", code="INELIGIBLE_PARENT_LOCATION"))
        else:
            for index, value in enumerate(locations):
                locator = _locator(value, "PARENT")
                if locator is None:
                    code = "INVALID_RECOGNITION_LOCATOR"
                    invalid += 1
                    locator = UnresolvedEvidence(kind="UNRESOLVED", role="PARENT", reason_code=code)
                    diagnostics.append(dict(ref=ref, role="PARENT", locator=index, code=code))
                parent_evidence.append(locator)
            if not any(not isinstance(item, UnresolvedEvidence) for item in parent_evidence):
                rejected.add(ref)
                if not locations:
                    missing += 1
                diagnostics.append(dict(ref=ref, role="PARENT", code="PARENT_EVIDENCE_UNAVAILABLE"))
                parent_ref, parent_tag, parent_evidence = None, None, []
            elif parent_ref:
                parents[ref] = parent_ref
        rows.append(
            (
                identity,
                evidence,
                parent_evidence,
                parent_ref,
                parent_tag,
                invalid_before == invalid + ineligible and not issue,
            )
        )

    cyclic = cyclic_children(parents)
    occurrences, exact_rows = [], {}
    for ordinal, (identity, evidence, parent_evidence, parent_ref, parent_tag, clean) in enumerate(
        rows
    ):
        ref = f"equipment-{ordinal + 1}"
        if ref in cyclic:
            rejected.add(ref)
            diagnostics.append(dict(ref=ref, role="PARENT", code="CYCLIC_PARENT"))
            parent_ref, parent_evidence = None, []
            clean = False
        occurrence = RecognitionOccurrence.from_identity(
            ordinal,
            identity,
            evidence + parent_evidence,
            parent_ref=parent_ref,
            parent_tag=parent_tag,
        )
        occurrences.append(occurrence)
        if clean and (identity.type_locations or identity.tag_locations or parent_evidence):
            key = canonical_json(occurrence.model_dump(mode="json", exclude={"local_ref"}))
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
        rejected_relationships=len(rejected),
        omitted_diagnostics=omitted,
    )
