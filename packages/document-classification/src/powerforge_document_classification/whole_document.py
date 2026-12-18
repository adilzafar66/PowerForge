"""Bounded, ordered thumbnail classification contract."""

import base64
import hashlib
import json
from importlib.resources import files
from typing import Protocol, Self

from pydantic import BaseModel, ConfigDict, model_validator

from powerforge_ai.providers import ClassificationImageInput, ClassificationUsage
from powerforge_document_classification.decision import (
    WRITABLE_DOCUMENT_TYPES,
    ClassificationDecision,
)
from powerforge_document_classification.errors import (
    ClassificationErrorCode,
    ClassificationProviderError,
)

MAX_IMAGES = 100
MAX_BODY_BYTES = 16 * 1024 * 1024
MAX_ESTIMATED_TOKENS = 64_000
ESTIMATED_TOKENS_PER_IMAGE = 512
MAX_OUTPUT_TOKENS = 512
PROMPT = (
    files("powerforge_document_classification").joinpath("prompts/whole_document.txt").read_text()
)


class ProviderClassificationDecision(BaseModel):
    """OpenAI requires a root object, so scope-specific alternatives sit one level below it."""

    model_config = ConfigDict(extra="forbid")
    classification: ClassificationDecision

    @model_validator(mode="before")
    @classmethod
    def set_internal_tag(cls, value):
        if isinstance(value, dict) and isinstance(value.get("classification"), dict):
            decision = value["classification"]
            if "equipment_tag" in decision:
                raise ValueError("Classifier responses cannot contain equipment tags")
            return {**value, "classification": {**decision, "equipment_tag": None}}
        return value


def _strict_object(**properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _string_enum(*values: str) -> dict:
    return {"type": "string", "enum": list(values)}


def _provider_schema() -> dict:
    decision = ClassificationDecision.model_json_schema()
    definitions = decision["$defs"]
    equipment = definitions["EquipmentSelection"]["properties"]
    registry_type, _ = equipment["registry_type"]["anyOf"]
    general, _ = equipment["general"]["anyOf"]
    subtype, _ = equipment["subtype"]["anyOf"]
    null = {"type": "null"}

    ordinary_types = _string_enum(*sorted(WRITABLE_DOCUMENT_TYPES - {"SINGLE_LINE_DIAGRAM"}))
    registry_choices = [
        {"$ref": "#/$defs/RegistryEquipment"},
        {"$ref": "#/$defs/BusWithSubtype"},
    ]
    principal_general = [
        value for value in general["enum"] if value not in {"MIXED_EQUIPMENT", "NOT_APPLICABLE"}
    ]

    return {
        **_strict_object(
            classification={
                "anyOf": [
                    _strict_object(
                        document_type=ordinary_types,
                        equipment={
                            "anyOf": [
                                *registry_choices,
                                _strict_object(
                                    registry_type=null,
                                    general=_string_enum(*principal_general),
                                    subtype=null,
                                ),
                            ]
                        },
                        equipment_scope=_string_enum("SINGLE", "MULTIPLE", "UNKNOWN"),
                    ),
                    _strict_object(
                        document_type=ordinary_types,
                        equipment=_strict_object(
                            registry_type=null,
                            general=_string_enum("MIXED_EQUIPMENT"),
                            subtype=null,
                        ),
                        equipment_scope=_string_enum("MULTIPLE", "UNKNOWN"),
                    ),
                    _strict_object(
                        document_type=_string_enum(*sorted(WRITABLE_DOCUMENT_TYPES)),
                        equipment=_strict_object(
                            registry_type=null, general=_string_enum("NOT_APPLICABLE"), subtype=null
                        ),
                        equipment_scope=_string_enum("NOT_APPLICABLE"),
                    ),
                ]
            }
        ),
        "$defs": {
            "EquipmentType": definitions["EquipmentType"],
            "RegistryEquipment": _strict_object(
                registry_type=registry_type, general=null, subtype=null
            ),
            "BusWithSubtype": _strict_object(
                registry_type=_string_enum("BUS"), general=null, subtype=subtype
            ),
        },
    }


_SCHEMA = _provider_schema()

CONTRACT_HASH = hashlib.sha256(
    json.dumps(
        [
            PROMPT,
            _SCHEMA,
            MAX_IMAGES,
            MAX_BODY_BYTES,
            MAX_ESTIMATED_TOKENS,
            ESTIMATED_TOKENS_PER_IMAGE,
            MAX_OUTPUT_TOKENS,
        ],
        sort_keys=True,
    ).encode()
).hexdigest()


class WholeDocumentRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    filename: str  # Used only by the deterministic fixture provider.
    images: tuple[ClassificationImageInput, ...]

    def provider_body(self, model: str, effort: str) -> dict:
        pages = [image.page_number for image in self.images]
        if not pages or pages != list(range(1, len(pages) + 1)):
            raise ClassificationProviderError(ClassificationErrorCode.CLASSIFICATION_INPUT_ERROR)
        validate_limits(len(pages), sum(4 * ((len(i.data) + 2) // 3) for i in self.images))
        body = {
            "model": model,
            "instructions": PROMPT,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_image",
                            "detail": "low",
                            "image_url": (
                                f"data:{i.mime_type};base64,"
                                + base64.b64encode(i.data).decode("ascii")
                            ),
                        }
                        for i in self.images
                    ],
                }
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "document_classification",
                    "strict": True,
                    "schema": _SCHEMA,
                }
            },
            "reasoning": {"effort": effort},
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "store": False,
        }
        validate_limits(len(pages), len(json.dumps(body, ensure_ascii=True).encode("ascii")))
        return body


def validate_limits(image_count: int, body_bytes: int) -> None:
    estimated = (
        image_count * ESTIMATED_TOKENS_PER_IMAGE
        + len(PROMPT.encode())
        + len(json.dumps(_SCHEMA).encode())
        + MAX_OUTPUT_TOKENS
    )
    if image_count > MAX_IMAGES or body_bytes > MAX_BODY_BYTES or estimated > MAX_ESTIMATED_TOKENS:
        raise ClassificationProviderError(ClassificationErrorCode.CLASSIFICATION_LIMIT_EXCEEDED)


class WholeDocumentResponse(BaseModel):
    result: ClassificationDecision
    usage: ClassificationUsage

    @model_validator(mode="after")
    def require_nullable_equipment_fields(self) -> Self:
        if self.result.equipment.model_fields_set != {"registry_type", "general", "subtype"}:
            raise ValueError("Provider equipment must include registry_type, general and subtype")
        return self


class WholeDocumentProvider(Protocol):
    def classify_whole_document(self, request: WholeDocumentRequest) -> WholeDocumentResponse: ...
