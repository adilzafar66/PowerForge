"""Run and score the offline hybrid evidence replay from private JSON inputs."""

import argparse
from collections import Counter
from functools import lru_cache
from pathlib import Path
from time import perf_counter, process_time

from powerforge_document_processing.native_spatial import native_identity
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.response_diagnostics import read_response_json

from .attribute_coverage import load_reference, match_subjects, reopen_admission
from .attribute_engineering_review import load_engineering_review
from .attribute_trial_admission import admit_provider_response as admit_trial
from .experimental_normalization import normalize_labeled_quantity
from .hybrid_localization import native_index
from .ledger import publish, read_json
from .localization_replay import prose_citations, replay_citation, stage4_citations
from .requests import sha
from .stage4_contract import admit_provider_response as admit_stage4
from .stage4_evaluation import EvidenceReview, compare_stage4, locator_key

LABELS = ("frozen", "alternative")


def _output(response):
    parts = [
        part["text"]
        for message in response["output"]
        if message["type"] == "message"
        for part in message["content"]
        if part["type"] == "output_text"
    ]
    if len(parts) != 1:
        raise ValueError("Expected one archived output")
    return parts[0].encode()


def _archived(previews, archive, number, request, stage4):
    raw_request = (previews / f"request-{number:02}.json").read_bytes()
    request_body = read_json(previews / f"request-{number:02}.json")
    folder = archive / "generations" / f"{number:02}"
    attempt = read_json(folder / "attempt.json")
    raw_response = (folder / "provider-response.bin").read_bytes()
    response = read_json(folder / "provider-response.bin")
    receipt_path = folder / "settlement" / "receipt.json"
    receipt = read_json(receipt_path)
    old = read_json(folder / "settlement" / "admission.json")
    digest = request["body_sha256"]
    if (
        sha(raw_request) != digest
        or attempt["request_body_sha256"] != digest
        or receipt["request_identity"] != digest
        or response != receipt["response"]
        or sha(raw_response) != attempt["response_sha256"]
        or sha(receipt_path.read_bytes()) != old["receipt_sha256"]
    ):
        raise ValueError("The settled response does not bind the pinned preview")
    content = request_body["input"][0]["content"]
    original_pages = [int(part["text"].splitlines()[0].split()[3]) for part in content[1::2]]
    if original_pages != request["original_pages"]:
        raise ValueError("Page scope differs from the pinned preview")
    pages = set(original_pages)
    model = request_body["model"]
    if stage4:
        [subject] = read_response_json(content[0]["text"].encode())["upstream"]["equipment"]
        occurrence = request["occurrence"]
        if (
            subject["local_ref"] != occurrence["subject_id"]
            or subject["registry_type"] != occurrence["equipment_type"]
            or any(
                subject[key] != occurrence[key]
                for key in ("model", "tag", "distinguishing_identity")
            )
        ):
            raise ValueError("Occurrence differs from the pinned preview")
        rebuilt = admit_stage4(response, model, occurrence, pages)
    else:
        rebuilt = admit_trial(response, model, request, pages)
    bound = rebuilt | {"request_identity": digest, "receipt_sha256": sha(receipt_path.read_bytes())}
    if old != bound:
        raise ValueError("Re-admission differs from the archived result")
    return bound, _output(response), sha(raw_response)


