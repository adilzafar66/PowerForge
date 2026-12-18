"""Bounded Stage 2 envelope admission and assertion quarantine."""

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from hashlib import sha256

from pydantic import Field, ValidationError

from powerforge_ai.extraction import ValidationIssue
from powerforge_engineering_model.errors import (
    EngineeringModelError,
    NumericConstraintViolation,
    UnknownAttribute,
)
from powerforge_engineering_model.registry import get_attribute_definition, supported_input_units
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.response_diagnostics import (
    ResponseNestingLimit,
    read_response_json,
    validation_issues,
)
from powerforge_extraction.stage_contracts import (
    MAX_ATTRIBUTE_ASSERTIONS,
    MAX_CITATIONS,
    MAX_RESPONSE_BYTES,
    OWNER_CARDINALITY,
    RECONCILIATION_DISPOSITIONS,
    AdmittedAttributeAssertion,
    AdmittedCalculationInput,
    AdmittedDirectDiscrepancy,
    AdmittedDirectTag,
    AttributeLocatorDecision,
    AttributeProviderAssertion,
    AttributeSupportTrace,
    CanonicalAttributeValue,
    ClaimLocator,
    Contract,
    DefinitionRef,
    DirectAttributeResult,
    DirectDiscrepancy,
    DirectTagValue,
    ImageRecognitionResult,
    PageAttributeResult,
    SourceSupport,
    contract_hash,
)
from powerforge_extraction.unit_notation import (
    SCALAR,
    matches_proposal,
    numeric_unit_spans,
    simple_unit_quantity,
)
from powerforge_extraction.value_proposal import (
    canonical_registry_scalar,
    normalize_canonical_scalar,
)


@dataclass(frozen=True)
class RejectedAssertion:
    collection: str
    index: int
    local_ref: str | None
    issues: tuple[ValidationIssue, ...]


def _validate_persistable_strings(value):
    """Reject strings that cannot be inserted into PostgreSQL JSONB."""
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("Invalid persisted string")
        value.encode("utf-8")
    elif isinstance(value, dict):
        for child in value.values():
            _validate_persistable_strings(child)
    elif isinstance(value, (tuple, list)):
        for child in value:
            _validate_persistable_strings(child)


class PageAttributeEnvelope(Contract):
    assertions: list[object] = Field(max_length=MAX_ATTRIBUTE_ASSERTIONS)


class DirectDiscrepancyEnvelope(DirectDiscrepancy):
    evidence: list[object] = Field(max_length=4)


class DirectTagEnvelope(DirectTagValue):
    evidence: list[object] = Field(min_length=1, max_length=4)


class DirectAttributeEnvelope(PageAttributeEnvelope):
    equipment_tag: object | None
    discrepancies: list[DirectDiscrepancyEnvelope] = Field(max_length=16)


@dataclass(frozen=True)
class PageAttributeAdmission:
    # Keep the exact bytes for the existing restricted audit writer. Never use
    # this field for diagnostics or a public result projection.
    output_text: bytes | None = field(repr=False)
    received: int | None = None
    result: PageAttributeResult | None = field(default=None, repr=False)
    rejected: tuple[RejectedAssertion, ...] = ()
    fatal: tuple[ValidationIssue, ...] = ()

    @property
    def accepted(self) -> int | None:
        return None if self.received is None else len(self.result.assertions) if self.result else 0

    @property
    def partial(self) -> bool:
        return self.result is not None and bool(self.rejected)

    @property
    def output_sha256(self) -> str | None:
        return sha256(self.output_text).hexdigest() if self.output_text is not None else None


class AssertionRejected(ValueError):
    def __init__(self, error_type, *path, category="CROSS_FIELD"):
        self.issue = ValidationIssue(category=category, error_type=error_type, path=path)
        super().__init__(error_type)


def _separate_locators(item):
    """Validate evidence containers as assertion shape, deferring individual entries."""
    if not isinstance(item, dict):
        return item, ()
    inputs = item.get("inputs")
    stripped_inputs = []
    groups = [item.get("evidence")]
    claim = dict(item)
    if isinstance(groups[0], list):
        claim["evidence"] = []
    if isinstance(inputs, list) and len(inputs) <= 8:
        for entry in inputs:
            entries = entry.get("evidence") if isinstance(entry, dict) else None
            groups.append(entries)
            stripped_inputs.append(
                {**entry, "evidence": []} if isinstance(entries, list) else entry
            )
        claim["inputs"] = stripped_inputs
    return claim, tuple(groups)


