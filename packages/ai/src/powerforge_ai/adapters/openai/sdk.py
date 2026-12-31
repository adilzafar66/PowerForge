"""OpenAI SDK transport and response access for classification callers."""

from typing import Any

import openai
from pydantic import BaseModel, ValidationError

from powerforge_ai.transport.errors import ProviderError, ProviderErrorCode

from .content import user_message


def create_client(key: str | None, timeout: float) -> openai.OpenAI:
    return openai.OpenAI(api_key=key, timeout=timeout, max_retries=0)


def create_response(client: Any, body: dict, timeout: float) -> Any:
    try:
        return client.responses.create(**body, timeout=timeout)
    except Exception as exc:
        raise ProviderError(_error_code(exc)) from None


def completed_text(response: Any) -> str:
    if refused(response):
        raise ProviderError(ProviderErrorCode.REFUSAL)
    if response.status == "incomplete":
        reason = getattr(getattr(response, "incomplete_details", None), "reason", None)
        detail = reason if reason in ("max_output_tokens", "content_filter") else "incomplete"
        raise ProviderError(ProviderErrorCode.INVALID, detail=detail)
    if response.status != "completed":
        raise ProviderError(ProviderErrorCode.INVALID, detail="not_completed")
    if not getattr(response, "usage", None):
        raise ProviderError(ProviderErrorCode.INVALID, detail="missing_usage")
    return response.output_text


def parse_response(
    client: Any,
    *,
    model: str,
    effort: str,
    instructions: str,
    content: list[dict],
    schema: type[BaseModel],
    timeout: float,
) -> tuple[BaseModel, Any]:
    try:
        response = client.responses.parse(
            model=model,
            instructions=instructions,
            input=user_message(content),
            text_format=schema,
            store=False,
            reasoning={"effort": effort},
            timeout=timeout,
        )
    except Exception as exc:
        raise ProviderError(_error_code(exc)) from None
    if refused(response):
        raise ProviderError(ProviderErrorCode.REFUSAL)
    parsed = getattr(response, "output_parsed", None)
    if parsed is None:
        raise ProviderError(ProviderErrorCode.INVALID)
    try:
        return schema.model_validate(parsed), response
    except ValidationError:
        raise ProviderError(ProviderErrorCode.INVALID) from None


def refused(response: object) -> bool:
    for item in getattr(response, "output", None) or []:
        if getattr(item, "type", None) == "refusal":
            return True
        for content in getattr(item, "content", None) or []:
            if getattr(content, "type", None) == "refusal":
                return True
    return False


def sdk_usage(response: object) -> dict:
    raw = getattr(response, "usage", None)
    if raw is None:
        raise ProviderError(ProviderErrorCode.INVALID)
    input_details = getattr(raw, "input_tokens_details", None)
    output_details = getattr(raw, "output_tokens_details", None)
    return {
        "provider_response_id": getattr(response, "id", None),
        "input_tokens": getattr(raw, "input_tokens", None),
        "cached_input_tokens": getattr(input_details, "cached_tokens", None),
        "output_tokens": getattr(raw, "output_tokens", None),
        "reasoning_tokens": getattr(output_details, "reasoning_tokens", None),
    }


def _error_code(exc: Exception) -> ProviderErrorCode:
    if isinstance(exc, openai.APIStatusError) and (
        exc.status_code == 413 or exc.code == "context_length_exceeded"
    ):
        return ProviderErrorCode.CAPACITY
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return ProviderErrorCode.AUTH
    if isinstance(exc, openai.RateLimitError):
        return ProviderErrorCode.RATE_LIMIT
    if isinstance(exc, openai.APITimeoutError):
        return ProviderErrorCode.TIMEOUT
    if isinstance(exc, openai.APIConnectionError):
        return ProviderErrorCode.UNAVAILABLE
    if isinstance(exc, openai.APIStatusError) and exc.status_code >= 500:
        return ProviderErrorCode.UNAVAILABLE
    return ProviderErrorCode.INVALID
