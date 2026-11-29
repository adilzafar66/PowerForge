"""The image-only recognition contract, independent of transport and publication."""

from importlib.resources import files
from typing import Annotated, Literal

from pydantic import (
    ConfigDict,
    Field,
    StringConstraints,
    WithJsonSchema,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from powerforge_engineering_model.enums import EquipmentType
from powerforge_extraction.stage_contracts import (
    Contract,
    Hash,
    PinnedPageContext,
    equipment_catalog,
)
from powerforge_provenance.locations import Region

VERSION = "equipment-recognition-v1"
INPUT_VERSION = "recognition-image-v1"
OCCURRENCE_IDENTITY_POLICY = "response-ordinal-v1"
MAX_OCCURRENCES = 128
MAX_LOCATORS = 12
MAX_TAG_LENGTH = 128
MAX_PAGE_BASIS_LENGTH = 512
Role = Literal["EQUIPMENT", "TAG"]
Tag = Annotated[str, StringConstraints(min_length=1, max_length=MAX_TAG_LENGTH)]


def _object_schema(**properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_STRING = {"type": "string"}
_LOCATORS = {
    "type": "array",
    "items": {
        "anyOf": [
            _object_schema(
                kind={"type": "string", "enum": ["REGION"]},
                region=_object_schema(x=_STRING, y=_STRING, width=_STRING, height=_STRING),
            ),
            _object_schema(kind={"type": "string", "enum": ["PAGE"]}, basis=_STRING),
        ]
    },
}

_EQUIPMENT_SCHEMA = {
    "type": "array",
    "items": _object_schema(
        type={"type": "string", "enum": sorted(item.value for item in EquipmentType)},
        tag={"type": ["string", "null"]},
        type_locations=_LOCATORS,
        tag_locations=_LOCATORS,
    ),
}


class RecognitionIdentity(Contract):
    """Admit an equipment identity and locator arrays, leaving locator items untouched."""

    type: EquipmentType
    tag: Tag | None
    type_locations: tuple[object, ...]
    tag_locations: tuple[object, ...]

    @field_validator("tag")
    @classmethod
    def exact_tag(cls, value):
        if value is not None and (
            value != value.strip()
            or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value)
        ):
            raise PydanticCustomError(
                "invalid_equipment_tag", "Equipment tag is padded or contains controls"
            )
        return value

    @model_validator(mode="after")
    def locator_capacity(self):
        if len(self.type_locations) + len(self.tag_locations) > MAX_LOCATORS:
            raise PydanticCustomError(
                "recognition_locator_capacity", "Recognition locator capacity exceeded"
            )
        return self


def _omit_generated_titles(schema):
    schema.pop("title", None)
    schema["properties"]["equipment"].pop("title", None)


class ImageRecognitionProviderResponse(Contract):
    model_config = ConfigDict(json_schema_extra=_omit_generated_titles)
    # The provider is asked for closed locator objects. The local identity
    # parser stays shallow so an invalid locator cannot reject the whole row.
    equipment: Annotated[
        tuple[RecognitionIdentity, ...],
        Field(max_length=MAX_OCCURRENCES),
        WithJsonSchema(_EQUIPMENT_SCHEMA),
    ]


class ImageRecognitionRequest(Contract):
    """Server-only source binding for the image sent to recognition."""

    version: Literal["equipment-recognition-v1"] = VERSION
    stage: Literal["EQUIPMENT_RECOGNITION"] = "EQUIPMENT_RECOGNITION"
    registry_version: str
    page_context_hash: Hash
    page: PinnedPageContext


class RegionEvidence(Contract):
    kind: Literal["REGION"]
    role: Role
    region: Region


class PageEvidence(Contract):
    kind: Literal["PAGE"]
    role: Role
    basis: Annotated[str, StringConstraints(min_length=1, max_length=MAX_PAGE_BASIS_LENGTH)]


class UnresolvedEvidence(Contract):
    kind: Literal["UNRESOLVED"]
    role: Role
    reason_code: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")]


RecognitionEvidence = Annotated[
    RegionEvidence | PageEvidence | UnresolvedEvidence, Field(discriminator="kind")
]


class RecognitionOccurrence(Contract):
    local_ref: Annotated[str, StringConstraints(pattern=r"^equipment-[1-9][0-9]{0,2}$")]
    registry_type: EquipmentType
    tag: Tag | None
    evidence: Annotated[tuple[RecognitionEvidence, ...], Field(max_length=MAX_LOCATORS + 1)]

    @classmethod
    def from_identity(cls, ordinal: int, identity: RecognitionIdentity, evidence):
        if not 0 <= ordinal < MAX_OCCURRENCES:
            raise ValueError("Recognition ordinal exceeds capacity")
        return cls(
            local_ref=f"equipment-{ordinal + 1}",
            registry_type=identity.type,
            tag=identity.tag,
            evidence=tuple(evidence),
        )


class ImageRecognitionResult(Contract):
    version: Literal["equipment-recognition-v1"] = VERSION
    stage: Literal["EQUIPMENT_RECOGNITION"] = "EQUIPMENT_RECOGNITION"
    page_context_hash: Hash
    equipment: Annotated[tuple[RecognitionOccurrence, ...], Field(max_length=MAX_OCCURRENCES)]

    @model_validator(mode="after")
    def require_response_order(self):
        if any(
            item.local_ref != f"equipment-{index}" for index, item in enumerate(self.equipment, 1)
        ):
            raise ValueError("Recognition references must follow the admitted provider order")
        return self


def instructions() -> str:
    prompt = files("powerforge_extraction").joinpath("prompts/equipment_recognition.txt")
    catalog = "\n".join(
        f"{item.key.value} | {item.name} | {item.description}" for item in equipment_catalog()
    )
    return f"{prompt.read_text(encoding='utf-8').rstrip()}\n{catalog}"
