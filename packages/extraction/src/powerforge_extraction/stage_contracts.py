"""Wire contracts for page-scoped equipment recognition and attribute extraction."""

import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    Field,
    StringConstraints,
    model_validator,
)

from powerforge_ai.extraction import ValidationIssue
from powerforge_engineering_model.enums import EquipmentType
from powerforge_engineering_model.extraction_descriptions import (
    EQUIPMENT_DESCRIPTIONS,
    EQUIPMENT_EXTRACTION_GUIDANCE,
)
from powerforge_engineering_model.registry import (
    get_equipment_definition,
    list_equipment_definitions,
    supported_input_units,
)
from powerforge_engineering_model.registry_v1 import REGISTRY
from powerforge_extraction.contract_base import Contract, Hash
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.recognition import MAX_LOCATORS as MAX_RECOGNITION_LOCATORS
from powerforge_extraction.recognition import VERSION as RECOGNITION_VERSION
from powerforge_extraction.recognition import ImageRecognitionResult, RecognitionRegion
from powerforge_extraction.unit_notation import SCALAR
from powerforge_provenance.layout_observations import SpatialLayout
from powerforge_provenance.spatial_sources import PageOwner

ATTRIBUTE_PAGE_INPUT_VERSION = "attribute-page-image-v1"
MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_RESPONSE_BYTES = 512 * 1024
MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_IMAGE_PIXELS = 24_000_000
MAX_CITATIONS = 12
MAX_ATTRIBUTE_ASSERTIONS = 512

Stage = Literal["EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"]
Role = Literal["EQUIPMENT", "TAG", "LABEL", "HEADER", "VALUE", "UNIT", "QUALIFIER", "CONTEXT"]
Association = Literal["ASSERTED", "UNCERTAIN", "UNASSIGNED"]
AttributeOrigin = Literal["EXTRACTED", "INFERRED"]
InferenceBasis = Literal["DOCUMENT_CONTEXT", "EQUIPMENT_CHARACTERISTICS", "ENGINEERING_KNOWLEDGE"]
Ref = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,96}$")]
Raw = Annotated[str, StringConstraints(min_length=1, max_length=2048)]
DecimalLiteral = Annotated[str, StringConstraints(max_length=128, pattern=rf"^{SCALAR.pattern}$")]
Short = Annotated[str, StringConstraints(min_length=1, max_length=256)]


# Stored pre-cutover representation consumed by Documents and the Debugger until C.
class AlternateRepresentation(Contract):
    value: DecimalLiteral
    unit: Annotated[str, StringConstraints(min_length=1, max_length=256, pattern=r"\S")]


class ReadingText(Contract):
    reading_ref: Ref
    text: Raw
    modality: Literal["NATIVE_PDF", "OCR"]
    alternate_texts: Annotated[tuple[Raw, ...], Field(max_length=7)]


class PinnedPageContext(Contract):
    owner: PageOwner
    source_sha256: Hash
    page_image_id: UUID
    image_sha256: Hash
    image_bytes: int = Field(gt=0, le=MAX_IMAGE_BYTES)
    image_width: int = Field(gt=0)
    image_height: int = Field(gt=0)
    preparation_sha256: Hash
    layout_sha256: Hash
    layout: SpatialLayout
    readings: tuple[ReadingText, ...]


class EquipmentDefinitionView(Contract):
    key: EquipmentType
    name: Short
    description: Short


class AttributeDefinitionView(Contract):
    equipment_type: EquipmentType
    key: Ref
    name: Short
    required: bool
    value_type: Literal["NUMBER", "INTEGER", "TEXT", "BOOLEAN", "ENUM"]
    canonical_unit: Short | None
    supported_units: tuple[Short, ...]
    allowed_values: tuple[Short, ...]
    notes: Raw | None


class ImageRecognitionRequest(Contract):
    """Server-only source binding for the image sent to recognition."""

    version: Literal[RECOGNITION_VERSION] = RECOGNITION_VERSION
    stage: Literal["EQUIPMENT_RECOGNITION"] = "EQUIPMENT_RECOGNITION"
    registry_version: str
    page_context_hash: Hash
    page: PinnedPageContext


class NoEligibleAttributes(Contract):
    version: Literal["attribute-assertions-v1"]
    stage: Literal["ATTRIBUTE_EXTRACTION"]
    outcome: Literal["NO_ELIGIBLE_ATTRIBUTES"]
    page_context_hash: Hash
    upstream_hash: Hash
    provider_calls: Literal[0]


def equipment_catalog() -> tuple[EquipmentDefinitionView, ...]:
    return tuple(
        EquipmentDefinitionView(
            key=item.key, name=item.display_name, description=EQUIPMENT_DESCRIPTIONS[item.key]
        )
        for item in sorted(list_equipment_definitions(), key=lambda item: item.key)
    )


