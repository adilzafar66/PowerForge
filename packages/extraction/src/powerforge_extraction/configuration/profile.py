"""Versioned resources for Phase 6.5R Revision 2.0."""

import json
import tomllib
from dataclasses import asdict, dataclass
from importlib.resources import files

from powerforge_ai.serialization import canonical_json, content_hash, identity_hash
from powerforge_ai.transport.providers import adapter
from powerforge_engineering_model.extraction_descriptions import (
    EQUIPMENT_DESCRIPTIONS,
    EQUIPMENT_EXTRACTION_GUIDANCE,
)
from powerforge_engineering_model.registry import (
    get_equipment_definition,
    list_equipment_definitions,
    supported_input_units,
)
from powerforge_extraction.configuration.versions import (
    ADMISSION_VERSION,
    ATTRIBUTES_SCHEMA_VERSION,
    ATTRIBUTES_VERSION,
    EXTRACTION_VERSION,
    HANDOFF_VERSION,
    RECOGNITION_SCHEMA_VERSION,
    RECOGNITION_VERSION,
    REGISTRY_GUIDANCE_VERSION,
    SELECTED_PAGE_RECOGNITION_VERSION,
    SHARED_EXTRACTION_VERSION,
    SOURCE_REPRESENTATION_VERSION,
    identity_version,
)
from powerforge_extraction.sources.document import (
    LONG_EDGE,
    renderer_versions,
)

_RESOURCE_FILES = files(__package__).joinpath("resources")


def _text(name: str) -> str:
    return _RESOURCE_FILES.joinpath(name).read_bytes().decode("utf-8")


RECOGNITION_PROMPT = _text("recognition.txt")
RECOGNITION_USER = _text("recognition_user.txt")
ATTRIBUTE_PROMPT = _text("attributes.txt")
EQUIPMENT_HEADER = "\nEquipment guidance\n"
REGISTRY_HEADER = "\nRegistry fields\n"
SUBJECT_HEADER = "Recognized occurrence\n"
SHARED_HEADER = "Recognized extraction unit\n"
CONTEXT_HEADER = (
    "\nReported recognition context (context only)\n"
    "The occurrence above is the extraction subject. A reported parent or associated item is "
    "separate from the subject. Verify any reported relationship from the supplied pages before "
    "using it to establish applicability.\n"
)
INDIVIDUAL_SENTENCE = (
    "Extract all determinable registry attributes for the one recognized\n"
    "equipment occurrence supplied in the user message."
)
SHARED_SENTENCE = (
    "Extract the registry attributes common to the supplied quantity group or verified "
    "configuration. Use the identified members and their sources to check for exceptions. "
    "Return only values that apply across the specified scope. Preserve material variations "
    "as unresolved with citations. Never assign an individual identifier to the group."
)
OMITTED_PAGES = " Omitted pages are unavailable."


def recognition_instructions(partial: bool) -> tuple[str, str]:
    if not partial:
        return RECOGNITION_PROMPT, RECOGNITION_USER
    return (
        RECOGNITION_PROMPT.replace(
            "reviewing the complete document",
            "reviewing the supplied selection of original document pages",
            1,
        ).replace(
            "Treat the document as source evidence.",
            "Treat the document as source evidence." + OMITTED_PAGES,
            1,
        ),
        RECOGNITION_USER.replace(
            "Review the complete document", "Review only the supplied original pages", 1
        ),
    )


RESPONSE_NAMES = {
    "recognition": "refined_engineering_inventory",
    "attributes": "multi_page_attribute_trial",
}


def response_schema(stage: str) -> dict:
    name = {"recognition": "recognition.json", "attributes": "attributes.json"}[stage]
    return json.loads(_text(name))


def _registry(equipment_type, overrides):
    definition = get_equipment_definition(equipment_type)
    override = overrides.get(definition.key, {})
    guidance = override.get(
        "replace_guidance",
        EQUIPMENT_EXTRACTION_GUIDANCE.get(definition.key, EQUIPMENT_DESCRIPTIONS[definition.key]),
    )
    if "append_guidance" in override:
        guidance += "\n" + override["append_guidance"]
    notes = override.get("notes", {})
    keys = [field.key for field in definition.attributes]
    if len(set(keys)) != len(keys) or not notes.keys() <= set(keys):
        raise ValueError("Unknown or duplicate registry attribute")
    fields = [
        {
            "key": field.key,
            "type": field.value_type,
            "unit": field.canonical_unit,
            "supported_units": supported_input_units(definition.key, field.key),
            "allowed_values": field.allowed_values,
            "notes": notes.get(field.key, field.notes),
        }
        for field in definition.attributes
    ]
    return guidance, fields


