"""Offline verification and engineering scoring for the pinned R1.3H.6 batch."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from powerforge_extraction.identities import identity_hash

from .direct_review import private_destination
from .h6_batch import CEILING, INPUT_LIMIT, settle_generation, verify_bundle
from .ledger import locked_run, publish, read_json, unique_keys
from .multidocument_scoring import (
    OccurrenceReview,
    reopen_reference,
    score_document,
    summarize,
)
from .requests import sha


def verify_receipts(
    requests, live, *, input_limit=INPUT_LIMIT, ceiling=CEILING, settle=settle_generation
):
    started = read_json(live / "started.json")
    originals = started["requests"]
    reservations = read_json(live / "reservations.json")
    results = read_json(live / "results.json")
    if identity_hash(originals) != started["binding"]:
        raise ValueError("Invalid dispatch binding")
    admitted = {}
    total = Decimal(0)
    for item, pin, count, row in zip(
        requests, originals, reservations["attempts"], results, strict=True
    ):
        expected = {
            "key": item.key,
            "arm": item.arm,
            "entry": item.entry,
            "request_sha256": sha(item.wire),
            "count_sha256": sha(item.count_wire),
        }
        directory = live / item.key
        counted = (directory / "count-response.bin").read_bytes()
        tokens = json.loads(counted, object_pairs_hook=unique_keys)["input_tokens"]
        gate = input_limit(item) if callable(input_limit) else input_limit
        if (
            pin != expected
            or read_json(directory / "attempt.json") != row
            or (directory / "request.json").read_bytes() != item.wire
            or (directory / "count-request.json").read_bytes() != item.count_wire
            or type(tokens) is not int
            or tokens < 1
            or count["status"] != ("counted" if tokens <= gate else "input_capacity")
            or any(count.get(key) != value for key, value in expected.items())
            or count["count_response_sha256"] != sha(counted)
            or count["input_tokens_exact"] != tokens
            or any(row.get(key) != value for key, value in count.items() if key != "status")
        ):
            raise ValueError("Invalid pinned request or exact-input receipt")
        if count["status"] == "input_capacity":
            if row != count or (directory / "provider-response.bin").exists():
                raise ValueError("Over-capacity request was dispatched")
            continue
        wire = (directory / "provider-response.bin").read_bytes()
        usage, cost, admission = settle(item, wire, tokens)
        reserve = item.reserve(tokens)
        total += reserve
        if (
            row["response_sha256"] != sha(wire)
            or row["admission_sha256"] != identity_hash(admission)
            or identity_hash(read_json(directory / "admission.json")) != identity_hash(admission)
            or row["status"] != admission["status"]
            or row["usage"] != usage
            or Decimal(row["reservation_usd"]) != reserve
            or Decimal(row["cost_usd"]) != cost
        ):
            raise ValueError("Generation receipt or admission differs from offline replay")
        admitted[item.key] = admission
    if total != Decimal(reservations["total_usd"]) or total > ceiling:
        raise ValueError("Invalid batch reservation")
    return results, admitted


def recognition_metrics(reference, known, entries):
    """Use only exact-response-bound human dispositions. Enforce unique new occurrence credit."""
    expected = {item.id: item for item in reference.occurrences}
    seen = set(known)
    counts = {}
    for request, row, admission, review in entries:
        observations = (admission.get("result") or {}).get("equipment", [])
        if (
            review["response_sha256"] != row.get("response_sha256")
            or review["request_sha256"] != sha(request.wire)
            or set(review["rows"]) != {item["local_ref"] for item in observations}
        ):
            raise ValueError("Recognition judgments do not cover the pinned admitted rows")
        for observation in observations:
            judgment = review["rows"][observation["local_ref"]]
            occurrence_id = judgment["occurrence_id"]
            disposition = judgment["disposition"]
            kind = observation["registry_type"]
            counter = counts.setdefault(kind, Counter())
            counter["reported"] += 1
            counter[disposition] += 1
            occurrence = expected.get(occurrence_id)
            if (
                not judgment["rationale"]
                or judgment["observation_sha256"] != identity_hash(observation)
                or disposition not in {"match", "duplicate", "excluded", "unresolved", "wrong_type"}
                or (
                    disposition in {"match", "duplicate"}
                    and (
                        occurrence is None
                        or not occurrence.individual
                        or occurrence.equipment_type != kind
                        or (occurrence_id in seen) != (disposition == "duplicate")
                        or not any(
                            fragment["kind"] == "REGION" for fragment in observation["evidence"]
                        )
                    )
                )
                or (disposition not in {"match", "duplicate"} and occurrence_id is not None)
            ):
                raise ValueError("Invalid targeted recognition adjudication")
            if disposition == "match":
                seen.add(occurrence_id)
                counter["tag_denominator"] += int(occurrence.tag is not None)
                counter["tag_correct"] += int(
                    occurrence.tag is not None and observation["tag"] == occurrence.tag
                )
                counter["assembly_denominator"] += int(occurrence.parent_id is not None)
                if occurrence.parent_id is not None:
                    parent = expected[occurrence.parent_id]
                    parent_review = review["rows"].get(observation["parent_ref"])
                    if parent_review is not None:
                        parent_matches = (
                            parent_review["disposition"] in {"match", "duplicate"}
                            and parent_review["occurrence_id"] == parent.id
                        )
                    else:
                        claimed = observation["parent_tag"]
                        parent_matches = claimed is not None and claimed == parent.tag
                    counter["assembly_correct"] += int(parent_matches)
    return counts


def score_archive(
    source, corrected, recovery, route_reviews, requests, live, review, *, observe=None
):
    receipts, admissions = verify_receipts(requests, live)
    index = read_json(corrected / "index.json")
    auth = read_json(live / "authorization.json")
    replay = read_json(recovery / "replay.json")
    routes = read_json(route_reviews)
    extraction_keys = {item.key for item in requests if item.arm == "extraction"}
    targeted_keys = {item.key for item in requests if item.arm == "targeted"}
    if (
        index["reference_binding"] != identity_hash(index["references"])
        or auth["reference_binding"] != index["reference_binding"]
        or review["reference_binding"] != index["reference_binding"]
        or routes["reference_binding"] != index["reference_binding"]
        or replay["binding"] != identity_hash(replay["documents"])
        or routes["recovery_binding"] != replay["binding"]
        or set(review["extraction"]) != extraction_keys
        or set(review["targeted"]) != targeted_keys
    ):
        raise ValueError("Live scoring is not bound to the frozen reference and reviewed routes")
    baseline = read_json(corrected / "original-admission-scores.json")["document_equipment_counts"]
    documents, recovery_counts, targeted, per_doc_ops = {}, {}, {}, {}
    extraction_cohort = {}
    for pinned, replayed in zip(index["references"], replay["documents"], strict=True):
        name = pinned["document"]
        path = corrected / f"{name}.json"
        reference = reopen_reference(path, source / f"{name}.pdf")
        if (
            name != replayed["document"]
            or reference.source_sha256 != replayed["source_sha256"]
            or read_json(path)["sha256"] != pinned["reference_sha256"]
        ):
            raise ValueError("Live scoring reference differs from the source or freeze")
        trials = replayed["requests"]
        h5_reviews = {row["subject_id"]: row for row in routes["documents"].get(name, [])}
        merged = dict(h5_reviews)
        doc_receipts = []
        doc_targeted = []
        accepted = {}
        raw_extractions = {}
        executed_fields = Counter()
        expected = {item.id: item for item in reference.occurrences}
        for request, row in zip(requests, receipts, strict=True):
            if request.entry["document"] != name:
                continue
            doc_receipts.append(row)
            admission = admissions.get(request.key, {})
            if request.arm == "targeted":
                doc_targeted.append((request, row, admission, review["targeted"][request.key]))
                continue
            trial = trials[request.entry["ordinal"] - 1]
            subject_id = trial["subject"]["subject_id"]
            decision = review["extraction"][request.key]
            if (
                trial["status"] != "preview_only"
                or trial["body_sha256"] != sha(request.wire)
                or request.subject != trial["subject"]
                or decision["subject_id"] != subject_id
                or decision["occurrence_id"] != h5_reviews[subject_id]["occurrence_id"]
            ):
                raise ValueError("Live response cannot change the recovered occurrence binding")
            trial["response_sha256"] = row.get("response_sha256")
            merged[subject_id] = decision
            accepted[subject_id] = admission
            if observe is not None and request.key in admissions:
                raw_extractions[subject_id] = json.loads(
                    (live / request.key / "provider-response.bin").read_bytes(),
                    object_pairs_hook=unique_keys,
                )
            if request.key in admissions and (
                occurrence := expected.get(decision["occurrence_id"])
            ):
                executed_fields[occurrence.equipment_type] += len(occurrence.fields)
        if replayed["strict_status"] == "completed":
            if accepted or doc_targeted:
                raise ValueError("Completed baseline needs an explicit non-overlapping merge")
            recovery_counts[name] = baseline[name]
            documents[name] = baseline[name]
            targeted[name] = {}
        else:
            adjudicated = [OccurrenceReview.model_validate(item) for item in merged.values()]
            partial = score_document(reference, trials, accepted, adjudicated)
            recovery_counts[name] = partial
            targeted[name] = recognition_metrics(
                reference,
                {item.occurrence_id for item in adjudicated if item.occurrence_id},
                doc_targeted,
            )
            if observe is not None:
                observe(
                    name,
                    reference,
                    trials,
                    accepted,
                    adjudicated,
                    raw_extractions,
                    doc_targeted,
                    replayed["response_sha256"],
                )
            documents[name] = {kind: dict(counts) for kind, counts in partial.items()}
            for kind, counts in targeted[name].items():
                combined = Counter(documents[name].get(kind, {}))
                combined["reported_individuals"] += counts["reported"] - counts["duplicate"]
                combined["matched_occurrences"] += counts["match"]
                for metric in (
                    "tag_denominator",
                    "tag_correct",
                    "assembly_denominator",
                    "assembly_correct",
                ):
                    combined[metric] += counts[metric]
                documents[name][kind] = dict(combined)
        per_doc_ops[name] = operational(doc_receipts)
        extraction_cohort[name] = {
            kind: dict(counts)
            | {
                "matched_fields": (
                    baseline[name].get(kind, {}).get("matched_fields", 0) + executed_fields[kind]
                )
            }
            for kind, counts in recovery_counts[name].items()
        }
    return {
        "with_targeted": summarize(documents),
        "before_targeted": summarize(recovery_counts),
        "extraction_cohort": summarize(extraction_cohort),
        "targeted_by_document_and_type": targeted,
        "operations": operational(receipts),
        "operations_by_document": per_doc_ops,
        "operations_by_arm": {
            arm: operational([row for row in receipts if row["arm"] == arm])
            for arm in ("extraction", "targeted")
        },
        "counts_by_document_and_type": documents,
    }


def operational(rows):
    return {
        "count_requests": len(rows),
        "generation_attempts": sum("usage" in row for row in rows),
        "input_tokens": sum(row.get("usage", {}).get("input_tokens", 0) for row in rows),
        "output_tokens": sum(row.get("usage", {}).get("output_tokens", 0) for row in rows),
        "statuses": dict(Counter(row["status"] for row in rows)),
        "cost_usd": str(sum((Decimal(row.get("cost_usd", 0)) for row in rows), Decimal(0))),
        "count_latency_seconds": sum(row.get("count_latency_seconds", 0) for row in rows),
        "generation_latency_seconds": sum(row.get("latency_seconds", 0) for row in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "source",
        "h4_preflight",
        "canonical",
        "previous_recovery",
        "recovery",
        "corrected",
        "route_reviews",
        "live",
        "review",
        "output",
    ):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    auth = read_json(args.live / "authorization.json")
    requests, omitted, additional = verify_bundle(
        args.source,
        args.h4_preflight,
        args.canonical,
        args.previous_recovery,
        args.recovery,
        auth["authorized_original_binding"],
    )
    if (
        auth["requests"] != [{"key": item.key, "body_sha256": sha(item.wire)} for item in requests]
        or auth["omitted"] != omitted
        or auth["additional_undispatched"] != additional
    ):
        raise ValueError("Replayed eligibility differs from dispatched allowlist")
    scores = score_archive(
        args.source,
        args.corrected,
        args.recovery,
        args.route_reviews,
        requests,
        args.live,
        read_json(args.review),
    )
    output = private_destination(args.output)
    with locked_run(output):
        if (output / "scores.json").exists():
            raise ValueError("Choose a fresh output directory")
        publish(output / "scores.json", scores)


if __name__ == "__main__":
    main()