def attribute_catalog(
    upstream: ImageRecognitionResult,
) -> tuple[AttributeDefinitionView, ...]:
    return attribute_catalog_for_types({item.registry_type for item in upstream.equipment})


def attribute_catalog_for_types(
    equipment_types: set[EquipmentType],
) -> tuple[AttributeDefinitionView, ...]:
    return tuple(
        AttributeDefinitionView(
            equipment_type=key,
            key=attribute.key,
            name=attribute.display_name,
            required=attribute.required,
            value_type=attribute.value_type.value,
            canonical_unit=attribute.canonical_unit,
            supported_units=supported_input_units(key, attribute.key),
            allowed_values=attribute.allowed_values,
            notes=attribute.notes,
        )
        for key in sorted(equipment_types)
        for attribute in sorted(get_equipment_definition(key).attributes, key=lambda item: item.key)
    )


def consolidated_catalog(definitions: tuple[AttributeDefinitionView, ...]) -> dict:
    catalog = {"attribute_catalog": [item.model_dump(mode="json") for item in definitions]}
    types = {item.equipment_type for item in definitions}
    guidance = {key: value for key, value in EQUIPMENT_EXTRACTION_GUIDANCE.items() if key in types}
    if guidance:
        catalog["equipment_extraction_guidance"] = guidance
    return catalog


def stage_schema_version(stage: Stage) -> str:
    return RECOGNITION_VERSION if stage == "EQUIPMENT_RECOGNITION" else ATTRIBUTE_ASSERTIONS_VERSION


def contract_hash(value: Contract) -> str:
    return identity_hash(value.model_dump(mode="json"))


def validate_request(
    request: "PageAttributeRequest | ImageRecognitionRequest",
    *,
    expected_owner: PageOwner,
) -> None:
    """Compare request ownership with the coordinator's authorized run/page binding."""
    page = request.page
    if page.owner != expected_owner or page.layout.owner != expected_owner:
        raise ValueError("Page ownership differs from the authorized run/page binding")
    reading_refs = [item.reading_ref for item in page.readings]
    if (
        page.image_width * page.image_height > MAX_IMAGE_PIXELS
        or reading_refs != [item.ref for item in page.layout.readings]
        or any(
            len(item.alternate_texts) != len(reading.members) - 1
            for item, reading in zip(page.readings, page.layout.readings, strict=True)
        )
        or page.preparation_sha256 != page.layout.prepared.manifest_sha256
        or page.layout_sha256 != page.layout.identity_hash
        or contract_hash(page) != request.page_context_hash
        or request.registry_version != REGISTRY.registry_version
        or (
            isinstance(request, ImageRecognitionRequest)
            and len(canonical_json(request.model_dump(mode="json")).encode()) > MAX_REQUEST_BYTES
        )
    ):
        raise ValueError("Page projection, registry identity or request capacity mismatch")
    if isinstance(request, PageAttributeRequest) and (
        request.upstream.page_context_hash != request.page_context_hash
        or contract_hash(request.upstream) != request.upstream_hash
        or not request.attribute_catalog
        or request.attribute_catalog != attribute_catalog(request.upstream)
    ):
        raise ValueError("Attribute prerequisite or catalog mismatch")


ATTRIBUTE_ASSERTIONS_VERSION = "attribute-assertions-v1"
ATTRIBUTE_PUBLICATION_VERSION = "attribute-publication-v1"
CANONICAL_NUMBER_PATTERN = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")


class PageAttributeRequest(Contract):
    version: Literal["attribute-assertions-v1"] = ATTRIBUTE_ASSERTIONS_VERSION
    stage: Literal["ATTRIBUTE_EXTRACTION"] = "ATTRIBUTE_EXTRACTION"
    page_context_hash: Hash
    page: PinnedPageContext
    registry_version: str
    upstream_hash: Hash
    upstream: ImageRecognitionResult
    attribute_catalog: tuple[AttributeDefinitionView, ...]


CanonicalOrigin = Literal["EXTRACTED", "CALCULATED", "INFERRED"]
OwnerMode = Literal["INDIVIDUAL", "SHARED", "UNCERTAIN", "UNASSIGNED"]
Disposition = Literal[
    "SPECIFIED", "PROVISIONAL", "ALTERNATIVE", "REQUESTED_MODIFICATION", "REVIEW_COMMENT"
]
ClaimRef = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"\S")]
ClaimText = Annotated[str, StringConstraints(min_length=1, max_length=4096, pattern=r"\S")]
ClaimUnit = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"\S")]
ClaimNote = Annotated[str, StringConstraints(min_length=1, max_length=512, pattern=r"\S")]
ClaimValue = ClaimText | int | bool
SourceSupport = Literal["TEXT_MATCH", "TEXT_MISMATCH", "UNVERIFIED"]
LocatorOrdinal = Annotated[int, Field(ge=1, le=MAX_CITATIONS)]


