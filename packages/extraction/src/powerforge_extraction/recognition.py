"""The image-only recognition contract, independent of transport and publication."""

from fractions import Fraction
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
from powerforge_extraction.contract_base import Contract, Hash

VERSION = "equipment-recognition-v2"
INPUT_VERSION = "recognition-image-v1"
OCCURRENCE_IDENTITY_POLICY = "response-ordinal-v1"
ADMISSION_POLICY = "recognition-admission-v3"
PUBLICATION_POLICY = "recognition-publication-v3"
MAX_OCCURRENCES = 128
MAX_LOCATORS = 12
MAX_TAG_LENGTH = 128
MAX_PAGE_BASIS_LENGTH = 512
Role = Literal["EQUIPMENT", "TAG", "PARENT"]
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
        parent_row={"type": ["integer", "null"], "minimum": 1},
        parent_tag={"type": ["string", "null"]},
        parent_locations=_LOCATORS,
    ),
}


def _validate_tag(value):
    if value is not None and (
        value != value.strip() or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value)
    ):
        raise PydanticCustomError(
            "invalid_equipment_tag", "Equipment tag is padded or contains controls"
        )
    if value is not None:
        value.encode("utf-8")
    return value


class RecognitionIdentity(Contract):
    """Admit an equipment identity and locator arrays, leaving locator items untouched."""

    type: EquipmentType
    tag: Tag | None
    type_locations: tuple[object, ...]
    tag_locations: tuple[object, ...]
    # The wire schema is strict. Local admission isolates malformed relationship proposals.
    parent_row: object = None
    parent_tag: object = None
    parent_locations: object = None

    _exact_tag = field_validator("tag")(_validate_tag)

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


Coordinate = Annotated[str, StringConstraints(pattern=r"^(?:0|1)(?:\.[0-9]{1,16})?$")]


class RecognitionRegion(Contract):
    model_config = ConfigDict(revalidate_instances="always")

    x: Coordinate
    y: Coordinate
    width: Coordinate
    height: Coordinate

    @model_validator(mode="after")
    def inside_page(self):
        x, y, width, height = map(Fraction, (self.x, self.y, self.width, self.height))
        if width <= 0 or height <= 0 or x + width > 1 or y + height > 1:
            raise ValueError("Recognition region must fit inside the upright page")
        return self


class RegionEvidence(Contract):
    model_config = ConfigDict(revalidate_instances="always")

    kind: Literal["REGION"]
    role: Role
    region: RecognitionRegion


class PageEvidence(Contract):
    model_config = ConfigDict(revalidate_instances="always")

    kind: Literal["PAGE"]
    role: Role
    basis: Annotated[str, StringConstraints(min_length=1, max_length=MAX_PAGE_BASIS_LENGTH)]

    @field_validator("basis")
    @classmethod
    def valid_basis(cls, value):
        if not value.strip() or "\x00" in value:
            raise ValueError("Recognition page evidence requires a nonblank basis")
        value.encode("utf-8")
        return value


MISSING_LOCATIONS = {"EQUIPMENT": "MISSING_TYPE_LOCATION", "TAG": "MISSING_TAG_LOCATION"}
UnresolvedReason = Literal[
    "MISSING_TYPE_LOCATION",
    "MISSING_TAG_LOCATION",
    "INVALID_RECOGNITION_LOCATOR",
]


class UnresolvedEvidence(Contract):
    model_config = ConfigDict(revalidate_instances="always")

    kind: Literal["UNRESOLVED"]
    role: Role
    reason_code: UnresolvedReason


RecognitionEvidence = Annotated[
    RegionEvidence | PageEvidence | UnresolvedEvidence, Field(discriminator="kind")
]


