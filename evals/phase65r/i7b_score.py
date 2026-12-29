"""Replay a source-adjudicated I.7B field and assertion comparison."""

import argparse
from collections import Counter
from decimal import Decimal
from pathlib import Path

from powerforge_extraction.identities import identity_hash
from powerforge_extraction.unified.source import digest

from .ledger import publish, read_json

OUTCOMES = {
    "supported",
    "additional",
    "wrong_value",
    "wrong_owner",
    "condition",
    "citation",
    "unsupported",
    "unresolved",
    "duplicate",
}


def score(reference, receipts, admissions, judgments):
    source = reference["cases"]
    if set(admissions) != {row["key"] for row in receipts}:
        raise ValueError("Incomplete receipt replay")
    expected_votes = set()
    cases = {}
    for case, owners in source.items():
        totals = {}
        support = {}
        for arm in ("individual", "batch"):
            earned = set()
            tally = Counter()
            totals[arm] = tally
            for row in receipts:
                if (row["entry"]["case"], row["arm"]) != (case, arm):
                    continue
                tally["calls"] += 1
                tally["cost_usd"] += Decimal(row["cost_usd"])
                tally["generation_seconds"] += row["latency_seconds"]
                usage = row["usage"]
                tally["input_tokens"] += usage["input_tokens"]
                tally["output_tokens"] += usage["output_tokens"]
                tally["reasoning_tokens"] += (usage.get("output_tokens_details") or {}).get(
                    "reasoning_tokens", 0
                )
                result = admissions[row["key"]]
                tally["incomplete_responses"] += bool(result["incomplete_details"])
                tally.update(problem["code"] for problem in result["diagnostics"])
                for member in row["entry"]["members"]:
                    owner = member["equipment_id"]
                    if owner not in result["owners"]:
                        tally["missing_owner"] += 1
                        continue
                    admitted = result["owners"][owner]
                    tally["invalid_owner"] += admitted["status"] == "invalid"
                    tally["rejected_assertions"] += len(admitted["diagnostics"])
                    fields = {f["key"]: f for f in owners[owner]["fields"]}
                    for item in admitted["assertions"]:
                        vote_id = f"{row['key']}/{owner}/{item['ordinal']}"
                        expected_votes.add(vote_id)
                        vote = judgments[vote_id]
                        status = vote["status"]
                        assertion = item["submitted"]
                        key = assertion["attribute"]
                        if (
                            vote["assertion_sha256"] != identity_hash(item)
                            or status not in OUTCOMES
                            or not vote["reason"].strip()
                            or (status == "unresolved") != (assertion["origin"] == "UNRESOLVED")
                        ):
                            raise ValueError(f"Invalid assertion adjudication {vote_id}")
                        tally[status] += 1
                        if status != "unresolved":
                            tally["non_null_admitted"] += 1
                        if status not in {"unresolved", "duplicate"}:
                            tally["precision_denominator"] += 1
                        if status in {"supported", "additional"}:
                            tally["precision_numerator"] += 1
                        if status == "supported":
                            if key not in fields:
                                raise ValueError(f"Supported field is outside reference {vote_id}")
                            earned.add((owner, key))
                            tally["origin_agreement"] += (
                                assertion["origin"] == fields[key]["origin"]
                            )
            tally["cost_usd"] = str(tally["cost_usd"])
            tally["recall_numerator"] = len(earned)
            tally["recall_denominator"] = sum(len(owner["fields"]) for owner in owners.values())
            tally["support_by_position"] = dict(Counter(owner for owner, _ in earned))
            support[arm] = earned
        cases[case] = {
            "arms": {arm: dict(tally) for arm, tally in totals.items()},
            "gained": sorted(support["batch"] - support["individual"]),
            "lost": sorted(support["individual"] - support["batch"]),
        }
    if expected_votes != set(judgments):
        raise ValueError("Judgments must cover all admitted assertions exactly")
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    manifest = read_json(args.target / "frozen/manifest.json")
    reference = args.target / "reference.json"
    if digest(reference.read_bytes()) != manifest["reference_sha256"]:
        raise ValueError("Reference differs from frozen bytes")
    data = read_json(args.replay)
    votes = read_json(args.target / "judgments.json")
    if votes["replay_sha256"] != identity_hash(data):
        raise ValueError("Adjudications do not bind the reproduced receipts and admissions")
    results = score(read_json(reference), data["receipts"], data["admissions"], votes["assertions"])
    publish(args.output, results)


if __name__ == "__main__":
    main()
