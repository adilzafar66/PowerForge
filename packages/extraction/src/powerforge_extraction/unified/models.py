"""Validate deployment model definitions and resolve immutable, credential-free stage snapshots."""

import tomllib
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from powerforge_extraction.errors import ExtractionError
from powerforge_extraction.identities import identity_hash
from powerforge_shared.config import MAX_EXTRACTION_STAGE_TIMEOUT_SECONDS

from .profile import PROFILE

REGISTRY_PATH = Path(__file__).with_name("resources") / "models.toml"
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
Rate = Annotated[Decimal, Field(gt=0, allow_inf_nan=False, max_digits=14, decimal_places=8)]
MILLION = Decimal(1_000_000)


class ModelDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    reasoning_efforts: tuple[str, ...]
    capabilities: tuple[str, ...]
    context_window: int = Field(gt=1)
    output_limit: int = Field(gt=0)
    pricing_basis: str = Field(min_length=1, max_length=128)
    input_per_million: Rate
    cached_input_per_million: Rate
    output_per_million: Rate
    long_context_after: int | None = Field(default=None, gt=0)
    long_input_multiplier: Rate = Decimal(1)
    long_output_multiplier: Rate = Decimal(1)

    @model_validator(mode="after")
    def valid_definition(self):
        if (
            self.cached_input_per_million > self.input_per_million
            or self.output_limit >= self.context_window
            or self.long_input_multiplier < 1
            or self.long_output_multiplier < 1
            or (
                self.long_context_after is None
                and (self.long_input_multiplier != 1 or self.long_output_multiplier != 1)
            )
        ):
            raise ValueError("Invalid model capacity or pricing")
        return self

    def rates(self, input_tokens: int):
        base = self.input_per_million, self.cached_input_per_million, self.output_per_million
        if self.long_context_after is None or input_tokens <= self.long_context_after:
            return base
        return (
            base[0] * self.long_input_multiplier,
            base[1] * self.long_input_multiplier,
            base[2] * self.long_output_multiplier,
        )


class StageModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    model: str = Field(min_length=1, max_length=128)
    reasoning_effort: str
    input_limit: int = Field(gt=0)
    max_output_tokens: int = Field(ge=16, le=128_000)
    timeout_seconds: int = Field(ge=1, le=MAX_EXTRACTION_STAGE_TIMEOUT_SECONDS)
    definition: ModelDefinition

    @model_validator(mode="after")
    def supported_stage(self):
        from .provider import adapter

        adapter(self.provider)
        if not REQUIRED_CAPABILITIES <= set(self.definition.capabilities):
            raise ValueError("Model lacks required extraction capabilities")
        if self.reasoning_effort not in self.definition.reasoning_efforts:
            raise ValueError("Model does not support this reasoning effort")
        if (
            self.max_output_tokens > self.definition.output_limit
            or self.input_limit + self.max_output_tokens > self.definition.context_window
        ):
            raise ValueError("Stage token limits exceed model capacity")
        return self

    @property
    def fingerprint(self):
        return identity_hash(self.model_dump(mode="json"))

    def reserve(self, input_tokens: int):
        input_rate, _, output_rate = self.definition.rates(input_tokens)
        return (input_rate * input_tokens + output_rate * self.max_output_tokens) / MILLION

    def public(self):
        return {
            "provider": self.provider,
            "model": self.model,
            "reasoning_effort": self.reasoning_effort,
            "max_output_tokens": self.max_output_tokens,
            "timeout_seconds": self.timeout_seconds,
            "fingerprint": self.fingerprint,
            "pricing": self.definition.model_dump(
                mode="json",
                exclude={
                    "reasoning_efforts",
                    "capabilities",
                    "context_window",
                    "output_limit",
                },
            ),
        }


def _registry(path):
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _build_stage(registry, *, provider, model, reasoning, inputs, output, timeout):
    return StageModel(
        provider=provider,
        model=model,
        reasoning_effort=reasoning,
        input_limit=inputs,
        max_output_tokens=output,
        timeout_seconds=timeout,
        definition=registry[provider][model],
    )


@cache
def _default(inputs):
    # Freeze the I.7G baseline independently of the editable deployment registry.
    # Tuple order and Decimal representation are part of the compatibility binding.
    return StageModel(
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
        registry = _registry(
            Path(settings.extraction_model_registry)
            if settings.extraction_model_registry
            else REGISTRY_PATH
        )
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
    except (KeyError, ValueError, OSError, ValidationError, TypeError) as exc:
        raise ExtractionError(
            "Invalid extraction model configuration. Check the selected providers, model registry, "
            "capabilities, pricing, reasoning and stage limits."
        ) from exc


def pinned_stage(policy, stage):
    if "stages" in policy:
        snapshot = policy["stages"][stage]
        config = StageModel.model_validate(snapshot["configuration"])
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
