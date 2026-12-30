"""Provider adapter boundary and financial usage accounting."""

from dataclasses import dataclass
from time import monotonic
from typing import Protocol

MILLION = 1_000_000


class DispatchLeaseExpired(Exception):
    """The transport's send window elapsed before any generation was sent."""


class EnvelopeError(ValueError):
    """A sanitized provider-envelope rejection independent of engineering admission."""


class TransportFailure(RuntimeError):
    """A provider transport failure whose diagnostic contains no request data."""


class Transport(Protocol):
    def count(self, wire: bytes) -> int: ...
    def generate(self, wire: bytes, *, deadline: float) -> bytes: ...


class ProviderAdapter(Protocol):
    def generation(self, config, instructions, content, output_format) -> dict: ...
    def count_body(self, body: dict) -> dict: ...
    def serialize(self, body: dict) -> tuple[bytes, bytes]: ...
    def payload(self, raw: bytes, model: str, collection: str, *, inventory=False) -> dict: ...
    def usage(self, raw: bytes, exact_input: int, config) -> "Usage": ...
    def ready(self, settings) -> bool: ...
    def transport(self, settings, config) -> Transport: ...


def adapter(provider: str) -> ProviderAdapter:
    from .openai import OpenAIAdapter

    adapters = {"openai": OpenAIAdapter}
    try:
        return adapters[provider]()
    except KeyError:
        raise ValueError("Extraction provider adapter is unavailable") from None


def require_dispatch_window(deadline: float):
    if monotonic() >= deadline:
        raise DispatchLeaseExpired


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    reasoning_tokens: int

    def cost(self, config, exact_input):
        # Price the full request using the more conservative tier if counts differ.
        inp, cached, out = config.definition.rates(max(exact_input, self.input_tokens))
        return (
            inp * (self.input_tokens - self.cached_tokens)
            + cached * self.cached_tokens
            + out * self.output_tokens
        ) / MILLION


def reserve_cost(exact_input):
    """Default profile cost used by offline qualification scripts."""
    from .models import RECOGNITION, baseline_stage

    return baseline_stage(RECOGNITION).reserve(exact_input)
