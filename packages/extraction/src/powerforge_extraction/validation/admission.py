"""Shared structural checks for recognition and assertion admission."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from powerforge_ai.transport.errors import EnvelopeError
from powerforge_ai.transport.providers import adapter

if TYPE_CHECKING:
    from powerforge_extraction.orchestration.requests import ExtractionRequest

Status = Literal["completed", "partial", "invalid"]
_PAGE_ONLY = re.compile(
    r"(?:see\s+)?(?:(?:original|pdf)\s+)*(?:pages?|pp?\.?|pgs?\.?)"
    r"\s*#?\s*\d+(?:\s*[-–/]\s*\d+|\s+of\s+\d+)?"
)
_GENERIC = re.compile(
    r"n/?a|unknown|none|no evidence|not specified|"
    r"(?:see\s+)?(?:page|table|figure|document|source|drawing|evidence)(?:\s*[\d.]+)?"
)


def _safe_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Invalid persisted text")
    value.encode("utf-8")
    return value


def meaningful(value: str) -> str:
    words = " ".join(_safe_text(value).casefold().split()).strip(" .:;!()[]")
    if (
        sum(char.isalnum() for char in words) < 3
        or not any(char.isalpha() for char in words)
        or _PAGE_ONLY.fullmatch(words)
        or _GENERIC.fullmatch(words)
    ):
        raise ValueError("Expected a source detail or a specific engineering basis")
    return value


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str
    ordinal: int | None = None
    source_ordinal: int | None = None
    issues: tuple = ()


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


def _response_collections(request: "ExtractionRequest", raw: bytes, *names: str) -> dict:
    config = request.model_config
    payload = adapter(config.provider).payload(raw, config.model)
    if (
        not isinstance(payload, dict)
        or set(payload) != set(names)
        or not all(isinstance(payload[name], list) for name in names)
    ):
        raise EnvelopeError("invalid_output_envelope")
    return payload
