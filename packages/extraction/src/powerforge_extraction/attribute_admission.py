"""Bounded Stage 2 envelope admission and assertion quarantine."""

import json
from dataclasses import dataclass, field, replace
from hashlib import sha256

from pydantic import Field, TypeAdapter, ValidationError

from powerforge_ai.extraction import ValidationIssue
from powerforge_engineering_model.errors import EngineeringModelError, UnknownAttribute
from powerforge_engineering_model.registry import get_attribute_definition, supported_input_units
from powerforge_extraction.compact_output import (
    OUTPUT_VERSION,
    PROVIDER_NAMES,
    CompactExtracted,
    CompactInferred,
    CompactUnmapped,
    expand_assertion,
)
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.response_diagnostics import (
    ResponseNestingLimit,
    read_response_json,
    validation_issues,
)
from powerforge_extraction.server_owned_output import (
    RAW_RECEIVE_LIMIT,
    SERVER_OWNED_OUTPUT_VERSION,
    assertion_ref,
)
from powerforge_extraction.stage_contracts import (
    ATTRIBUTE_VERSION,
    MAX_ATTRIBUTE_ASSERTIONS,
    MAX_CITATIONS,
    MAX_RAW_ASSERTIONS,
    MAX_RESPONSE_BYTES,
    OWNER_CARDINALITY,
    AdmittedAttributeAssertion,
    AdmittedCalculationInput,
    AttributeLocatorDecision,
    AttributeProviderAssertion,
    AttributeRequest,
    AttributeResponse,
    CanonicalAttributeValue,
    ClaimLocator,
    Contract,
    DefinitionRef,
    ImageRecognitionResult,
    InferredAssertion,
    PageAttributeResult,
    RawUnmappedAssertion,
    Ref,
    RegistryAssertion,
    SourceSupport,
    contract_hash,
)
from powerforge_extraction.unit_notation import matches_proposal
from powerforge_extraction.value_proposal import (
    canonical_registry_scalar,
    normalize_canonical_scalar,
)

_REF = TypeAdapter(Ref)


class AttributeEnvelope(Contract):
    attributes: list[object] = Field(max_length=MAX_ATTRIBUTE_ASSERTIONS)
    raw_unmapped: list[object] = Field(max_length=MAX_RAW_ASSERTIONS)


class BoundedAttributeEnvelope(AttributeEnvelope):
    raw_unmapped: list[object] = Field(max_length=RAW_RECEIVE_LIMIT)


@dataclass(frozen=True)
class RejectedAssertion:
    collection: str
    index: int
    local_ref: str | None
    issues: tuple[ValidationIssue, ...]


@dataclass(frozen=True)
class AttributeAdmission:
    received: int | None = None
    result: AttributeResponse | None = None
    rejected: tuple[RejectedAssertion, ...] = ()
    fatal: tuple[ValidationIssue, ...] = ()
    overflow_indices: tuple[int, ...] = ()

    @property
    def accepted(self):
        if self.received is None:
            return None
        return (len(self.result.attributes) + len(self.result.raw_unmapped)) if self.result else 0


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


