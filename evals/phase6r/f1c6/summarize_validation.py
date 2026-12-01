"""Export sanitized F1-C6 outcomes from the frozen campaign ledger."""

import argparse
import json
import sqlite3
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from summarize_screen import export_campaign, read

COHORTS = (
    ("development_repeats", ("D01", "D02", "D03", "D04", "D06", "D07")),
    ("previous_holdout_repeats", ("H02", "H03")),
    ("repeated_negative_control", ("H04",)),
    ("fresh_positive_holdout", ("F01", "F02", "F03", "F04")),
    ("fresh_outline_control", ("F05",)),
)
BASELINE = Path(__file__).resolve().parent.parent / "f1c5/initial-live-screen-results.json"


def engineering_totals(pages):
    rows = [page["engineering_review"] for page in pages]
    if any(row is None for row in rows):
        return None

    def total(key):
        return sum(row[key] for row in rows)

    def tally(key):
        return sum(len(row[key]) for row in rows)

    return {
        "owner_anchors": [
            tally("confirmed_owner_ordinals"),
            sum(p["owner_anchors"] for p in pages),
        ],
        "completeness": [total("complete_opportunities"), total("recognized_owner_opportunities")],
        "end_to_end_recall": [
            total("correct_opportunities"),
            sum(p["opportunities"] for p in pages),
        ],
        "engineering_correctness_lower": [
            total("engineering_correct_claims_lower"),
            total("claims_reviewed"),
        ],
        "engineering_correctness_upper": [
            total("engineering_correct_claims_upper"),
            total("claims_reviewed"),
        ],
        "unsupported": [tally("unsupported_claim_ordinals"), total("claims_reviewed")],
        "assigned_ownership": [
            total("assigned_links") - total("wrong_assigned_links"),
            total("assigned_links"),
        ],
        "sufficient_extracted_evidence": [
            total("sufficient_extracted_evidence"),
            total("extracted_claims"),
        ],
        "occurrence_localization": [
            total("occurrence_localization_correct"),
            total("occurrence_localization_eligible"),
        ],
    }


def summarize(archive, review):
    matrix = archive / "validation-matrix.json"
    raw = matrix.read_bytes()
    if raw != Path(__file__).with_name(matrix.name).read_bytes():
        raise ValueError("Frozen evaluation matrix changed")
    spec = json.loads(raw)
    frozen = archive / "annotations.json"
    if sha256(frozen.read_bytes()).hexdigest() != spec["manifest_sha256"]["annotations.json"]:
        raise ValueError("Frozen annotations changed")
    sources = {row["id"]: row for row in spec["slots"] if row["stage"] == "EQUIPMENT_RECOGNITION"}
    result = export_campaign(
        archive, matrix, read(frozen), sources, review, COHORTS, version="f1c6-live-validation-v1"
    )
    with sqlite3.connect(
        f"{(archive / 'dispatch.sqlite').resolve().as_uri()}?mode=ro", uri=True
    ) as ledger:
        requests = {
            slot: (receipt, wire, state)
            for slot, receipt, wire, state in ledger.execute(
                "SELECT slot, request_hash, wire_hash, state FROM dispatch"
            )
        }
    for pin in spec["slots"]:
        if pin["slot"] not in requests:
            continue
        receipt, wire, _ = requests[pin["slot"]]
        actual = read(archive / f"{pin['slot']}.request-pin.json")
        if (
            not actual
            or receipt != wire
            or actual["body_sha256"] != wire
            or (pin["prerequisite"] is None and wire != pin["recognition_body_sha256"])
        ):
            raise ValueError("Live request differs from its dispatch ledger or frozen pin")

    stage_records = [
        s for page in result["pages"].values() for s in page["stages"].values() if "usage" in s
    ]
    result["known_usage"] = {
        key: sum(stage["usage"][key] or 0 for stage in stage_records)
        for key in (
            "input_tokens",
            "output_tokens",
            "reasoning_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
        )
    }
    for key in ("cost_estimate_usd", "cost_upper_estimate_usd"):
        result[f"summed_{key}"] = str(
            sum((Decimal(s[key]) for s in stage_records if s[key] is not None), Decimal(0))
        )
    support = Counter()
    for stage in stage_records:
        support.update(stage["source_support"])
    result["source_support"] = dict(support)
    for label, cases in COHORTS:
        result["cohorts"][label]["engineering"] = engineering_totals(
            [result["pages"][case] for case in cases]
        )
    prior = read(BASELINE)["pages"]
    result["historical_comparison"] = {}
    for label, cases in COHORTS[:3]:
        old = [prior[case]["engineering_review"] for case in cases]
        for case in cases:
            if prior[case]["image_sha256"] != result["pages"][case]["image_sha256"]:
                raise ValueError("Historical comparison image differs")
        result["historical_comparison"][label] = {
            "complete": sum(row["complete_opportunities"] for row in old),
            "correct": sum(row["correct_opportunities"] for row in old),
            "opportunities": sum(row["opportunity_count"] for row in old),
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.archive, read(args.review) if args.review else {}), indent=2))