def _locators(entries, *path):
    decisions = []
    for ordinal, entry in enumerate(entries, 1):
        try:
            locator = ClaimLocator.model_validate(entry)
            _validate_persistable_strings(locator.model_dump(mode="json"))
            decision = AttributeLocatorDecision(ordinal=ordinal, locator=locator, issue=None)
        except ValueError as error:
            issues = validation_issues(error) if isinstance(error, ValidationError) else ()
            issue = (
                issues[0]
                if issues
                else ValidationIssue(
                    category="FIELD_CONSTRAINT", error_type="invalid_attribute_locator"
                )
            )
            if issue.error_type == "schema_invalid":
                issue = issue.model_copy(update={"error_type": "invalid_attribute_locator"})
            issue = issue.model_copy(update={"path": (*path, ordinal - 1, *issue.path)[:8]})
            decision = AttributeLocatorDecision(ordinal=ordinal, locator=None, issue=issue)
        decisions.append(decision)
    return tuple(decisions)


def _definitions(claim, equipment):
    refs = claim.owner_refs
    minimum, maximum = OWNER_CARDINALITY[claim.owner_mode]
    if not minimum <= len(refs) <= maximum:
        raise AssertionRejected("invalid_owner_cardinality", "owner_refs")
    if len(set(refs)) != len(refs):
        raise AssertionRejected("duplicate_reference", "owner_refs")
    if any(ref not in equipment for ref in refs):
        raise AssertionRejected("foreign_owner_reference", "owner_refs")
    types = sorted({equipment[ref] for ref in refs} if refs else set(equipment.values()))
    definitions = []
    for kind in types:
        try:
            definitions.append((kind, get_attribute_definition(kind, claim.attribute_key)))
        except UnknownAttribute:
            if refs:
                raise AssertionRejected(
                    "registry_attribute_inapplicable", "attribute_key"
                ) from None
    if not definitions:
        raise AssertionRejected("registry_attribute_inapplicable", "attribute_key")
    return definitions


def _validate_claim(claim, definitions):
    if not claim.has_valid_origin(claim.inputs):
        raise AssertionRejected("invalid_origin_shape", "origin")

    if claim.proposal is None:
        return None
    checks = [
        canonical_registry_scalar(
            claim.proposal, kind, definition, allow_unit_alias=len(definitions) == 1
        )
        for kind, definition in definitions
    ]
    failures = [reason for _, reason in checks if reason]
    if failures and (claim.owner_mode != "UNASSIGNED" or len(failures) == len(checks)):
        reason = failures[0]
        raise AssertionRejected(
            reason,
            "proposal",
            "unit" if reason == "registry_proposal_unit" else "value",
            category="FIELD_CONSTRAINT",
        )
    # Validate numerical constraints even if evidence is absent. A dimensional
    # proposal with no source unit has no canonical conversion to validate.
    for (kind, definition), (quantity, failure) in zip(definitions, checks, strict=True):
        if failure:
            continue
        scalar, unit = quantity
        if definition.canonical_unit is not None and unit is None:
            continue
        try:
            normalize_canonical_scalar(kind, definition, scalar, unit)
        except NumericConstraintViolation:
            # Keep a valid source observation and its proposal available for review.
            continue
        except (EngineeringModelError, ValueError):
            raise AssertionRejected(
                "registry_proposal_value", "proposal", "value", category="FIELD_CONSTRAINT"
            ) from None
    return checks[0][0] if len(definitions) == 1 else None


@dataclass(frozen=True)
class BoundAttributeSupport:
    """Supplementary page-bound observations, independent of equipment ownership."""

    binding_sha256: str
    source_locators: tuple[int, ...]
    literal_units: tuple[str, ...] = ()
    source_support: SourceSupport = "UNVERIFIED"
    trace: AttributeSupportTrace | None = None


def attribute_support_binding(result, assertion):
    return identity_hash(
        {
            "page_context_hash": result.page_context_hash,
            "upstream_hash": result.upstream_hash,
            "assertion": assertion.model_dump(
                mode="json",
                exclude={
                    "normalization",
                    "canonical_value",
                    "source_support",
                    "reconciliation_eligibility",
                    "review_reasons",
                    "support_trace",
                },
            ),
        }
    )


def _usable_ordinals(decisions):
    return {item.ordinal for item in decisions if item.locator is not None}


