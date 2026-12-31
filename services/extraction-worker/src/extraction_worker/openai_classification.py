"""OpenAI Responses API adapter. Returns only the package result models."""

from __future__ import annotations

import logging
import time
from typing import Any

from pydantic import BaseModel, ValidationError

from powerforge_ai.adapters.openai import sdk
from powerforge_ai.adapters.openai.content import image_part, text_part
from powerforge_ai.providers import (
    ClassificationUsage,
    ClassifyDocumentRequest,
    ClassifyPagesRequest,
    DocumentClassificationResponse,
    DocumentClassificationResult,
    PageClassificationResponse,
    PageClassificationResult,
)
from powerforge_ai.transport.errors import ProviderError, ProviderErrorCode
from powerforge_document_classification.errors import (
    ClassificationErrorCode,
    ClassificationProviderError,
)
from powerforge_document_classification.whole_document import (
    ProviderClassificationDecision,
    WholeDocumentRequest,
    WholeDocumentResponse,
)
from powerforge_shared.config import Settings

logger = logging.getLogger(__name__)

_MAX_ATTEMPTS = 3
_RETRYABLE = frozenset(
    {
        ClassificationErrorCode.PROVIDER_RATE_LIMITED,
        ClassificationErrorCode.PROVIDER_UNAVAILABLE,
        ClassificationErrorCode.PROVIDER_TIMEOUT,
    }
)


class _PageBatchSchema(BaseModel):
    pages: list[PageClassificationResult]


class OpenAIClassificationProvider:
    """One stateless Responses call at a time. No tools, no stored responses."""

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self._settings = settings
        self._client = (
            client
            if client is not None
            else sdk.create_client(
                settings.openai_api_key, settings.ai_classification_timeout_seconds
            )
        )

    def classify_whole_document(self, request: WholeDocumentRequest) -> WholeDocumentResponse:
        body = request.provider_body(
            self._settings.ai_classification_model,
            self._settings.ai_classification_reasoning_effort,
        )
        started = time.perf_counter()
        try:
            response = sdk.create_response(
                self._client, body, float(self._settings.ai_classification_timeout_seconds)
            )
            output = sdk.completed_text(response)
        except ProviderError as exc:
            raise _classification_error(exc) from None
        try:
            return WholeDocumentResponse(
                result=ProviderClassificationDecision.model_validate_json(output).classification,
                usage=_usage(self._settings, response, len(request.images), started),
            )
        except (ValidationError, TypeError):
            raise ClassificationProviderError(
                ClassificationErrorCode.INVALID_PROVIDER_RESPONSE,
                diagnostic="The OpenAI response failed classification contract validation.",
            ) from None

    def classify_document(self, request: ClassifyDocumentRequest) -> DocumentClassificationResponse:
        parsed, usage = self._parse(
            schema=DocumentClassificationResult,
            instructions=request.instructions,
            content=_document_content(request, self._settings.ai_classification_image_detail),
            image_count=len(request.images),
        )
        return DocumentClassificationResponse(result=parsed, usage=usage)

    def classify_pages(self, request: ClassifyPagesRequest) -> PageClassificationResponse:
        images = [page.image for page in request.pages if page.image is not None]
        parsed, usage = self._parse(
            schema=_PageBatchSchema,
            instructions=request.instructions,
            content=_page_content(request, self._settings.ai_classification_image_detail),
            image_count=len(images),
        )
        return PageClassificationResponse(pages=parsed.pages, usage=usage)

    def _parse(
        self,
        *,
        schema: type[BaseModel],
        instructions: str,
        content: list[dict[str, Any]],
        image_count: int,
    ) -> tuple[Any, ClassificationUsage]:
        last: ClassificationProviderError | None = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            started = time.perf_counter()
            try:
                parsed, response = sdk.parse_response(
                    self._client,
                    model=self._settings.ai_classification_model,
                    effort=self._settings.ai_classification_reasoning_effort,
                    instructions=instructions,
                    content=content,
                    schema=schema,
                    timeout=float(self._settings.ai_classification_timeout_seconds),
                )
                return parsed, _usage(self._settings, response, image_count, started)
            except ClassificationProviderError as exc:
                last = exc
            except ProviderError as exc:
                last = _classification_error(exc)
            except Exception:
                last = ClassificationProviderError(
                    ClassificationErrorCode.INVALID_PROVIDER_RESPONSE
                )
            if last.code not in _RETRYABLE or attempt == _MAX_ATTEMPTS:
                raise last
            logger.warning(
                "classification provider call failed",
                extra={"error_code": last.code.value, "attempt": attempt},
            )
        assert last is not None
        raise last


def _document_content(request: ClassifyDocumentRequest, detail: str) -> list[dict[str, Any]]:
    parts = [
        text_part(
            f"filename: {request.filename}\n"
            f"extension: {request.extension}\n"
            f"page_count: {request.page_count}"
        )
    ]
    parts.extend(
        text_part(f"page {excerpt.page_number}:\n{excerpt.text}")
        for excerpt in request.text_excerpts
    )
    parts.extend(image_part(image.data, image.mime_type, detail) for image in request.images)
    return parts


def _page_content(request: ClassifyPagesRequest, detail: str) -> list[dict[str, Any]]:
    parts = [text_part(f"filename: {request.filename}\nextension: {request.extension}")]
    for page in request.pages:
        if page.text:
            parts.append(text_part(f"page {page.page_number}:\n{page.text}"))
        if page.image is not None:
            parts.append(image_part(page.image.data, page.image.mime_type, detail))
    return parts


def _usage(
    settings: Settings,
    response: object,
    image_count: int,
    started: float,
) -> ClassificationUsage:
    try:
        usage = sdk.sdk_usage(response)
    except ProviderError as exc:
        raise _classification_error(exc) from None
    return ClassificationUsage(
        provider="openai",
        model=settings.ai_classification_model,
        image_count=image_count,
        latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
        **usage,
    )


def _classification_error(exc: ProviderError) -> ClassificationProviderError:
    code = (
        ClassificationErrorCode.CLASSIFICATION_LIMIT_EXCEEDED
        if exc.code == ProviderErrorCode.CAPACITY
        else ClassificationErrorCode(exc.code.value)
    )
    diagnostics = {
        "max_output_tokens": "OpenAI reached the classification output token limit.",
        "content_filter": "OpenAI stopped classification due to content filtering.",
        "incomplete": "OpenAI returned an incomplete classification response.",
        "not_completed": "OpenAI did not complete the classification response.",
        "missing_usage": "OpenAI returned a classification response without usage metadata.",
    }
    return ClassificationProviderError(
        code, diagnostic=diagnostics.get(exc.detail) if exc.detail is not None else None
    )
