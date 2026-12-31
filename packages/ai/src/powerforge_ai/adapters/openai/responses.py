"""OpenAI synchronous Standard Responses serialization, parsing, and transport."""

import json

import httpx

from powerforge_ai.models.usage import Usage
from powerforge_ai.serialization import canonical_json, read_response_json
from powerforge_ai.transport.errors import EnvelopeError, TransportFailure
from powerforge_ai.transport.providers import MAX_RESPONSE_BYTES, require_dispatch_window

from .content import (
    image_capacity,
    image_part,
    structured_image_request,
    structured_image_request_bytes,
    structured_output,
    text_part,
    user_message,
)

_COUNT_KEYS = ("model", "input", "instructions", "reasoning", "text", "truncation")


def generation_envelope(model, reasoning_effort, max_output_tokens):
    return {
        "model": model,
        "reasoning": {"effort": reasoning_effort},
        "max_output_tokens": max_output_tokens,
        "prompt_cache_options": {"mode": "explicit"},
        "service_tier": "default",
        "store": False,
        "truncation": "disabled",
    }


class OpenAIResponsesTransport:
    def __init__(self, key, timeout):
        self.key = key
        self.timeout = timeout

    def _post(self, path, wire, *, deadline=None):
        try:
            return self._send(path, wire, deadline=deadline)
        except httpx.HTTPStatusError as exc:
            raise TransportFailure(f"OpenAI HTTP {exc.response.status_code}") from None
        except httpx.HTTPError:
            raise TransportFailure("OpenAI transport unavailable") from None

    def _send(self, path, wire, *, deadline):
        def check_lease(_request):
            require_dispatch_window(deadline)

        with httpx.Client(
            base_url="https://api.openai.com/v1/",
            timeout=self.timeout,
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
            transport=httpx.HTTPTransport(retries=0),
            follow_redirects=False,
            trust_env=False,
            event_hooks={"request": [check_lease]} if deadline is not None else None,
        ) as client:
            with client.stream("POST", path, content=wire) as response:
                response.raise_for_status()
                raw = bytearray()
                for chunk in response.iter_bytes():
                    if len(raw) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise TransportFailure("OpenAI response exceeds the audit bound")
                    raw.extend(chunk)
        return bytes(raw)

    def count(self, wire):
        raw = self._post("responses/input_tokens", wire)
        try:
            return read_response_json(raw)["input_tokens"]
        except (ValueError, KeyError, TypeError):
            raise TransportFailure("OpenAI input count unavailable") from None

    def generate(self, wire, *, deadline):
        return self._post("responses", wire, deadline=deadline)


def _payload(raw: bytes, model: str) -> object:
    # The cap bounds decoding only. The profile's output token gate is separate.
    if len(raw) > MAX_RESPONSE_BYTES:
        raise EnvelopeError("response_capacity")
    try:
        envelope = read_response_json(raw)
        if not isinstance(envelope, dict):
            raise EnvelopeError("invalid_provider_envelope")
        if envelope.get("model") != model:
            raise EnvelopeError("unexpected_model")
        if (
            envelope.get("status") != "completed"
            or envelope.get("incomplete_details") is not None
            or envelope.get("error") is not None
        ):
            raise EnvelopeError("provider_response_not_completed")
        output = envelope["output"]
        if not isinstance(output, list):
            raise EnvelopeError("invalid_provider_output")
        messages = []
        for item in output:
            if item["type"] == "reasoning":
                continue
            if (
                item["type"] != "message"
                or item.get("role") != "assistant"
                or item.get("status") != "completed"
            ):
                raise EnvelopeError("invalid_provider_message")
            messages.append(item)
        if len(messages) != 1:
            raise EnvelopeError("invalid_provider_output")
        parts = messages[0]["content"]
        if not isinstance(parts, list):
            raise EnvelopeError("invalid_provider_output")
        if any(part["type"] == "refusal" for part in parts):
            raise EnvelopeError("provider_refusal")
        if len(parts) != 1 or parts[0]["type"] != "output_text":
            raise EnvelopeError("invalid_provider_output")
        payload = read_response_json(parts[0]["text"].encode("utf-8"))
    except EnvelopeError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise EnvelopeError("invalid_provider_output") from None
    return payload


def _usage(raw: bytes, exact_input: int, config) -> Usage:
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
            body["model"] != config.model
            or body.get("service_tier", "default") != "default"
            or any(type(n) is not int for n in (inp, out, cached, reasoning))
            or not 0 <= cached <= inp <= exact_input
            or not 0 <= reasoning <= out <= config.max_output_tokens
            or details.get("cache_write_tokens", 0)
            or any((details.get("cache_write_tokens_details") or {}).values())
        ):
            raise ValueError("Provider usage cannot be settled against this reservation")
    except (AttributeError, KeyError, TypeError):
        raise ValueError("Provider usage unavailable") from None
    return Usage(inp, cached, out, reasoning)


class OpenAIAdapter:
    text_part = staticmethod(text_part)
    image_part = staticmethod(image_part)
    image_capacity = staticmethod(image_capacity)
    structured_output = staticmethod(structured_output)
    structured_image_request = staticmethod(structured_image_request)
    structured_image_request_bytes = staticmethod(structured_image_request_bytes)

    @staticmethod
    def non_image_bytes_and_count(wire: bytes) -> tuple[int, int]:
        content = json.loads(wire)["input"][0]["content"]
        urls = [item["image_url"] for item in content if item["type"] == "input_image"]
        return len(wire) - sum(map(len, urls)), len(urls)

    generation_envelope = staticmethod(generation_envelope)

    @staticmethod
    def generation(config, instructions, content, schema_name, schema):
        return generation_envelope(
            config.model, config.reasoning_effort, config.max_output_tokens
        ) | {
            "instructions": instructions,
            "input": user_message(content),
            "text": structured_output(schema_name, schema),
        }

    @staticmethod
    def count_body(body):
        return {key: body[key] for key in _COUNT_KEYS}

    @classmethod
    def serialize(cls, body):
        return canonical_json(body).encode(), canonical_json(cls.count_body(body)).encode()

    @staticmethod
    def ready(settings):
        return bool(settings.openai_api_key)

    @staticmethod
    def transport(settings, config):
        if not settings.openai_api_key:
            raise ValueError("OpenAI credentials unavailable")
        return OpenAIResponsesTransport(settings.openai_api_key, config.timeout_seconds)

    payload = staticmethod(_payload)
    usage = staticmethod(_usage)
