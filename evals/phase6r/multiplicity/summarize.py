"""Verify the paired campaign and export digest-bound telemetry only."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from summarize_screen import cost, latency


def summarize(archive):
    matrix_bytes = (archive / "matrix.json").read_bytes()
    matrix = json.loads(matrix_bytes)
    digest = sha256(matrix_bytes).hexdigest()
    (expected_manifest,) = matrix["manifest_sha256"].items()
    name, expected = expected_manifest
    if sha256((archive / name).read_bytes()).hexdigest() != expected:
        raise ValueError("Source manifest differs from the approved matrix")
    ledger = (archive / "dispatch.sqlite").resolve().as_uri()
    with closing(sqlite3.connect(f"{ledger}?mode=ro", uri=True)) as db:
        if db.execute("SELECT digest FROM campaign").fetchone() != (digest,):
            raise ValueError("Ledger belongs to another matrix")
        dispatch = db.execute(
            "SELECT slot, request_hash, wire_hash, reservation, state FROM dispatch ORDER BY rowid"
        ).fetchall()
    slots = matrix["slots"]
    if [entry[0] for entry in dispatch] != [slot["slot"] for slot in slots[: len(dispatch)]]:
        raise ValueError("Dispatch order differs from the approved prefix")
    pages = {}
    settled_rows = []
    for row, spec in zip(dispatch, slots, strict=False):
        slot, receipt, wire, reserve, state = row
        pin = json.loads((archive / f"{slot}.request-pin.json").read_bytes())
        if receipt != wire or wire != pin["body_sha256"] or wire != spec["recognition_body_sha256"]:
            raise ValueError("Request receipt differs from the approved body")
        if spec["stage"] != "EQUIPMENT_RECOGNITION" or pin["prerequisite_sha256"] is not None:
            raise ValueError("Unexpected campaign stage or prerequisite")
        result = {"state": state, "request_sha256": wire, "reservation_microusd": reserve}
        if state == "settled":
            raw = (archive / f"{slot}.output").read_bytes()
            full = json.loads((archive / f"{slot}.settlement.json").read_bytes())
            if sha256(raw).hexdigest() != full["audit_sha256"]:
                raise ValueError("Response audit bytes differ from the committed digest")
            performance = full["performance"]
            equipment = (full["result"] or {}).get("equipment", [])
            evidence = full["extraction_evidence"]
            parent_regions = [fragment for fragment in evidence if fragment["role"] == "PARENT"]
            result.update(
                status=full["status"],
                error=full["error"],
                audit_sha256=full["audit_sha256"],
                admitted=len(equipment),
                admitted_relationships=sum(
                    bool(x["parent_ref"] or x["parent_tag"]) for x in equipment
                ),
                rejected_relationships=performance.get("recognition_rejected_relationships"),
                localization=dict(Counter(f["localization"] for f in evidence)),
                relationship_evidence_regions=len(parent_regions),
                relationships_with_evidence=len({f["candidate_id"] for f in parent_regions}),
                provider_duration_ms=performance.get("provider_call_ms"),
                attempt_duration_ms=performance.get("attempt_total_ms"),
                request_bytes=performance["request"]["body_bytes"],
                usage=full["usage"],
                cost_estimate_usd=str(cost(full["usage"])),
                cost_upper_estimate_usd=str(cost(full["usage"], upper=True)),
            )
            settled_rows.append((spec["case"], spec["arm"], result))
        page = pages.setdefault(spec["case"], {})
        if "trial" in spec:
            page.setdefault(spec["arm"], {})[str(spec["trial"])] = result
        else:
            page[spec["arm"]] = result
    aggregates = {}
    for cohort in ("development", "holdout"):
        for arm in matrix["arm_profiles"]:
            rows = [
                row
                for case, row_arm, row in settled_rows
                if row_arm == arm and case.startswith("H") == (cohort == "holdout")
            ]
            aggregates[f"{cohort}_{arm}"] = {
                "settled": len(rows),
                "provider_latency": latency([row["provider_duration_ms"] for row in rows]),
                "input_tokens": sum(row["usage"]["input_tokens"] or 0 for row in rows),
                "output_tokens": sum(row["usage"]["output_tokens"] or 0 for row in rows),
                "cost_estimate_usd": str(
                    sum(
                        Decimal(row["cost_estimate_usd"])
                        for row in rows
                        if row["cost_estimate_usd"] != "None"
                    )
                ),
            }
    return {
        "matrix_sha256": digest,
        "dispatches": len(dispatch),
        "pages": pages,
        "aggregate": aggregates,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.archive), indent=2, sort_keys=True))
