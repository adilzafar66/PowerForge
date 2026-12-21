"""Score recovered recognition and routing with a private, content-bound adjudication."""

import argparse
from pathlib import Path

from powerforge_extraction.identities import identity_hash

from .direct_review import private_destination
from .ledger import locked_run, publish, read_json
from .multidocument_scoring import OccurrenceReview, reopen_reference, score_document, summarize


def score_recovery(source, corrected, recovered, reviews, output):
    baseline = read_json(corrected / "original-admission-scores.json")
    index = read_json(corrected / "index.json")
    replay = read_json(recovered / "replay.json")
    adjudication = read_json(reviews)
    if (
        replay["binding"] != identity_hash(replay["documents"])
        or index["reference_binding"] != identity_hash(index["references"])
        or adjudication["recovery_binding"] != replay["binding"]
        or adjudication["reference_binding"] != index["reference_binding"]
    ):
        raise ValueError("Recovery judgments require the pinned replay and corrected reference")
    existing = baseline["document_equipment_counts"]
    counts = {}
    rows = []
    for entry, pinned in zip(replay["documents"], index["references"], strict=True):
        name = entry["document"]
        if name != pinned["document"]:
            raise ValueError("Reference and replay document order differ")
        path = corrected / f"{name}.json"
        ref = reopen_reference(path, source / f"{name}.pdf")
        if (
            ref.source_sha256 != entry["source_sha256"]
            or read_json(path)["sha256"] != pinned["reference_sha256"]
        ):
            raise ValueError("Incorrect recovered document reference")
        trials = entry["requests"]
        expected = {item.id: item for item in ref.occurrences}
        ready = [
            trial
            for trial in trials
            if trial["status"]
            in {
                "preview_only",
                "historically_executed",
            }
        ]
        if entry["strict_status"] == "completed":
            counts[name] = existing[name]
            ready_matches = sum(
                item.get("matched_occurrences", 0) for item in counts[name].values()
            )
            route_rows = sum(item.get("relevant_assignments", 0) for item in counts[name].values())
        else:
            reviewed = [
                OccurrenceReview.model_validate(item) for item in adjudication["documents"][name]
            ]
            # No attribute receipts exist for recovered routes.
            counts[name] = score_document(ref, trials, {}, reviewed)
            verified = {
                item.subject_id: expected[item.occurrence_id]
                for item in reviewed
                if item.occurrence_id is not None
            }
            ready_matches = sum(
                verified[trial["subject"]["subject_id"]].individual
                for trial in ready
                if trial["subject"]["subject_id"] in verified
            )
            route_rows = sum(
                len(set(trial["pages"]) & {p.page for p in item.primary + item.selection})
                for trial in ready
                if (item := verified.get(trial["subject"]["subject_id"])) is not None
            )
        rows.append(
            {
                "document": name,
                "review_status": entry["status"],
                "extraction_ready_routes": len(ready),
                "individual_ready_matches": ready_matches,
                "exact_ready_page_assignments": route_rows,
                "unresolved_groups": sum(trial["status"] == "unresolved_group" for trial in trials),
                "applicability_holds": sum(
                    trial["status"] == "quarantined_applicability" for trial in trials
                ),
            }
        )
    result = summarize(counts) | {"routing": rows}
    target = private_destination(output)
    with locked_run(target):
        if (target / "scores.json").exists():
            raise ValueError("Use a new scoring directory")
        publish(target / "scores.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "corrected", "recovered", "reviews", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    score_recovery(args.source, args.corrected, args.recovered, args.reviews, args.output)
