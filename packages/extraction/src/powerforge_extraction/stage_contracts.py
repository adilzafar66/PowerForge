"""Wire contracts for page-scoped equipment recognition and attribute extraction."""

from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    WithJsonSchema,
    field_validator,
)
from pydantic_core import PydanticCustomError

from powerforge_ai.extraction import ResponseValidationFailure, ValidationIssue
from powerforge_engineering_model.enums import EquipmentType
from powerforge_engineering_model.extraction_descriptions import (
    ATTRIBUTE_DESCRIPTION_VERSION,
    ATTRIBUTE_DESCRIPTIONS,
    ATTRIBUTE_NOTES_VERSION,
    DESCRIPTION_VERSION,
    EQUIPMENT_DESCRIPTIONS,
    EQUIPMENT_EXTRACTION_GUIDANCE,
)
from powerforge_engineering_model.legacy_attribute_notes import LEGACY_ATTRIBUTE_NOTES
from powerforge_engineering_model.registry import (
    get_equipment_definition,
    list_equipment_definitions,
    supported_input_units,
)
from powerforge_engineering_model.registry_v1 import REGISTRY
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.unit_notation import SCALAR
from powerforge_provenance.layout_observations import SpatialLayout
from powerforge_provenance.spatial_base import ExactDecimal
from powerforge_provenance.spatial_sources import PageOwner
from powerforge_shared.config import AttributeInputVersion, AttributeOutputVersion

VERSION = "phase-6r-v1"
ATTRIBUTE_VERSION = "phase-6r-attributes-v7"
LEGACY_ATTRIBUTE_INPUT_VERSION = "compact-page-v1"
ATTRIBUTE_INPUT_VERSION = "compact-page-v2"
MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_RESPONSE_BYTES = 512 * 1024
MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_IMAGE_PIXELS = 24_000_000
MAX_ALTERNATE_REPRESENTATIONS = 4
MAX_CITATIONS = 12
MAX_ATTRIBUTE_ASSERTIONS = 512
MAX_RAW_ASSERTIONS = 16