def _scaled_source_reason(claim, definition, scalar, unit, supported, observed_units):
    """Require express scale before projecting a unitless quantity from a scaled source."""
    literal = None
    if claim.origin == "EXTRACTED" and claim.source.kind == "LITERAL":
        text = claim.source.expression.strip()
        for label in (
            definition.display_name,
            definition.key,
        ):
            if text.casefold().startswith(label.casefold()):
                suffix = text[len(label) :]
                if suffix and (suffix[0].isspace() or suffix[0] in ":="):
                    text = suffix.lstrip().lstrip(":=").strip()
                    break
        for source_unit in supported:
            marker = f"({source_unit})"
            if text.startswith(marker):
                number = text[len(marker) :].lstrip().lstrip(":=").strip()
                if len(number) <= 128 and SCALAR.fullmatch(number) and "e" not in number.lower():
                    text = f"{number} {source_unit}"
                break
        literal = simple_unit_quantity(text)
        if literal is None:
            if number := SCALAR.match(text):
                spelling = number.group()
                tail = text[number.end() :]
                # Compare an identifiable leading quantity without stripping its qualifiers.
                if (
                    len(spelling) <= 128
                    and "e" not in spelling.lower()
                    and (not tail or not (tail[0].isalnum() or tail[0] in "._"))
                    and (
                        scalar != Decimal(spelling)
                        or re.match(r"\s*(?:[/–—]|-(?=\s*\d)|(?:to|or)\b)", tail, re.I)
                    )
                ):
                    return "UNIT_AMBIGUOUS"
            if any(
                start == 0
                and any(
                    matches_proposal(raw.split("/", 1)[0].strip(), allowed, supported)
                    for allowed in supported
                )
                for (start, _), _, raw in numeric_unit_spans(text)
            ):
                # A scaled compound does not authorize selecting a scalar.
                return "UNIT_AMBIGUOUS"
    if literal is not None:
        magnitude, spelling = literal
        if unit is None or scalar != magnitude or not matches_proposal(spelling, unit, supported):
            return "UNIT_AMBIGUOUS"
    if observed_units and (
        unit is None or any(not matches_proposal(raw, unit, supported) for raw in observed_units)
    ):
        return "UNIT_AMBIGUOUS"
    if unit is not None and literal is None and not observed_units:
        return "SCALE_UNVERIFIED"
    return None


def _assessment(claim, definitions, quantity, evidence, inputs, support=None):
    reasons = []
    source_support = support.source_support if support else "UNVERIFIED"
    proposal = claim.proposal
    kind, definition = definitions[0] if len(definitions) == 1 else (None, None)
    normalized = None
    if not definition:
        reasons.append("UNRESOLVED_DEFINITION")
    if proposal is None:
        reasons.append("LITERAL_ONLY")
    elif definition:
        scalar, unit = quantity
        constraints = definition.numeric_constraints
        if definition.canonical_unit is not None and unit is None:
            reasons.append("UNIT_MISSING")
        else:
            observed_units = support.literal_units if support else ()
            if constraints and constraints.source_representations:
                if reason := _scaled_source_reason(
                    claim,
                    definition,
                    scalar,
                    unit,
                    supported_input_units(kind, definition.key),
                    observed_units,
                ):
                    reasons.append(reason)
            elif definition.canonical_unit is not None:
                # A single unambiguous transcription can reveal an internal
                # unit contradiction. It cannot corroborate its own proposal.
                literal = (
                    simple_unit_quantity(claim.source.expression)
                    if claim.origin == "EXTRACTED" and claim.source.kind == "LITERAL"
                    else None
                )
                unit_checks = (*observed_units, literal[1]) if literal else observed_units
                supported_units = supported_input_units(kind, definition.key)
                if any(
                    not matches_proposal(observed, unit, supported_units)
                    for observed in unit_checks
                ):
                    reasons.append("UNIT_AMBIGUOUS")
                elif not observed_units:
                    reasons.append("UNIT_UNVERIFIED")
            if not {"UNIT_AMBIGUOUS", "SCALE_UNVERIFIED"}.intersection(reasons):
                try:
                    value = normalize_canonical_scalar(kind, definition, scalar, unit)
                except NumericConstraintViolation:
                    reasons.append("NUMERIC_OUT_OF_BOUNDS")
                else:
                    if value is None:
                        reasons.append("INEXACT_CONVERSION")
                    else:
                        normalized = CanonicalAttributeValue(
                            value_type=definition.value_type,
                            value=value,
                            unit=definition.canonical_unit,
                        )
    has_locator = bool(_usable_ordinals(evidence)) or any(
        _usable_ordinals(item.evidence) for item in inputs
    )
    if not has_locator:
        reasons.append("INSUFFICIENT_LOCATOR")
    if source_support == "UNVERIFIED" or claim.origin != "EXTRACTED":
        reasons.append("UNVERIFIED_SOURCE_CONTEXT")
    # Exact occurrence refs are valid attribution proposals, never confirmation.
    reasons.append("UNRESOLVED_OWNER")
    if claim.disposition != "SPECIFIED":
        reasons.append("UNSUPPORTED_DISPOSITION")
    if source_support == "TEXT_MISMATCH":
        reasons.append("SOURCE_MISMATCH")
    if claim.condition is not None:
        reasons.append("UNRESOLVED_CONDITION")
    if support and support.trace and support.trace.competing_refs:
        reasons.append("COMPETING_CLAIM")
    if claim.origin == "CALCULATED":
        reasons.append("UNCERTAIN_DERIVATION")
    return {
        "normalization": "NORMALIZED" if normalized is not None else "UNRESOLVED",
        "canonical_value": normalized,
        "source_support": source_support,
        "reconciliation_eligibility": (
            "RECONCILIATION_ELIGIBLE"
            if claim.disposition in RECONCILIATION_DISPOSITIONS
            else "REVIEW_ONLY"
        ),
        "review_reasons": tuple(reasons),
        "support_trace": support.trace if support else None,
    }


