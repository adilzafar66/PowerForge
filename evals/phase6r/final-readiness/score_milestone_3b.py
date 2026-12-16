"""Apply the Milestone 3B decisions as an overlay on a verified, frozen offline replay."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from score_live_adjudication import DENSE, FRESH, HERE, REVIEW, attribute_metrics, load, rate
from score_live_adjudication import score_opportunities as match_correct

# All of these claims originally reported EXTRACTED.
# Tuple columns are ordinal, strict verdict, value verdict, correct origin, and reason.
DECISIONS = {
    "R02": (
        *(
            (n, "correct", "correct", "EXTRACTED", "manufacturer_product_specific_bom")
            for n in (18, 27, 32, 37)
        ),
        (30, "incorrect", "incorrect", "INFERRED", "cmd6_800_af_600_at"),
        (35, "incorrect", "correct", "INFERRED", "cjd6_400_af_400_at_distinct_roles"),
        (40, "incorrect", "incorrect", "INFERRED", "cnd6_1200_af_1000_at"),
    ),
    "R03": (
        *(
            (n, "incorrect", "correct", "INFERRED", "t3n225tw_exact_fixed_thermal_rating")
            for n in (29, 36, 43, 50)
        ),
    ),
    "N01": (
        *((n, "correct", "correct", "EXTRACTED", "printed_bab_h_series") for n in (15, 24, 33, 42)),
    ),
}


def baseline(root):
    with TemporaryDirectory() as temporary:
        worksheet = Path(temporary) / "verified.json"
        replay = subprocess.check_output(
            [
                sys.executable,
                str(HERE / "score_live_adjudication.py"),
                str(root),
                "--private-output",
                str(worksheet),
            ]
        )
        if replay != (HERE / "milestone-3-adjudication.json").read_bytes():
            raise ValueError("Frozen Milestone 3 replay drifted")
        return load(worksheet), json.loads(replay)


def coverage_for(targets, claims, semantic):
    result = {}
    for target in targets:
        opportunity = target["id"]
        key = target.get("attribute_key", target.get("attribute"))
        prepared = [
            row["ordinal"]
            for row in claims
            if target["owner"] in row["owners"] and row["attribute_key"] == key
        ]
        # The independent review accepted complete alternate identifier roles.
        # For N01-25 this means the printed model, without an ordering suffix claim.
        result[opportunity] = {
            "exact_field_assertions": prepared,
            "semantic_identifier_assertions": semantic[opportunity]["matched_ordinals"],
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("restricted_root", type=Path)
    args = parser.parse_args()
    private, original = baseline(args.restricted_root)
    claims = private["assertions"]
    changes = {}
    for case, decisions in DECISIONS.items():
        by_ordinal = {row["ordinal"]: row for row in claims[case]}
        changes[case] = {}
        for ordinal, strict, value, origin, reason in decisions:
            row = by_ordinal[ordinal]
            if row["origin"] != "EXTRACTED" or row["engineering"] != "unresolved":
                raise ValueError(
                    f"Decision no longer matches the original claim at {case}/{ordinal}"
                )
            changes[case][ordinal] = {
                "original_origin": row["origin"],
                "adjudicated_origin": origin,
                "value": value,
                "strict_correctness": strict,
                "reason": reason,
            }
            row.update(engineering=strict, unsupported="no")

    gold = private["frozen_references"]
    probes = set(load(HERE / "milestone-1-pins.json")["identifier_opportunities"])
    exact, semantic, coverage = {}, {}, {}
    for case in REVIEW:
        targets = gold[case]["opportunities"]
        exact[case] = match_correct(targets, claims[case], probes)
        semantic[case] = match_correct(targets, claims[case], probes, alternate=True)
        coverage[case] = coverage_for(targets, claims[case], semantic[case])
    if exact != original["opportunities"]:
        raise ValueError("Frozen opportunity adjudication changed")

    results = {}
    for label, cases in {
        "pooled": tuple(REVIEW),
        "fresh": FRESH,
        "repeat": ("R02", "R03"),
        "dense": DENSE,
        **{case: (case,) for case in REVIEW},
    }.items():
        stats = attribute_metrics(cases, claims, exact, gates=label in ("pooled", "fresh"))
        for key in (
            "source_target",
            "occurrence_localization",
            "extracted_collective_sufficiency",
            "engineering_with_sufficient_evidence",
            "readability_breakdown",
        ):
            if stats[key] != original["frozen_stage2"][label][key]:
                raise ValueError(f"Frozen evidence adjudication changed for {label}/{key}")
        output = [row for case in cases for row in coverage[case].values()]
        stats["exact_field_extraction_coverage"] = rate(
            ["yes" if row["exact_field_assertions"] else "no" for row in output]
        )
        stats["semantic_extraction_coverage"] = rate(
            [
                "yes"
                if row["exact_field_assertions"] or row["semantic_identifier_assertions"]
                else "no"
                for row in output
            ]
        )
        stats["semantic_engineering_recall"] = rate(
            [row["engineering"] for case in cases for row in semantic[case].values()]
        )
        # The worksheet contains the independently reviewed occurrence(s) for
        # each claim. All assigned occurrences were verified, including both
        # owners on each of the two shared N03 assertions.
        link_verdicts = [
            row["owner_verdict"] for case in cases for row in claims[case] for _ in row["owners"]
        ]
        stats["individual_owner_link_accuracy"] = rate(link_verdicts)
        stats["engineering_value_correct_ignoring_origin"] = rate(
            [
                "yes"
                if (
                    row["engineering"] == "correct"
                    or (case, row["ordinal"]) in (("R03", 7), ("R03", 14))
                    or changes.get(case, {}).get(row["ordinal"], {}).get("value") == "correct"
                )
                else "no"
                for case in cases
                for row in claims[case]
            ]
        )
        results[label] = stats

    print(
        json.dumps(
            {
                "version": "phase6r-milestone-3b-adjudication-v1",
                "archived_matrix_sha256": original["matrix_sha256"],
                "revised_claims": changes,
                "frozen_exact_field_identifier_probes": original["frozen_identifier_probes"],
                "semantic_identifier_probes": original["other_role_reference_sensitivity"][
                    "identifier_probes"
                ],
                "frozen_recognition": original["recognition"],
                "engineering": results,
                "opportunity_coverage": coverage,
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
