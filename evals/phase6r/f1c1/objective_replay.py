"""Score the objective overlay without changing the historical gold or replay."""

import argparse
import json
from collections import Counter
from pathlib import Path

from replay import HERE, digest, load, verified_stage

ORIGINS = {"EXTRACTED", "CALCULATED", "INFERRED"}
BASE_ORIGIN = {"DIRECT": "EXTRACTED", "COMPOUND": "EXTRACTED", "INFERABLE": "INFERRED"}
OVERLAY = HERE / "objective-overlay-v1.json"


def origin_verdict(expected, returned, correct):
    if returned not in {"EXTRACTED", "INFERRED"}:
        raise ValueError("Unexpected origin from historical two-origin contract")
    if expected == "CALCULATED":
        return "ORIGIN_UNAVAILABLE_IN_LEGACY_CONTRACT"
    if expected != returned:
        return "ORIGIN_MISMATCH"
    return "ORIGIN_MATCH" if correct else "ORIGIN_MATCH_VALUE_NOT_CONFIRMED"


def score(private):
    gold = load(HERE / "gold.json")
    historical = load(HERE / "results.json")
    overlay = load(OVERLAY)
    for name, pin in historical["fixture_sha256"].items():
        if digest((HERE / name).read_bytes()) != pin:
            raise ValueError(f"Historical fixture changed: {name}")
    if (
        digest(
            (HERE.parents[2] / "docs/specs/phase-6r-attribute-extraction-objective.md").read_bytes()
        )
        != overlay["objective_sha256"]
    ):
        raise ValueError("Approved objective differs from the overlay pin")
    review = load(HERE / "adjudication.json")
    verified = {
        slot: verified_stage(private, slot, pin)[0] for slot, pin in review["audit_sha256"].items()
    }
    result = {
        "version": overlay["version"],
        "overlay_sha256": digest(OVERLAY.read_bytes()),
        "historical_results_sha256": digest((HERE / "results.json").read_bytes()),
        "historical_raw_unmapped_by_slot": {
            slot: len(response["raw_unmapped"]) for slot, response in verified.items()
        },
        "opportunities": [],
    }
    end_to_end = {origin: Counter() for origin in sorted(ORIGINS)}
    conditional = {origin: Counter() for origin in sorted(ORIGINS)}
    unexecuted = Counter()
    for case in gold["cases"]:
        case_id = case["id"]
        historical_case = historical["cases"][case_id]
        overrides = overlay["origin_overrides"].get(case_id, {})
        additions = overlay["additional_opportunities"].get(case_id, {})
        assert overrides.keys() <= set(historical_case["opportunities"])
        assert additions.keys() <= case["attributes"].keys()
        assert not additions.keys() & set(historical_case["opportunities"])
        for key in [*historical_case["opportunities"], *additions]:
            expected = (overrides.get(key) or additions.get(key) or {}).get("origin")
            if expected is None:
                expected = BASE_ORIGIN[case["attributes"][key]["state"]]
            row = {
                "case": case_id,
                "key": key,
                "expected_origin": expected,
                "claims": [],
            }
            result["opportunities"].append(row)
            slot = case["stage2"]
            if slot is None:
                row["outcome"] = "STAGE2_NOT_RUN"
                unexecuted[expected] += 1
                continue
            recognized = historical_case["recognition"] != "MISSING"
            for mark in historical_case["assertions"]:
                if mark["registry_key"] != key or mark["owner"] != "YES":
                    continue
                index = mark["original_index"]
                actual = verified[slot]["attributes"][index]
                returned = actual.get("origin")
                correct = mark["engineering"] == "MATCH"
                row["claims"].append(
                    {
                        "ref": mark["ref"],
                        "returned_origin": returned,
                        "engineering_correct": correct,
                        "origin_verdict": origin_verdict(expected, returned, correct),
                        "inference_rationale_present": bool(actual.get("inference_explanation")),
                        "historical_evidence_support": mark["evidence_support"],
                    }
                )
            origin_evaluable = recognized and expected != "CALCULATED"
            row["outcome"] = "REVIEWED" if recognized else "OWNER_MISSING"
            metrics = {
                "opportunities": 1,
                "engineering_correct": int(any(c["engineering_correct"] for c in row["claims"])),
                "engineering_and_origin_match": int(
                    any(c["origin_verdict"] == "ORIGIN_MATCH" for c in row["claims"])
                ),
                "origin_evaluable_given_recognition": int(origin_evaluable),
            }
            end_to_end[expected].update(metrics)
            if recognized:
                conditional[expected].update(metrics)
    result.update(
        historical_end_to_end=end_to_end,
        conditional_recognition=conditional,
        unexecuted_opportunities=dict(unexecuted),
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(score(args.private), indent=2) + "\n")
