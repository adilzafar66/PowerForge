"""Replay a recorded R1.3 run offline and preview Stage 1 on recovered evidence."""

import argparse
import json
import os
from collections import Counter
from pathlib import Path

from powerforge_extraction.identities import identity_hash

from .admission import admit_consolidation, admit_pages
from .ledger import inspect, locked_run, publish, read_json, unique_keys
from .planning import compact_page, consolidate, explicit_page_uses, reconcile, stage_zero_uses
from .requests import PAGE_ANALYSIS, Profile, canonical_json, reserve_usd, sha
from .scoring import GOLD_USES, score


def recorded_output(directory, attempt):
    response = read_json(directory / f"response-{attempt['attempt']:02}.json")
    if response.get("id") != attempt["response_id"] or response.get("status") != "completed":
        raise ValueError("Response does not match the original completed attempt")
    parts = [
        part["text"]
        for item in response["output"]
        if item["type"] == "message"
        for part in item["content"]
        if part["type"] == "output_text"
    ]
    if len(parts) != 1:
        raise ValueError("Expected one complete structured output")
    return json.loads(parts[0], object_pairs_hook=unique_keys)


def stage_zero_metrics(rows, gold):
    confusion = Counter()
    expected_uses = Counter()
    proposed_uses = Counter()
    effective_uses = Counter()
    role_hits = Counter()
    effective_hits = Counter()
    supply_candidate_promotions = []
    rows_by_page = {row["page"]: row for row in rows}
    for expected in gold["pages"]:
        row = rows_by_page[expected["page"]]
        analysis = row["analysis"]
        reference = expected["relevance"]
        confusion[(reference, (analysis or {}).get("relevance", "unavailable"))] += 1
        expected_roles = {GOLD_USES[role] for role in expected["roles"] if role in GOLD_USES}
        roles = explicit_page_uses(analysis) if analysis is not None else set()
        effective = stage_zero_uses(analysis) if analysis is not None else set()
        if "recognition" in effective - roles:
            supply_candidate_promotions.append(row["page"])
        proposed_uses.update(roles)
        effective_uses.update(effective)
        expected_uses.update(expected_roles)
        role_hits.update(expected_roles.intersection(roles))
        effective_hits.update(expected_roles.intersection(effective))
    return {
        "statuses": dict(Counter(row["status"] for row in rows)),
        "relevance": [
            {"reference": g, "proposal": p, "pages": n} for (g, p), n in sorted(confusion.items())
        ],
        "proposed_uses": dict(proposed_uses),
        "effective_uses": dict(effective_uses),
        "supply_candidate_promotions": supply_candidate_promotions,
        "reference_uses": dict(expected_uses),
        "matching_uses": dict(role_hits),
        "effective_matching_uses": dict(effective_hits),
    }