class ClaimProposal(Contract):
    value: ClaimValue
    unit: ClaimUnit | None


class ClaimSource(Contract):
    kind: Literal["LITERAL", "DEPICTED"]
    expression: ClaimText


class ClaimLocator(Contract):
    region: RecognitionRegion | None
    whole_page_basis: ClaimNote | None

    @model_validator(mode="after")
    def one_location(self):
        if (self.region is None) == (self.whole_page_basis is None):
            raise ValueError("Exactly one locator is required")
        return self


class CalculationInput(Contract):
    name: ClaimRef
    value: ClaimValue
    unit: ClaimUnit | None
    origin: CanonicalOrigin
    uncertain: bool


class ProviderCalculationInput(CalculationInput):
    evidence: tuple[ClaimLocator, ...] = Field(max_length=MAX_CITATIONS)


OWNER_CARDINALITY = {
    "INDIVIDUAL": (1, 1),
    "SHARED": (2, 16),
    "UNCERTAIN": (1, 16),
    "UNASSIGNED": (0, 0),
}


class AttributeClaim(Contract):
    attribute_key: ClaimRef
    owner_mode: OwnerMode
    owner_refs: tuple[ClaimRef, ...] = Field(max_length=16)
    origin: CanonicalOrigin
    proposal: ClaimProposal | None
    source: ClaimSource | None
    condition: ClaimNote | None
    disposition: Disposition
    rationale: ClaimNote | None

    def has_valid_origin(self, inputs):
        if self.owner_mode == "UNASSIGNED" and self.source is None:
            return False
        if self.origin == "EXTRACTED":
            return self.source is not None and not inputs
        return (
            self.proposal is not None
            and self.rationale is not None
            and bool(inputs) == (self.origin == "CALCULATED")
        )


class AttributeProviderAssertion(AttributeClaim):
    inputs: tuple[ProviderCalculationInput, ...] = Field(max_length=8)
    evidence: tuple[ClaimLocator, ...] = Field(max_length=MAX_CITATIONS)


class PageAttributeProviderResponse(Contract):
    assertions: tuple[AttributeProviderAssertion, ...] = Field(max_length=MAX_ATTRIBUTE_ASSERTIONS)


class AttributeLocatorDecision(Contract):
    ordinal: LocatorOrdinal
    locator: ClaimLocator | None
    issue: ValidationIssue | None

    @model_validator(mode="after")
    def one_decision(self):
        if (self.locator is None) == (self.issue is None):
            raise ValueError("Exactly one locator decision is required")
        return self


class AdmittedCalculationInput(CalculationInput):
    evidence: tuple[AttributeLocatorDecision, ...] = Field(max_length=MAX_CITATIONS)


class DefinitionRef(Contract):
    equipment_type: EquipmentType
    attribute_key: ClaimRef


class CanonicalAttributeValue(ClaimProposal):
    value_type: Literal["NUMBER", "INTEGER", "TEXT", "BOOLEAN", "ENUM"]

    @model_validator(mode="after")
    def check_carrier(self):
        value = self.value
        if self.value_type == "NUMBER":
            valid = isinstance(value, str) and CANONICAL_NUMBER_PATTERN.fullmatch(value)
        elif self.value_type == "INTEGER":
            valid = type(value) is int and -(2**63) <= value < 2**63
        elif self.value_type == "BOOLEAN":
            valid = type(value) is bool and self.unit is None
        else:
            valid = isinstance(value, str) and self.unit is None and value == value.strip()
        if not valid:
            raise ValueError("Invalid canonical value carrier")
        return self


ReviewReason = Literal[
    "LITERAL_ONLY",
    "UNIT_MISSING",
    "UNIT_UNVERIFIED",
    "UNIT_AMBIGUOUS",
    "INEXACT_CONVERSION",
    "SOURCE_MISMATCH",
    "INSUFFICIENT_LOCATOR",
    "UNRESOLVED_OWNER",
    "UNRESOLVED_DEFINITION",
    "UNRESOLVED_CONDITION",
    "UNSUPPORTED_DISPOSITION",
    "UNVERIFIED_SOURCE_CONTEXT",
    "UNCERTAIN_DERIVATION",
    "COMPETING_CLAIM",
    "SUPPORT_BUDGET_EXHAUSTED",
]