def _effective_registry():
    definitions = list_equipment_definitions()
    schema = response_schema("recognition")
    allowed = schema["$defs"]["RefinedItem"]["properties"]["equipment_type"]["enum"]
    if set(allowed) != {"OTHER", *(definition.key for definition in definitions)}:
        raise ValueError("The pinned recognition schema differs from the engineering registry")
    overrides = tomllib.loads(_text("overrides.toml"))
    if not overrides.keys() <= {definition.key for definition in definitions}:
        raise ValueError("Unknown equipment override")
    for override in overrides.values():
        if (
            not override.keys() <= {"replace_guidance", "append_guidance", "notes"}
            or {"replace_guidance", "append_guidance"} <= override.keys()
        ):
            raise ValueError("Conflicting or unknown registry override")
    return {definition.key: _registry(definition.key, overrides) for definition in definitions}


# Freeze the registry projection on import. No overlay or user setting affects this profile.
_EFFECTIVE: dict[str, tuple[str, str]] = {
    key: (guide, canonical_json(fields)) for key, (guide, fields) in _effective_registry().items()
}


def attribute_instructions(equipment_type: str, *, shared: bool = False) -> str:
    guidance, registry = _EFFECTIVE[equipment_type]
    prompt = ATTRIBUTE_PROMPT
    if shared:
        if prompt.count(INDIVIDUAL_SENTENCE) != 1:
            raise ValueError("Shared scope no longer matches the pinned individual prompt")
        prompt = prompt.replace(INDIVIDUAL_SENTENCE, SHARED_SENTENCE, 1)
    return prompt + EQUIPMENT_HEADER + guidance + REGISTRY_HEADER + registry


def is_equipment_type(value: str) -> bool:
    return value in _EFFECTIVE


@dataclass(frozen=True, slots=True)
class ExtractionProfile:
    key: str = EXTRACTION_VERSION
    model: str = "gpt-6.1-terra"
    reasoning_effort: str = "low"
    recognition_input_limit: int = 200_000
    attribute_input_limit: int = 60_000
    max_output_tokens: int = 32_768
    recognition_prompt_version: str = RECOGNITION_VERSION
    scoped_prompt_version: str = SELECTED_PAGE_RECOGNITION_VERSION
    recognition_schema_version: str = RECOGNITION_SCHEMA_VERSION
    attribute_prompt_version: str = ATTRIBUTES_VERSION
    attribute_schema_version: str = ATTRIBUTES_SCHEMA_VERSION
    registry_version: str = REGISTRY_GUIDANCE_VERSION
    handoff_version: str = HANDOFF_VERSION
    shared_request_version: str = SHARED_EXTRACTION_VERSION
    admission_version: str = ADMISSION_VERSION
    source_representation: str = SOURCE_REPRESENTATION_VERSION
    long_edge: int = LONG_EDGE

    @property
    def fingerprint(self) -> str:
        profile = asdict(self)
        for name in profile:
            if name == "key" or name.endswith("_version") or name == "source_representation":
                profile[name] = identity_version(profile[name])
        return identity_hash(
            {
                "profile": profile,
                "renderer": renderer_versions(),
                "envelope": self.generation_envelope(),
                "recognition": [recognition_instructions(False), recognition_instructions(True)],
                "schemas": [
                    adapter("openai").structured_output(name, response_schema(stage))
                    for stage, name in RESPONSE_NAMES.items()
                ],
                "attribute_prefix": content_hash(ATTRIBUTE_PROMPT),
                "registry": _EFFECTIVE,
                "handoff": [
                    SUBJECT_HEADER,
                    SHARED_HEADER,
                    CONTEXT_HEADER,
                    INDIVIDUAL_SENTENCE,
                    SHARED_SENTENCE,
                ],
            }
        )

    def generation_envelope(self) -> dict:
        return adapter("openai").generation_envelope(
            self.model, self.reasoning_effort, self.max_output_tokens
        )


PROFILE = ExtractionProfile()
