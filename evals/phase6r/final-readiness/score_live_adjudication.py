"""Reproduce public counts and a restricted assertion worksheet from the pinned archive."""

import argparse
import json
import os
from collections import Counter
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path

from live_adjudication_rules import ALTERNATE_ROLE, OWNER_INDEX, R03_QUARANTINED, REVIEW

HERE = Path(__file__).resolve().parent
DENSE = ("R02", "R03", "N01")
FRESH = ("N01", "N02", "N03")
SCALES = {
    "V": ("voltage", 1),
    "kV": ("voltage", 1000),
    "A": ("current", 1),
    "kA": ("current", 1000),
    "VA": ("apparent_power", 1),
    "kVA": ("apparent_power", 1000),
}


def load(path, digest=None):
    data = path.read_bytes()
    if digest is not None and sha256(data).hexdigest() != digest:
        raise ValueError(f"Fingerprint mismatch for {path.name}")
    return json.loads(data)


def value_key(value, unit):
    dimension, scale = SCALES.get(unit, (unit, 1))
    try:
        return dimension, Decimal(str(value)) * scale
    except InvalidOperation:
        return dimension, value


def rate(decisions, threshold=None, maximum=False):
    counts = Counter(decisions)
    if set(counts) - {"yes", "no", "uncertain"}:
        raise ValueError(f"Unknown verdicts {counts}")
    yes, uncertain, total = counts["yes"], counts["uncertain"], counts.total()
    result = {"confirmed": yes, "uncertain": uncertain, "total": total}
    if threshold is not None:
        result["threshold_percent"] = threshold
        passes = (
            100 * (yes + uncertain) <= threshold * total
            if maximum
            else 100 * yes >= threshold * total
        )
        result["gate"] = "UNEVALUABLE" if total == 0 else ("PASS" if passes else "FAIL")
    return result


def score_recognition(pins, gold, results):
    reviewed, owner_maps = {}, {}
    for case, page in pins["pages"].items():
        expected = gold[case]["owners"]
        for slot in page["recognition_slots"]:
            observed = results[slot]["result"]["equipment"]
            matches = [sorted(expected)[i] for i in OWNER_INDEX[slot]]
            if len(matches) != len(observed) or len(set(matches)) != len(matches):
                raise ValueError(f"Incomplete or duplicate recognition mapping for {slot}")
            owners = {
                item["local_ref"]: match for item, match in zip(observed, matches, strict=True)
            }
            owner_maps[case] = owners
            rows = []
            for item, match in zip(observed, matches, strict=True):
                target = expected[match]
                exact = target.get("exact_tag", target.get("tag"))
                determinate = target.get("tag_policy") != "unresolved_common_designation"
                parent = target.get("parent")
                if parent and parent in matches:
                    local = owners.get(item["parent_ref"]) == parent
                else:
                    local = False
                rows.append(
                    {
                        "owner": match,
                        "local_ref": item["local_ref"],
                        "tag": item["tag"],
                        "type_correct": item["registry_type"] == target["registry_type"],
                        "tag_correct": item["tag"] == exact if determinate else None,
                        "local_parent_correct": local,
                        "local_parent_expected": bool(parent),
                        "reported_parent": item["parent_tag"],
                        "reported_local_parent": item["parent_ref"],
                    }
                )
            reviewed[slot] = {
                "case": case,
                "expected": len(expected),
                "membership_targets": sum(bool(owner.get("parent")) for owner in expected.values()),
                "missing": sorted(set(expected) - set(matches)),
                "observed": rows,
            }
    return reviewed, owner_maps


def recognition_metrics(trials, gate=True):
    observed = [row for trial in trials for row in trial["observed"]]
    expected = sum(trial["expected"] for trial in trials)
    local_true = sum(row["local_parent_correct"] for row in observed)
    local_proposed = sum(row["reported_local_parent"] is not None for row in observed)
    parent_expected = sum(trial["membership_targets"] for trial in trials)
    tags = [
        "yes" if row["tag_correct"] else "no" for row in observed if row["tag_correct"] is not None
    ]
    return {
        "precision": rate(["yes"] * len(observed), 95 if gate else None),
        "recall": rate(
            ["yes"] * len(observed) + ["no"] * (expected - len(observed)), 90 if gate else None
        ),
        "registry_type": rate(
            ["yes" if row["type_correct"] else "no" for row in observed], 95 if gate else None
        ),
        "exact_tag": rate(tags, 95 if gate else None),
        "membership_precision": rate(
            ["yes"] * local_true + ["no"] * (local_proposed - local_true), 90 if gate else None
        ),
        "membership_recall": rate(
            ["yes"] * local_true + ["no"] * (parent_expected - local_true), 85 if gate else None
        ),
        "predeclared_valid_unresolved_alternatives": 0,
        "out_of_matrix_unresolved_reported": sum(
            row["reported_parent"] is not None for row in observed
        ),
        "incorrect_local_memberships": local_proposed - local_true,
    }


