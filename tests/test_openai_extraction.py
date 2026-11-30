"""Exercise the live adapter using the installed SDK and an in-process HTTP transport."""

import json
from hashlib import sha256
from uuid import uuid4

import httpx
import openai
import pytest

from extraction_worker.openai_extraction import OpenAIExtractionProvider
from powerforge_ai.extraction import (
    AttributeOutput,
    ErrorCode,
    ExtractionRequest,
    ProviderFailure,
    RecognitionOutput,
)
from powerforge_extraction.extraction_profile import RESPONSES, STAGES, extraction_profile
from powerforge_extraction.performance import AttemptPerformance, active_performance
from powerforge_extraction.provider_body import dispatch_hash, encoded_body, responses_body
from powerforge_extraction.recognition import INPUT_VERSION, recognition_catalog_text
from powerforge_extraction.stage_contracts import stage_schema_version
from powerforge_shared.config import Settings


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize(
    "outcome, category, error_type",
    [
        ("success", None, None),
        ("timeout", None, None),
        ("connection", "TRANSPORT", "connection_error"),
        ("upstream", "TRANSPORT", "upstream_http_error"),
        ("incomplete", "INCOMPLETE", "max_output_tokens"),
        ("refusal", "REFUSAL", "refusal"),
        ("invalid", "JSON", "json_invalid"),
        ("envelope", "ENVELOPE", "invalid_envelope"),
        ("provider_schema", "ENVELOPE", "invalid_json_schema"),
        ("schema", "SCHEMA", "extra_forbidden"),
        ("pattern", "SCHEMA", "extra_forbidden"),
        ("cardinality", "FIELD_CONSTRAINT", "too_long"),
    ],
)
def test_responses_transport_is_bounded_and_retains_measured_usage(
    stage, outcome, category, error_type
):
    settings = Settings(_env_file=None, extraction_external_enabled=True)
    profile = extraction_profile(settings)
    payload = {"equipment": []} if stage == STAGES[0] else {"assertions": []}
    secret = "CONFIDENTIAL SOURCE STRING"
    if outcome == "schema":
        payload[secret] = secret
    if outcome == "pattern":
        payload["page_context_hash"] = secret
    if outcome == "cardinality":
        field = "equipment" if stage == STAGES[0] else "assertions"
        payload[field] = [None] * 513
    seen = []

    def respond(http_request):
        wire = json.loads(http_request.content)
        seen.append(wire)
        assert http_request.url.path == "/v1/responses"
        assert wire["store"] is False and "tools" not in wire
        if stage == STAGES[1]:
            assert wire["reasoning"] == {"effort": "medium"}
        else:
            assert "reasoning" not in wire
        assert wire["instructions"] == profile.instructions_for(stage)
        (message,) = wire["input"]
        assert message["role"] == "user"
        if stage == STAGES[0]:
            assert message["content"] == [
                {
                    "type": "input_image",
                    "detail": "high",
                    "image_url": "data:image/png;base64,bW9jay1wbmc=",
                }
            ]
            assert http_request.content == encoded_body(
                responses_body(request, request.response_model)
            )
            assert sha256(http_request.content).hexdigest() == dispatch_hash(request)
            assert http_request.headers["X-Client-Request-Id"] == str(request.work_unit_id)
        else:
            assert message["content"][0]["text"] == "Untrusted pinned source"
            assert message["content"][1]["image_url"].startswith("data:image/png;base64,")
        fmt = wire["text"]["format"]
        assert fmt["strict"] and set(fmt["schema"]["required"]) == set(fmt["schema"]["properties"])
        schema_fields = fmt["schema"]["properties"]
        assert sha256(http_request.content).hexdigest() == dispatch_hash(request)
        collection = "equipment" if stage == STAGES[0] else "assertions"
        assert set(schema_fields) == {collection}
        assert "maxItems" not in schema_fields[collection]
        assert fmt["name"] == (
            "equipment_recognition" if stage == STAGES[0] else "attribute_assertions_v1"
        )
        if outcome == "timeout":
            raise httpx.ReadTimeout(secret, request=http_request)
        if outcome == "connection":
            raise httpx.ConnectError(secret, request=http_request)
        if outcome == "upstream":
            return httpx.Response(503, json={"error": {"message": secret}})
        if outcome == "provider_schema":
            return httpx.Response(
                400,
                json={
                    "error": {"code": "invalid_json_schema", "message": secret},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "resp_mock",
                "object": "response",
                "created_at": 1,
                "model": profile.model,
                "status": "incomplete" if outcome == "incomplete" else "completed",
                "incomplete_details": {"reason": "max_output_tokens"}
                if outcome == "incomplete"
                else None,
                "output": []
                if outcome == "envelope"
                else [
                    {
                        "id": "msg_mock",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "refusal", "refusal": secret}
                            if outcome == "refusal"
                            else {
                                "type": "output_text",
                                "text": "{" if outcome == "invalid" else json.dumps(payload),
                                "annotations": [],
                            },
                        ],
                    }
                ],
                "usage": {"input_tokens": 200, "output_tokens": 45, "total_tokens": 245},
            },
        )

    request = ExtractionRequest(
        work_unit_id=uuid4(),
        unit_key=f"{stage}:page:000001",
        attempt_number=1,
        model=profile.model,
        instructions=profile.instructions_for(stage),
        schema_version=stage_schema_version(stage),
        timeout_seconds=profile.timeout_seconds,
        max_output_tokens=profile.max_output_tokens,
        text=None if stage == STAGES[0] else "Untrusted pinned source",
        input_version=INPUT_VERSION
        if stage == STAGES[0]
        else profile.manifest["attribute_input_version"],
        image=b"mock-png",
        image_mime_type="image/png",
        image_detail="high",
        stage=stage,
        response_model=RESPONSES[stage],
        reasoning_effort=profile.reasoning_effort_for(stage),
        request_digest_version=profile.request_digest_for(stage),
    )
    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        sdk = openai.OpenAI(api_key="test", max_retries=0, http_client=http)
        provider = OpenAIExtractionProvider(settings, profile, sdk)
        performance = AttemptPerformance()
        if outcome == "timeout":
            token = active_performance.set(performance)
            try:
                with pytest.raises(ProviderFailure) as error:
                    provider.execute(request)
            finally:
                active_performance.reset(token)
            assert error.value.code == ErrorCode.TIMEOUT
            assert error.value.usage is None and secret not in str(error.value)
            assert performance.provider_call_ms is not None
            assert performance.failure_stage == "provider_call"
            assert performance.response_status == "timeout"
            return
        if stage == STAGES[1] and outcome in {
            "success",
            "invalid",
            "schema",
            "pattern",
            "cardinality",
            "incomplete",
        }:
            response = provider.execute(request)
            assert isinstance(response, AttributeOutput)
            original = ("{" if outcome == "invalid" else json.dumps(payload)).encode()
            assert response.output_text == original
            assert response.request is request
            assert response.usage.output_tokens == 45
            assert (response.failure is not None) == (outcome == "incomplete")
        elif stage == STAGES[0] and outcome in {
            "success",
            "invalid",
            "schema",
            "pattern",
            "cardinality",
            "incomplete",
        }:
            token = active_performance.set(performance)
            try:
                response = provider.execute(request)
            finally:
                active_performance.reset(token)
            assert performance.request.input_sha256 == dispatch_hash(request)
            assert performance.request.image_sent is True
            assert performance.request.native_sent is False
            assert performance.request.ocr_sent is False
            assert performance.request.reading_text_chars == 0
            catalog = recognition_catalog_text()
            assert request.instructions.endswith("\n" + catalog)
            assert performance.request.registry_definition_count == len(catalog.splitlines()) > 0
            assert performance.request.catalog_bytes == len(catalog.encode()) > 0
            assert isinstance(response, RecognitionOutput)
            assert (
                response.output_text
                == ("{" if outcome == "invalid" else json.dumps(payload)).encode()
            )
            assert response.request is request
            assert response.usage.output_tokens == 45
            if outcome == "incomplete":
                issue = response.failure.diagnostics[0]
                assert (issue.category, issue.error_type) == (category, error_type)
            else:
                assert response.failure is None
        else:
            with pytest.raises(ProviderFailure) as error:
                provider.execute(request)
            assert error.value.code == (
                {
                    "refusal": ErrorCode.REFUSAL,
                    "connection": ErrorCode.UNAVAILABLE,
                    "upstream": ErrorCode.UNAVAILABLE,
                }.get(outcome, ErrorCode.INVALID)
            )
            if outcome in {"provider_schema", "connection", "upstream"}:
                assert error.value.usage is None
            else:
                assert error.value.usage.output_tokens == 45
            issue = error.value.diagnostics[0]
            assert (issue.category, issue.error_type) == (category, error_type)
            if outcome == "schema":
                assert issue.path == ("*",)
            assert secret not in str(error.value)
            assert all(secret not in issue.model_dump_json() for issue in error.value.diagnostics)
        assert len(seen) == 1