Stage = Literal["EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"]
TagState = Literal["PRESENT", "ABSENT", "UNREADABLE", "AMBIGUOUS"]
Qualification = Literal[
    "INSTALLED", "PROPOSED", "FUTURE", "SPARE", "REFERENCE", "LEGEND_ONLY", "UNKNOWN"
]
Role = Literal["EQUIPMENT", "TAG", "LABEL", "HEADER", "VALUE", "UNIT", "QUALIFIER", "CONTEXT"]
Association = Literal["ASSERTED", "UNCERTAIN", "UNASSIGNED"]
AttributeOrigin = Literal["EXTRACTED", "INFERRED"]
InferenceBasis = Literal["DOCUMENT_CONTEXT", "EQUIPMENT_CHARACTERISTICS", "ENGINEERING_KNOWLEDGE"]
Ref = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,96}$")]
Hash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Raw = Annotated[str, StringConstraints(min_length=1, max_length=2048)]
AssertionValue = Annotated[str, StringConstraints(min_length=1, max_length=2048, pattern=r"\S")]
ProposedValue = AssertionValue | int | bool
DecimalLiteral = Annotated[str, StringConstraints(max_length=128, pattern=rf"^{SCALAR.pattern}$")]
Short = Annotated[str, StringConstraints(min_length=1, max_length=256)]
Quote = Annotated[str, StringConstraints(min_length=1, max_length=512)]
# Pydantic's default Decimal schema advertises fractional JSON numbers. The
# exact-decimal decoder accepts decimal strings and JSON integers on the wire.
ReportedCoordinate = Annotated[
    ExactDecimal,
    WithJsonSchema({"anyOf": [{"type": "string"}, {"type": "integer"}]}, mode="validation"),
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class ReadingCitation(Contract):
    kind: Literal["READING"]
    role: Role
    reading_ref: Ref
    quote: Quote | None


class QuoteCitation(Contract):
    kind: Literal["QUOTE"]
    role: Role
    quote: Quote


class ReportedRegion(Contract):
    x: ReportedCoordinate
    y: ReportedCoordinate
    width: ReportedCoordinate
    height: ReportedCoordinate


class VisualCitation(Contract):
    kind: Literal["VISUAL"]
    role: Role
    region: ReportedRegion
    reported_text: Quote | None


Citations = Annotated[
    tuple[ReadingCitation | QuoteCitation | VisualCitation, ...], Field(max_length=MAX_CITATIONS)
]


class EquipmentObservation(Contract):
    local_ref: Ref
    source_description: Raw
    registry_type: EquipmentType | None
    tag_state: TagState
    tag: Short | None
    qualification: Qualification
    raw_qualification: Short | None
    evidence: Citations


class AttributeAssertion(Contract):
    local_ref: Ref
    equipment_ref: Ref | None
    association: Association
    raw_label: Short | None
    raw_value: AssertionValue
    raw_unit: Short | None
    qualifiers: Annotated[tuple[Short, ...], Field(max_length=8)]
    value_form: Literal["SINGLE", "RANGE", "MULTIPLE", "QUALIFIED"]
    evidence: Citations


class AlternateRepresentation(Contract):
    value: DecimalLiteral
    unit: Annotated[str, StringConstraints(min_length=1, max_length=256, pattern=r"\S")]


class RegistryAssertion(AttributeAssertion):
    origin: Literal["EXTRACTED"]
    attribute_key: Ref
    proposed_value: ProposedValue | None
    proposed_unit: Short | None
    value_form: Literal["SINGLE", "RANGE", "MULTIPLE", "QUALIFIED", "EQUIVALENT_UNITS"]
    alternate_representations: Annotated[
        tuple[AlternateRepresentation, ...], Field(max_length=MAX_ALTERNATE_REPRESENTATIONS)
    ]

    @field_validator("alternate_representations")
    @classmethod
    def validate_value_form(cls, representations, info: ValidationInfo):
        form = info.data.get("value_form")
        if form is not None and (form == "EQUIVALENT_UNITS") != bool(representations):
            raise PydanticCustomError(
                "alternate_representations_mismatch",
                "Only EQUIVALENT_UNITS requires a nonempty alternate representations list",
            )
        return representations


class InferredAssertion(Contract):
    origin: Literal["INFERRED"]
    local_ref: Ref
    equipment_ref: Ref
    association: Literal["ASSERTED", "UNCERTAIN"]
    attribute_key: Ref
    proposed_value: ProposedValue
    proposed_unit: Short | None
    inference_explanation: Annotated[
        str, StringConstraints(min_length=1, max_length=512, strip_whitespace=True)
    ]
    inference_basis: InferenceBasis | None
    source_expression: Raw | None
    evidence: Citations


class RawUnmappedAssertion(AttributeAssertion):
    raw_label: Short
    display_label: Short | None


class RecognitionProviderResponse(Contract):
    equipment: Annotated[tuple[EquipmentObservation, ...], Field(max_length=128)]


class RecognitionResponse(RecognitionProviderResponse):
    version: Literal["phase-6r-v1"]
    stage: Literal["EQUIPMENT_RECOGNITION"]
    page_context_hash: Hash


class AttributeProviderResponse(Contract):
    attributes: Annotated[
        tuple[RegistryAssertion | InferredAssertion, ...],
        Field(max_length=MAX_ATTRIBUTE_ASSERTIONS),
    ]
    raw_unmapped: Annotated[tuple[RawUnmappedAssertion, ...], Field(max_length=MAX_RAW_ASSERTIONS)]


class AttributeResponse(AttributeProviderResponse):
    version: Literal[ATTRIBUTE_VERSION]
    stage: Literal["ATTRIBUTE_EXTRACTION"]
    page_context_hash: Hash
    upstream_hash: Hash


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
    extraction_guidance: Raw | None


class RecognitionRequest(Contract):
    version: Literal["phase-6r-v1"]
    stage: Literal["EQUIPMENT_RECOGNITION"]
    page_context_hash: Hash
    page: PinnedPageContext
    registry_version: str
    description_version: str
    equipment_catalog: tuple[EquipmentDefinitionView, ...]


class AttributeRequest(Contract):
    output_version: AttributeOutputVersion = Field(default="legacy-v7", exclude=True)
    input_version: AttributeInputVersion = Field(
        default=LEGACY_ATTRIBUTE_INPUT_VERSION, exclude=True
    )
    version: Literal[ATTRIBUTE_VERSION]
    stage: Literal["ATTRIBUTE_EXTRACTION"]
    page_context_hash: Hash
    page: PinnedPageContext
    registry_version: str
    attribute_description_version: str
    upstream_hash: Hash
    upstream: RecognitionResponse
    attribute_catalog: tuple[AttributeDefinitionView, ...]


class NoEligibleAttributes(Contract):
    version: Literal[ATTRIBUTE_VERSION]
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
    upstream: RecognitionResponse, version: str = ATTRIBUTE_DESCRIPTION_VERSION
) -> tuple[AttributeDefinitionView, ...]:
    types = {
        item.registry_type
        for item in upstream.equipment
        if item.registry_type is not None and item.qualification != "LEGEND_ONLY"
    }
    return attribute_catalog_for_types(types, version)


