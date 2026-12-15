"""Replay the E3-R engineering decisions over the verified E3 inputs."""

import argparse
import json
from copy import deepcopy
from pathlib import Path

from engineering_evaluation import (
    HERE,
    digest,
    engineering_verdict,
    evaluate,
    read,
    verify_archives,
)

# These ordinals index the original provider responses. Z is the offline Eaton recovery.
CORRECT = "correct"
INCORRECT = "incorrect"
UNRESOLVED = "unresolved"

DECISIONS = {
    "D01": [
        (
            "B",
            (5, 7),
            {"condition": CORRECT},
            None,
            "One source block establishes the temperature rise and ANN/AFN applicability.",
        ),
    ],
    "D02": [
        (
            "B",
            (3, 4),
            {"value": CORRECT},
            "no",
            "The current registry supports both the front and box catalogue identifiers "
            "as panel identifiers.",
        ),
    ],
    "D03": [
        (
            "B",
            (18,),
            {"value": CORRECT, "origin": UNRESOLVED},
            "no",
            "Manual review supports the WL 4000 A frame from the catalogue designation. "
            "The cited current and plug alone do not establish direct extraction of "
            "frame size.",
        ),
        (
            "B",
            (20,),
            {"origin": CORRECT},
            None,
            "ETU745 permits semantic extraction of electronic trip technology.",
        ),
        (
            "A",
            (22, 27, 32),
            {"derivation": UNRESOLVED},
            None,
            "Model-specific thermal-magnetic interpretation is defensible. Exact "
            "supplied configuration remains unconfirmed in the retained source.",
        ),
    ],
    "D04": [
        (
            "B",
            tuple(range(8, 22)),
            {"condition": CORRECT},
            None,
            "Separate same-owner 2600 kVA and 600 V attributes establish the only base. "
            "Saturation state remains distinct.",
        ),
    ],
    "D06": [
        (
            "B",
            (6,),
            {"origin": CORRECT},
            None,
            "Reading the trailing 1.15 as service factor is reasonable semantic "
            "interpretation of this motor specification.",
        ),
    ],
    "D07": [
        (
            "B",
            (16, 22),
            {"origin": CORRECT},
            None,
            "TMF in XT1-TMF-70 supports semantic extraction of thermal-magnetic fixed "
            "trip technology.",
        ),
        (
            "A",
            (26, 32, 38, 44),
            {"derivation": UNRESOLVED},
            None,
            "T3N225TW provides a defensible model-specific basis. Exact configuration "
            "applicability remains unconfirmed in the retained records.",
        ),
        (
            "B",
            (27, 32, 37, 43),
            {"derivation": UNRESOLVED},
            None,
            "T3N225TW provides a defensible model-specific basis. Exact configuration "
            "applicability remains unconfirmed in the retained records.",
        ),
    ],
    "E01": [
        (
            arm,
            (4, 5),
            {"condition": CORRECT},
            None,
            "The utility boundary excludes customer motors. The typical full-system "
            "configuration is the single source scenario and does not imply a "
            "guaranteed maximum.",
        )
        for arm in ("A", "B")
    ],
    "E02": [
        (
            arm,
            ordinals,
            {"origin": CORRECT},
            None,
            "Panel designation, construction and function justify inferred PANELBOARD "
            "classification.",
        )
        for arm, ordinals in (("B", (1,)), ("Z", (3,)))
    ]
    + [
        (
            "B",
            (18, 26, 34),
            {"value": CORRECT},
            "no",
            "The printed breaker identifiers can serve both model and catalogue roles "
            "under the current registry semantics.",
        ),
    ],
    "E05": [
        (
            "B",
            (1,),
            {"condition": CORRECT},
            None,
            "This single 1500 kVA ANN rating is unambiguous with cooling captured separately.",
        ),
        (
            "B",
            (3, 4),
            {"condition": INCORRECT},
            "no",
            "Page-local dual-primary notation supports both magnitudes. The scalars are "
            "unqualified and SPECIFIED. Separate alternatives would need their "
            "applicability preserved. Page 3 corroborates the interpretation for review "
            "only.",
        ),
    ],
    "E06": [
        (
            arm,
            ordinals,
            {"condition": CORRECT},
            None,
            "The sole apparent-power rating has separately represented cooling and "
            "temperature rise.",
        )
        for arm, ordinals in (("A", (4,)), ("B", (3,)))
    ]
    + [
        (
            arm,
            ordinals,
            {"condition": INCORRECT},
            None,
            "The sole 1500 kVA base is implicit. The 170 °C reference temperature "
            "and PROVISIONAL disposition are still missing.",
        )
        for arm, ordinals in (("A", (5,)), ("B", (9,)))
    ]
    + [
        (
            "B",
            (4, 5),
            {"condition": CORRECT},
            None,
            "Each voltage configuration is identified. A separate nominal-tap qualifier "
            "is redundant for nominal winding voltage.",
        ),
    ],
    "E07": [
        (
            arm,
            (1,),
            {"value": UNRESOLVED},
            UNRESOLVED,
            "15 hp regenerative is plausible, but the supplied page does not "
            "independently establish the meaning of the R suffix.",
        )
        for arm in ("A", "B")
    ]
    + [
        (
            arm,
            (2,),
            {"value": UNRESOLVED},
            UNRESOLVED,
            "Drive current could be output or input. The running-demand summation "
            "supports retaining the ambiguity.",
        )
        for arm in ("A", "B")
    ]
    + [
        (
            "A",
            (5,),
            {"value": UNRESOLVED},
            UNRESOLVED,
            "The 60 A breaker could be a nominal trip rating, but the source does not "
            "settle its role. REVIEW_COMMENT remains incorrect.",
        ),
        (
            "B",
            (4,),
            {"value": UNRESOLVED},
            UNRESOLVED,
            "The 60 A breaker could be a nominal trip rating, but the source does not "
            "settle its role.",
        ),
        (
            "B",
            (3,),
            {"origin": INCORRECT, "derivation": UNRESOLVED},
            UNRESOLVED,
            "VVVF and regeneration establish a defensible contextual inference, while "
            "individual drive applicability remains uncertain. EXTRACTED is still "
            "incorrect.",
        ),
    ],
}

