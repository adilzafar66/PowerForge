"""Bounded, content-free observations of extraction work."""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from powerforge_extraction.identities import canonical_json
from powerforge_extraction.recognition import INPUT_VERSION as RECOGNITION_INPUT_VERSION
from powerforge_extraction.recognition import recognition_catalog_text
from powerforge_extraction.stage_contracts import (
    ATTRIBUTE_ASSERTIONS_VERSION,
    ATTRIBUTE_PAGE_INPUT_VERSION,
    DIRECT_PAGE_INPUT_VERSION,
    equipment_catalog,
)

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Count = Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]
Phase = Literal[
    "source_load",
    "request_build",
    "provider_call",
    "admission",
    "localization_normalization",
    "audit_store",
    "db_publish",
]
ServiceTier = Literal["auto", "default", "flex", "priority", "scale"]
Effort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]
ResponseStatus = Literal[
    "completed",
    "incomplete",
    "failed",
    "cancelled",
    "queued",
    "in_progress",
    "refusal",
    "timeout",
    "transport_error",
]
SERVICE_TIERS = ("auto", "default", "flex", "priority", "scale")
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
RESPONSE_STATUSES = ("completed", "incomplete", "failed", "cancelled", "queued", "in_progress")


class Metrics(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class RequestMetrics(Metrics):
    image_sent: bool | None = None
    native_sent: bool | None = None
    ocr_sent: bool | None = None
    input_sha256: Digest
    body_bytes: Count
    encoded_image_bytes: Count
    image_detail: Literal["low", "high", "auto"] | None = None
    image_width: Count | None = None
    image_height: Count | None = None
    native_readings: Count
    ocr_readings: Count
    reading_text_chars: Count
    alternate_readings: Count
    uncertain_readings: Count
    line_count: Count | None = None
    table_count: Count
    cell_count: Count
    order_count: Count
    overlap_count: Count
    conflicting_overlap_count: Count
    equipment_count: Count | None = None
    eligible_type_count: Count | None = None
    registry_definition_count: Count
    catalog_bytes: Count
    recognition_bytes: Count | None = None
    layout_bytes: Count | None = None
    page_bytes: Count
    instructions_bytes: Count
    schema_bytes: Count


class InputCapacity(Metrics):
    kind: Literal["image", "encoded_request"]
    actual_bytes: Count
    limit_bytes: Count


class AttemptPerformance(Metrics):
    version: Literal[2] = 2
    output_version: Literal[ATTRIBUTE_ASSERTIONS_VERSION] | None = None
    assertions_received: Count | None = None
    assertions_accepted: Count | None = None
    assertions_quarantined: Count | None = None
    input_configuration: Literal[ATTRIBUTE_PAGE_INPUT_VERSION, DIRECT_PAGE_INPUT_VERSION] | None = (
        None
    )
    source_projection: Literal[RECOGNITION_INPUT_VERSION, "none"] | None = None
    available_readings: Count | None = None
    recognition_occurrences: Count | None = None
    recognition_missing_locations: Count | None = None
    recognition_invalid_locations: Count | None = None
    recognition_ineligible_locations: Count | None = None
    recognition_rejected_relationships: Count | None = None
    recognition_diagnostics_omitted: Count | None = None
    queue_wait_ms: Count | None = None
    source_load_ms: Count | None = None
    request_build_ms: Count | None = None
    provider_call_ms: Count | None = None
    admission_ms: Count | None = None
    localization_normalization_ms: Count | None = None
    audit_store_ms: Count | None = None
    db_publish_ms: Count | None = None
    attempt_total_ms: Count | None = None
    failure_stage: Phase | None = None
    reasoning_tokens: Count | None = None
    visible_output_tokens: Count | None = None
    service_tier: ServiceTier | None = None
    reasoning_effort: Effort | None = None
    response_status: ResponseStatus | None = None
    ocr_selected: bool | None = None
    profile_sha256: Digest | None = None
    prompt_sha256: Digest | None = None
    schema_sha256: Digest | None = None
    request: RequestMetrics | None = None
    input_capacity: InputCapacity | None = None


active_performance: ContextVar[AttemptPerformance | None] = ContextVar(
    "active_extraction_performance", default=None
)


def require_input_bytes(kind: Literal["image", "encoded_request"], actual: int, limit: int):
    if actual <= limit:
        return
    if (performance := active_performance.get()) is not None:
        performance.input_capacity = InputCapacity(
            kind=kind, actual_bytes=actual, limit_bytes=limit
        )
    label = "Extraction image" if kind == "image" else "Encoded extraction request"
    raise ValueError(f"{label} is {actual:,} bytes and exceeds the {limit:,}-byte limit")


@contextmanager
def measure(phase: Phase) -> Iterator[None]:
    performance = active_performance.get()
    if performance is None:
        yield
        return
    start = time.perf_counter_ns()
    try:
        yield
    except Exception:
        performance.failure_stage = phase
        raise
    finally:
        field = f"{phase}_ms"
        setattr(performance, field, (getattr(performance, field) or 0) + elapsed_ms(start))


def elapsed_ms(start: int) -> int:
    return (time.perf_counter_ns() - start) // 1_000_000


def request_metrics(
    payload,
    *,
    body_bytes,
    encoded_image_bytes,
    image_detail,
    instructions,
    schema_bytes,
    image_only_digest=None,
):
    if payload is None:
        catalog = recognition_catalog_text()
        return RequestMetrics(
            input_sha256=image_only_digest,
            body_bytes=body_bytes,
            encoded_image_bytes=encoded_image_bytes,
            image_detail=image_detail,
            image_sent=True,
            native_sent=False,
            ocr_sent=False,
            native_readings=0,
            ocr_readings=0,
            reading_text_chars=0,
            alternate_readings=0,
            uncertain_readings=0,
            table_count=0,
            cell_count=0,
            order_count=0,
            overlap_count=0,
            conflicting_overlap_count=0,
            registry_definition_count=len(equipment_catalog()),
            catalog_bytes=len(catalog.encode()),
            layout_bytes=0,
            page_bytes=0,
            instructions_bytes=len(instructions.encode()),
            schema_bytes=schema_bytes,
        )
    catalog = payload["attribute_catalog"]
    upstream = payload.get("upstream")
    context_key = "upstream" if upstream is not None else "confirmed_equipment"
    return RequestMetrics(
        input_sha256=sha256(canonical_json(payload).encode()).hexdigest(),
        body_bytes=body_bytes,
        encoded_image_bytes=encoded_image_bytes,
        image_detail=image_detail,
        image_sent=True,
        native_sent=False,
        ocr_sent=False,
        native_readings=0,
        ocr_readings=0,
        reading_text_chars=0,
        alternate_readings=0,
        uncertain_readings=0,
        table_count=0,
        cell_count=0,
        order_count=0,
        overlap_count=0,
        conflicting_overlap_count=0,
        equipment_count=len(upstream["equipment"]) if upstream is not None else 0,
        eligible_type_count=len({definition["equipment_type"] for definition in catalog}),
        registry_definition_count=len(catalog),
        catalog_bytes=len(
            canonical_json(
                {key: value for key, value in payload.items() if key != context_key}
            ).encode()
        ),
        recognition_bytes=len(canonical_json(upstream).encode()) if upstream is not None else 0,
        layout_bytes=0,
        page_bytes=0,
        instructions_bytes=len(instructions.encode()),
        schema_bytes=schema_bytes,
    )
