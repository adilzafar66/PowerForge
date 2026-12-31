"""Normalized provider usage and billing against a pinned model configuration."""

from dataclasses import dataclass

from .configuration import MILLION, ModelConfiguration


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    reasoning_tokens: int

    def cost(self, config: ModelConfiguration, exact_input: int):
        # Price the full request using the more conservative tier if counts differ.
        inp, cached, out = config.definition.rates(max(exact_input, self.input_tokens))
        return (
            inp * (self.input_tokens - self.cached_tokens)
            + cached * self.cached_tokens
            + out * self.output_tokens
        ) / MILLION