def replay(original: Path, destination: Path):
    original, destination = original.resolve(), destination.resolve()
    if (
        original == destination
        or original in destination.parents
        or destination in original.parents
    ):
        raise ValueError("Replay must use a separate private directory")
    with locked_run(destination):
        if any(item.name != ".lock" for item in destination.iterdir()):
            raise ValueError("Replay directory already has results")
        manifest = read_json(original / "manifest.json")
        reference = read_json(original / "reference.frozen.json")
        reference_hash = sha((original / "reference.frozen.json").read_bytes())
        if reference_hash != manifest["frozen_reference_sha256"]:
            raise ValueError("Frozen reference digest mismatch")
        original_analysis = read_json(original / "page-analysis.json")
        source = manifest["source_sha256"]
        (gold,) = [doc for doc in reference["documents"] if doc["source_sha256"] == source]
        expected_pages = list(range(1, manifest["page_count"] + 1))
        original_rows = original_analysis["pages"]
        if (
            original_analysis["source_sha256"] != source
            or [row["page"] for row in original_rows] != expected_pages
        ):
            raise ValueError("Invalid original page index")
        summary = read_json(original / "summary.json")
        attempts = summary["attempts"]
        if len(attempts) != 7 or len({attempt["identity"] for attempt in attempts}) != 7:
            raise ValueError("Expected the original seven distinct pilot attempts")

        inputs = [path for path in original.rglob("*.json") if path.is_file()]
        originals = {str(path.relative_to(original)): sha(path.read_bytes()) for path in inputs}
        recovered = {}
        attempts_replayed = []
        for attempt in attempts:
            if attempt["stage"] != PAGE_ANALYSIS:
                continue
            pages = tuple(attempt["pages"])
            result = admit_pages(recorded_output(original, attempt), pages)
            attempts_replayed.append({"attempt": attempt["attempt"], "pages": pages, **result})
            admitted = {row["page"]: row for row in (result["output"] or {}).get("pages", [])}
            upstream = identity_hash({"original_attempt": attempt["identity"], "admission": result})
            for page in pages:
                if page in recovered or page not in expected_pages:
                    raise ValueError("Overlapping or foreign Stage 0 batch")
                recovered[page] = original_rows[page - 1] | {
                    "analysis": admitted.get(page),
                    "status": result["page_statuses"].get(str(page), result["status"]),
                    "admission_diagnostics": [
                        issue for issue in result["diagnostics"] if page in issue["pages"]
                    ],
                    "settlement_identity": upstream,
                }
        if sorted(recovered) != expected_pages:
            raise ValueError("Replay missed source pages")
        rows = [recovered[page] for page in expected_pages]

        (final_attempt,) = [attempt for attempt in attempts if attempt["stage"] != PAGE_ANALYSIS]
        record = read_json(original / "units" / final_attempt["identity"] / "request.json")
        body = record["redacted_body"]
        if sha(canonical_json(body).encode()) != final_attempt["body_sha256"]:
            raise ValueError("Original text-only Stage 1 request digest mismatch")
        context = json.loads(body["input"][0]["content"][0]["text"])
        if (
            context.get("page_rows") != [compact_page(row) for row in original_rows]
            or final_attempt["pages"] != expected_pages
        ):
            raise ValueError("Recorded Stage 1 did not consume the archived original index")
        original_projection = admit_consolidation(
            recorded_output(original, final_attempt), tuple(expected_pages)
        )
        output = original_projection["output"]
        if output is None:
            raise ValueError("No independent final proposal survived admission")
        affected = sorted(
            {page for issue in original_projection["diagnostics"] for page in issue["pages"]}
        )
        proposals = [(final_attempt["identity"], True, output)]
        failures = [((page,), "consolidation_component_quarantined") for page in affected]
        plan = {
            "source_sha256": source,
            "page_count": len(rows),
            "document_type": output["document_type"] or "UNKNOWN",
            "whole_document_result": output,
            "failed_scopes": [
                {"scope": [page, page], "reason": reason} for (page,), reason in failures
            ],
            "completed_windows": [
                {
                    "request_identity": final_attempt["identity"],
                    "scope": "document",
                    "proposal": output,
                }
            ],
            "pages": reconcile(original_rows, proposals, failures, allow_exclusions=False),
        }
        units = destination / "preview-units"
        units.mkdir(mode=0o700)
        profile = Profile()
        requests = []

        def preview(request):
            requests.append(inspect(units, request))
            return {"status": "preview_only", "result_sha256": None, "output": None}

        consolidate(source, rows, profile, profile.material(), preview)
        requests.sort(key=lambda req: (len(req["pages"]), req["pages"][0]))
        for path, digest in originals.items():
            if sha((original / path).read_bytes()) != digest:
                raise ValueError("Original run changed during replay")
        publish(destination / "original-artifact-digests.json", originals)
        publish(destination / "stage-zero.json", {"pages": rows, "attempts": attempts_replayed})
        publish(
            destination / "stage-one-original-inputs.json",
            {
                "original_request_identity": final_attempt["identity"],
                "original_usable_stage_zero_pages": sum(
                    row["analysis"] is not None for row in original_rows
                ),
                "admission": original_projection,
                "plan": plan,
                "score": score(plan, reference),
            },
        )
        publish(
            destination / "stage-one-recovered-input-preview.json",
            {
                "mode": "body construction only; hierarchical reductions use placeholders",
                "requests": requests,
                "estimated_reservation_usd": round(
                    sum(
                        reserve_usd(
                            req["estimated_input_tokens"], req["max_output_tokens"], profile
                        )
                        for req in requests
                    ),
                    6,
                ),
            },
        )
        publish(
            destination / "summary.json",
            {
                "source_sha256": source,
                "frozen_reference_sha256": reference_hash,
                "original_stage_zero": stage_zero_metrics(original_rows, gold),
                "recovered_stage_zero": stage_zero_metrics(rows, gold),
                "original_input_stage_one_replay_recognition_pages": [
                    row["page"] for row in plan["pages"] if "recognition" in row["uses"]
                ],
                "affected_pages": [row["page"] for row in rows if row["admission_diagnostics"]],
                "otherwise_valid_pages_previously_rejected": [
                    row["page"]
                    for old, row in zip(original_rows, rows, strict=True)
                    if old["analysis"] is None and row["status"] == "completed"
                ],
            },
        )


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    replay(args.original, args.destination)
    print("Offline recovery and request preview written locally.")


if __name__ == "__main__":
    main()