class AttributeWitness(Contract):
    locator_ordinal: LocatorOrdinal
    reading_refs: tuple[ClaimRef, ...] = Field(min_length=1, max_length=24)
    owner_ref: ClaimRef | None
    recognition_locator_ordinal: Annotated[int, Field(ge=1, le=MAX_RECOGNITION_LOCATORS + 1)] | None

    @model_validator(mode="after")
    def validate_anchor(self):
        if (self.owner_ref is None) != (self.recognition_locator_ordinal is None):
            raise ValueError("A corroborated owner must have a recognition locator")
        return self


class AttributeSupportTrace(Contract):
    binding_sha256: Hash
    witnesses: tuple[AttributeWitness, ...] = Field(max_length=MAX_CITATIONS)
    supported_owners: tuple[ClaimRef, ...] = Field(max_length=16)
    competing_refs: tuple[ClaimRef, ...] = Field(max_length=MAX_CITATIONS)


class AdmittedAttributeAssertion(AttributeClaim):
    model_config = {"revalidate_instances": "always"}

    local_ref: Annotated[str, StringConstraints(pattern=r"^attribute-[1-9][0-9]{0,2}$")]
    ordinal: Annotated[int, Field(ge=1, le=MAX_ATTRIBUTE_ASSERTIONS)]
    inputs: tuple[AdmittedCalculationInput, ...] = Field(max_length=8)
    evidence: tuple[AttributeLocatorDecision, ...] = Field(max_length=MAX_CITATIONS)
    locator_count: int = Field(ge=0, le=MAX_RESPONSE_BYTES)
    locator_overflow: bool
    definitions: tuple[DefinitionRef, ...]
    definition_compatibility: Literal["APPLICABLE", "UNRESOLVED"]
    normalization: Literal["NORMALIZED", "UNRESOLVED"]
    canonical_value: CanonicalAttributeValue | None
    source_support: SourceSupport
    reconciliation_eligibility: Literal["RECONCILIATION_ELIGIBLE", "REVIEW_ONLY"]
    review_reasons: tuple[ReviewReason, ...] = Field(max_length=16)
    support_trace: AttributeSupportTrace | None = None

    @model_validator(mode="after")
    def check_projections(self):
        locators = (self.evidence, *(item.evidence for item in self.inputs))
        stored_count = sum(map(len, locators))
        minimum, maximum = OWNER_CARDINALITY[self.owner_mode]
        if (
            not minimum <= len(self.owner_refs) <= maximum
            or len(set(self.owner_refs)) != len(self.owner_refs)
            or not self.has_valid_origin(self.inputs)
            or self.origin != "EXTRACTED"
            and self.source_support != "UNVERIFIED"
            or self.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"
            and (
                self.owner_mode not in {"INDIVIDUAL", "SHARED"}
                or self.disposition != "SPECIFIED"
                or self.canonical_value is None
                or self.definition_compatibility != "APPLICABLE"
                or self.source_support == "TEXT_MISMATCH"
                or not any(decision.locator for group in locators for decision in group)
                or any(item.uncertain for item in self.inputs)
            )
            or len({item.equipment_type for item in self.definitions}) != len(self.definitions)
            or self.local_ref != f"attribute-{self.ordinal}"
            or self.locator_overflow != (self.locator_count > MAX_CITATIONS)
            or stored_count != (0 if self.locator_overflow else self.locator_count)
            or any(
                item.ordinal != position
                for group in locators
                for position, item in enumerate(group, 1)
            )
            or not self.definitions
            or any(item.attribute_key != self.attribute_key for item in self.definitions)
            or (self.definition_compatibility == "APPLICABLE") != (len(self.definitions) == 1)
            or (self.canonical_value is not None) != (self.normalization == "NORMALIZED")
            or bool(self.review_reasons) != (self.reconciliation_eligibility == "REVIEW_ONLY")
        ):
            raise ValueError("Inconsistent canonical assertion projection")
        return self


class PageAttributeResult(Contract):
    version: Literal["attribute-assertions-v1"] = ATTRIBUTE_ASSERTIONS_VERSION
    stage: Literal["ATTRIBUTE_EXTRACTION"] = "ATTRIBUTE_EXTRACTION"
    page_context_hash: Hash
    upstream_hash: Hash
    assertions: tuple[AdmittedAttributeAssertion, ...] = Field(max_length=MAX_ATTRIBUTE_ASSERTIONS)

    @model_validator(mode="after")
    def require_response_order(self):
        ordinals = [item.ordinal for item in self.assertions]
        if ordinals != sorted(set(ordinals)):
            raise ValueError("Assertions must retain unique provider ordinals in order")
        return self
