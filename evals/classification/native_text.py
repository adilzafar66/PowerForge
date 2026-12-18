"""Offline request preparation and scoring for the paired native-text experiment."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from time import monotonic
from typing import Literal

from powerforge_ai.providers import ClassificationImageInput
from powerforge_document_classification import whole_document
from powerforge_document_classification.decision import ClassificationDecision
from powerforge_document_classification.errors import ClassificationProviderError

TEXT_POLICY = "native-text-full-pages-v1"
Configuration = Literal["A", "B"]


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def request_digest(body: dict) -> str:
    return digest(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())


def _serialized_size(value: object) -> int:
    # Match the production request size check, including ASCII escaping.
    return len(json.dumps(value, ensure_ascii=True).encode("ascii"))


@dataclass(frozen=True)
class PreparedRequest:
    body: dict
    body_sha256: str
    identity: str
    payload_bytes: int
    estimated_tokens: int
    native_text: tuple[dict, ...]


def prepare(
    request: whole_document.WholeDocumentRequest,
    native_text: tuple[str | None, ...],
    configuration: Configuration,
    *,
    model: str,
    effort: str,
    timeout_seconds: int,
) -> PreparedRequest:
    """Keep complete ordered images and add only complete, page-bound text artifacts."""
    if configuration not in ("A", "B") or timeout_seconds <= 0:
        raise ValueError("Invalid experiment configuration")
    if len(native_text) != len(request.images):
        raise ValueError("Native text must have one entry per image in page order")
    body = deepcopy(request.provider_body(model, effort))
    content = body["input"][0]["content"]
    payload_bytes = _serialized_size(body)
    estimate = (
        len(request.images) * whole_document.ESTIMATED_TOKENS_PER_IMAGE
        + len(body["instructions"].encode())
        + len(json.dumps(body["text"]["format"]["schema"]).encode())
        + body["max_output_tokens"]
    )
    supplemented = []
    coverage = []
    for image, image_item, text in zip(request.images, content, native_text, strict=True):
        supplemented.append(image_item)
        if configuration == "A":
            continue
        record = {"page": image.page_number, "status": "missing", "utf8_bytes": 0, "sha256": None}
        if text and text.strip():
            source = text.encode()
            record.update(utf8_bytes=len(source), sha256=digest(source))
            item = {
                "type": "input_text",
                "text": json.dumps(
                    {"page": image.page_number, "untrusted_native_pdf_text": text},
                    ensure_ascii=False,
                ),
            }
            # Charge one estimated token per UTF-8 byte of the complete text item plus framing.
            text_estimate = len(item["text"].encode()) + 16
            delta = _serialized_size(item) + 2
            if payload_bytes + delta > whole_document.MAX_BODY_BYTES:
                record["status"] = "omitted_payload"
            elif estimate + text_estimate > whole_document.MAX_ESTIMATED_TOKENS:
                record["status"] = "omitted_context"
            else:
                supplemented.append(item)
                payload_bytes += delta
                estimate += text_estimate
                record["status"] = "included"
        coverage.append(record)
    body["input"][0]["content"] = supplemented
    assert _serialized_size(body) == payload_bytes
    body_hash = request_digest(body)
    identity = request_digest(
        {
            "baseline_contract": whole_document.CONTRACT_HASH,
            "configuration": configuration,
            "text_policy": TEXT_POLICY,
            "body_sha256": body_hash,
            "timeout_seconds": timeout_seconds,
            "retries": 0,
            "native_text": coverage,
        }
    )
    return PreparedRequest(body, body_hash, identity, payload_bytes, estimate, tuple(coverage))


@dataclass(frozen=True)
class Trial:
    case: str
    configuration: Configuration
    repetition: int
    expected: ClassificationDecision
    predicted: ClassificationDecision | None = None
    error: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None
    request_identity: str | None = None
    error_diagnostic: str | None = None

    def __post_init__(self):
        if (self.predicted is None) == (self.error is None):
            raise ValueError("Record either a validated decision or a failure")


def run_trial(
    prepared: PreparedRequest,
    *,
    case: str,
    configuration: Configuration,
    repetition: int,
    expected: ClassificationDecision,
    dispatch: Callable[[dict], whole_document.WholeDocumentResponse],
) -> Trial:
    """Execute one slot through an injected, externally authorized transport."""
    if request_digest(prepared.body) != prepared.body_sha256:
        raise ValueError("Prepared request body changed")
    started = monotonic()
    try:
        result = dispatch(deepcopy(prepared.body))
    except ClassificationProviderError as error:
        return Trial(
            case,
            configuration,
            repetition,
            expected,
            error=error.code.value,
            request_identity=prepared.identity,
            error_diagnostic=error.diagnostic,
            latency_ms=round((monotonic() - started) * 1000),
        )
    return Trial(
        case,
        configuration,
        repetition,
        expected,
        predicted=result.result,
        input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens,
        latency_ms=result.usage.latency_ms,
        request_identity=prepared.identity,
    )


def summarize(trials: list[Trial]) -> dict:
    """Count failures in accuracy denominators and keep missing usage unmeasured."""
    report = {}
    for configuration in ("A", "B"):
        rows = [row for row in trials if row.configuration == configuration]
        keys = [(row.case, row.repetition) for row in rows]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate trial slot")
        fields = ("document_type", "equipment", "equipment_scope", "equipment_tag")
        hits = {field: 0 for field in (*fields, "equipment_type", "equipment_subtype")}
        failures = Counter()
        repeated: dict[str, list] = {}
        false_scope = Counter()
        for row in rows:
            observed = row.predicted.model_dump(mode="json") if row.predicted else None
            repeated.setdefault(row.case, []).append(observed)
            if observed is None:
                failures[row.error] += 1
                continue
            expected = row.expected.model_dump(mode="json")
            for field in fields:
                hits[field] += observed[field] == expected[field]
            hits["equipment_type"] += all(
                observed["equipment"][field] == expected["equipment"][field]
                for field in ("registry_type", "general")
            )
            hits["equipment_subtype"] += (
                observed["equipment"]["subtype"] == expected["equipment"]["subtype"]
            )
            if observed["equipment_scope"] != expected["equipment_scope"]:
                false_scope[observed["equipment_scope"]] += 1
        latency = [row.latency_ms for row in rows if row.latency_ms is not None]
        usage = [
            row for row in rows if row.input_tokens is not None and row.output_tokens is not None
        ]
        input_tokens = sum(row.input_tokens for row in usage)
        output_tokens = sum(row.output_tokens for row in usage)
        report[configuration] = {
            "attempts": len(rows),
            "individual_results": [
                {
                    "case": row.case,
                    "repetition": row.repetition,
                    "request_identity": row.request_identity,
                    "expected": row.expected.model_dump(mode="json"),
                    "predicted": row.predicted.model_dump(mode="json") if row.predicted else None,
                    "error": row.error,
                    "diagnostic": row.error_diagnostic,
                    "input_tokens": row.input_tokens,
                    "output_tokens": row.output_tokens,
                    "latency_ms": row.latency_ms,
                }
                for row in rows
            ],
            "field_hits": hits,
            "failures": dict(failures),
            "false_single": false_scope["SINGLE"],
            "false_multiple": false_scope["MULTIPLE"],
            "cases_with_three_identical_valid_predictions": sum(
                len(values) == 3 and values[0] is not None and values[0] == values[1] == values[2]
                for values in repeated.values()
            ),
            "latency_samples": len(latency),
            "median_latency_ms": median(latency) if latency else None,
            "usage_samples": len(usage),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_standard_usd": (input_tokens * 0.10 + output_tokens * 0.50) / 1_000_000,
        }
    return report


def _artifact(path: Path, expected_hash: str) -> bytes:
    content = path.read_bytes()
    if digest(content) != expected_hash:
        raise ValueError(f"Artifact digest mismatch for {path.name}")
    return content


def verify_plan(manifest: dict, private_root: Path) -> dict:
    """Verify frozen inputs and return a safe execution plan without any provider client."""
    if manifest["baseline_contract"] != whole_document.CONTRACT_HASH:
        raise ValueError("Classifier contract has changed")
    settings = manifest["settings"]
    expected_controls = {
        "max_retries": 0,
        "max_output_tokens": whole_document.MAX_OUTPUT_TOKENS,
        "image_detail": "low",
        "service_tier": "default",
        "store": False,
    }
    if any(settings.get(key) != value for key, value in expected_controls.items()):
        raise ValueError("Manifest controls differ from the experiment contract")
    verified = {}
    for case in manifest["cases"]:
        name = case["id"]
        if name in verified:
            raise ValueError("Duplicate case")
        ClassificationDecision.model_validate(case["expected"])
        images = []
        texts = []
        for index, page in enumerate(case["pages"], 1):
            root = private_root / name

            images.append(
                ClassificationImageInput(
                    page_number=index,
                    mime_type=page["mime_type"],
                    data=_artifact(root / f"{index}.thumbnail", page["image_sha256"]),
                )
            )
            text_hash = page["text_sha256"]
            texts.append(
                _artifact(root / f"{index}.txt", text_hash).decode() if text_hash else None
            )
        request = whole_document.WholeDocumentRequest(filename=f"{name}.pdf", images=tuple(images))
        verified[name] = {}
        for configuration in ("A", "B"):
            candidate = prepare(
                request,
                tuple(texts),
                configuration,
                model=settings["model"],
                effort=settings["effort"],
                timeout_seconds=settings["timeout_seconds"],
            )
            pinned = case["variants"][configuration]
            if (
                candidate.body_sha256 != pinned["body_sha256"]
                or candidate.identity != pinned["identity"]
            ):
                raise ValueError(f"Request identity mismatch for {name}/{configuration}")
            verified[name][configuration] = {
                "identity": candidate.identity,
                "body_sha256": candidate.body_sha256,
                "payload_bytes": candidate.payload_bytes,
                "estimated_tokens": candidate.estimated_tokens,
                "native_text": candidate.native_text,
            }
    slots = []
    for repetition in range(1, 4):
        for index, name in enumerate(verified):
            order = ("A", "B") if (index + repetition) % 2 else ("B", "A")
            for configuration in order:
                slots.append(
                    {
                        "case": name,
                        "configuration": configuration,
                        "repetition": repetition,
                        "request_identity": verified[name][configuration]["identity"],
                    }
                )
    return {"settings": settings, "cases": verified, "slots": slots}


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Verify a frozen native-text experiment offline")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("private_root", type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    print(json.dumps(verify_plan(manifest, args.private_root), indent=2))


if __name__ == "__main__":
    main()
