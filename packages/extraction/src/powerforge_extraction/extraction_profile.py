"""One versioned extraction plan shared by provider and deterministic test transport."""

from importlib.resources import files
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from powerforge_document_processing.layout_derive import layout_rules_identity
from powerforge_extraction.errors import ExtractionDisabled
from powerforge_extraction.identities import content_hash, identity_hash
from powerforge_extraction.profiles import ExecutionProfile
from powerforge_extraction.recognition import (
    ADMISSION_POLICY,
    OCCURRENCE_IDENTITY_POLICY,
    PUBLICATION_POLICY,
    ImageRecognitionProviderResponse,
)
from powerforge_extraction.recognition import INPUT_VERSION as RECOGNITION_INPUT_VERSION
from powerforge_extraction.recognition import VERSION as RECOGNITION_VERSION
from powerforge_extraction.recognition import instructions as recognition_instructions
from powerforge_extraction.stage_contracts import (
    ATTRIBUTE_ADMISSION_VERSION,
    ATTRIBUTE_ASSERTIONS_VERSION,
    ATTRIBUTE_PAGE_INPUT_VERSION,
    ATTRIBUTE_PUBLICATION_VERSION,
    DIRECT_PAGE_INPUT_VERSION,
    MAX_IMAGE_BYTES,
    MAX_IMAGE_PIXELS,
    DirectAttributeProviderResponse,
    PageAttributeProviderResponse,
    attribute_catalog_for_types,
    consolidated_catalog,
    equipment_catalog,
)
from powerforge_shared.config import AttributeReasoningEffort

KEY = "phase-6r"
PROFILE_VERSION = "phase-6r-profile-v1"
STAGES = ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION")
RESPONSES = dict(
    zip(STAGES, (ImageRecognitionProviderResponse, PageAttributeProviderResponse), strict=True)
)
PROMPT_VERSION = "attribute-engineering-v5"
SCHEMA_VERSION = "recognition-and-page-attributes-v1"
BODY_DIGEST_VERSION = "responses-body-v1"
PROMPTS = {
    STAGES[0]: recognition_instructions(),
    STAGES[1]: files("powerforge_extraction")
    .joinpath("prompts/attribute_engineering.txt")
    .read_text(encoding="utf-8"),
}


REASONING_POLICY_VERSION = "openai-stage2-effort-v1"
REASONING_MODEL = "gpt-6-luna"


class AttributeReasoningPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[REASONING_POLICY_VERSION] = REASONING_POLICY_VERSION
    effort: AttributeReasoningEffort


