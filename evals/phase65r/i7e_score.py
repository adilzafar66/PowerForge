"""Score source adjudications on the frozen paired Strategy D receipts."""

import argparse
from pathlib import Path

from powerforge_extraction.identities import identity_hash
from powerforge_extraction.unified.source import digest

from .direct_review import private_destination
from .i7b_score import score
from .i7e_live import BINDING
from .ledger import publish, read_json


def evaluate(reference, replay, judgments, output_limit):
    receipts, admissions = replay["receipts"], replay["admissions"]
    votes = judgments["assertions"]
    results = score(reference, receipts, admissions, votes)
    for case, result in results.items():
        owners = reference["cases"][case]
        targets = {
            (owner, target["id"]): target["key"]
            for owner, record in owners.items()
            for target in record["supplemental_targets"]
        }
        for arm, metrics in result["arms"].items():
            selected = [r for r in receipts if (r["entry"]["case"], r["arm"]) == (case, arm)]
            metrics["minimum_output_headroom"] = min(
                output_limit - r["usage"]["output_tokens"] for r in selected
            )
            metrics["supplemental_denominator"] = len(targets)
            metrics["member_details"] = {}
            found = set()
            for row in selected:
                for owner, admission in admissions[row["key"]]["owners"].items():
                    member = {
                        "response_position": admission.get("response_position", 1),
                        "admitted_assertions": len(admission["assertions"]),
                        "supported_core": [],
                        "supported_supplemental": [],
                        "calculations": [],
                    }
                    for item in admission["assertions"]:
                        vote = votes[f"{row['key']}/{owner}/{item['ordinal']}"]
                        claim = item["submitted"]
                        status = vote["status"]
                        if status == "supported":
                            member["supported_core"].append(claim["attribute"])
                        awarded = vote.get("supplements", [])
                        if awarded and (
                            status not in {"supported", "additional"}
                            or any(
                                targets.get((owner, key)) != claim["attribute"] for key in awarded
                            )
                        ):
                            raise ValueError(
                                "Supplemental credit requires a supported target assertion"
                            )
                        found.update((owner, key) for key in awarded)
                        member["supported_supplemental"].extend(awarded)
                        if claim["origin"] == "CALCULATED":
                            member["calculations"].append(
                                {
                                    "attribute": claim["attribute"],
                                    "status": status,
                                    "reason": vote["reason"],
                                }
                            )
                    metrics["member_details"][owner] = member
            metrics["supplemental_found"] = sorted(found)
            metrics["supplemental_numerator"] = len(found)
        individual = {tuple(row) for row in result["arms"]["individual"]["supplemental_found"]}
        batch = {tuple(row) for row in result["arms"]["batch"]["supplemental_found"]}
        result["supplemental_gained"] = sorted(batch - individual)
        result["supplemental_lost"] = sorted(individual - batch)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    target = private_destination(args.target)
    manifest = read_json(target / "frozen/manifest.json")
    reference = target / "reference.json"
    replay = read_json(target / "replay.json")
    judgments = read_json(target / "judgments.json")
    if (
        manifest["binding"] != BINDING
        or identity_hash({k: v for k, v in manifest.items() if k != "binding"}) != BINDING
        or digest(reference.read_bytes()) != manifest["reference_sha256"]
        or judgments["replay_sha256"] != identity_hash(replay)
        or any(
            identity_hash(replay["admissions"][row["key"]]) != row["admission_sha256"]
            for row in replay["receipts"]
        )
    ):
        raise ValueError("Scoring material differs from the frozen reference or verified replay")
    publish(
        private_destination(args.output),
        evaluate(read_json(reference), replay, judgments, manifest["output_limit"]),
    )


if __name__ == "__main__":
    main()
