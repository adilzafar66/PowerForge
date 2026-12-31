"""Time Strategy D planning for synthetic, pre-routed single-page inventories."""

import json
from dataclasses import replace
from time import perf_counter
from unittest.mock import patch

import pymupdf

from powerforge_ai.serialization import canonical_json
from powerforge_extraction.attributes import batching
from powerforge_extraction.attributes.routing import plan_extraction
from powerforge_extraction.configuration.profile import PROFILE
from powerforge_extraction.orchestration.requests import (
    TransportLimits,
    build_recognition_request,
)
from powerforge_extraction.recognition.admission import admit_recognition
from powerforge_extraction.sources.document import (
    SourceBinding,
    digest,
    prepare_source,
)


def scenario(count, mode):
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=200, height=300)
        page.insert_text((15, 30), "Synthetic distribution schedule")
        data = pdf.tobytes()
    source = prepare_source(
        data,
        SourceBinding(
            project_id="benchmark",
            revision_id="bench-rev",
            revision_document_id="bench-doc",
            processing_run_id="bench-processing",
            source_sha256=digest(data),
            page_ids=("page-1",),
        ),
    )
    equipment = [
        {
            "equipment_type": "LV_BREAKER",
            "kind": "individual",
            "scope": "supplied",
            "tag": f"CB-{i:03d}",
            "position": None,
            "parent_assembly": "MDB",
            "quantity": None,
            "sources": [{"page": 1, "description": "Distribution schedule"}],
            "uncertainties": ["Repeated design note. " * 45]
            if mode == "oversized" or (mode == "mixed" and i % 2 == 0)
            else [],
        }
        for i in range(count)
    ]
    raw = canonical_json(
        {
            "model": PROFILE.model,
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {
                            "type": "output_text",
                            "text": canonical_json(
                                {
                                    "equipment": equipment,
                                    "unresolved": [],
                                }
                            ),
                        }
                    ],
                }
            ],
        }
    ).encode()
    recognized = admit_recognition(build_recognition_request(source), raw, result_id="benchmark")
    plan = plan_extraction(source, recognized)
    if len(plan.requests) != count:
        raise ValueError("Synthetic inventory failed to produce all individual controls")
    if mode != "feasible":
        maximum = max(len(control.wire) for control in plan.requests)
        plan = replace(plan, limits=TransportLimits(max_body_bytes=maximum + 64))
    return source, recognized, plan


def measure(count, mode):
    args = scenario(count, mode)
    builds = 0
    original = batching._build_batch

    def counted(*args, **kwargs):
        nonlocal builds
        builds += 1
        return original(*args, **kwargs)

    with patch.object(batching, "_build_batch", counted):
        started = perf_counter()
        result = batching.plan_batches(*args)
        elapsed = perf_counter() - started
    return {
        "occurrences": count,
        "scenario": mode,
        "seconds": round(elapsed, 6),
        "builds": builds,
        "requests": len(result.requests),
        "fallbacks": len(result.capacity_fallbacks),
    }


if __name__ == "__main__":
    for count in (50, 100, 300):
        for mode in ("feasible", "oversized", "mixed"):
            print(json.dumps(measure(count, mode), sort_keys=True), flush=True)