def admit_attributes(request: AttributeRequest, raw: bytes) -> AttributeAdmission:
    if len(raw) > MAX_RESPONSE_BYTES:
        return AttributeAdmission(
            fatal=(ValidationIssue(category="CAPACITY", error_type="response_byte_limit"),)
        )
    try:
        value = read_response_json(raw)
    except (ValueError, RecursionError):
        return AttributeAdmission(
            fatal=(ValidationIssue(category="JSON", error_type="invalid_json_structure"),)
        )
    compact = request.output_version == OUTPUT_VERSION
    server_owned = compact or request.output_version == SERVER_OWNED_OUTPUT_VERSION
    try:
        envelope = (BoundedAttributeEnvelope if server_owned else AttributeEnvelope).model_validate(
            value
        )
    except ValidationError as error:
        return AttributeAdmission(fatal=validation_issues(error))
    items = [
        (group, index, item)
        for group in ("attributes", "raw_unmapped")
        for index, item in enumerate(getattr(envelope, group))
    ]
    received = len(items)
    refs = set()
    identified = []
    for group, index, item in items:
        if server_owned:
            identified.append((group, index, item, assertion_ref(group, index)))
            continue
        try:
            ref = (
                _REF.validate_python(item.get("local_ref"), strict=True)
                if isinstance(item, dict)
                else None
            )
        except ValidationError:
            ref = None
        if ref is not None and ref in refs:
            return AttributeAdmission(
                received=received,
                fatal=(
                    ValidationIssue(
                        category="CROSS_FIELD",
                        error_type="duplicate_reference",
                        path=(group, index, "local_ref"),
                    ),
                ),
            )
        if ref is not None:
            refs.add(ref)
        identified.append((group, index, item, ref))

    attributes = []
    raw_unmapped = []
    rejected = []
    overflow = []
    for group, index, item, ref in identified:
        path = (group, index)
        try:
            if not isinstance(item, dict):
                issues = (ValidationIssue(category="SCHEMA", error_type="model_type", path=path),)
            elif server_owned and not compact and "local_ref" in item:
                issues = (
                    ValidationIssue(
                        category="SCHEMA", error_type="extra_forbidden", path=(*path, "*")
                    ),
                )
            elif group == "attributes" and item.get("origin") not in ("INFERRED", "EXTRACTED"):
                issues = (
                    ValidationIssue(
                        category="SCHEMA", error_type="literal_error", path=(*path, "origin")
                    ),
                )
            else:
                model = (
                    RawUnmappedAssertion
                    if group == "raw_unmapped"
                    else InferredAssertion
                    if item["origin"] == "INFERRED"
                    else RegistryAssertion
                )
                if compact:
                    compact_model = {
                        RawUnmappedAssertion: CompactUnmapped,
                        InferredAssertion: CompactInferred,
                        RegistryAssertion: CompactExtracted,
                    }[model]
                    compact_item = compact_model.model_validate_json(
                        json.dumps(item, allow_nan=False)
                    )
                    item = expand_assertion(compact_item, ref)
                elif server_owned:
                    item = {"local_ref": ref, **item}
                # JSON mode preserves strict tuple and exact-decimal wire semantics.
                assertion = model.model_validate_json(json.dumps(item, allow_nan=False))
                _validate_persistable_strings(assertion.model_dump(mode="json"))
                if group == "raw_unmapped":
                    if server_owned and len(raw_unmapped) == MAX_RAW_ASSERTIONS:
                        overflow.append(index)
                    else:
                        raw_unmapped.append(assertion)
                else:
                    attributes.append(assertion)
                continue
        except ValidationError as error:
            issues = tuple(
                issue.model_copy(
                    update={
                        "path": (
                            *path,
                            *(
                                tuple(PROVIDER_NAMES.get(part, part) for part in issue.path)
                                if compact
                                else issue.path
                            ),
                        )[:8]
                    }
                )
                for issue in validation_issues(error)
            )
        except ValueError:
            issues = (ValidationIssue(category="SCHEMA", error_type="schema_invalid", path=path),)
        rejected.append(RejectedAssertion(group, index, ref, issues))
    admission = AttributeAdmission(
        received=received, rejected=tuple(rejected), overflow_indices=tuple(overflow)
    )
    if items and len(rejected) == len(items):
        return replace(
            admission,
            fatal=(ValidationIssue(category="SCHEMA", error_type="all_assertions_quarantined"),),
        )
    return replace(
        admission,
        result=AttributeResponse(
            version=ATTRIBUTE_VERSION,
            stage="ATTRIBUTE_EXTRACTION",
            page_context_hash=request.page_context_hash,
            upstream_hash=request.upstream_hash,
            attributes=tuple(attributes),
            raw_unmapped=tuple(raw_unmapped),
        ),
    )


class PageAttributeEnvelope(Contract):
    assertions: list[object] = Field(max_length=MAX_ATTRIBUTE_ASSERTIONS)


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
        canonical_registry_scalar(claim.proposal, kind, definition)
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
    for (kind, definition), (scalar, failure) in zip(definitions, checks, strict=True):
        if failure or (definition.canonical_unit is not None and claim.proposal.unit is None):
            continue
        try:
            normalize_canonical_scalar(kind, definition, scalar, claim.proposal.unit)
        except (EngineeringModelError, ValueError):
            raise AssertionRejected(
                "registry_proposal_value", "proposal", "value", category="FIELD_CONSTRAINT"
            ) from None
    return checks[0][0] if len(definitions) == 1 else None


@dataclass(frozen=True)
class BoundAttributeSupport:
    """Server-only evidence assessment for an admitted assertion on its pinned source.

    The source verifier establishes semantic applicability, locator reliability and
    attribution independently. A valid provider box alone establishes none of them.
    Locator ordinals are one-based within the assertion or the named input.
    """

    binding_sha256: str
    source_locators: tuple[int, ...]
    owner_refs: tuple[str, ...]
    input_locators: tuple[tuple[int, int], ...] = ()
    unit_supported: bool = False
    literal_units: tuple[str, ...] = ()
    source_support: SourceSupport = "UNVERIFIED"
    unresolved_condition: bool = False
    competing_claim: bool = False


def attribute_support_binding(result, assertion):
    return identity_hash(
        {
            "page_context_hash": result.page_context_hash,
            "upstream_hash": result.upstream_hash,
            "assertion": assertion.model_dump(mode="json"),
        }
    )


def _usable_ordinals(decisions):
    return {item.ordinal for item in decisions if item.locator is not None}