def assess_attribute_support(result, assertion, support):
    """Apply independently established source support without mutating admission."""
    if assertion not in result.assertions or support.binding_sha256 != attribute_support_binding(
        result, assertion
    ):
        raise ValueError("Source assessment does not bind to the admitted assertion")
    if (
        not support.source_locators
        or not set(support.source_locators) <= _usable_ordinals(assertion.evidence)
        or (
            assertion.origin != "EXTRACTED"
            and (support.source_support != "UNVERIFIED" or support.literal_units)
        )
    ):
        raise ValueError("Source assessment references ineligible support")
    if (trace := support.trace) is not None:
        peers = {
            item.local_ref
            for item in result.assertions
            if item.ordinal != assertion.ordinal
            and item.attribute_key == assertion.attribute_key
            and set(item.owner_refs).intersection(assertion.owner_refs)
        }
        if (
            trace.binding_sha256 != support.binding_sha256
            or {item.locator_ordinal for item in trace.witnesses} != set(support.source_locators)
            or not set(trace.competing_refs) <= peers
        ):
            raise ValueError("Support trace differs from the bound evidence or competing claims")
    definitions = tuple(
        (ref.equipment_type, get_attribute_definition(ref.equipment_type, ref.attribute_key))
        for ref in assertion.definitions
    )
    quantity = _validate_claim(assertion, definitions)
    return AdmittedAttributeAssertion.model_validate(
        {
            **dict(assertion),
            **_assessment(
                assertion, definitions, quantity, assertion.evidence, assertion.inputs, support
            ),
        }
    )


def _admit_claim(item, ordinal, equipment, *, direct=False):
    stripped, groups = _separate_locators(item)
    # Use strict JSON mode for tuples and reject fractional numbers without
    # coercing them to ints or decimal strings.
    claim = AttributeProviderAssertion.model_validate_json(json.dumps(stripped, allow_nan=False))
    _validate_persistable_strings(claim.model_dump(mode="json"))
    if direct and claim.owner_mode == "SHARED":
        raise AssertionRejected("invalid_owner_cardinality", "owner_refs")
    definitions = _definitions(claim, equipment)
    quantity = _validate_claim(claim, definitions)
    count = sum(map(len, groups))
    overflow = count > MAX_CITATIONS
    values = dict(claim)
    values["evidence"] = () if overflow else _locators(groups[0], "evidence")
    values["inputs"] = tuple(
        AdmittedCalculationInput.model_validate(
            {
                **dict(entry),
                "evidence": ()
                if overflow
                else _locators(groups[index + 1], "inputs", index, "evidence"),
            }
        )
        for index, entry in enumerate(claim.inputs)
    )
    # The provider model is fully typed after stripping locator arrays. The
    # following assessment uses the normalized locator decisions in their place.
    return AdmittedAttributeAssertion(
        **values,
        ordinal=ordinal,
        local_ref=f"attribute-{ordinal}",
        locator_count=count,
        locator_overflow=overflow,
        definitions=tuple(
            DefinitionRef(equipment_type=kind, attribute_key=item.key) for kind, item in definitions
        ),
        definition_compatibility="APPLICABLE" if len(definitions) == 1 else "UNRESOLVED",
        **_assessment(claim, definitions, quantity, values["evidence"], values["inputs"]),
    )


