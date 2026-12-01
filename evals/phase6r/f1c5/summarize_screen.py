"""Export non-sensitive operational metrics and reviewed counts from the private screen."""

import argparse
import json
import math
import sqlite3
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from statistics import median

DEVELOPMENT = tuple(f"D{i:02}" for i in range(1, 8))
HOLDOUT = tuple(f"H{i:02}" for i in range(1, 5))


def read(path):
    return json.loads(path.read_bytes()) if path.exists() else None


def cost(usage, *, upper=False):
    inp, out = usage["input_tokens"], usage["output_tokens"]
    if inp is None or out is None:
        return None
    hit = usage["cache_read_tokens"] or 0
    write = usage["cache_write_tokens"] or 0
    if hit + write > inp:
        raise ValueError("Invalid token breakdown")
    input_multiplier, output_multiplier = (2, Decimal("1.5")) if inp > 272_000 else (1, 1)
    duration = usage["cache_write_duration_seconds"]
    write_rate = Decimal(
        "0.25" if (duration and duration > 1800) or (duration is None and upper) else "0.125"
    )
    return (
        (Decimal("0.10") * (inp - hit - write) + Decimal("0.01") * hit + write_rate * write)
        * input_multiplier
        + Decimal("0.50") * out * output_multiplier
    ) / 1_000_000


def latency(values):
    values = sorted(x for x in values if x is not None)
    if not values:
        return None
    return {
        "n": len(values),
        "median_ms": median(values),
        "p90_nearest_rank_ms": values[math.ceil(0.90 * len(values)) - 1],
        "max_ms": values[-1],
    }


def verify_publication(recognition, attributes):
    if not attributes or not attributes["result"]:
        return 0
    if not recognition or not recognition["result"]:
        raise ValueError("Published attributes have no recognition prerequisite")
    owners = {row["id"]: row for row in recognition["candidates"]}
    by_ref = {row["local_ref"]: row for row in attributes["candidates"]}
    assertions = attributes["result"]["assertions"]
    if set(by_ref) != {x["local_ref"] for x in assertions}:
        raise ValueError("Published candidate identities differ from the canonical assertions")
    links = attributes["extraction_attribute_owners"]
    for assertion in assertions:
        row = by_ref[assertion["local_ref"]]
        matches = sorted(
            (link for link in links if link["candidate_id"] == row["id"]),
            key=lambda link: link["ordinal"],
        )
        refs = []
        for link in matches:
            owner = owners.get(link["equipment_id"])
            if owner is None or (
                owner["document_page_id"],
                owner["run_id"],
                owner["work_unit_id"],
            ) != (row["document_page_id"], row["run_id"], link["equipment_work_unit_id"]):
                raise ValueError("Foreign or cross-page published equipment owner")
            refs.append(owner["local_ref"])
        if refs != assertion["owner_refs"]:
            raise ValueError("Published owner ordering differs from the canonical assertion")
    return len(links)


def export(root, review):
    archive = root / "live"
    annotations = read(root / "engineering-opportunities.json")["pages"]
    sources = {r["id"]: r for r in read(root / "source-pins.json")["source_pins"]}
    return export_campaign(
        archive,
        root / "matrix.json",
        annotations,
        sources,
        review,
        (("development", DEVELOPMENT), ("holdout", HOLDOUT)),
        version="f1c5-approved-initial-screen-v1",
    )


