"""OpenAI adapter contract. The SDK client is injected and no socket is opened."""

from __future__ import annotations

import base64
import json
import socket
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pydantic import BaseModel

from extraction_worker.openai_classification import OpenAIClassificationProvider
from powerforge_ai.providers import (
    ClassificationImageInput,
    ClassificationTextExcerpt,
    ClassifyDocumentRequest,
    ClassifyPageInput,
    ClassifyPagesRequest,
    DocumentClassificationResponse,
    DocumentClassificationResult,
    PageClassificationResponse,
    PageClassificationResult,
)
from powerforge_document_classification.errors import (
    ClassificationErrorCode,
    ClassificationProviderError,
)
from powerforge_shared.config import Settings


class _ScriptedResponses:
    def __init__(self, items: list[object]) -> None:
        self.items = list(items)
        self.calls: list[dict[str, object]] = []

    def parse(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _ScriptedClient:
    def __init__(self, items: list[object]) -> None:
        self.responses = _ScriptedResponses(items)


@pytest.fixture(autouse=True)
def _no_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(*args: object, **kwargs: object) -> None:
        raise AssertionError("adapter test opened a socket")

    monkeypatch.setattr(socket, "create_connection", blocked)


def _settings() -> Settings:
    return Settings(
        ai_provider="openai",
        ai_classification_model="gpt-test-model",
        ai_classification_reasoning_effort="medium",
        ai_classification_image_detail="high",
        ai_classification_timeout_seconds=15,
        openai_api_key="sk-test",
    )


def _image() -> ClassificationImageInput:
    return ClassificationImageInput(page_number=1, mime_type="image/webp", data=b"RIFFWEBP")


def _document_request() -> ClassifyDocumentRequest:
    return ClassifyDocumentRequest(
        filename="sheet.pdf",
        extension=".pdf",
        page_count=1,
        text_excerpts=[ClassificationTextExcerpt(page_number=1, text="bus rating")],
        images=[_image()],
        allowed_types=("SINGLE_LINE_DIAGRAM",),
        instructions="Choose a document class.",
    )


def _usage() -> SimpleNamespace:
    return SimpleNamespace(
        input_tokens=11,
        output_tokens=7,
        input_tokens_details=SimpleNamespace(cached_tokens=2),
        output_tokens_details=SimpleNamespace(reasoning_tokens=1),
    )


def _parsed_document() -> SimpleNamespace:
    return SimpleNamespace(
        id="resp_doc",
        output=[],
        output_parsed=DocumentClassificationResult(
            predicted_type="SINGLE_LINE_DIAGRAM",
            confidence_score=0.91,
            rationale="One line.",
        ),
        usage=_usage(),
    )


def _request() -> httpx.Request:
    return httpx.Request("POST", "https://api.openai.com/v1/responses")


def _status(status_code: int, error_type: type[Exception]) -> Exception:
    response = httpx.Response(status_code, request=_request())
    return error_type("provider error", response=response, body=None)


def test_document_call_uses_responses_structured_output_and_maps_usage() -> None:
    client = _ScriptedClient([_parsed_document()])
    provider = OpenAIClassificationProvider(_settings(), client)
    result = provider.classify_document(_document_request())
    assert isinstance(result, DocumentClassificationResponse)
    assert isinstance(result.result, DocumentClassificationResult)
    assert type(result).__module__.startswith("powerforge_ai")
    assert type(result.result).__module__.startswith("powerforge_ai")
    assert result.result.predicted_type == "SINGLE_LINE_DIAGRAM"
    assert result.usage.provider == "openai"
    assert result.usage.model == "gpt-test-model"
    assert result.usage.provider_response_id == "resp_doc"
    assert result.usage.input_tokens == 11
    assert result.usage.cached_input_tokens == 2
    assert result.usage.output_tokens == 7
    assert result.usage.reasoning_tokens == 1
    assert result.usage.image_count == 1
    call = client.responses.calls[0]
    assert call["model"] == "gpt-test-model"
    assert call["store"] is False
    assert call["text_format"] is DocumentClassificationResult
    assert issubclass(call["text_format"], BaseModel)
    assert call["reasoning"] == {"effort": "medium"}
    assert call["timeout"] == 15.0
    assert call["instructions"] == "Choose a document class."
    assert "tools" not in call
    assert "background" not in call
    assert "conversation" not in call
    parts = call["input"][0]["content"]
    image = next(part for part in parts if part["type"] == "input_image")
    assert image["detail"] == "high"
    assert image["image_url"].startswith("data:image/webp;base64,")
    encoded = image["image_url"].split(",", 1)[1]
    assert base64.b64decode(encoded) == b"RIFFWEBP"
    assert "sheet.pdf" in parts[0]["text"]
    assert not any(part["type"] == "input_file" for part in parts)


def test_page_call_sends_image_bytes_and_returns_page_results() -> None:
    parsed = SimpleNamespace(
        id="resp_pages",
        output=[],
        output_parsed={
            "pages": [
                {
                    "page_number": 1,
                    "predicted_type": "ELECTRICAL_DRAWING",
                    "confidence_score": 0.8,
                }
            ]
        },
        usage=_usage(),
    )
    client = _ScriptedClient([parsed])
    provider = OpenAIClassificationProvider(_settings(), client)
    request = ClassifyPagesRequest(
        filename="sheet.pdf",
        extension=".pdf",
        pages=[ClassifyPageInput(page_number=1, text="panel", image=_image())],
        allowed_types=("ELECTRICAL_DRAWING",),
        instructions="Choose a page class.",
    )
    result = provider.classify_pages(request)
    assert isinstance(result, PageClassificationResponse)
    assert isinstance(result.pages[0], PageClassificationResult)
    assert result.pages[0].predicted_type == "ELECTRICAL_DRAWING"
    assert result.usage.image_count == 1
    call = client.responses.calls[0]
    assert call["text_format"].model_fields.keys() == {"pages"}
    assert "tools" not in call
    image = next(part for part in call["input"][0]["content"] if part["type"] == "input_image")
    assert image["detail"] == "high"
    assert base64.b64decode(image["image_url"].split(",", 1)[1]) == b"RIFFWEBP"


def test_refusal_is_not_retried() -> None:
    refused = SimpleNamespace(
        id="resp_refuse",
        output=[
            SimpleNamespace(
                type="message",
                content=[SimpleNamespace(type="refusal", refusal="no")],
            )
        ],
        output_parsed=None,
        usage=_usage(),
    )
    client = _ScriptedClient([refused])
    provider = OpenAIClassificationProvider(_settings(), client)
    with pytest.raises(ClassificationProviderError) as caught:
        provider.classify_document(_document_request())
    assert caught.value.code == ClassificationErrorCode.PROVIDER_REFUSAL
    assert len(client.responses.calls) == 1


def test_auth_is_not_retried_and_rate_limit_retries_twice() -> None:
    import openai

    auth = _ScriptedClient([_status(401, openai.AuthenticationError)])
    provider = OpenAIClassificationProvider(_settings(), auth)
    with pytest.raises(ClassificationProviderError) as caught:
        provider.classify_document(_document_request())
    assert caught.value.code == ClassificationErrorCode.PROVIDER_AUTH_ERROR
    assert len(auth.responses.calls) == 1

    limited = _ScriptedClient(
        [
            _status(429, openai.RateLimitError),
            _status(429, openai.RateLimitError),
            _parsed_document(),
        ]
    )
    recovered = OpenAIClassificationProvider(_settings(), limited)
    result = recovered.classify_document(_document_request())
    assert result.result.predicted_type == "SINGLE_LINE_DIAGRAM"
    assert len(limited.responses.calls) == 3

    exhausted = _ScriptedClient([_status(429, openai.RateLimitError) for _ in range(3)])
    failing = OpenAIClassificationProvider(_settings(), exhausted)
    with pytest.raises(ClassificationProviderError) as limited_error:
        failing.classify_document(_document_request())
    assert limited_error.value.code == ClassificationErrorCode.PROVIDER_RATE_LIMITED
    assert len(exhausted.responses.calls) == 3


def test_timeout_and_unavailable_retry_then_map() -> None:
    import openai

    request = _request()
    timed = _ScriptedClient([openai.APITimeoutError(request) for _ in range(3)])
    provider = OpenAIClassificationProvider(_settings(), timed)
    with pytest.raises(ClassificationProviderError) as timeout_error:
        provider.classify_document(_document_request())
    assert timeout_error.value.code == ClassificationErrorCode.PROVIDER_TIMEOUT
    assert len(timed.responses.calls) == 3

    down = _ScriptedClient(
        [openai.APIConnectionError(message="down", request=request) for _ in range(3)]
    )
    unavailable = OpenAIClassificationProvider(_settings(), down)
    with pytest.raises(ClassificationProviderError) as connection_error:
        unavailable.classify_document(_document_request())
    assert connection_error.value.code == ClassificationErrorCode.PROVIDER_UNAVAILABLE

    server = _ScriptedClient([_status(500, openai.InternalServerError) for _ in range(3)])
    server_provider = OpenAIClassificationProvider(_settings(), server)
    with pytest.raises(ClassificationProviderError) as server_error:
        server_provider.classify_document(_document_request())
    assert server_error.value.code == ClassificationErrorCode.PROVIDER_UNAVAILABLE
    assert len(server.responses.calls) == 3


def test_invalid_output_is_not_retried() -> None:
    invalid = SimpleNamespace(id="resp_bad", output=[], output_parsed=None, usage=_usage())
    client = _ScriptedClient([invalid, invalid])
    provider = OpenAIClassificationProvider(_settings(), client)
    with pytest.raises(ClassificationProviderError) as caught:
        provider.classify_document(_document_request())
    assert caught.value.code == ClassificationErrorCode.INVALID_PROVIDER_RESPONSE
    assert len(client.responses.calls) == 1


def test_client_timeout_comes_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class _FakeOpenAI:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setattr("openai.OpenAI", _FakeOpenAI)
    OpenAIClassificationProvider(_settings())
    assert captured["api_key"] == "sk-test"
    assert captured["timeout"] == 15
    assert captured["max_retries"] == 0


def test_whole_document_wire_is_one_exact_image_only_request():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from powerforge_document_classification.whole_document import (
        CONTRACT_HASH,
        PROMPT,
        WholeDocumentRequest,
    )

    decision = {
        "document_type": "SHOP_DRAWING",
        "equipment": {"registry_type": "BUS", "general": None, "subtype": "PANELBOARD"},
        "equipment_scope": "MULTIPLE",
        "equipment_tag": None,
    }
    sdk = Mock()
    sdk.responses.create.return_value = SimpleNamespace(
        status="completed",
        output=[],
        output_text=json.dumps({"classification": decision}),
        usage=SimpleNamespace(input_tokens=200, output_tokens=50),
        id="fixture",
    )
    settings = Settings(_env_file=None)
    adapter = OpenAIClassificationProvider(settings, client=sdk)
    request = WholeDocumentRequest(
        filename="private org.pdf",
        images=(
            ClassificationImageInput(page_number=1, mime_type="image/webp", data=b"page-one"),
            ClassificationImageInput(page_number=2, mime_type="image/webp", data=b"page-two"),
        ),
    )
    assert adapter.classify_whole_document(request).result.equipment_scope == "MULTIPLE"
    sdk.responses.create.assert_called_once()
    wire = sdk.responses.create.call_args.kwargs
    assert wire["model"] == settings.ai_classification_model
    assert wire["timeout"] == settings.ai_classification_timeout_seconds
    assert wire["instructions"] == PROMPT
    assert CONTRACT_HASH == "eed39f4e666e5186317e81b269d93c361ede28c85507d66272cbdddb8bed3ba6"
    assert wire["store"] is False
    assert [item["image_url"] for item in wire["input"][0]["content"]] == [
        "data:image/webp;base64,cGFnZS1vbmU=",
        "data:image/webp;base64,cGFnZS10d28=",
    ]
    assert all(
        item["type"] == "input_image" and item["detail"] == "low"
        for item in wire["input"][0]["content"]
    )
    assert "private org" not in str(wire)
    assert wire["text"]["format"]["strict"] is True
    assert wire["text"]["format"]["schema"]["required"] == ["classification"]

    sdk.responses.create.return_value.output_text = json.dumps(decision)
    with pytest.raises(ClassificationProviderError) as error:
        adapter.classify_whole_document(request)
    assert error.value.code == ClassificationErrorCode.INVALID_PROVIDER_RESPONSE
    assert (
        error.value.diagnostic == "The OpenAI response failed classification contract validation."
    )


@pytest.mark.parametrize(
    ("case", "pages", "registry_type", "subtype", "scope", "route"),
    [
        ("panel-1p-and-2p", 1, "BUS", "PANELBOARD", "SINGLE", "DIRECT"),
        ("panel-3p-branch", 1, "BUS", "PANELBOARD", "MULTIPLE", "STANDARD"),
        ("panel-indeterminate-poles", 1, "BUS", "PANELBOARD", "UNKNOWN", "STANDARD"),
        ("panel-3p-main-and-indeterminate-branch", 1, "BUS", "PANELBOARD", "MULTIPLE", "STANDARD"),
        ("same-type-panels", 2, "BUS", "PANELBOARD", "MULTIPLE", "STANDARD"),
        ("switchboard-eligible-breakers", 2, "BUS", "SWITCHBOARD", "MULTIPLE", "STANDARD"),
        ("mcc-with-eligible-starters", 2, "BUS", "MCC", "MULTIPLE", "STANDARD"),
        ("panel-separately-supplied-transformer", 2, None, None, "MULTIPLE", "STANDARD"),
        ("generator-and-breaker-on-page-40", 40, None, None, "MULTIPLE", "STANDARD"),
        ("five-transformers", 5, "TWO_WINDING_TRANSFORMER", None, "MULTIPLE", "STANDARD"),
        ("one-transformer-repeated-views", 5, "TWO_WINDING_TRANSFORMER", None, "SINGLE", "DIRECT"),
        ("3p-breaker-with-integral-trip-unit", 1, "LV_BREAKER", None, "SINGLE", "DIRECT"),
        ("two-pole-safety-switch", 1, "SINGLE_THROW_SWITCH", None, "SINGLE", "DIRECT"),
    ],
)
def test_whole_document_refined_equipment_scope_contract(
    case, pages, registry_type, subtype, scope, route
):
    """Exercise contract and routing with scripted labels, without testing model interpretation."""
    from unittest.mock import Mock

    from powerforge_document_classification.whole_document import WholeDocumentRequest
    from powerforge_extraction.direct_ownership import extraction_route

    general = "MIXED_EQUIPMENT" if registry_type is None else None
    expected = {
        "document_type": "SHOP_DRAWING",
        "equipment": {"registry_type": registry_type, "general": general, "subtype": subtype},
        "equipment_scope": scope,
        "equipment_tag": "LP-1" if subtype == "PANELBOARD" and case.startswith("panel-") else None,
    }
    sdk = Mock()
    sdk.responses.create.return_value = SimpleNamespace(
        status="completed",
        output=[],
        output_text=json.dumps({"classification": expected}),
        usage=_usage(),
    )
    request = WholeDocumentRequest(
        filename=f"{case}.pdf",
        images=tuple(
            ClassificationImageInput(
                page_number=page, mime_type="image/webp", data=f"fixture-page-{page}".encode()
            )
            for page in range(1, pages + 1)
        ),
    )
    decision = (
        OpenAIClassificationProvider(_settings(), client=sdk)
        .classify_whole_document(request)
        .result
    )
    assert decision.model_dump(mode="json") == expected
    sdk.responses.create.assert_called_once()
    content = sdk.responses.create.call_args.kwargs["input"][0]["content"]
    assert [base64.b64decode(item["image_url"].split(",", 1)[1]) for item in content] == [
        image.data for image in request.images
    ]

    confirmed = SimpleNamespace(
        id=uuid4(),
        revision_id=uuid4(),
        document_id=uuid4(),
        decision_revision=1,
        document_type=decision.document_type,
        equipment_type=decision.equipment.registry_type,
        equipment_subtype=decision.equipment.subtype,
        equipment_scope=decision.equipment_scope,
        equipment_tag=decision.equipment_tag,
        accepted_classification_prediction_id=uuid4(),
    )
    actual_route, _, owner = extraction_route(confirmed)
    assert actual_route == route
    assert (owner is not None) == (route == "DIRECT")


@pytest.mark.parametrize(
    ("status", "reason", "expected"),
    [
        (
            "incomplete",
            "max_output_tokens",
            "OpenAI reached the classification output token limit.",
        ),
        (
            "incomplete",
            "content_filter",
            "OpenAI stopped classification due to content filtering.",
        ),
        (
            "incomplete",
            "untrusted response data",
            "OpenAI returned an incomplete classification response.",
        ),
        ("failed", None, "OpenAI did not complete the classification response."),
        ("completed", None, "OpenAI returned a classification response without usage metadata."),
    ],
)
def test_whole_document_response_failures_preserve_safe_diagnostics(status, reason, expected):
    from unittest.mock import Mock

    from powerforge_document_classification.whole_document import WholeDocumentRequest

    sdk = Mock()
    sdk.responses.create.return_value = SimpleNamespace(
        status=status, incomplete_details=SimpleNamespace(reason=reason), output=[]
    )
    adapter = OpenAIClassificationProvider(_settings(), client=sdk)
    request = WholeDocumentRequest(filename="fixture", images=(_image(),))
    with pytest.raises(ClassificationProviderError) as error:
        adapter.classify_whole_document(request)
    assert error.value.code == ClassificationErrorCode.INVALID_PROVIDER_RESPONSE
    assert error.value.diagnostic == expected
    sdk.responses.create.assert_called_once()


@pytest.mark.parametrize("limit", ["images", "payload", "context"])
def test_whole_document_limit_prevents_any_provider_call(monkeypatch, limit):
    from unittest.mock import Mock

    from powerforge_document_classification import whole_document

    caps = {
        "images": ("MAX_IMAGES", 1),
        "payload": ("MAX_BODY_BYTES", 150),
        "context": ("MAX_ESTIMATED_TOKENS", 10),
    }
    key, bound = caps[limit]
    monkeypatch.setattr(whole_document, key, bound)
    mock = Mock()
    adapter = OpenAIClassificationProvider(Settings(_env_file=None), client=mock)
    request = whole_document.WholeDocumentRequest(
        filename="fixture",
        images=tuple(
            ClassificationImageInput(page_number=page, mime_type="image/webp", data=b"data")
            for page in (1, 2)
        ),
    )
    with pytest.raises(ClassificationProviderError) as error:
        adapter.classify_whole_document(request)
    assert error.value.code == ClassificationErrorCode.CLASSIFICATION_LIMIT_EXCEEDED
    mock.responses.create.assert_not_called()


@pytest.mark.parametrize("missing", ["registry_type", "general", "subtype", "equipment_tag"])
def test_whole_document_requires_explicit_nullable_fields(missing):
    from unittest.mock import Mock

    from powerforge_document_classification.decision import ClassificationDecision
    from powerforge_document_classification.whole_document import WholeDocumentRequest

    decision = {
        "document_type": "SHOP_DRAWING",
        "equipment": {"registry_type": "SYNCHRONOUS_GENERATOR", "general": None, "subtype": None},
        "equipment_scope": "SINGLE",
        "equipment_tag": None,
    }
    if missing == "registry_type":
        decision["equipment"] = {"general": "UNKNOWN", "subtype": None}
    elif missing == "equipment_tag":
        del decision[missing]
    else:
        del decision["equipment"][missing]
    if missing != "equipment_tag":
        ClassificationDecision.model_validate(decision)
    sdk = Mock()
    sdk.responses.create.return_value = SimpleNamespace(
        status="completed",
        output=[],
        output_text=json.dumps({"classification": decision}),
        usage=SimpleNamespace(input_tokens=200, output_tokens=50),
    )
    provider = OpenAIClassificationProvider(Settings(_env_file=None), client=sdk)
    request = WholeDocumentRequest(
        filename="fixture",
        images=(ClassificationImageInput(page_number=1, mime_type="image/webp", data=b"page"),),
    )
    with pytest.raises(ClassificationProviderError) as error:
        provider.classify_whole_document(request)
    assert error.value.code == ClassificationErrorCode.INVALID_PROVIDER_RESPONSE


def test_whole_document_rejects_mixed_equipment_with_tag_without_retry_or_response_leak(caplog):
    from unittest.mock import Mock

    from powerforge_document_classification.whole_document import WholeDocumentRequest

    sdk = Mock()
    sdk.responses.create.return_value = SimpleNamespace(
        status="completed",
        output=[],
        output_text=json.dumps(
            {
                "classification": {
                    "document_type": "SHOP_DRAWING",
                    "equipment": {
                        "registry_type": None,
                        "general": "MIXED_EQUIPMENT",
                        "subtype": None,
                    },
                    "equipment_scope": "MULTIPLE",
                    "equipment_tag": "private-diagnostic-tag",
                }
            }
        ),
        usage=_usage(),
    )
    request = WholeDocumentRequest(filename="fixture", images=(_image(),))
    with pytest.raises(ClassificationProviderError) as error:
        OpenAIClassificationProvider(_settings(), client=sdk).classify_whole_document(request)
    assert error.value.code == ClassificationErrorCode.INVALID_PROVIDER_RESPONSE
    assert (
        error.value.diagnostic == "The OpenAI response failed classification contract validation."
    )
    sdk.responses.create.assert_called_once()
    assert "private-diagnostic-tag" not in caplog.text
