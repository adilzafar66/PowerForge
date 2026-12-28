"""Qualified provider transport contract, pinned pricing and usage validation."""

from dataclasses import dataclass
from decimal import Decimal
from time import monotonic

from powerforge_extraction.response_diagnostics import read_response_json
from powerforge_extraction.stage_contracts import MAX_RESPONSE_BYTES

from .profile import PROFILE

PRICING_BASIS = "openai-terra-standard-2026-12"
# The qualified stage gates are below the long-context pricing threshold.
INPUT = Decimal("1")
CACHED = Decimal("0.05")
OUTPUT = Decimal("5")
MILLION = Decimal(1_000_000)
CONTEXT_WINDOW = 1_050_000


class DispatchLeaseExpired(Exception):
    """The transport's send window elapsed before any generation was sent."""


def require_dispatch_window(deadline: float):
    if monotonic() >= deadline:
        raise DispatchLeaseExpired


def reserve_cost(exact_input: int) -> Decimal:
    return (INPUT * exact_input + OUTPUT * PROFILE.max_output_tokens) / MILLION


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int
    cached_tokens: int
    output_tokens: int

    @property
    def cost(self) -> Decimal:
        return (
            INPUT * (self.input_tokens - self.cached_tokens)
            + CACHED * self.cached_tokens
            + OUTPUT * self.output_tokens
        ) / MILLION


def generation_usage(raw: bytes, exact_input: int) -> Usage:
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Response exceeds the bounded audit")
    body = read_response_json(raw)
    try:
        usage = body["usage"]
        inp, out = usage["input_tokens"], usage["output_tokens"]
        details = usage.get("input_tokens_details") or {}
        cached = details.get("cached_tokens", 0)
        reasoning = (usage.get("output_tokens_details") or {}).get("reasoning_tokens", 0)
        if (
            body["model"] != PROFILE.model
            or body.get("service_tier", "default") != "default"
            or any(type(n) is not int for n in (inp, out, cached, reasoning))
            or not 0 <= cached <= inp <= exact_input
            or not 0 <= reasoning <= out <= PROFILE.max_output_tokens
            or details.get("cache_write_tokens", 0)
            or any((details.get("cache_write_tokens_details") or {}).values())
        ):
            raise ValueError("Provider usage cannot be settled against this reservation")
    except (AttributeError, KeyError, TypeError):
        raise ValueError("Provider usage unavailable") from None
    return Usage(inp, cached, out)
