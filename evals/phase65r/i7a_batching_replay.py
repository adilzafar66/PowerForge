"""Compare production Stage 2 request previews on private archived recognition responses."""

import argparse
import json
from collections import Counter
from dataclasses import replace
from math import ceil
from pathlib import Path

from powerforge_ai.models.configuration import MILLION
from powerforge_extraction.attributes.batching import (
    BatchRequest,
    plan_batches,
)
from powerforge_extraction.attributes.routing import plan_extraction
from powerforge_extraction.configuration.stage_models import (
    ATTRIBUTES,
    baseline_stage,
)
from powerforge_extraction.configuration.versions import BATCH_VERSION
from powerforge_extraction.orchestration.launch import limits
from powerforge_extraction.orchestration.requests import build_recognition_request
from powerforge_extraction.recognition.admission import admit_recognition
from powerforge_extraction.sources.document import (
    SourceBinding,
    digest,
    prepare_source,
)
from powerforge_shared.config import Settings

INPUT = baseline_stage(ATTRIBUTES).definition.input_per_million


def estimate_text(data):
    ascii_bytes = sum(char < 128 for char in data)
    return ceil(ascii_bytes / 2) + len(data) - ascii_bytes + 256


def _estimate(request, source):
    body = json.loads(request.count_wire)
    content = body["input"][0]["content"]
    body["input"][0]["content"] = [part for part in content if part["type"] == "input_text"]
    text = estimate_text(json.dumps(body, ensure_ascii=False).encode()) + 64 * len(content)
    patches = sum(
        ceil(page.width / 32) * ceil(page.height / 32) for page in source.select(request.pages)
    )
    return (text + patches, text + 2 * patches)


def archived_plan(source_dir, archive, cohort, receipt, transport):
    """Rebuild the production plan directly from a receipt and its original source blocks."""
    name = receipt["key"]
    entry = receipt["entry"]
    expected = entry.get("source_sha256", entry.get("sha256"))
    count = entry.get("page_count", len(entry["pages"]))
    data = (source_dir / f"{name}.pdf").read_bytes()
    raw = (archive / name / "provider-response.bin").read_bytes()
    archived_request = (archive / name / "request.json").read_bytes()
    archived_count = (archive / name / "count-request.json").read_bytes()
    if tuple(map(digest, (data, raw, archived_request, archived_count))) != (
        expected,
        receipt["response_sha256"],
        receipt["request_sha256"],
        receipt["count_sha256"],
    ):
        raise ValueError(f"Archived binding mismatch for {name}")
    binding = SourceBinding(
        project_id=f"offline:{cohort}",
        revision_id="frozen",
        revision_document_id=name,
        processing_run_id="original-rendition",
        source_sha256=expected,
        page_ids=tuple(f"{name}:{n}" for n in range(1, count + 1)),
    )
    source = prepare_source(data, binding)
    request = build_recognition_request(source)
    # I.6A intentionally changed recognition instructions. The source blocks must match.
    if (
        json.loads(request.wire)["input"][0]["content"][1:]
        != json.loads(archived_request)["input"][0]["content"][1:]
    ):
        raise ValueError(f"Source blocks differ from archived recognition for {name}")
    recognition = admit_recognition(request, raw, result_id=receipt["response_sha256"])
    if recognition.status == "invalid":
        raise ValueError(f"Archived recognition did not admit for {name}")
    plan = plan_extraction(source, recognition, limits=transport)
    return source, recognition, plan


def replay(source_dir, archive_dir):
    transport = limits(Settings(_env_file=None))
    documents = []
    for cohort in ("r13h9f", "r13h11b"):
        archive = archive_dir / cohort / "live"
        for receipt in json.loads((archive / "results.json").read_bytes()):
            name = receipt["key"]
            source, recognition, plan = archived_plan(
                source_dir, archive, cohort, receipt, transport
            )
            batch_plan = plan_batches(source, recognition, plan)
            shuffled = replace(plan, requests=tuple(reversed(plan.requests)))
            if batch_plan != plan_batches(source, recognition, shuffled):
                raise ValueError(f"Non-reproducible batch plan for {name}")
            batches = [item for item in batch_plan.requests if isinstance(item, BatchRequest)]
            after = [
                item.request if isinstance(item, BatchRequest) else item
                for item in batch_plan.requests
            ]
            before_estimates = [_estimate(item, source) for item in plan.requests]
            after_estimates = [_estimate(item, source) for item in after]
            savings = [
                sum(item[index] for item in before_estimates)
                - sum(item[index] for item in after_estimates)
                for index in range(2)
            ]
            documents.append(
                {
                    "strategy": BATCH_VERSION,
                    "cohort": cohort,
                    "document": name,
                    "dispositions": dict(Counter(row.disposition for row in plan.decisions)),
                    "eligible_individuals": sum(
                        item.unit.kind == "individual" for item in plan.requests
                    ),
                    "before": len(plan.requests),
                    "after": len(after),
                    "pages_before": sum(len(item.pages) for item in plan.requests),
                    "pages_after": sum(len(item.pages) for item in after),
                    "input_savings_estimate": savings,
                    "uncached_input_savings_usd": [
                        str(INPUT * value / MILLION) for value in savings
                    ],
                    "batch_sizes_by_type": [
                        [item.members[0].control.unit.equipment_type, len(item.members)]
                        for item in batches
                    ],
                    "overlap_batches": sum(
                        len({member.control.pages for member in item.members}) > 1
                        for item in batches
                    ),
                    "capacity_fallbacks": dict(
                        Counter(code for _, code in batch_plan.capacity_fallbacks)
                    ),
                    "max_batch_estimate": max(
                        (item.estimated_input for item in batches), default=0
                    ),
                    "max_batch_bytes": max((len(item.request.wire) for item in batches), default=0),
                    "bindings": [
                        {
                            "request": item.identity,
                            "body": item.request.body_sha256,
                            "count": item.request.count_sha256,
                            "members": [
                                [member.equipment_id, member.control.identity, member.control.pages]
                                for member in item.members
                            ],
                        }
                        for item in batches
                    ],
                }
            )
    return documents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(args.sources, args.archive), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