# Reference-dependent differences are isolated from the common engineering review.
# Each position is a one-based frozen opportunity index for the named case.
REFERENCE_CORRECTIONS = {
    "D01": {
        2: "Separate same-owner temperature rise suffices for ANN.",
        3: "Separate rise suffices for AFN; preserve provisional disposition.",
    },
    "D03": {
        6: "Accept semantic EXTRACTED origin for ETU745 alongside the supported baseline inference."
    },
    "D04": dict.fromkeys(
        range(6, 10), "Use separately established reference base and retain saturation condition."
    ),
    "E01": dict.fromkeys(
        (4, 5),
        "Utility boundary and single typical full-system scenario suffice without "
        "repeated conditions.",
    ),
    "E02": {3: "Accept INFERRED for panelboard classification from construction and designation."},
    "E05": {2: "The sole rating and separate cooling class establish ANN applicability."},
    "E06": {
        3: "Separate cooling and temperature rise establish the sole rating.",
        4: "Nominal tap is inherent in the voltage key; retain the 12470 V configuration.",
        5: "Nominal tap is inherent in the voltage key; retain the 24940 V configuration.",
        9: "The sole power base can be implicit; retain temperature and provisional disposition.",
    },
}


def revise(original, key):
    reviewed = deepcopy(original)
    changes = []
    labels = {**key, "Z": "Z"}
    for case, rules in DECISIONS.items():
        for arm, ordinals, dimensions, unsupported, reason in rules:
            claims = {c["ordinal"]: c for c in reviewed[case]["arms"][labels[arm]]["claims"]}
            for ordinal in ordinals:
                claim = claims[ordinal]
                previous = snapshot(claim)
                claim["dimensions"].update(dimensions)
                if unsupported is not None:
                    claim["unsupported"] = unsupported
                claim["reason"] = reason
                claim["adjudication_uncertainty"] = [
                    name for name, status in claim["dimensions"].items() if status == UNRESOLVED
                ]
                if snapshot(claim) != previous:
                    changes.append(
                        {
                            "case": case,
                            "arm": arm,
                            "ordinal": ordinal,
                            "before": previous,
                            "after": snapshot(claim),
                        }
                    )

    for observation in reviewed["D06"]["recognition"]:
        if observation["ref"] in {"equipment-3", "equipment-4"}:
            previous = observation["scope"]
            observation["scope"] = CORRECT
            observation["reason"] = (
                "Two supplied controllers include a transfer-switch option. These are defensible "
                "integrated occurrences, with no independent equipment anchor or "
                "validated parent link."
            )
            changes.append(
                {
                    "case": "D06",
                    "scope": observation["ref"],
                    "before": previous,
                    "after": CORRECT,
                    "reason": observation["reason"],
                }
            )

    frozen = deepcopy(reviewed)
    opportunity_changes = []
    for case, page in reviewed.items():
        for label, arm in page["arms"].items():
            claims = {c["ordinal"]: c for c in arm["claims"]}
            for row, frozen_row in zip(
                arm["opportunities"], frozen[case]["arms"][label]["opportunities"], strict=True
            ):
                correction = REFERENCE_CORRECTIONS.get(case, {}).get(row["index"])
                if not correction or not row["claims"]:
                    continue
                before = deepcopy(row)
                for ordinal in row["claims"]:
                    row["claim_verdicts"][str(ordinal)] = engineering_verdict(claims[ordinal])
                verdicts = row["claim_verdicts"].values()
                row["recall"] = (
                    CORRECT
                    if CORRECT in verdicts
                    else UNRESOLVED
                    if UNRESOLVED in verdicts
                    else INCORRECT
                )
                row["failure"] = (
                    None
                    if row["recall"] == CORRECT
                    else (
                        "engineering_uncertainty"
                        if row["recall"] == UNRESOLVED
                        else "engineering_interpretation"
                    )
                )
                if row != before:
                    opportunity_changes.append(
                        {
                            "case": case,
                            "arm": next(a for a, b in labels.items() if b == label),
                            "id": row["id"],
                            "reason": correction,
                            "before": {
                                k: frozen_row[k]
                                for k in ("covered", "recall", "claim_verdicts", "failure")
                            },
                            "after": {
                                k: row[k]
                                for k in ("covered", "recall", "claim_verdicts", "failure")
                            },
                        }
                    )
    return frozen, reviewed, changes, opportunity_changes