def _assessment(claim, definitions, scalar, evidence, inputs, support=None):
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
        if definition.canonical_unit is not None and proposal.unit is None:
            reasons.append("UNIT_MISSING")
        elif (
            definition.canonical_unit is not None
            and support
            and any(
                not matches_proposal(
                    unit,
                    proposal.unit,
                    supported_input_units(kind, definition.key),
                )
                for unit in support.literal_units
            )
        ):
            reasons.append("UNIT_AMBIGUOUS")
        elif definition.canonical_unit is not None and (not support or not support.unit_supported):
            reasons.append("UNIT_UNVERIFIED")
        else:
            value = normalize_canonical_scalar(kind, definition, scalar, proposal.unit)
            if value is None:
                reasons.append("INEXACT_CONVERSION")
            else:
                normalized = CanonicalAttributeValue(
                    value_type=definition.value_type, value=value, unit=definition.canonical_unit
                )
    has_locator = bool(_usable_ordinals(evidence)) or any(
        _usable_ordinals(item.evidence) for item in inputs
    )
    if not has_locator:
        reasons.append("INSUFFICIENT_LOCATOR")
    if not support:
        reasons.append("UNVERIFIED_SOURCE_CONTEXT")
    if (
        claim.owner_mode not in {"INDIVIDUAL", "SHARED"}
        or not support
        or set(support.owner_refs) != set(claim.owner_refs)
    ):
        reasons.append("UNRESOLVED_OWNER")
    if claim.disposition != "SPECIFIED":
        reasons.append("UNSUPPORTED_DISPOSITION")
    if source_support == "TEXT_MISMATCH":
        reasons.append("SOURCE_MISMATCH")
    if support and support.unresolved_condition:
        reasons.append("UNRESOLVED_CONDITION")
    if support and support.competing_claim:
        reasons.append("COMPETING_CLAIM")
    if claim.origin == "CALCULATED" and (
        any(item.uncertain for item in inputs)
        or not support
        or {index for index, _ in support.input_locators} != set(range(1, len(inputs) + 1))
    ):
        reasons.append("UNCERTAIN_DERIVATION")
    return {
        "normalization": "NORMALIZED" if normalized is not None else "UNRESOLVED",
        "canonical_value": normalized,
        "source_support": source_support,
        "reconciliation_eligibility": "REVIEW_ONLY" if reasons else "RECONCILIATION_ELIGIBLE",
        "review_reasons": tuple(reasons),
    }


def assess_attribute_support(result, assertion, support):
    """Apply independently established source support without mutating admission."""
    if assertion not in result.assertions or support.binding_sha256 != attribute_support_binding(
        result, assertion
    ):
        raise ValueError("Source assessment does not bind to the admitted assertion")
    input_locators = {
        (index, ordinal)
        for index, item in enumerate(assertion.inputs, 1)
        for ordinal in _usable_ordinals(item.evidence)
    }
    if (
        (not support.source_locators and not support.input_locators)
        or not set(support.source_locators) <= _usable_ordinals(assertion.evidence)
        or not set(support.input_locators) <= input_locators
        or not set(support.owner_refs) <= set(assertion.owner_refs)
        or (assertion.origin != "EXTRACTED" and support.source_support != "UNVERIFIED")
    ):
        raise ValueError("Source assessment references ineligible support")
    definitions = tuple(
        (ref.equipment_type, get_attribute_definition(ref.equipment_type, ref.attribute_key))
        for ref in assertion.definitions
    )
    scalar = _validate_claim(assertion, definitions)
    return AdmittedAttributeAssertion.model_validate(
        {
            **dict(assertion),
            **_assessment(
                assertion, definitions, scalar, assertion.evidence, assertion.inputs, support
            ),
        }
    )


def _admit_claim(item, ordinal, equipment):
    stripped, groups = _separate_locators(item)
    # Use strict JSON mode for tuples and reject fractional numbers without
    # coercing them to ints or decimal strings.
    claim = AttributeProviderAssertion.model_validate_json(json.dumps(stripped, allow_nan=False))
    _validate_persistable_strings(claim.model_dump(mode="json"))
    definitions = _definitions(claim, equipment)
    scalar = _validate_claim(claim, definitions)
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
        **_assessment(claim, definitions, scalar, values["evidence"], values["inputs"]),
    )


def admit_page_attributes(
    raw: bytes, *, upstream: ImageRecognitionResult, page_context_hash: str, upstream_hash: str
) -> PageAttributeAdmission:
    """Admit output against independently pinned page and recognition identities."""
    if len(raw) > MAX_RESPONSE_BYTES:
        return PageAttributeAdmission(
            output_text=None,
            fatal=(ValidationIssue(category="CAPACITY", error_type="response_byte_limit"),),
        )
    fatal = None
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
        envelope = PageAttributeEnvelope.model_validate(decoded)
    except ValidationError as error:
        return PageAttributeAdmission(
            output_text=raw, fatal=validation_issues(error, attributes=True)
        )
    equipment = {item.local_ref: item.registry_type for item in upstream.equipment}
    admitted = []
    rejected = []
    for index, item in enumerate(envelope.assertions):
        try:
            admitted.append(_admit_claim(item, index + 1, equipment))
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
    return PageAttributeAdmission(
        output_text=raw,
        received=len(envelope.assertions),
        rejected=tuple(rejected),
        result=PageAttributeResult(
            page_context_hash=page_context_hash,
            upstream_hash=upstream_hash,
            assertions=tuple(admitted),
        ),
    )