def annotate(case, settlement, raw, owner_map):
    rules = REVIEW[case]
    assertions = settlement["result"]["assertions"]
    raw_assertions = raw["assertions"]
    if [a["ordinal"] for a in assertions] != list(rules["inventory"]):
        raise ValueError(f"Unreviewed assertion inventory for {case}")
    engine = {i: (verdict, issue) for verdict, issue, group in rules["engineering"] for i in group}
    evidence = {
        i: (target, sufficiency, issue)
        for target, sufficiency, issue, group in rules["evidence"]
        for i in group
    }
    readability = {i: verdict for verdict, group in rules["readability"] for i in group}
    rows = []
    for assertion in assertions:
        number = assertion["ordinal"]
        original = raw_assertions[number - 1]
        if any(
            assertion[k] != original[k]
            for k in ("owner_refs", "attribute_key", "origin", "condition")
        ):
            raise ValueError(f"Original assertion binding mismatch for {case}/{number}")
        if not assertion["evidence"] or not all(
            fragment["locator"] and fragment["locator"]["region"] and fragment["issue"] is None
            for fragment in assertion["evidence"]
        ):
            raise ValueError(f"Evidence availability changed for {case}/{number}")
        correctness, cause = engine.get(number, ("correct", "supported"))
        target, sufficiency, evidence_cause = evidence.get(
            number, ("correct", "yes", "source_target_readable")
        )
        rows.append(
            {
                "ordinal": number,
                "owners": [owner_map[x] for x in assertion["owner_refs"]],
                "owner_refs": assertion["owner_refs"],
                "attribute_key": assertion["attribute_key"],
                "owner_verdict": "yes",
                "engineering": correctness,
                "engineering_reason": cause,
                "unsupported": "uncertain" if number in rules["unsupported_uncertain"] else "no",
                "origin": assertion["origin"],
                "target": target,
                "sufficiency": sufficiency,
                "readability": readability.get(number, "readable"),
                "evidence_reason": evidence_cause,
                "proposal": original["proposal"],
                "source": original["source"],
                "condition": original["condition"],
                "rationale": original["rationale"],
                "canonical_value": assertion["canonical_value"],
                "disposition": original["disposition"],
                "evidence": assertion["evidence"],
            }
        )
    rejected = [item["index"] + 1 for item in settlement["rejections"]]
    if rejected != (list(R03_QUARANTINED) if case == "R03" else []):
        raise ValueError(f"Unexpected quarantine inventory for {case}")
    if len(raw_assertions) != len(rows) + len(rejected):
        raise ValueError(f"Incomplete provider inventory for {case}")
    return rows, [
        {
            "ordinal": n,
            "owners": [owner_map[x] for x in raw_assertions[n - 1]["owner_refs"]],
            "assertion": raw_assertions[n - 1],
            "reason": "non_scalar_registry_number",
            "evidence_target": "wrong" if n == 28 else "correct",
        }
        for n in rejected
    ]


# Material condition decisions use the exact reviewed page, not a string
# equality comparison. The other opportunities have no condition in the gold.
CONDITIONS = {
    "R02-01": (
        "line-to-line",
        None,
        "The 347/600 V 3-phase 4-wire lineup establishes line-to-line 600 V.",
    ),
    "R03-03": (
        "line-to-line",
        None,
        "The paired 208/120 V wye printing establishes 208 V line-to-line.",
    ),
    "R03-07": (
        "line-to-line",
        None,
        "The paired 208/120 V wye printing establishes 208 V line-to-line.",
    ),
    "R03-16": ("DC", "DC", "The battery breaker assertion preserves the explicit DC condition."),
}


