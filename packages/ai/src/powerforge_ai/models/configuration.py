"""Provider-neutral model configuration and Standard rate calculations."""

from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from powerforge_ai.serialization import identity_hash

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


class ModelConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    model: str = Field(min_length=1, max_length=128)
    reasoning_effort: str
    input_limit: int = Field(gt=0)
    max_output_tokens: int = Field(gt=0)
    timeout_seconds: int = Field(gt=0)
    definition: ModelDefinition

    @model_validator(mode="after")
    def supported_configuration(self):
        from powerforge_ai.transport.providers import adapter

        adapter(self.provider)
        if self.reasoning_effort not in self.definition.reasoning_efforts:
            raise ValueError("Model does not support this reasoning effort")
        if (
            self.max_output_tokens > self.definition.output_limit
            or self.input_limit + self.max_output_tokens > self.definition.context_window
        ):
            raise ValueError("Token limits exceed model capacity")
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
