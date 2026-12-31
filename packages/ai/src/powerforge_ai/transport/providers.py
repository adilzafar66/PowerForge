"""Provider adapter and transmission contracts."""

from time import monotonic
from typing import TYPE_CHECKING, Protocol

from .errors import DispatchLeaseExpired

if TYPE_CHECKING:
    from powerforge_ai.models.configuration import ModelConfiguration
    from powerforge_ai.models.usage import Usage

MAX_RESPONSE_BYTES = 512 * 1024


class Transport(Protocol):
    def count(self, wire: bytes) -> int: ...
    def generate(self, wire: bytes, *, deadline: float) -> bytes: ...


class ProviderAdapter(Protocol):
    def structured_output(self, name: str, schema: dict) -> dict: ...
    def structured_image_request(
        self,
        model: str,
        effort: str,
        instructions: str,
        images: list[tuple[bytes, str]],
        detail: str,
        schema_name: str,
        schema: dict,
        max_output_tokens: int,
    ) -> dict: ...
    def structured_image_request_bytes(self, body: dict) -> int: ...
    def text_part(self, text: str) -> dict[str, str]: ...
    def image_part(self, data: bytes, mime_type: str, detail: str) -> dict[str, str]: ...
    def image_capacity(
        self, size: int, mime_type: str, detail: str
    ) -> tuple[dict[str, str], int]: ...
    def non_image_bytes_and_count(self, wire: bytes) -> tuple[int, int]: ...
    def generation_envelope(
        self, model: str, reasoning_effort: str, max_output_tokens: int
    ) -> dict: ...
    def generation(
        self,
        config: "ModelConfiguration",
        instructions: str,
        content: list[dict],
        schema_name: str,
        schema: dict,
    ) -> dict: ...
    def count_body(self, body: dict) -> dict: ...
    def serialize(self, body: dict) -> tuple[bytes, bytes]: ...
    def payload(self, raw: bytes, model: str) -> object: ...
    def usage(self, raw: bytes, exact_input: int, config: "ModelConfiguration") -> "Usage": ...
    def ready(self, settings) -> bool: ...
    def transport(self, settings, config: "ModelConfiguration") -> Transport: ...


def adapter(provider: str) -> ProviderAdapter:
    from powerforge_ai.adapters.openai.responses import OpenAIAdapter

    adapters = {"openai": OpenAIAdapter}
    try:
        return adapters[provider]()
    except KeyError:
        raise ValueError("Provider adapter is unavailable") from None


def require_dispatch_window(deadline: float):
    if monotonic() >= deadline:
        raise DispatchLeaseExpired