def export_campaign(archive, matrix, annotations, sources, review, cohorts, *, version):
    db = sqlite3.connect(f"{(archive / 'dispatch.sqlite').resolve().as_uri()}?mode=ro", uri=True)
    rows = dict(db.execute("SELECT slot, state FROM dispatch"))
    reservation = db.execute("SELECT sum(reservation) FROM dispatch").fetchone()[0] or 0
    pages = {}
    for case in (case for _, cases in cohorts for case in cases):
        stages = {}
        for stage in ("R", "A"):
            slot = case + stage
            result = read(archive / f"{slot}.settlement.json")
            if not result:
                stages[stage] = {"state": rows.get(slot, "unused")}
                continue
            pin = read(archive / f"{slot}.request-pin.json")
            payload = (archive / f"{slot}.output").read_bytes()
            if sha256(payload).hexdigest() != result["audit_sha256"] or rows[slot] != "settled":
                raise ValueError("Audit or settlement changed")
            metrics = result["performance"] or {}
            known_cost = cost(result["usage"])
            high_cost = cost(result["usage"], upper=True)
            entities = result["result"] or {}
            assertions = entities.get("assertions", [])
            stages[stage] = {
                "state": rows[slot],
                "status": result["status"],
                "error": result["error"],
                "usage": result["usage"],
                "performance": {
                    **{k: v for k, v in metrics.items() if k.endswith("_ms")},
                    "request_bytes": metrics.get("request", {}).get("body_bytes"),
                    "response_status": metrics.get("response_status"),
                },
                "audit_sha256": result["audit_sha256"],
                "request_sha256": pin["body_sha256"],
                "prerequisite_sha256": pin["prerequisite_sha256"],
                "cost_estimate_usd": str(known_cost) if known_cost is not None else None,
                "cost_upper_estimate_usd": str(high_cost) if high_cost is not None else None,
                "recognition_count": len(entities.get("equipment", [])),
                "counts": {k: result[k] for k in ("received", "accepted", "quarantined")},
                "origins": dict(Counter(x["origin"] for x in assertions)),
                "owner_modes": dict(Counter(x["owner_mode"] for x in assertions)),
                "normalization": dict(Counter(x["normalization"] for x in assertions)),
                "source_support": dict(Counter(x["source_support"] for x in assertions)),
                "eligibility": dict(Counter(x["reconciliation_eligibility"] for x in assertions)),
                "localization": dict(
                    Counter(x["localization"] for x in result["extraction_evidence"])
                ),
                "quarantine_diagnostics": dict(
                    Counter(
                        f"{issue['category']}/{issue['error_type']}"
                        for rejection in result["rejections"]
                        for issue in rejection["issues"]
                    )
                ),
                "fatal_diagnostics": [
                    f"{x['category']}/{x['error_type']}" for x in result["diagnostics"]
                ],
            }
        pages[case] = {
            "stages": stages,
            "source_sha256": sources[case]["pdf_sha256"],
            "image_sha256": sources[case]["image_sha256"],
            "wall": read(archive / f"{case}.page.json"),
            "opportunities": len(annotations[case]["opportunities"]),
            "owner_anchors": len(annotations[case]["owners"]),
            "published_owner_links_verified": verify_publication(
                read(archive / f"{case}R.settlement.json"),
                read(archive / f"{case}A.settlement.json"),
            ),
            "engineering_review": review.get(case),
        }

    groups = {}
    for label, cases in cohorts:
        stages = [s for case in cases for s in pages[case]["stages"].values() if "usage" in s]
        groups[label] = {
            "provider_latency": {
                k: latency(
                    [
                        pages[case]["stages"][k].get("performance", {}).get("provider_call_ms")
                        for case in cases
                    ]
                )
                for k in ("R", "A")
            },
            "settled_count": len(stages),
            "opportunities": sum(pages[case]["opportunities"] for case in cases),
            "known_usage": {
                k: sum(s["usage"][k] or 0 for s in stages)
                for k in ("input_tokens", "output_tokens", "reasoning_tokens", "cache_read_tokens")
            },
            "summed_known_cost_estimate_usd": str(
                sum(
                    Decimal(s["cost_estimate_usd"])
                    for s in stages
                    if s["cost_estimate_usd"] is not None
                )
            ),
        }
    return {
        "version": version,
        "matrix_sha256": sha256(matrix.read_bytes()).hexdigest(),
        "dispatches": len(rows),
        "reservation_microusd": reservation,
        "unsettled": sorted(slot for slot, state in rows.items() if state != "settled"),
        "cohorts": groups,
        "pages": pages,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("private_root", type=Path)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    print(json.dumps(export(args.private_root, read(args.review) if args.review else {}), indent=2))
