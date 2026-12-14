"""Export shareable operational results without source text or provider payloads."""

import argparse
import json
from collections import Counter
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from sqlite3 import connect

from matrix import digest, pages, read, verify_annotations
from summarize_screen import cost, latency, verify_publication


def summarize(root, annotations=(), continuations=(), ledger=None):
    gold = {}
    if annotations:
        verify_annotations(annotations)
        gold = read(annotations[0])["pages"] | read(annotations[1])["pages"]
    ledger = ledger or root / "dispatch.sqlite"
    with closing(connect(f"{ledger.resolve().as_uri()}?mode=ro", uri=True)) as db:
        rows = dict(db.execute("SELECT slot, state FROM dispatch ORDER BY rowid"))
        reservation = db.execute("SELECT coalesce(sum(reservation), 0) FROM dispatch").fetchone()[0]
    result = {
        "matrix_sha256": digest((root / "matrix.json").read_bytes()),
        "consumed": len(rows),
        "reservation_microusd": reservation,
        "cohorts": {},
        "pages": {},
    }

    def record(directory, arm, slot):
        path = directory / arm / "audit" / f"{slot}.settlement.json"
        return json.loads(path.read_bytes()) if path.is_file() else None

    def find_record(arm, slot):
        for directory in (root, *continuations):
            current = record(directory, arm, slot)
            if current is not None:
                return directory, current
        return None, None

    for page in pages():
        case = page["id"]
        _, recognition = find_record("A", case + "R")
        out = {
            "arm_order": page["arm_order"],
            "owner_anchors": page["owner_anchors"],
            "opportunities": page["attribute_opportunities"],
            "stages": {},
        }
        for arm, stage in (("A", "R"), ("A", "A"), ("B", "B")):
            slot = case + stage
            directory, current = find_record(arm, slot)
            if current is None:
                out["stages"][stage] = {
                    "state": rows.get(slot, "unused"),
                    "blocked_by_recognition": recognition is not None
                    and recognition["result"] is None,
                }
                continue
            archive = directory / arm / "audit"
            assert rows[slot] == "settled"
            assert digest((archive / f"{slot}.output").read_bytes()) == current["audit_sha256"]
            pin = json.loads((archive / f"{slot}.request-pin.json").read_bytes())
            performance = current["performance"] or {}
            attrs = current["result"] or {}
            claims = attrs.get("assertions", [])
            if stage != "R" and case in gold:
                keys = {claim["attribute_key"] for claim in claims}
                opportunities = gold[case]["opportunities"]
                hit = sum(
                    item.get("attribute_key", item.get("attribute")) in keys
                    for item in opportunities
                )
                ceiling = [hit, len(opportunities)]
            else:
                ceiling = None
            out["stages"][stage] = {
                "state": "settled",
                "status": current["status"],
                "error": current["error"],
                "audit_sha256": current["audit_sha256"],
                "request_sha256": pin["body_sha256"],
                "prerequisite_sha256": pin["prerequisite_sha256"],
                "performance": {
                    key: value for key, value in performance.items() if key.endswith("_ms")
                },
                "request_bytes": performance.get("request", {}).get("body_bytes"),
                "usage": current["usage"],
                "cost_usd_estimate": (
                    str(estimate) if (estimate := cost(current["usage"])) is not None else None
                ),
                "cost_usd_upper_estimate": (
                    str(estimate)
                    if (estimate := cost(current["usage"], upper=True)) is not None
                    else None
                ),
                "recognized": len(attrs.get("equipment", [])) if stage == "R" else None,
                "counts": {key: current[key] for key in ("received", "accepted", "quarantined")},
                "registry_key_ceiling": ceiling,
                "origins": dict(Counter(claim["origin"] for claim in claims)),
                "owner_modes": dict(Counter(claim["owner_mode"] for claim in claims)),
                "normalization": dict(Counter(claim["normalization"] for claim in claims)),
                "source_support": dict(Counter(claim["source_support"] for claim in claims)),
                "localization": dict(
                    Counter(fragment["localization"] for fragment in current["extraction_evidence"])
                ),
                "verified_owner_links": (
                    verify_publication(record(directory, arm, case + "R"), current)
                    if stage != "R"
                    else None
                ),
            }
        result["pages"][case] = out
    for cohort, prefix in (("historical", ("D", "H")), ("holdout", ("E",))):
        results = [page for case, page in result["pages"].items() if case.startswith(prefix)]
        stages = {}
        for stage in ("R", "A", "B"):
            settled = [
                page["stages"][stage]
                for page in results
                if page["stages"][stage]["state"] == "settled"
            ]
            stages[stage] = {
                "settled": len(settled),
                "provider_latency": latency(
                    [item["performance"].get("provider_call_ms") for item in settled]
                ),
                "tokens": {
                    key: sum(item["usage"][key] or 0 for item in settled)
                    for key in (
                        "input_tokens",
                        "output_tokens",
                        "reasoning_tokens",
                        "cache_read_tokens",
                        "cache_write_tokens",
                    )
                },
                "cost_usd_estimate": str(
                    sum(
                        Decimal(item["cost_usd_estimate"])
                        for item in settled
                        if item["cost_usd_estimate"] is not None
                    )
                ),
                "missing_cost_telemetry": sum(
                    item["cost_usd_estimate"] is None for item in settled
                ),
            }
        result["cohorts"][cohort] = {
            "pages": len(results),
            "opportunities": sum(page["opportunities"] for page in results),
            "stages": stages,
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("campaign", type=Path)
    parser.add_argument("--annotations", nargs=2, type=Path)
    parser.add_argument("--continuation", type=Path, action="append", default=[])
    parser.add_argument("--ledger", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            summarize(args.campaign, args.annotations, args.continuation, args.ledger),
            indent=2,
            sort_keys=True,
        )
    )