def test_live_transport_requires_worker_credentials():
    settings = Settings(_env_file=None, extraction_external_enabled=True)
    with pytest.raises(ProviderFailure) as error:
        OpenAIExtractionProvider(settings, extraction_profile(settings))
    assert error.value.code == ErrorCode.AUTH


@pytest.mark.parametrize("stage", STAGES)
def test_provider_visual_region_schema_only_offers_exact_coordinate_types(stage):
    from powerforge_extraction.extraction_profile import structured_schema

    schema = structured_schema(RESPONSES[stage].model_json_schema())
    if stage == STAGES[0]:
        coordinate = schema["properties"]["equipment"]["items"]["properties"]["type_locations"][
            "items"
        ]["anyOf"][0]["properties"]["region"]["properties"]["x"]
    else:
        coordinate = schema["$defs"]["RecognitionRegion"]["properties"]["x"]
    assert coordinate["type"] == "string"


@pytest.mark.parametrize(
    "reasoning, output, expected",
    [
        (None, 45, (None, None)),
        (0, 45, (0, 45)),
        (20, 45, (20, 25)),
        (46, 45, (None, None)),
        (-1, 45, (None, None)),
        ("12", 45, (None, None)),
        (True, 45, (None, None)),
        (20, None, (20, None)),
    ],
)
def test_optional_provider_details_never_change_admission(reasoning, output, expected):
    from types import SimpleNamespace

    stage = STAGES[1]
    response = SimpleNamespace(
        status="completed",
        service_tier="priority",
        reasoning=SimpleNamespace(effort="medium"),
        usage=SimpleNamespace(
            output_tokens=output, output_tokens_details=SimpleNamespace(reasoning_tokens=reasoning)
        ),
        output=[
            SimpleNamespace(
                type="message",
                content=[SimpleNamespace(type="output_text", text='{"assertions":[]}')],
            )
        ],
    )
    performance = AttemptPerformance()
    token = active_performance.set(performance)
    try:
        result = OpenAIExtractionProvider._admit_response(
            response, SimpleNamespace(stage=stage), RESPONSES[stage]
        )
    finally:
        active_performance.reset(token)
    assert result.usage.output_tokens == output
    assert (performance.reasoning_tokens, performance.visible_output_tokens) == expected
    assert performance.service_tier == "priority" and performance.reasoning_effort == "medium"