class ExtractionProfile(ExecutionProfile):
    provider: Literal["fake", "openai"]
    key: Literal["phase-6r"] = KEY
    version: Literal[PROFILE_VERSION] = PROFILE_VERSION
    execution_kind: Literal["FAKE_TEST", "UNIFIED_EXTRACTION"]
    stage: Literal["EQUIPMENT_RECOGNITION"] = "EQUIPMENT_RECOGNITION"
    input_strategy: Literal["PINNED_PAGE"] = "PINNED_PAGE"
    stages: tuple[Literal["EQUIPMENT_RECOGNITION"], Literal["ATTRIBUTE_EXTRACTION"]] = STAGES
    schema_version: Literal[SCHEMA_VERSION] = SCHEMA_VERSION
    manifest: dict
    source_rules: str
    max_transport_bytes: int = Field(gt=0)
    response_audit_retention_days: int = Field(ge=1, le=365)
    image_rendition: Literal["lossless-indexed-png-v1"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    attribute_reasoning: AttributeReasoningPolicy | None = None

    @model_validator(mode="after")
    def validate_attribute_reasoning(self):
        if self.attribute_reasoning is not None and (
            self.provider != "openai" or self.model != REASONING_MODEL
        ):
            raise ValueError("Unsupported model for the pinned Stage 2 reasoning policy")
        return self

    def reasoning_effort_for(self, stage: str) -> AttributeReasoningEffort | None:
        if stage == STAGES[1] and self.attribute_reasoning is not None:
            return self.attribute_reasoning.effort
        return None

    def instructions_for(self, stage: str) -> str:
        return PROMPTS[stage]

    def response_model_for(self, stage: str):
        return RESPONSES.get(stage)

    def request_digest_for(self, stage: str) -> str:
        return next(
            item["request_digest_version"]
            for item in self.manifest["stages"]
            if item["stage"] == stage
        )

    @property
    def identity_hash(self):
        # PostgreSQL JSONB can reorder nested manifest keys on reload.
        exclude = {"attribute_reasoning"} if self.attribute_reasoning is None else None
        return identity_hash(self.model_dump(mode="json", exclude=exclude))


DIRECT_KEY = "phase-65-direct"
DIRECT_VERSION = "phase-65-direct-v1"
DIRECT_PROMPT = "direct-attribute-engineering-v1"
DIRECT_STAGE = STAGES[1]


def direct_instructions():
    from powerforge_extraction.direct_instructions import instructions

    return instructions(PROMPTS[DIRECT_STAGE])


class DirectExtractionProfile(ExtractionProfile):
    key: Literal[DIRECT_KEY] = DIRECT_KEY
    version: Literal[DIRECT_VERSION] = DIRECT_VERSION
    stage: Literal[DIRECT_STAGE] = DIRECT_STAGE
    stages: tuple[Literal[DIRECT_STAGE]] = (DIRECT_STAGE,)
    schema_version: Literal[DIRECT_VERSION] = DIRECT_VERSION

    def instructions_for(self, stage):
        if stage != DIRECT_STAGE:
            raise ValueError("Direct supports only attribute extraction")
        return direct_instructions()

    def response_model_for(self, stage):
        return DirectAttributeProviderResponse if stage == DIRECT_STAGE else None


def structured_schema(value: dict, *, attribute_constraints=False) -> dict:
    """Use the provider subset and the constraints supported by each stage."""
    properties = {}

    def project(child):
        return structured_schema(child, attribute_constraints=attribute_constraints)

    for name, child in value.items():
        if name in {"properties", "$defs"}:
            properties[name] = {key: project(item) for key, item in child.items()}
        elif name in {"items"}:
            properties[name] = project(child)
        elif name == "anyOf":
            properties[name] = [project(item) for item in child]
        elif name == "const":
            properties["enum"] = [child]
        elif name in {
            "type",
            "$ref",
            "enum",
            "title",
            "description",
        }:
            properties[name] = child
        elif (
            not attribute_constraints
            and name == "minimum"
            and value.get("type") == ["integer", "null"]
        ):
            properties[name] = child
        elif attribute_constraints and (
            (name in {"minItems", "maxItems"} and value.get("title") in {"Owner Refs", "Inputs"})
            or (name == "pattern" and child == r"\S")
        ):
            properties[name] = child
    if properties.get("type") == "object":
        properties["required"] = list(properties.get("properties", ()))
        properties["additionalProperties"] = False
    return properties


def manifest():
    from powerforge_engineering_model.registry_v1 import REGISTRY
    from powerforge_extraction.evidence_localization import ATTRIBUTE_SUPPORT_POLICY
    from powerforge_extraction.unit_notation import VERSION as UNIT_INTERPRETATION_VERSION

    schema = PageAttributeProviderResponse.model_json_schema()
    catalog = consolidated_catalog(
        attribute_catalog_for_types({item.key for item in equipment_catalog()})
    )
    return {
        "version": SCHEMA_VERSION,
        "registry_version": REGISTRY.registry_version,
        "publication_version": ATTRIBUTE_PUBLICATION_VERSION,
        "attribute_input_version": ATTRIBUTE_PAGE_INPUT_VERSION,
        "attribute_output_version": ATTRIBUTE_ASSERTIONS_VERSION,
        "prompt_hash": identity_hash(PROMPTS),
        "stages": [
            {"stage": STAGES[0], **image_recognition_manifest()},
            {
                "stage": STAGES[1],
                "version": ATTRIBUTE_ASSERTIONS_VERSION,
                "input_version": ATTRIBUTE_PAGE_INPUT_VERSION,
                "prompt_version": PROMPT_VERSION,
                "prompt_hash": identity_hash(PROMPTS[STAGES[1]]),
                "registry_hash": identity_hash(catalog),
                "schema_hash": identity_hash(schema),
                "transport_schema_hash": identity_hash(
                    structured_schema(schema, attribute_constraints=True)
                ),
                "request_digest_version": BODY_DIGEST_VERSION,
                "assertion_identity_policy": "response-ordinal-v1",
                "admission_policy": ATTRIBUTE_ADMISSION_VERSION,
                "unit_interpretation_version": UNIT_INTERPRETATION_VERSION,
                "source_support_policy": ATTRIBUTE_SUPPORT_POLICY,
                "publication_policy": ATTRIBUTE_PUBLICATION_VERSION,
            },
        ],
    }


def extraction_profile(settings):
    fake = settings.extraction_use_fake_provider
    if not fake and settings.extraction_model != REASONING_MODEL:
        raise ExtractionDisabled("The configured model is unsupported for Stage 2 reasoning effort")
    record = manifest()
    return ExtractionProfile(
        provider="fake" if fake else "openai",
        model="deterministic-phase-6r-v1" if fake else settings.extraction_model,
        execution_kind="FAKE_TEST" if fake else "UNIFIED_EXTRACTION",
        prompt_version=PROMPT_VERSION,
        prompt_hash=record["prompt_hash"],
        schema_hash=identity_hash(record["stages"]),
        manifest=record,
        attribute_reasoning=None
        if fake
        else AttributeReasoningPolicy(effort=settings.extraction_attribute_reasoning_effort),
        source_rules=layout_rules_identity(),
        max_pages=min(50, settings.extraction_max_pages),
        max_input_bytes=min(MAX_IMAGE_BYTES, settings.extraction_max_input_bytes),
        max_image_pixels=min(MAX_IMAGE_PIXELS, settings.extraction_max_image_pixels),
        max_transport_bytes=settings.extraction_max_request_bytes,
        image_rendition=(
            "lossless-indexed-png-v1" if settings.extraction_lossless_image_rendition else None
        ),
        response_audit_retention_days=settings.extraction_response_audit_retention_days,
        max_output_tokens=settings.extraction_max_output_tokens,
        max_attempts=settings.extraction_max_attempts,
        max_calls=settings.extraction_max_calls,
        max_concurrent=settings.extraction_max_concurrent_per_run,
        timeout_seconds=settings.extraction_timeout_seconds,
        lease_seconds=settings.extraction_lease_seconds,
        backoff_seconds=settings.extraction_backoff_seconds,
        fake_scenario=settings.extraction_fake_scenario if fake else "success",
        pricing_basis=None if fake else settings.extraction_pricing_basis,
        input_usd_per_million=None if fake else settings.extraction_input_usd_per_million,
        output_usd_per_million=None if fake else settings.extraction_output_usd_per_million,
    )


def direct_manifest():
    original = manifest()
    schema = DirectAttributeProviderResponse.model_json_schema()
    prompt_hash = identity_hash(direct_instructions())
    return {
        **original,
        "version": DIRECT_VERSION,
        "attribute_input_version": DIRECT_PAGE_INPUT_VERSION,
        "prompt_hash": prompt_hash,
        "stages": [
            {
                **original["stages"][1],
                "input_version": DIRECT_PAGE_INPUT_VERSION,
                "prompt_version": DIRECT_PROMPT,
                "prompt_hash": prompt_hash,
                "schema_hash": identity_hash(schema),
                "transport_schema_hash": identity_hash(
                    structured_schema(schema, attribute_constraints=True)
                ),
                "owner_policy": "confirmed-run-owner-v1",
            }
        ],
    }


def direct_profile(settings):
    configuration = extraction_profile(settings).model_dump()
    record = direct_manifest()
    return DirectExtractionProfile.model_validate(
        {
            **configuration,
            "key": DIRECT_KEY,
            "version": DIRECT_VERSION,
            "schema_version": DIRECT_VERSION,
            "stage": DIRECT_STAGE,
            "stages": (DIRECT_STAGE,),
            "prompt_version": DIRECT_PROMPT,
            "prompt_hash": record["prompt_hash"],
            "schema_hash": identity_hash(record["stages"]),
            "manifest": record,
        }
    )


def require_profile(profile):
    direct = isinstance(profile, DirectExtractionProfile)
    record = direct_manifest() if direct else manifest()
    if (
        profile.manifest != record
        or profile.prompt_version != (DIRECT_PROMPT if direct else PROMPT_VERSION)
        or profile.prompt_hash != record["prompt_hash"]
        or profile.schema_hash != identity_hash(record["stages"])
        or profile.source_rules != layout_rules_identity()
        or (profile.provider == "fake") != (profile.execution_kind == "FAKE_TEST")
    ):
        raise ValueError("Pinned extraction resources do not match this installation")


def provider_available(settings, provider):
    if provider == "local":
        return settings.enrichment_enabled
    if not settings.extraction_enabled:
        return False
    if provider == "fake":
        return settings.extraction_use_fake_provider
    return (
        provider == "openai"
        and settings.extraction_external_enabled
        and not (settings.extraction_use_fake_provider or settings.enrichment_worker_only)
    )


def image_recognition_manifest():
    """Canonical resources pinned directly in the recognition stage identity."""
    return {
        "version": RECOGNITION_VERSION,
        "input_version": RECOGNITION_INPUT_VERSION,
        "occurrence_identity_policy": OCCURRENCE_IDENTITY_POLICY,
        "admission_policy": ADMISSION_POLICY,
        "publication_policy": PUBLICATION_POLICY,
        "registry_hash": identity_hash(
            [item.model_dump(mode="json") for item in equipment_catalog()]
        ),
        "prompt_hash": content_hash(PROMPTS[STAGES[0]]),
        "schema_hash": identity_hash(ImageRecognitionProviderResponse.model_json_schema()),
        "transport_schema_hash": identity_hash(
            structured_schema(ImageRecognitionProviderResponse.model_json_schema())
        ),
        "request_digest_version": BODY_DIGEST_VERSION,
    }