def admit_page_attributes(
    raw: bytes,
    *,
    upstream: ImageRecognitionResult | None = None,
    page_context_hash: str,
    upstream_hash: str,
    confirmed_owner=None,
) -> PageAttributeAdmission:
    """Admit output against independently pinned page and recognition identities."""
    if len(raw) > MAX_RESPONSE_BYTES:
        return PageAttributeAdmission(
            output_text=None,
            fatal=(ValidationIssue(category="CAPACITY", error_type="response_byte_limit"),),
        )
    fatal = None
    if confirmed_owner is not None:
        if upstream is not None or contract_hash(confirmed_owner) != upstream_hash:
            return PageAttributeAdmission(
                output_text=raw,
                fatal=(
                    ValidationIssue(
                        category="CROSS_FIELD", error_type="upstream_identity_mismatch"
                    ),
                ),
            )
        equipment = {confirmed_owner.local_ref: confirmed_owner.decision.registry_type}
        return _admit_envelope(raw, page_context_hash, upstream_hash, equipment, direct=True)
    try:
        upstream = ImageRecognitionResult.model_validate(upstream)
    except ValidationError:
        fatal = "upstream_identity_mismatch"
    else:
        if upstream.page_context_hash != page_context_hash:
            fatal = "page_identity_mismatch"
        elif contract_hash(upstream) != upstream_hash:
            fatal = "upstream_identity_mismatch"
    if fatal:
        return PageAttributeAdmission(
            output_text=raw, fatal=(ValidationIssue(category="CROSS_FIELD", error_type=fatal),)
        )
    equipment = {item.local_ref: item.registry_type for item in upstream.equipment}
    return _admit_envelope(raw, page_context_hash, upstream_hash, equipment, direct=False)


def _admit_envelope(raw, page_context_hash, upstream_hash, equipment, *, direct):
    try:
        decoded = read_response_json(raw)
    except ResponseNestingLimit:
        return PageAttributeAdmission(
            output_text=raw,
            fatal=(ValidationIssue(category="CAPACITY", error_type="response_nesting_limit"),),
        )
    except (ValueError, RecursionError):
        return PageAttributeAdmission(
            output_text=raw,
            fatal=(ValidationIssue(category="JSON", error_type="invalid_json_structure"),),
        )
    try:
        envelope = (DirectAttributeEnvelope if direct else PageAttributeEnvelope).model_validate(
            decoded
        )
        if direct:
            for item in envelope.discrepancies:
                _validate_persistable_strings(item.detail)
    except ValidationError as error:
        return PageAttributeAdmission(
            output_text=raw, fatal=validation_issues(error, attributes=True)
        )
    except ValueError:
        return PageAttributeAdmission(
            output_text=raw,
            fatal=(ValidationIssue(category="SCHEMA", error_type="schema_invalid"),),
        )
    admitted = []
    rejected = []
    for index, item in enumerate(envelope.assertions):
        try:
            admitted.append(_admit_claim(item, index + 1, equipment, direct=direct))
            continue
        except AssertionRejected as error:
            issues = (error.issue,)
        except ValidationError as error:
            issues = validation_issues(error)
        except ValueError:
            issues = (ValidationIssue(category="SCHEMA", error_type="schema_invalid"),)
        rejected.append(
            RejectedAssertion(
                "assertions",
                index,
                None,
                tuple(
                    issue.model_copy(update={"path": ("assertions", index, *issue.path)[:8]})
                    for issue in issues
                ),
            )
        )
    extra = {}
    if direct:
        extra["discrepancies"] = tuple(
            AdmittedDirectDiscrepancy(
                kind=item.kind,
                detail=item.detail,
                evidence=_locators(item.evidence, "discrepancies", index, "evidence"),
            )
            for index, item in enumerate(envelope.discrepancies)
        )
        if envelope.equipment_tag is not None:
            try:
                tag = DirectTagEnvelope.model_validate(envelope.equipment_tag)
                extra["equipment_tag"] = AdmittedDirectTag(
                    tag=tag.tag, evidence=_locators(tag.evidence, "equipment_tag", "evidence")
                )
            except ValueError:
                extra["equipment_tag_issue"] = ValidationIssue(
                    category="SCHEMA", error_type="invalid_equipment_tag", path=("equipment_tag",)
                )
    result_type = DirectAttributeResult if direct else PageAttributeResult
    return PageAttributeAdmission(
        output_text=raw,
        received=len(envelope.assertions),
        rejected=tuple(rejected),
        result=result_type(
            **extra,
            page_context_hash=page_context_hash,
            upstream_hash=upstream_hash,
            assertions=tuple(admitted),
        ),
    )
