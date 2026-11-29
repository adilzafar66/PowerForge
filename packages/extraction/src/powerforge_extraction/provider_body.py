"""Assemble the exact JSON body used for dispatch and offline reconstruction."""

import base64
import json

from powerforge_extraction.extraction_profile import (
    BODY_DIGEST_VERSION,
    STAGES,
    stage_request_hash,
    structured_schema,
)
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.recognition import INPUT_VERSION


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
    else:
        content = [{"type": "input_text", "text": request.text}]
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
                "name": request.stage.lower(),
                "strict": True,
                "schema": structured_schema(model.model_json_schema()),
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


def encoded_body(body, *, recognition=False):
    if recognition:
        # Send the canonical bytes directly so responses-body-v1 is also the wire digest.
        return canonical_json(body).encode()
    # Preserve the Stage 2 serialization and transport.
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def dispatch_hash(request):
    if request.stage == STAGES[0]:
        return identity_hash(responses_body(request, request.response_model))
    if request.request_digest_version == BODY_DIGEST_VERSION:
        return identity_hash(responses_body(request, request.response_model))
    return stage_request_hash(request.text, request.reasoning_effort)