def blind_replay(pdf, trials):
    """Only PDF and dispatch artifacts cross this boundary."""
    if set(trials) != {"H.3B", "H.3C"}:
        raise ValueError("Replay expects the separate H.3B and H.3C trials")
    timings = {}
    document = sha(pdf)

    @lru_cache(maxsize=32)
    def positioned(page):
        start, cpu = perf_counter(), process_time()
        result = native_index(pdf, page)
        timings[page] = [perf_counter() - start, process_time() - cpu]
        return result

    runs = {}
    for label, paths in trials.items():
        previews, archive = (Path(paths[key]) for key in ("previews", "archive"))
        manifest = read_json(previews / "manifest.json")
        requests = manifest["requests"]
        if (
            manifest["source_sha256"] != document
            or identity_hash(requests) != manifest["request_batch_identity"]
        ):
            raise ValueError("Archive differs from the source or batch manifest")
        stage4 = label == "H.3C"
        result = []
        for number, request in enumerate(requests, 1):
            admission, output, response = _archived(previews, archive, number, request, stage4)
            pages = {page: positioned(page) for page in request["original_pages"]}
            start, cpu = perf_counter(), process_time()
            citations = tuple(
                stage4_citations(admission) if stage4 else prose_citations(admission["accepted"])
            )
            located = [replay_citation(item, pages) for item in citations]
            recovery = {}
            if stage4:
                bound = admission | {"source_sha256": document}
                for citation in citations:
                    if citation.index not in recovery and (
                        correction := normalize_labeled_quantity(
                            output, bound, request["occurrence"], citation, pages[citation.page]
                        )
                    ):
                        recovery[citation.index] = correction | {"response_identity": response}
            result.append(
                {
                    "request": request,
                    "admission": admission,
                    "response_identity": response,
                    "raw_proposals": read_response_json(output)["assertions"] if not stage4 else [],
                    "citations": located,
                    "normalization": list(recovery.values()),
                    "duration": [perf_counter() - start, process_time() - cpu],
                }
            )
        runs[label] = result
    return {
        "source_sha256": document,
        "producer": native_identity(),
        "timings": timings,
        "runs": runs,
    }


def _reviewed_candidates(run, records):
    """Bind each human verdict to the exact nominated region, not just its page."""
    expected = {}
    for citation in run["citations"]:
        origin = citation["original"]
        key = locator_key(origin["index"], origin["path"])
        for arm in ("text", "hybrid"):
            if candidate := citation[arm]["selected"]:
                expected[key, arm] = candidate
        for i, fragment in enumerate(citation["quoted_fragments"]):
            if candidate := fragment["result"]["selected"]:
                expected[key, f"quote.{i}"] = candidate
    verdicts = {}
    for record in records:
        key = (record["locator"], record["arm"])
        if (
            key in verdicts
            or key not in expected
            or record["identity"] != identity_hash(expected[key])
        ):
            raise ValueError("Localization review is stale or refers to another candidate")
        if record["verdict"] not in {"usable", "partial", "context", "wrong_role", "incorrect"}:
            raise ValueError("Unknown localization verdict")
        verdicts[key] = record["verdict"]
    if set(verdicts) != set(expected):
        raise ValueError("Every nominated region needs independent review")
    return expected, verdicts


def _score_stage4(run, decisions, reference, alternative, matched):
    candidates, verdicts = _reviewed_candidates(run, decisions["positions"])
    request, original = run["request"], run["admission"]
    original_review = EvidenceReview.model_validate(decisions["original_review"])
    scores = {
        "A": compare_stage4(reference, alternative, matched, request, original, original_review)
    }
    for arm, mode in (("B", "text"), ("C", "hybrid")):
        # Counterfactual copy. Provider bytes and original admission remain untouched.
        projected = original.copy()
        accepted = {
            row["index"]: row | {"locators": list(row["locators"]) if arm == "C" else []}
            for row in original["accepted"]
        }
        for correction in run["normalization"]:
            record = accepted[correction["index"]]
            record["assertion"] = record["assertion"] | {
                "canonical_value": correction["canonical_value"]
            }
        projected["accepted"] = list(accepted.values())
        original_regions = set(original_review.accurate_locators) if arm == "C" else set()
        added = set()
        for (key, strategy), hit in candidates.items():
            if strategy != mode or verdicts[key, strategy] not in ("usable", "partial"):
                continue
            index, path = key.split(".", 1)
            row = accepted[int(index)]
            origin = next(
                cite["original"]
                for cite in run["citations"]
                if locator_key(cite["original"]["index"], cite["original"]["path"]) == key
            )
            generated = ["replay", path]
            row["locators"].append(
                {"path": generated, "page": origin["page"], "status": "bound", "witness": hit}
            )
            added.add(locator_key(int(index), generated))
        judgment = decisions["arms"][arm]
        if set(judgment["accurate_locators"]) != original_regions | added:
            raise ValueError("Engineering review must match the original and nominated evidence")
        review = EvidenceReview.model_validate(
            judgment
            | {
                "admission_identity": identity_hash(projected),
                "reference_occurrence": original_review.reference_occurrence,
            }
        )
        scores[arm] = compare_stage4(reference, alternative, matched, request, projected, review)
    return scores, verdicts