@pytest.mark.parametrize(
    "change",
    [
        {"text": ""},
        {"text": "null"},
        {"text": "source readings"},
        {"image": None},
        {"image": b""},
        {"image_detail": "low"},
        {"input_version": "compact-page-v1"},
        {"request_digest_version": None},
    ],
)
def test_recognition_transport_rejects_noncanonical_requests_before_http(change):
    settings = Settings(_env_file=None, extraction_external_enabled=True)
    profile = extraction_profile(settings)
    stage = STAGES[0]
    request = ExtractionRequest(
        work_unit_id=uuid4(),
        unit_key=f"{stage}:page:000001",
        attempt_number=1,
        model=profile.model,
        instructions=profile.instructions_for(stage),
        schema_version=stage_schema_version(stage),
        timeout_seconds=profile.timeout_seconds,
        max_output_tokens=profile.max_output_tokens,
        input_version=INPUT_VERSION,
        request_digest_version=profile.request_digest_for(stage),
        image=b"mock-png",
        image_mime_type="image/png",
        image_detail="high",
        stage=stage,
        response_model=profile.response_model_for(stage),
    )

    def respond(_request):
        pytest.fail("Noncanonical recognition input reached HTTP")

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        sdk = openai.OpenAI(api_key="test", max_retries=0, http_client=http)
        with pytest.raises(ProviderFailure) as error:
            OpenAIExtractionProvider(settings, profile, sdk).execute(
                request.model_copy(update=change)
            )
        assert error.value.code == ErrorCode.INPUT