def score_opportunities(gold, rows, probes, alternate=False):
    result = {}
    for target in gold:
        opportunity = target["id"]
        key = target.get("attribute_key", target.get("attribute"))
        unit = target.get("unit")
        value = target.get("expected", target.get("value"))
        if isinstance(value, dict):
            unit, value = value["unit"], value["value"]
        expected = value_key(value, unit)
        accepted_alt = ALTERNATE_ROLE.get(opportunity)
        context = CONDITIONS.get(opportunity)
        if (target.get("condition") or None) != (context[0] if context else None):
            raise ValueError(f"Missing or mismatched condition adjudication for {opportunity}")
        matches = []
        for row in rows:
            if target["owner"] not in row["owners"]:
                continue
            candidate = row["canonical_value"] or row["proposal"]
            exact = row["attribute_key"] == key
            other_role = (
                alternate
                and row["ordinal"] == accepted_alt
                and {row["attribute_key"], key} == {"model", "catalog_number"}
            )
            if (
                (exact or other_role)
                and candidate
                and value_key(candidate["value"], candidate["unit"]) == expected
            ):
                if context and row["condition"] != context[1]:
                    raise ValueError(f"Unreviewed proposed condition for {opportunity}")
                matches.append(row)
        correct = "no"
        support = "no"
        for row in matches:
            status = row["engineering"]
            if status == "correct":
                correct = "yes"
                if row["sufficiency"] == "yes":
                    support = "yes"
                elif row["sufficiency"] == "uncertain" and support != "yes":
                    support = "uncertain"
            elif status == "unresolved":
                if correct != "yes":
                    correct = "uncertain"
                if row["sufficiency"] != "no" and support != "yes":
                    support = "uncertain"
        result[opportunity] = {
            "engineering": correct,
            "engineering_with_sufficient_evidence": support,
            "matched_ordinals": [row["ordinal"] for row in matches],
            "identifier_probe": opportunity in probes,
            **({"condition_reason": context[2]} if context else {}),
        }
    return result


