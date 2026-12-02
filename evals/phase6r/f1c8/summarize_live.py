"""Export verified, non-sensitive campaign telemetry using the existing screen exporter."""

import argparse
import json
import sqlite3
from collections import Counter
from decimal import Decimal
from pathlib import Path

from live_driver import digest
from summarize_screen import export_campaign, read

ROOT = Path(__file__).parent


def summarize(archive, review):
    path = archive / "validation-matrix.json"
    if path.read_bytes() != (ROOT / path.name).read_bytes():
        raise ValueError("Frozen evaluation matrix changed")
    matrix = read(path)
    for name, expected in matrix["manifest_sha256"].items():
        if digest((archive / name).read_bytes()) != expected:
            raise ValueError("Frozen annotation or protocol changed")
    sources = {s["id"]: s for s in matrix["slots"] if s["prerequisite"] is None}
    cohorts = tuple(
        (cohort, tuple(case for case, s in sources.items() if s["cohort"] == cohort))
        for cohort in ("repeat", "negative", "unseen")
    )
    gold = (
        read(archive / "repeat-annotations.json")
        | read(archive / "holdout-annotations.json")["pages"]
    )
    result = export_campaign(
        archive, path, gold, sources, review, cohorts, version="f1c8-live-validation-v1"
    )
    ledger_path = (archive / "dispatch.sqlite").resolve().as_uri()
    with sqlite3.connect(ledger_path + "?mode=ro", uri=True) as ledger:
        ledger_hash = ledger.execute("SELECT digest FROM campaign").fetchone()[0]
        if ledger_hash != digest(path.read_bytes()):
            raise ValueError("Ledger belongs to a different matrix")
        receipts = dict(
            (slot, (receipt, wire, state))
            for slot, receipt, wire, state in ledger.execute(
                "SELECT slot, request_hash, wire_hash, state FROM dispatch"
            )
        )
    for spec in matrix["slots"]:
        slot = spec["slot"]
        if slot not in receipts:
            continue
        receipt, wire, _ = receipts[slot]
        pin = read(archive / f"{slot}.request-pin.json")
        if (
            not pin
            or wire != pin["body_sha256"]
            or wire != receipt
            or (spec["prerequisite"] is None and wire != spec["recognition_body_sha256"])
        ):
            raise ValueError("Dispatch differs from its verified request pin")

    settled = [
        stage
        for page in result["pages"].values()
        for stage in page["stages"].values()
        if "usage" in stage
    ]
    result["first_stage2_gate"] = read(archive / "first-stage2-gate.json")
    result["ledger_states"] = dict(Counter(state for _, _, state in receipts.values()))
    result["known_usage"] = {
        key: sum(stage["usage"][key] or 0 for stage in settled)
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
            sum((Decimal(s[key]) for s in settled if s[key] is not None), Decimal(0))
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.archive, read(args.review) if args.review else {}), indent=2))
