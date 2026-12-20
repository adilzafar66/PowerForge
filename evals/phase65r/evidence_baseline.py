"""Evaluate recorded evidence and size revised consolidation requests offline."""

import argparse
import json
import os
from pathlib import Path
from threading import Lock

from powerforge_extraction.identities import identity_hash

from .attribute_diagnostics import load_trace, trace_pages
from .evidence_evaluation import page_metrics, validate_reference
from .evidence_routing import EXACT_REFERENCE_KINDS, legacy_evidence_row
from .ledger import locked_run, publish, read_json, unique_keys
from .offline import preview_attribute_window
from .planning import consolidate, stage_zero_uses
from .requests import evidence_profile, reserve_usd, sha
from .scoring import score


def string_values(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from string_values(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from string_values(item)


def build_preview(source, rows, profile):
    requests = []
    lock = Lock()

    def preview(request):
        with lock:
            requests.append(request)
        result = preview_attribute_window(request.pages)
        del result["attribute_candidates"]
        return {"status": "completed", "output": result, "result_sha256": identity_hash(result)}

    plan = consolidate(source, rows, profile, profile.material(), preview)
    requests.sort(key=lambda req: (len(req.pages), req.pages[0]))
    return plan, requests


def evaluate_baseline(archive, reference_path, destination):
    if (
        archive.resolve() == destination.resolve()
        or archive.resolve() in destination.resolve().parents
    ):
        raise ValueError("Write the baseline outside the historical archive")
    archived_plan = read_json(archive / "plan.json")
    archived_rows = read_json(archive / "page-analysis.json")["pages"]
    manifest = read_json(archive / "manifest.json")
    accounting = read_json(archive / "provider-accounting.json")
    source = manifest["source_sha256"]
    if any(
        manifest[key] != archived_plan[key] for key in ("source_sha256", "profile", "page_count")
    ):
        raise ValueError("Run binding mismatch")
    summary = read_json(archive / "summary.json")
    raw_zero, stage_one = load_trace(archive, archived_plan, archived_rows, summary)
    passed = [row for row in archived_rows if row["status"] == "completed" and row["analysis"]]
    rows = [legacy_evidence_row(row) for row in archived_rows]
    profile = evidence_profile()
    # Request construction has no access to labels or the benchmark contents.
    preview_plan, requests = build_preview(source, rows, profile)

    frozen = reference_path.read_bytes()
    reference_sha = sha(frozen)
    if reference_sha != accounting["reference_sha256"]:
        raise ValueError("Expected the archived frozen benchmark")
    reference = json.loads(frozen, object_pairs_hook=unique_keys)
    (gold,) = [doc for doc in reference["documents"] if doc["source_sha256"] == source]
    allowed = set(range(1, manifest["page_count"] + 1))
    validate_reference(gold, allowed)
    markers = (reference_sha, '"engineer_selected_pages"', '"extraction_groups"')
    if any(marker.encode() in request.body for marker in markers for request in requests):
        raise ValueError("Reference marker appeared in a preview request")
    old = trace_pages(gold, archived_rows, archived_plan, raw_zero, stage_one)
    expected = set(gold["engineer_selected_pages"])
    identity = {row["page"] for row in passed if "recognition" in stage_zero_uses(row["analysis"])}
    applicable = {
        row["page"]
        for row in passed
        if any(
            cue["basis"] in {"direct", "selection_dependent"}
            for cue in row["analysis"]["attribute_evidence"]
        )
    }
    exact_refs = {
        (row["page"], ref["kind"], ref["text"])
        for row in passed
        for ref in row["analysis"]["references"]
        if ref["kind"] in EXACT_REFERENCE_KINDS
    }
    selection_only_proxy = (identity - applicable) & {page for page, _, _ in exact_refs}
    final_request = next((item for item in stage_one if item["final"]), None)
    if final_request is None:
        historical_matching_literals = None
    else:
        inspected = read_json(
            archive / "units" / final_request["request_identity"] / "request.json"
        )
        context = json.loads(inspected["redacted_body"]["input"][0]["content"][0]["text"])
        historical_matching_literals = set(string_values(context))
    carried = preview_plan["evidence_handoff"]
    if set(map(tuple, carried["exact_references"])) != exact_refs:
        raise ValueError("Replay lost a recorded exact reference")
    outcome = score(archived_plan, reference)
    archive_cost = {key: accounting[key] for key in ("reserved_usd", "known_estimated_usd")} | {
        "requests": [
            {key: record[key] for key in ("stage", "pages", "bytes", "estimated_input_tokens")}
            for record in accounting["attempts"]
        ]
    }
    result = {
        "source_sha256": source,
        "reference_sha256": reference_sha,
        "recorded_results": {
            "attribute_trace_metrics": old["stage_metrics"],
            "identification_or_applicable_hint": page_metrics(expected, identity | applicable),
            "identification_only": page_metrics(expected, identity - applicable),
            "selection_only_proxy": page_metrics(expected, selection_only_proxy),
            "retention": outcome["retention"],
            "final_relationships": outcome["relationships"],
            "exact_reference_records": len(exact_refs),
            "distinct_exact_reference_literals": len({text for _, _, text in exact_refs}),
            "archived_final_context_exact_literal_matches": (
                len({text for _, _, text in exact_refs} & historical_matching_literals)
                if historical_matching_literals is not None
                else None
            ),
            "structured_selection_marks_available": False,
            "usage": archive_cost,
        },
        "revised_request_preview_on_recorded_stage_zero": {
            "engineering_cue_slots": len(carried["cue_index"]),
            "exact_reference_records": len(carried["exact_references"]),
            "hint_and_page_provenance_count": len(carried["page_settlements"]),
            "engineering_review_pages": carried["evidence_review_pages"],
            "failure_scopes": preview_plan["failed_scopes"],
            "synthetic_final_consolidation_available": carried["document_consolidation_available"],
            "requests": [req.summary() for req in requests],
            "estimated_stage_one_reservation_usd": round(
                sum(reserve_usd(req.estimated_input, req.output_cap, profile) for req in requests),
                6,
            ),
        },
    }
    with locked_run(destination):
        path = destination / "evidence-baseline.json"
        if path.exists():
            raise ValueError("Baseline already exists")
        publish(path, result)
    return result


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    evaluate_baseline(args.archive, args.reference, args.destination)
    print("Recorded evidence and revised offline request sizes written locally.")


if __name__ == "__main__":
    main()
