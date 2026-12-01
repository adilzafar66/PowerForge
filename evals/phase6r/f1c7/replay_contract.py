"""Replay the retained F1-C6 outputs and audit observed contract losses."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from powerforge_engineering_model.registry import get_attribute_definition
from powerforge_extraction.attribute_admission import admit_page_attributes
from powerforge_extraction.recognition import ImageRecognitionResult
from powerforge_extraction.stage_contracts import contract_hash


def read(path):
    return json.loads(path.read_bytes())


def replay(archive):
    hashes = {}
    cases = {}
    errors = Counter()
    for path in sorted(archive.glob("*.settlement.json")):
        slot = path.name.split(".")[0]
        record = read(path)
        raw = (archive / f"{slot}.output").read_bytes()
        hashed = sha256(raw).hexdigest()
        if hashed != record["audit_sha256"]:
            raise ValueError(f"{slot}: retained output differs from its audit")
        hashes[slot] = hashed
        if not slot.endswith("A"):
            continue
        parent = read(archive / f"{slot[:-1]}R.settlement.json")
        upstream = ImageRecognitionResult.model_validate_json(json.dumps(parent["result"]))
        bound = record["result"]
        if contract_hash(upstream) != bound["upstream_hash"]:
            raise ValueError(f"{slot}: prerequisite changed")
        admitted = admit_page_attributes(
            raw,
            upstream=upstream,
            page_context_hash=bound["page_context_hash"],
            upstream_hash=bound["upstream_hash"],
        )
        if admitted.fatal or admitted.received != record["received"]:
            raise ValueError(f"{slot}: admission changed")
        observed = [assertion.ordinal for assertion in admitted.result.assertions]
        if observed != [assertion["ordinal"] for assertion in bound["assertions"]]:
            raise ValueError(f"{slot}: admitted assertions changed")
        observed_issues = {
            r.index: sorted({issue.error_type for issue in r.issues}) for r in admitted.rejected
        }
        original = json.loads(raw)["assertions"]
        rejections = []
        for rejected in record["rejections"]:
            index = rejected["index"]
            issues = sorted({issue["error_type"] for issue in rejected["issues"]})
            if observed_issues.pop(index) != issues:
                raise ValueError(f"{slot}: quarantine diagnostics changed")
            errors.update(issues)
            rejections.append(
                {
                    "ordinal": index + 1,
                    "attribute_key": original[index]["attribute_key"],
                    "origin": original[index]["origin"],
                    "issues": issues,
                }
            )
        if observed_issues:
            raise ValueError(f"{slot}: unexpected quarantines")
        cases[slot[:-1]] = {
            "received": admitted.received,
            "admitted": len(observed),
            "origins": dict(Counter(claim["origin"] for claim in original)),
            "rejections": rejections,
        }
    if len(hashes) != 27 or len(cases) != 13:
        raise ValueError("Incomplete F1-C6 live archive")

    # Counterfactual on a copy of an original claim. This tests representability
    # under the current contract without republishing or treating an absent unit
    # as an implicit percent.
    abb = read(archive / "F01A.settlement.json")["result"]
    motor = ImageRecognitionResult.model_validate_json(
        json.dumps(read(archive / "F01R.settlement.json")["result"])
    )
    claim = read(archive / "F01A.output")["assertions"][11]
    definition = get_attribute_definition("INDUCTION_MOTOR", claim["attribute_key"])
    high_ratios = [
        row["ordinal"]
        for row in abb["assertions"]
        if row["canonical_value"]
        and row["attribute_key"] in {"power_factor", "locked_rotor_power_factor"}
        and Decimal(row["canonical_value"]["value"]) > 1
    ]
    trial = admit_page_attributes(
        json.dumps(
            {"assertions": [claim | {"proposal": claim["proposal"] | {"unit": "%"}}]}
        ).encode(),
        upstream=motor,
        page_context_hash=abb["page_context_hash"],
        upstream_hash=abb["upstream_hash"],
    )
    return {
        "version": "f1c7-provider-admission-replay-v1",
        "audited_slots": len(hashes),
        "stored_assertions_reproduced": sum(row["admitted"] for row in cases.values()),
        "cases": cases,
        "rejection_diagnostics": dict(errors),
        "motor_power_factor": {
            "definition_has_canonical_unit": definition.canonical_unit is not None,
            "normalized_outside_ratio_range_ordinals": high_ratios,
            "explicit_percent_trial_admitted": bool(trial.result and trial.result.assertions),
            "explicit_percent_trial_diagnostic": trial.rejected[0].issues[0].error_type,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(args.archive), indent=2))