def _score_legacy(run, decision, history):
    candidates, verdicts = _reviewed_candidates(run, decision["positions"])
    request = run["request"]
    if (history["ledger"]["request_body_sha256"], history["ledger"]["response_sha256"]) != (
        request["body_sha256"],
        run["response_identity"],
    ):
        raise ValueError("Historical prose score is not from this response")
    cited = set()
    for item in decision["support"]:
        index = item["index"]
        candidate_keys = [(entry["locator"], entry["arm"]) for entry in item["fragments"]]
        if (
            not candidate_keys
            or any(key not in candidates or verdicts[key] != "usable" for key in candidate_keys)
            or not any(key[0].startswith(f"{index}.") for key in candidate_keys)
            or index in cited
        ):
            raise ValueError("Prose support does not bind reviewed fragments from this claim")
        cited.add(index)
    known = {row["index"]: row["assertion"]["attribute"] for row in run["admission"]["accepted"]}
    if not cited <= known.keys():
        raise ValueError("Prose support references an unadmitted assertion")
    proposals = run["raw_proposals"]
    distinct = {
        identity_hash(row)
        for row in proposals
        if isinstance(row, dict) and row.get("value") is not None
    }
    if any(proposals[index].get("value") is None for index in cited):
        raise ValueError("A null observation cannot count as supported prose value")
    supported = {identity_hash(proposals[index]) for index in cited}
    keys = {known[index] for index in cited}
    for label in LABELS:
        baseline = history["scores"][label]
        if (
            len(distinct) != baseline["distinct_non_null_proposals"]
            or len(supported) > baseline["supported_assertions"]
            or not keys <= set(baseline["supported_keys"])
        ):
            raise ValueError("Fragment-only review cannot change the historical proposal basis")
    return {
        label: {
            "fields": history["scores"][label]["denominator"],
            "proposals": history["scores"][label]["distinct_non_null_proposals"],
            "historical_supported": len(history["scores"][label]["supported_keys"]),
            "historical_supported_proposals": history["scores"][label]["supported_assertions"],
            "supported": len(keys),
            "supported_proposals": len(supported),
        }
        for label in LABELS
    }, verdicts


def _replay_identity(replay):
    # Timing is observational. Every scoring input, including repeated list
    # entries and each proposed canonical value, participates in this check.
    return identity_hash(
        {
            **{key: value for key, value in replay.items() if key not in ("timings", "runs")},
            "runs": {
                label: [
                    {key: value for key, value in run.items() if key != "duration"} for run in runs
                ]
                for label, runs in replay["runs"].items()
            },
        }
    )


def _verified_replay(replay, pdf, trials):
    rebuilt = blind_replay(pdf, trials)
    if _replay_identity(replay) != _replay_identity(rebuilt):
        raise ValueError(
            "Stored replay differs from the independently rebuilt evidence and corrections"
        )
    return rebuilt


