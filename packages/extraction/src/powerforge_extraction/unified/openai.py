"""OpenAI synchronous Standard Responses serialization, parsing, and transport."""

import httpx

from powerforge_extraction.identities import canonical_json
from powerforge_extraction.response_diagnostics import read_response_json

from .limits import MAX_RESPONSE_BYTES
from .provider import EnvelopeError, TransportFailure, Usage, require_dispatch_window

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


class OpenAIDocumentExtraction:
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


def _payload(raw: bytes, model: str, collection: str, *, inventory=False):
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
    keys = {collection, "unresolved"} if inventory else {collection}
    if (
        not isinstance(payload, dict)
        or set(payload) != keys
        or not all(isinstance(payload[key], list) for key in keys)
    ):
        raise EnvelopeError("invalid_output_envelope")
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
    @staticmethod
    def generation(config, instructions, content, output_format):
        return generation_envelope(
            config.model, config.reasoning_effort, config.max_output_tokens
        ) | {
            "instructions": instructions,
            "input": [{"role": "user", "content": content}],
            "text": output_format,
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
        return OpenAIDocumentExtraction(settings.openai_api_key, config.timeout_seconds)

    payload = staticmethod(_payload)
    usage = staticmethod(_usage)
