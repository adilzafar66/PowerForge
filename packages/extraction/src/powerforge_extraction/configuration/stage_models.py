"""Validate deployment model definitions and resolve immutable, credential-free stage snapshots."""

from decimal import Decimal
from functools import cache

from powerforge_ai.models.configuration import ModelConfiguration, ModelDefinition
from powerforge_ai.models.registry import load_model_registry
from powerforge_extraction.configuration.profile import PROFILE
from powerforge_extraction.errors import ExtractionError
from powerforge_shared.config import MAX_EXTRACTION_STAGE_TIMEOUT_SECONDS

RECOGNITION = "EQUIPMENT_RECOGNITION"
ATTRIBUTES = "ATTRIBUTE_EXTRACTION"
REQUIRED_CAPABILITIES = {
    "text",
    "image",
    "original_detail",
    "exact_count",
    "structured_outputs",
    "explicit_cache",
    "no_store",
    "no_truncation",
}


def _require_stage(config: ModelConfiguration) -> ModelConfiguration:
    if not REQUIRED_CAPABILITIES <= set(config.definition.capabilities):
        raise ValueError("Model lacks required extraction capabilities")
    if not 16 <= config.max_output_tokens <= 128_000:
        raise ValueError("Invalid extraction output limit")
    if config.timeout_seconds > MAX_EXTRACTION_STAGE_TIMEOUT_SECONDS:
        raise ValueError("Invalid extraction timeout")
    return config


def _build_stage(registry, *, provider, model, reasoning, inputs, output, timeout):
    return _require_stage(
        ModelConfiguration(
            provider=provider,
            model=model,
            reasoning_effort=reasoning,
            input_limit=inputs,
            max_output_tokens=output,
            timeout_seconds=timeout,
            definition=registry[provider][model],
        )
    )


@cache
def _default(inputs):
    # Freeze the I.7G baseline independently of the editable deployment registry.
    # Tuple order and Decimal representation are part of the compatibility binding.
    return ModelConfiguration(
        provider="openai",
        model=PROFILE.model,
        reasoning_effort=PROFILE.reasoning_effort,
        input_limit=inputs,
        max_output_tokens=PROFILE.max_output_tokens,
        timeout_seconds=100,
        definition=ModelDefinition(
            reasoning_efforts=("none", "low", "medium", "high", "xhigh", "max"),
            capabilities=(
                "text",
                "image",
                "original_detail",
                "exact_count",
                "structured_outputs",
                "explicit_cache",
                "no_store",
                "no_truncation",
            ),
            context_window=1_050_000,
            output_limit=128_000,
            pricing_basis="openai-terra-standard-2026-12",
            input_per_million=Decimal("1"),
            cached_input_per_million=Decimal("0.05"),
            output_per_million=Decimal("5"),
            long_context_after=272_000,
            long_input_multiplier=Decimal("2"),
            long_output_multiplier=Decimal("1.5"),
        ),
    )


def baseline_stage(stage):
    return _default(
        PROFILE.recognition_input_limit
        if stage in (RECOGNITION, "recognition")
        else PROFILE.attribute_input_limit
    )


def effective_stages(settings):
    try:
        registry = load_model_registry(settings.extraction_model_registry)
        return {
            stage: _build_stage(
                registry,
                provider=getattr(settings, f"{prefix}_provider"),
                model=getattr(settings, f"{prefix}_model"),
                reasoning=getattr(settings, f"{prefix}_reasoning_effort"),
                inputs=inputs,
                output=getattr(settings, f"{prefix}_max_output_tokens"),
                timeout=getattr(settings, f"{prefix}_timeout_seconds")
                or settings.extraction_timeout_seconds,
            )
            for stage, prefix, inputs in (
                (RECOGNITION, "extraction_stage1", PROFILE.recognition_input_limit),
                (ATTRIBUTES, "extraction_stage2", PROFILE.attribute_input_limit),
            )
        }
    except (KeyError, ValueError, OSError, TypeError) as exc:
        raise ExtractionError(
            "Invalid extraction model configuration. Check the selected providers, model registry, "
            "capabilities, pricing, reasoning and stage limits."
        ) from exc


def pinned_stage(policy, stage):
    if "stages" in policy:
        snapshot = policy["stages"][stage]
        config = _require_stage(ModelConfiguration.model_validate(snapshot["configuration"]))
        if config.fingerprint != snapshot["fingerprint"]:
            raise ValueError("Extraction stage configuration fingerprint does not match")
        return config
    # Operations sealed before configurable models have an implicit, qualified profile.
    config = baseline_stage(stage)
    pricing = policy["pricing"]
    definition = ModelDefinition.model_validate(
        config.definition.model_dump()
        | {
            key: pricing[key]
            for key in ("input_per_million", "cached_input_per_million", "output_per_million")
        }
        | {"pricing_basis": pricing["basis"]}
    )
    return config.model_copy(
        update={
            "definition": definition,
            "timeout_seconds": policy["transport"]["timeout_seconds"],
        }
    )


def execution_provider(policy, config):
    return "fake" if policy["provider"] == "fake" else config.provider