def attribute_catalog_for_types(
    equipment_types: set[EquipmentType], version: str
) -> tuple[AttributeDefinitionView, ...]:
    if version not in (ATTRIBUTE_DESCRIPTION_VERSION, ATTRIBUTE_NOTES_VERSION):
        raise ValueError("Unknown Stage 2 attribute guidance")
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
            notes=(
                attribute.notes
                if version == ATTRIBUTE_NOTES_VERSION
                else LEGACY_ATTRIBUTE_NOTES.get((key, attribute.key), attribute.notes)
            ),
            extraction_guidance=(
                ATTRIBUTE_DESCRIPTIONS.get(attribute.key)
                if version == ATTRIBUTE_DESCRIPTION_VERSION
                else None
            ),
        )
        for key in sorted(equipment_types)
        for attribute in sorted(get_equipment_definition(key).attributes, key=lambda item: item.key)
    )


def consolidated_catalog(definitions: tuple[AttributeDefinitionView, ...]) -> dict:
    catalog = {
        "attribute_catalog": [
            item.model_dump(mode="json", exclude={"extraction_guidance"}) for item in definitions
        ]
    }
    types = {item.equipment_type for item in definitions}
    guidance = {key: value for key, value in EQUIPMENT_EXTRACTION_GUIDANCE.items() if key in types}
    if guidance:
        catalog["equipment_extraction_guidance"] = guidance
    return catalog


def stage_schema_version(stage: Stage) -> str:
    from powerforge_extraction.recognition import VERSION as RECOGNITION_VERSION

    return RECOGNITION_VERSION if stage == "EQUIPMENT_RECOGNITION" else ATTRIBUTE_VERSION


def contract_hash(value: Contract) -> str:
    return identity_hash(value.model_dump(mode="json"))


if TYPE_CHECKING:
    from powerforge_extraction.recognition import ImageRecognitionRequest


def validate_request(
    request: "RecognitionRequest | AttributeRequest | ImageRecognitionRequest",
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
        or len(canonical_json(request.model_dump(mode="json")).encode()) > MAX_REQUEST_BYTES
    ):
        raise ValueError("Page projection, registry identity or request capacity mismatch")
    if isinstance(request, RecognitionRequest):
        if (
            request.equipment_catalog != equipment_catalog()
            or request.description_version != DESCRIPTION_VERSION
        ):
            raise ValueError("Equipment catalog mismatch")
    elif isinstance(request, AttributeRequest) and (
        request.upstream.page_context_hash != request.page_context_hash
        or contract_hash(request.upstream) != request.upstream_hash
        or not request.attribute_catalog
        or request.attribute_catalog
        != attribute_catalog(request.upstream, request.attribute_description_version)
    ):
        raise ValueError("Attribute prerequisite or catalog mismatch")


def parse_response(
    request: RecognitionRequest | AttributeRequest, payload: bytes
) -> RecognitionResponse | AttributeResponse:
    """Reject a malformed complete envelope. Worker checks provider finish status first."""
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ResponseValidationFailure(
            ValidationIssue(category="CAPACITY", error_type="response_byte_limit"),
            "Response capacity exceeded",
        )
    if isinstance(request, RecognitionRequest):
        observations = RecognitionProviderResponse.model_validate_json(payload)
        result = RecognitionResponse(
            version=request.version,
            stage=request.stage,
            page_context_hash=request.page_context_hash,
            equipment=observations.equipment,
        )
        collections = (("equipment", result.equipment),)
        for index, item in enumerate(result.equipment):
            if (
                item.tag_state == "PRESENT"
                and not (item.tag or "").strip()
                or item.tag_state in ("ABSENT", "UNREADABLE")
                and item.tag is not None
            ):
                raise ResponseValidationFailure(
                    ValidationIssue(
                        category="CROSS_FIELD",
                        error_type="invalid_tag_state",
                        path=("equipment", index, "tag"),
                    ),
                    "Inconsistent equipment tag state",
                )
    else:
        assertions = AttributeProviderResponse.model_validate_json(payload)
        result = AttributeResponse(
            version=ATTRIBUTE_VERSION,
            stage=request.stage,
            page_context_hash=request.page_context_hash,
            upstream_hash=request.upstream_hash,
            attributes=assertions.attributes,
            raw_unmapped=assertions.raw_unmapped,
        )
        collections = (("attributes", result.attributes), ("raw_unmapped", result.raw_unmapped))
    if result.page_context_hash != request.page_context_hash:
        raise ResponseValidationFailure(
            ValidationIssue(
                category="CROSS_FIELD",
                error_type="page_identity_mismatch",
                path=("page_context_hash",),
            ),
            "Foreign page context",
        )
    refs = set()
    for collection, observations in collections:
        for index, item in enumerate(observations):
            if item.local_ref in refs:
                raise ResponseValidationFailure(
                    ValidationIssue(
                        category="CROSS_FIELD",
                        error_type="duplicate_reference",
                        path=(collection, index, "local_ref"),
                    ),
                    "Found a duplicate observation reference",
                )
            refs.add(item.local_ref)
    return result
