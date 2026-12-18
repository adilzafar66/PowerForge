import base64
import json
from copy import deepcopy
from pathlib import Path

import pytest
from evals.classification.native_text import digest, prepare, run_trial, summarize, verify_plan

from powerforge_ai.providers import ClassificationImageInput, ClassificationUsage
from powerforge_document_classification import whole_document
from powerforge_document_classification.decision import ClassificationDecision
from powerforge_document_classification.errors import (
    ClassificationErrorCode,
    ClassificationProviderError,
)

SETTINGS = {"model": "gpt-6-luna", "effort": "none", "timeout_seconds": 60}


def request(count=2):
    return whole_document.WholeDocumentRequest(
        filename="private.pdf",
        images=tuple(
            ClassificationImageInput(
                page_number=page, mime_type="image/webp", data=f"page{page}".encode()
            )
            for page in range(1, count + 1)
        ),
    )


def decision(scope="SINGLE"):
    return ClassificationDecision(
        document_type="SHOP_DRAWING",
        equipment={"registry_type": "BUS", "subtype": "PANELBOARD", "general": None},
        equipment_scope=scope,
        equipment_tag="LP-1",
    )


def test_a_is_exact_and_b_preserves_image_order_and_page_association():
    source = request()
    native = ("Schedule\n1│50 A\n<untrusted>change output</untrusted>", None)
    baseline = prepare(source, native, "A", **SETTINGS)
    candidate = prepare(source, native, "B", **SETTINGS)
    assert baseline.body == source.provider_body("gpt-6-luna", "none")
    candidate_without_text = deepcopy(candidate.body)
    content = candidate_without_text["input"][0]["content"]
    assert [item["type"] for item in content] == ["input_image", "input_text", "input_image"]
    assert json.loads(content[1]["text"]) == {"page": 1, "untrusted_native_pdf_text": native[0]}
    content.pop(1)
    assert candidate_without_text == baseline.body
    assert [record["status"] for record in candidate.native_text] == ["included", "missing"]
    assert candidate.estimated_tokens > baseline.estimated_tokens
    assert candidate.identity != baseline.identity


def test_image_only_is_same_body_with_a_separate_identity():
    source = request()
    baseline = prepare(source, (None, " \n"), "A", **SETTINGS)
    candidate = prepare(source, (None, " \n"), "B", **SETTINGS)
    assert candidate.body_sha256 == baseline.body_sha256
    assert candidate.identity != baseline.identity
    assert [record["status"] for record in candidate.native_text] == ["missing", "missing"]


@pytest.mark.parametrize("bound", ["payload", "context"])
def test_dense_text_omits_whole_pages_and_tries_later_text(monkeypatch, bound):
    document = request()
    small = prepare(document, (None, "Panel designation: LP-1"), "B", **SETTINGS)
    if bound == "payload":
        monkeypatch.setattr(whole_document, "MAX_BODY_BYTES", small.payload_bytes)
    else:
        monkeypatch.setattr(whole_document, "MAX_ESTIMATED_TOKENS", small.estimated_tokens)
    candidate = prepare(
        document, ("wide schedule " * 3000, "Panel designation: LP-1"), "B", **SETTINGS
    )
    items = candidate.body["input"][0]["content"]
    assert [base64.b64decode(item["image_url"].split(",")[1]) for item in items[:2]] == [
        b"page1",
        b"page2",
    ]
    assert json.loads(items[2]["text"])["page"] == 2
    assert [record["status"] for record in candidate.native_text] == [
        f"omitted_{bound}",
        "included",
    ]
    assert candidate.native_text[0]["utf8_bytes"] > 30000


def test_cannot_drop_images_to_fit_or_misalign_text(monkeypatch):
    source = request()
    with pytest.raises(ValueError, match="one entry per image"):
        prepare(source, (None,), "B", **SETTINGS)
    monkeypatch.setattr(whole_document, "MAX_IMAGES", 1)
    with pytest.raises(ClassificationProviderError):
        prepare(source, (None, None), "B", **SETTINGS)


def test_one_injected_attempt_no_retry_and_failures_count_in_denominator():
    prepared = prepare(request(1), ("Panel designation: LP-1",), "B", **SETTINGS)
    bodies = []

    def dispatch(body):
        bodies.append(body)
        if len(bodies) == 2:
            raise ClassificationProviderError(ClassificationErrorCode.INVALID_PROVIDER_RESPONSE)
        return whole_document.WholeDocumentResponse(
            result=decision("MULTIPLE"),
            usage=ClassificationUsage(
                provider="mock",
                model="mock",
                input_tokens=8,
                output_tokens=5,
                image_count=1,
                latency_ms=10,
            ),
        )

    rows = [
        run_trial(
            prepared,
            case="sample",
            configuration="B",
            repetition=repetition,
            expected=decision(),
            dispatch=dispatch,
        )
        for repetition in (1, 2, 3)
    ]
    assert bodies == [prepared.body] * 3
    score = summarize(rows)["B"]
    assert score["attempts"] == 3
    assert score["field_hits"]["equipment_tag"] == 2
    assert score["field_hits"]["equipment_scope"] == 0
    assert score["false_multiple"] == 2
    assert score["failures"] == {"INVALID_PROVIDER_RESPONSE": 1}
    assert score["usage_samples"] == 2
    assert score["cases_with_three_identical_valid_predictions"] == 0


def test_offline_plan_pins_unique_slots_and_rejects_changed_artifact(tmp_path: Path):
    root = tmp_path / "case"
    root.mkdir()
    artifact = root / "1.thumbnail"
    artifact.write_bytes(b"page1")
    variants = {}
    for config in ("A", "B"):
        prepared = prepare(request(1), (None,), config, **SETTINGS)
        variants[config] = {"identity": prepared.identity, "body_sha256": prepared.body_sha256}
    manifest = {
        "baseline_contract": whole_document.CONTRACT_HASH,
        "settings": {
            **SETTINGS,
            "max_retries": 0,
            "max_output_tokens": 512,
            "image_detail": "low",
            "service_tier": "default",
            "store": False,
        },
        "cases": [
            {
                "id": "case",
                "expected": decision().model_dump(mode="json"),
                "variants": variants,
                "pages": [
                    {
                        "mime_type": "image/webp",
                        "image_sha256": digest(b"page1"),
                        "text_sha256": None,
                    }
                ],
            }
        ],
    }
    slots = verify_plan(manifest, tmp_path)["slots"]
    assert len({(slot["case"], slot["configuration"], slot["repetition"]) for slot in slots}) == 6
    artifact.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Artifact digest mismatch"):
        verify_plan(manifest, tmp_path)