class RecognitionOccurrence(Contract):
    model_config = ConfigDict(revalidate_instances="always")

    local_ref: Annotated[str, StringConstraints(pattern=r"^equipment-[1-9][0-9]{0,2}$")]
    registry_type: EquipmentType
    tag: Tag | None
    evidence: Annotated[tuple[RecognitionEvidence, ...], Field(max_length=MAX_LOCATORS + 1)]
    parent_ref: Annotated[str, StringConstraints(pattern=r"^equipment-[1-9][0-9]{0,2}$")] | None = (
        None
    )
    parent_tag: Tag | None = None

    _exact_tag = field_validator("tag")(_validate_tag)

    _exact_parent_tag = field_validator("parent_tag")(_validate_tag)

    @model_validator(mode="after")
    def require_role_evidence(self):
        by_role = {
            role: tuple(item for item in self.evidence if item.role == role)
            for role in ("EQUIPMENT", "TAG", "PARENT")
        }
        if self.evidence != tuple(item for fragments in by_role.values() for item in fragments):
            raise ValueError("Recognition evidence must follow type, tag and parent role order")
        if self.parent_ref is not None and self.parent_tag is not None:
            raise ValueError("Recognition parent reference and tag are mutually exclusive")
        parents = by_role["PARENT"]
        if parents and self.parent_ref is None and self.parent_tag is None:
            raise ValueError("Recognition parent evidence requires an established relationship")
        if parents and all(isinstance(item, UnresolvedEvidence) for item in parents):
            raise ValueError("Recognition parent evidence must include a usable locator")
        if any(
            isinstance(item, UnresolvedEvidence)
            and item.reason_code != "INVALID_RECOGNITION_LOCATOR"
            for item in parents
        ):
            raise ValueError("Invalid unresolved recognition parent evidence")
        supplied = len(self.evidence)
        for role in MISSING_LOCATIONS:
            fragments = by_role[role]
            if role == "TAG" and self.tag is None:
                if fragments:
                    raise ValueError("An absent tag cannot have canonical tag evidence")
                continue
            if not fragments:
                raise ValueError("Required recognition evidence role lacks a decision")
            placeholders = [
                item
                for item in fragments
                if isinstance(item, UnresolvedEvidence)
                and item.reason_code in MISSING_LOCATIONS.values()
            ]
            if placeholders:
                if len(fragments) != 1 or placeholders[0].reason_code != MISSING_LOCATIONS[role]:
                    raise ValueError("Invalid recognition missing-role placeholder")
                supplied -= 1
        if supplied > MAX_LOCATORS:
            raise ValueError("Recognition evidence exceeds locator capacity")
        return self

    @classmethod
    def from_identity(
        cls,
        ordinal: int,
        identity: RecognitionIdentity,
        evidence,
        *,
        parent_ref=None,
        parent_tag=None,
    ):
        if not 0 <= ordinal < MAX_OCCURRENCES:
            raise ValueError("Recognition ordinal exceeds capacity")
        return cls(
            local_ref=f"equipment-{ordinal + 1}",
            registry_type=identity.type,
            tag=identity.tag,
            evidence=tuple(evidence),
            parent_ref=parent_ref,
            parent_tag=parent_tag,
        )


class ImageRecognitionResult(Contract):
    model_config = ConfigDict(revalidate_instances="always")

    version: Literal["equipment-recognition-v2"] = VERSION
    stage: Literal["EQUIPMENT_RECOGNITION"] = "EQUIPMENT_RECOGNITION"
    page_context_hash: Hash
    equipment: Annotated[tuple[RecognitionOccurrence, ...], Field(max_length=MAX_OCCURRENCES)]

    @model_validator(mode="after")
    def require_response_order(self):
        if any(
            item.local_ref != f"equipment-{index}" for index, item in enumerate(self.equipment, 1)
        ):
            raise ValueError("Recognition references must follow the admitted provider order")
        refs = {item.local_ref for item in self.equipment}
        parents = {
            item.local_ref: item.parent_ref
            for item in self.equipment
            if item.parent_ref is not None
        }
        if not set(parents.values()) <= refs or cyclic_children(parents):
            raise ValueError("Recognition parents must form a forest within the same result")
        return self


def cyclic_children(parents: dict[str, str]) -> set[str]:
    """Return only cycle members, including self loops, in a one-parent graph."""
    visited, cyclic = set(), set()
    for ref in parents:
        path = {}
        while ref in parents and ref not in visited and ref not in path:
            path[ref] = len(path)
            ref = parents[ref]
        if ref in path:
            cyclic.update(list(path)[path[ref] :])
        visited.update(path)
    return cyclic


def recognition_catalog_text() -> str:
    from powerforge_extraction.stage_contracts import equipment_catalog

    return "\n".join(
        f"{item.key.value} | {item.name} | {item.description}" for item in equipment_catalog()
    )


def instructions() -> str:
    prompt = files("powerforge_extraction").joinpath("prompts/equipment_recognition.txt")
    return f"{prompt.read_text(encoding='utf-8').rstrip()}\n{recognition_catalog_text()}"