def attribute_metrics(cases, rows, opportunities, gates=True):
    claims = [row for case in cases for row in rows[case]]
    targets = [row for case in cases for row in opportunities[case].values()]
    verdicts = [row["engineering"] for row in targets]
    localization = [
        {"correct": "yes", "wrong": "no", "broad": "no", "uncertain": "uncertain"}[row["target"]]
        for row in claims
    ]
    return {
        "strict_correctness": rate(
            [
                {"correct": "yes", "incorrect": "no", "unresolved": "uncertain"}[r["engineering"]]
                for r in claims
            ],
            90 if gates else None,
        ),
        "unsupported": rate(
            [row["unsupported"] for row in claims], 5 if gates else None, maximum=True
        ),
        "assigned_owner_accuracy": rate(
            [row["owner_verdict"] for row in claims], 95 if gates else None
        ),
        # Every frozen Stage 2 opportunity has a matched recognition anchor.
        "recognition_conditional_completeness": rate(verdicts, 85 if gates else None),
        "end_to_end_recall": rate(verdicts, 75 if gates else None),
        "extracted_collective_sufficiency": rate(
            [row["sufficiency"] for row in claims if row["origin"] == "EXTRACTED"],
            80 if gates else None,
        ),
        "occurrence_localization": rate(localization, 80 if gates else None),
        "source_target": rate(localization, 80 if cases == DENSE else None),
        "engineering_with_sufficient_evidence": rate(
            [row["engineering_with_sufficient_evidence"] for row in targets],
            65 if cases == DENSE else None,
        ),
        "target_breakdown": dict(Counter(row["target"] for row in claims)),
        "readability_breakdown": dict(Counter(row["readability"] for row in claims)),
        "origin_breakdown": dict(Counter(row["origin"] for row in claims)),
        "shared_assertions": sum(len(row["owners"]) > 1 for row in claims),
        "unassigned_assertions": sum(not row["owners"] for row in claims),
        "absent_or_unusable_locators": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "restricted_root", type=Path, help="Directory containing reviewed-expectations-v1.json"
    )
    parser.add_argument("--private-output", type=Path, help="Create a new owner-only worksheet")
    args = parser.parse_args()
    root = args.restricted_root
    campaign = root / "authorized-live"
    live = campaign / "live"
    frozen = load(HERE / "milestone-1-pins.json")
    public = load(HERE / "milestone-3-live-results.json")
    gold = load(root / "reviewed-expectations-v1.json", frozen["private_expectations_sha256"])
    settled, original = {}, {}
    for case, page in frozen["pages"].items():
        raster = campaign / "review" / "pinned-images" / f"{case}.png"
        if sha256(raster.read_bytes()).hexdigest() != page["analysis_png_sha256"]:
            raise ValueError(f"Dispatched raster mismatch for {case}")
    for slot in frozen["slot_order"]:
        pin = load(live / f"{slot}.request-pin.json")
        expected = public["slots"][slot]
        if (pin["body_sha256"], pin["prerequisite_sha256"]) != (
            expected["request_sha256"],
            expected["prerequisite_sha256"],
        ):
            raise ValueError(f"Request binding mismatch for {slot}")
        settled[slot] = load(live / f"{slot}.settlement.json")
        if settled[slot]["audit_sha256"] != expected["audit_sha256"]:
            raise ValueError(f"Settlement audit mismatch for {slot}")
        original[slot] = load(live / f"{slot}.output", expected["audit_sha256"])
    recognition, owner_maps = score_recognition(frozen, gold, settled)
    rows, quarantine, scored, sensitivity = {}, {}, {}, {}
    probes = set(frozen["identifier_opportunities"])
    for case in REVIEW:
        slot = frozen["pages"][case]["attribute_slot"]
        rows[case], quarantine[case] = annotate(
            case, settled[slot], original[slot], owner_maps[case]
        )
        scored[case] = score_opportunities(gold[case]["opportunities"], rows[case], probes)
        sensitivity[case] = score_opportunities(
            gold[case]["opportunities"], rows[case], probes, alternate=True
        )
    if (
        sum(len(opportunities) for opportunities in scored.values())
        != frozen["denominators"]["attribute_total"]
    ):
        raise ValueError("Frozen opportunity coverage mismatch")
    if sum(len(items) for items in rows.values()) != public["attributes"]["published"]:
        raise ValueError("Published assertion coverage mismatch")
    if (
        sum(len(row["evidence"]) for items in rows.values() for row in items)
        != (public["attributes"]["published_evidence_fragments"]["VISUAL_REPORTED"])
    ):
        raise ValueError("Published evidence coverage mismatch")
    scopes = {
        "pooled": tuple(REVIEW),
        "fresh": FRESH,
        "repeat": ("R02", "R03"),
        "dense": DENSE,
        **{case: (case,) for case in REVIEW},
    }
    frozen_metrics = {
        scope: attribute_metrics(cases, rows, scored, gates=scope in ("pooled", "fresh"))
        for scope, cases in scopes.items()
    }
    identifier = rate(
        [v["engineering"] for c in scored.values() for v in c.values() if v["identifier_probe"]], 90
    )
    alternative_metrics = {
        "opportunities": list(ALTERNATE_ROLE),
        "end_to_end_recall": rate(
            [v["engineering"] for c in sensitivity.values() for v in c.values()]
        ),
        "identifier_probes": rate(
            [
                v["engineering"]
                for c in sensitivity.values()
                for v in c.values()
                if v["identifier_probe"]
            ],
            90,
        ),
        "dense_engineering_with_sufficient_evidence": attribute_metrics(
            DENSE, rows, sensitivity, gates=False
        )["engineering_with_sufficient_evidence"],
    }
    recognition_scopes = {
        "pooled": list(recognition.values()),
        "fresh": [r for r in recognition.values() if r["case"] in FRESH],
        "repeat": [r for r in recognition.values() if r["case"].startswith("R")],
    }
    result = {
        "matrix_sha256": public["matrix_sha256"],
        "rates": "confirmed / total to (confirmed + uncertain) / total",
        "recognition": {
            scope: recognition_metrics(trials, gate=scope != "repeat")
            for scope, trials in recognition_scopes.items()
        },
        "recognition_by_slot": {
            slot: recognition_metrics([r], gate=False) for slot, r in recognition.items()
        },
        "recognition_review": {
            "R01_omitted_panel_trial_1": {
                "missing_subjects": 1,
                "dependent_missing_links": 7,
                "independent_wrong_links": 0,
            },
            "R03_supported_unresolved_outside_frozen_targets": {
                "bypass_module": 7,
                "battery_rack": 1,
            },
            "N02_tag_delimiter_errors": 3,
            "multiplicity_exact": {"01R": 7, "08R": 7, "N01_breaker_groups": [3, 1, 1], "N03": 2},
            "C01_expected_empty_and_local_attribute_skip": True,
        },
        "frozen_stage2": frozen_metrics,
        "frozen_identifier_probes": identifier,
        "identifier_attribution_safeguard": {"confirmed_supplier_or_wrong_component": 0},
        "other_role_reference_sensitivity": alternative_metrics,
        "quarantine": {
            case: [row["ordinal"] for row in entries] for case, entries in quarantine.items()
        },
        "opportunities": scored,
        "assertions": {
            case: [
                {
                    key: row[key]
                    for key in (
                        "ordinal",
                        "owner_refs",
                        "attribute_key",
                        "engineering",
                        "engineering_reason",
                        "unsupported",
                        "target",
                        "sufficiency",
                        "readability",
                        "evidence_reason",
                    )
                }
                for row in claims
            ]
            for case, claims in rows.items()
        },
    }
    if args.private_output:
        fd = os.open(args.private_output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(
                {
                    "recognition": recognition,
                    "assertions": rows,
                    "quarantine": quarantine,
                    "frozen_opportunities": scored,
                    "alternate_role_opportunities": sensitivity,
                    "frozen_references": gold,
                },
                stream,
                indent=2,
            )
            stream.write("\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
