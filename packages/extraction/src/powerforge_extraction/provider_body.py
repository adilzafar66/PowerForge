"""Assemble the exact JSON body used for dispatch and offline reconstruction."""

import base64
from dataclasses import dataclass, field
from hashlib import sha256
from weakref import ReferenceType, ref

from pydantic import PrivateAttr

from powerforge_ai.extraction import ExtractionRequest
from powerforge_extraction.extraction_profile import (
    BODY_DIGEST_VERSION,
    STAGES,
    structured_schema,
)
from powerforge_extraction.identities import canonical_json
from powerforge_extraction.recognition import INPUT_VERSION
from powerforge_extraction.stage_contracts import (
    ATTRIBUTE_PAGE_INPUT_VERSION,
    DIRECT_PAGE_INPUT_VERSION,
)


def _validate_recognition_input(request):
    if (
        request.stage != STAGES[0]
        or request.input_version != INPUT_VERSION
        or request.request_digest_version != BODY_DIGEST_VERSION
        or request.text is not None
        or not request.image
        or request.image_mime_type != "image/png"
        or request.image_detail != "high"
    ):
        raise ValueError("Recognition requires one high-detail image and no input text")


def responses_body(request, model):
    if request.stage == STAGES[0]:
        _validate_recognition_input(request)
        content = []
    elif (
        request.stage == STAGES[1]
        and request.input_version in (ATTRIBUTE_PAGE_INPUT_VERSION, DIRECT_PAGE_INPUT_VERSION)
        and request.request_digest_version == BODY_DIGEST_VERSION
        and request.text
        and request.image
        and request.image_mime_type == "image/png"
        and request.image_detail == "high"
    ):
        content = [{"type": "input_text", "text": request.text}]
    else:
        raise ValueError("Attribute extraction requires context and one high-detail image")
    if request.image is not None:
        content.append(
            {
                "type": "input_image",
                "detail": request.image_detail,
                "image_url": "data:image/png;base64," + base64.b64encode(request.image).decode(),
            }
        )
    body = {
        "model": request.model,
        "instructions": request.instructions,
        "input": [{"role": "user", "content": content}],
        "text": {
            "format": {
                "type": "json_schema",
                "name": (
                    request.stage.lower()
                    if request.stage == STAGES[0]
                    else (
                        "direct_attribute_assertions_v1"
                        if request.input_version == DIRECT_PAGE_INPUT_VERSION
                        else "attribute_assertions_v1"
                    )
                ),
                "strict": True,
                "schema": structured_schema(
                    model.model_json_schema(), attribute_constraints=request.stage == STAGES[1]
                ),
            }
        },
        "max_output_tokens": request.max_output_tokens,
        "store": False,
    }
    if request.reasoning_effort is not None:
        body["reasoning"] = {"effort": request.reasoning_effort}
    if request.request_digest_version == BODY_DIGEST_VERSION:
        body["service_tier"] = "default"
    return body


def encoded_body(body):
    return canonical_json(body).encode()


@dataclass(frozen=True)
class EncodedExtractionBody:
    content: bytes = field(repr=False)
    sha256: str
    schema_bytes: int


class WorkerExtractionRequest(ExtractionRequest):
    _encoded: tuple[ReferenceType, EncodedExtractionBody] | None = PrivateAttr(default=None)

    def encode(self) -> EncodedExtractionBody:
        cached = self._encoded
        # Pydantic model_copy copies private state. Only the original immutable
        # request may reuse its encoding, even on a copy with updated fields.
        if cached is not None and cached[0]() is self:
            return cached[1]
        body = _encode_request(self)
        self._encoded = (ref(self), body)
        return body


def _encode_request(request) -> EncodedExtractionBody:
    body = responses_body(request, request.response_model)
    content = encoded_body(body)
    return EncodedExtractionBody(
        content,
        sha256(content).hexdigest(),
        len(encoded_body(body["text"]["format"]["schema"])),
    )


def encode_request(request) -> EncodedExtractionBody:
    if isinstance(request, WorkerExtractionRequest):
        return request.encode()
    return _encode_request(request)


def dispatch_hash(request):
    return encode_request(request).sha256