def aggregate(replay, scoring, trials):
    pdf = Path(scoring["pdf"])
    # Score only the independently reconstructed data, including the canonical
    # recoveries. A replay snapshot is an audit artifact, not scoring authority.
    replay = _verified_replay(replay, pdf.read_bytes(), trials)
    reference = load_reference(
        Path(scoring["reference"]), pdf, Path(scoring["benchmark"]), Path(scoring["review_input"])
    )
    alternative = load_engineering_review(Path(scoring["alternative"]))
    _, parent = reopen_admission(Path(scoring["parent_previews"]), Path(scoring["parent_archive"]))
    matched = match_subjects(reference, parent, read_json(Path(scoring["review_input"])))
    decisions = read_json(Path(scoring["decisions"]))
    if decisions["source_sha256"] != replay["source_sha256"]:
        raise ValueError("Stale reviewer document binding")
    prose_history = read_json(Path(scoring["h3b_history"]))
    if prose_history["frozen_identity"] != alternative.frozen_identity or prose_history[
        "alternative_identity"
    ] != identity_hash(alternative.model_dump()):
        raise ValueError("The prose baseline uses different scoring interpretations")
    historical = prose_history["paired_results"]
    ledgers, totals = {}, {}
    for label, runs in replay["runs"].items():
        records = decisions[label]
        if set(records) != {run["request"]["body_sha256"] for run in runs}:
            raise ValueError("Incomplete or unrelated engineering reviews")
        rows, verdicts = [], Counter()
        for index, run in enumerate(runs):
            item = records[run["request"]["body_sha256"]]
            if item["response_identity"] != run["response_identity"]:
                raise ValueError("Stale reviewer response binding")
            if label == "H.3C":
                score, tags = _score_stage4(run, item, reference, alternative, matched)
            else:
                score, tags = _score_legacy(run, item, historical[index]["supplemented"])
            rows.append(score)
            verdicts.update((arm.split(".")[0], tag) for (_, arm), tag in tags.items())
        locators = [cite for run in runs for cite in run["citations"]]
        totals[label] = {
            "automated": {
                arm: dict(Counter(cite[arm]["status"] for cite in locators))
                for arm in ("text", "hybrid")
            },
            "reviewed_positions": {
                arm: {tag: count for (mode, tag), count in verdicts.items() if mode == arm}
                for arm in ("text", "hybrid", "quote")
            },
            "citations": len(locators),
            "located_fragment_anchors": sum(
                any(fragment["result"]["selected"] for fragment in cite["quoted_fragments"])
                for cite in locators
            ),
            "table_cells": sum(
                len(group["candidates"]) for cite in locators for group in cite["table_rows"]
            ),
            "normalization_recoveries": sum(len(run["normalization"]) for run in runs),
        }
        if label == "H.3C":
            totals[label]["scores"] = _stage4_totals(rows)
        else:
            totals[label]["scores"] = {
                ref: {k: sum(row[ref][k] for row in rows) for k in rows[0][ref]} for ref in LABELS
            }
        ledgers[label] = rows
    return {"totals": totals, "scores": ledgers}


def _stage4_totals(rows):
    metrics = {
        "fields": "expected_fields",
        "proposals": "distinct_non_null_proposals",
        "supported_proposals": "supported_proposals",
        "correct_values": "correct_value_keys",
        "supported": "supported_keys",
        "origin_aligned": "origin_aligned_keys",
    }
    totals = {}
    for arm in ("A", "B", "C"):
        totals[arm] = {}
        for label in LABELS:
            counts = {}
            for name, field in metrics.items():
                entries = [row[arm][label][field] for row in rows]
                counts[name] = sum(
                    len(entry) if isinstance(entry, list) else entry for entry in entries
                )
            totals[arm][label] = counts
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("replay", "score"))
    parser.add_argument("configuration", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    configuration = read_json(args.configuration)
    if args.command == "replay":
        report = blind_replay(Path(configuration["pdf"]).read_bytes(), configuration["trials"])
        args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
        publish(args.output / "replay.json", report)
    else:
        replay = read_json(args.output / "replay.json")
        report = aggregate(
            replay,
            configuration["scoring"] | {"pdf": configuration["pdf"]},
            configuration["trials"],
        )
        publish(args.output / "aggregate.json", report)


if __name__ == "__main__":
    main()