def snapshot(claim):
    return {
        "dimensions": claim["dimensions"].copy(),
        "unsupported": claim["unsupported"],
        "reason": claim["reason"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("adjudications", type=Path)
    parser.add_argument("unblinding_key", type=Path)
    parser.add_argument("--archive", action="append", type=Path, required=True)
    parser.add_argument("--private-output", type=Path, required=True)
    args = parser.parse_args()
    original = read(args.adjudications)
    original_export = read(HERE / "e3-results.json")
    for path, field in ((args.adjudications, "adjudications"), (args.packet, "blinded_packet")):
        if digest(path) != original_export["input_sha256"][field]:
            raise ValueError(f"E3 input identity changed: {field}")
    packet, key = read(args.packet), read(args.unblinding_key)
    e2, thresholds = (
        read(HERE / "live-continuation-results.json"),
        read(HERE / "review-protocol.json")["holdout_thresholds"],
    )
    mechanical = verify_archives(e2, args.archive, packet, key)
    frozen, revised, changes, opp_changes = revise(original, key)
    output = {
        "version": "e3-r-v1",
        "historical_e3_sha256": digest(HERE / "e3-results.json"),
        "claim_and_recognition_changes": changes,
        "opportunity_changes": opp_changes,
    }
    for name, judgments in (("frozen_reference", frozen), ("reviewed_reference", revised)):
        result = evaluate(packet, judgments, key, e2, thresholds)
        result["mechanical_integrity"] = mechanical
        result["refined_holdout_gates"]["mechanical_integrity"] = "pass"
        output[name] = result
    private = args.private_output
    with open(private, "x", opener=restricted_open, encoding="utf-8") as file:
        json.dump(revised, file, indent=2, sort_keys=True, ensure_ascii=False)
        file.write("\n")
    output["private_readjudication_sha256"] = digest(private)
    print(json.dumps(output, indent=2, sort_keys=True))


def restricted_open(path, flags):
    import os

    return os.open(path, flags | os.O_EXCL, 0o600)


if __name__ == "__main__":
    main()
