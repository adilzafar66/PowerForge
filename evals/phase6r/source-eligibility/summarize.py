"""Export only non-sensitive measurements from the isolated comparison archive."""

import argparse
import json
import sqlite3
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from statistics import median


def read(path):
    return json.loads(path.read_bytes())


def measurements(result, usage, performance):
    row = {
        name: usage.get(name)
        for name in (
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "reasoning_tokens",
        )
    }
    row.update(
        provider_ms=performance.get("provider_call_ms"),
        request_bytes=performance.get("request", {}).get("body_bytes"),
        ocr_selected=performance.get("ocr_selected"),
        available_readings=performance.get("available_readings"),
    )
    if result is not None:
        if "equipment" in result:
            row["occurrences"] = len(result["equipment"])
        else:
            assertions = result["assertions"]
            row.update(
                accepted=len(assertions),
                normalized=sum(a["canonical_value"] is not None for a in assertions),
                source_support=dict(Counter(a["source_support"] for a in assertions)),
                origins=dict(Counter(a["origin"] for a in assertions)),
                region_locators=sum(
                    bool((part.get("locator") or {}).get("region"))
                    for a in assertions
                    for part in a["evidence"]
                ),
            )
    return row


def cost(row):
    base = row["input_tokens"]
    output = row["output_tokens"]
    if base is None or output is None:
        return None
    cached = row["cache_read_tokens"] or 0
    writes = row["cache_write_tokens"] or 0
    assert 0 <= cached + writes <= base
    long_context = base > 272_000
    input_rate = Decimal("0.20" if long_context else "0.10")
    output_rate = Decimal("0.75" if long_context else "0.50")
    return (
        (base - cached - writes) * input_rate
        + cached * input_rate / 10
        + writes * input_rate * Decimal("1.25")
        + output * output_rate
    ) / 1_000_000


def historical(unit):
    performance = unit["performance"] or {}
    row = measurements(
        unit["payload"] if unit["outcome"] == "RESULT" else None,
        {
            "input_tokens": unit["input_tokens"],
            "output_tokens": unit["output_tokens"],
            "cache_read_tokens": unit["cached_input_tokens"],
            "reasoning_tokens": performance.get("reasoning_tokens"),
        },
        performance,
    )
    return row | {
        "outcome": unit["outcome"],
        "status": unit["status"],
        "quarantined": unit["quarantined"],
        "received": unit["received"],
    }


def candidate(settlement):
    row = measurements(settlement["result"], settlement["usage"], settlement["performance"] or {})
    return row | {
        "status": settlement["status"],
        "error": settlement["error"],
        "quarantined": settlement["quarantined"],
        "received": settlement["received"],
        "audited_output_sha256": settlement["audit_sha256"],
    }


def aggregates(pages, arm, stage):
    rows = [p[arm][stage] for p in pages]
    called = [r for r in rows if r.get("input_tokens") is not None]
    delays = [r["provider_ms"] for r in called if r["provider_ms"] is not None]
    return {
        "calls_with_reported_usage": len(called),
        "sum": {
            key: sum(row.get(key) or 0 for row in rows)
            for key in (
                "occurrences",
                "received",
                "accepted",
                "quarantined",
                "normalized",
                "region_locators",
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "cache_write_tokens",
                "reasoning_tokens",
            )
            if any(row.get(key) is not None for row in rows)
        },
        "median_provider_ms": median(delays) if delays else None,
        "max_provider_ms": max(delays) if delays else None,
        "estimated_standard_usd": str(sum((cost(r) or Decimal(0) for r in called), Decimal(0))),
        "source_support": dict(
            sum((Counter(r.get("source_support", {})) for r in rows), Counter())
        ),
    }


def summarize(archive, baseline):
    matrix = read(archive / "matrix.json")
    manifest = read(archive / "mixed-drawings-pins.json")
    indexes = {(int(row["page"]), row["stage"]): row for row in baseline["units"]}
    with sqlite3.connect(
        f"{(archive / 'dispatch.sqlite').resolve().as_uri()}?mode=ro", uri=True
    ) as db:
        count, reserved = db.execute("SELECT count(*), sum(reservation) FROM dispatch").fetchone()
        ledger = {
            slot: (state, wire_hash)
            for slot, state, wire_hash in db.execute("SELECT slot,state,wire_hash FROM dispatch")
        }
    pages = []
    stages = ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION")
    for number in range(1, manifest["document"]["pages"] + 1):
        case = f"P{number:02}"
        status_path = archive / f"{case}.page.json"
        outcome = read(status_path)["outcome"] if status_path.is_file() else "not_completed"
        page = {"page": number, "outcome": outcome, "baseline": {}, "candidate": {}}
        for stage, suffix in zip(stages, ("R", "A"), strict=True):
            page["baseline"][stage] = historical(indexes[number, stage])
            slot = case + suffix
            path = archive / f"{slot}.settlement.json"
            settlement = candidate(read(path)) if path.is_file() else {}
            state, wire_hash = ledger.get(slot, (None, None))
            pin = archive / f"{slot}.request-pin.json"
            request = read(pin) if pin.is_file() else {}
            if wire_hash is not None:
                assert wire_hash == request["body_sha256"]
            page["candidate"][stage] = settlement | {
                "ledger_state": state,
                "body_sha256": wire_hash,
                "prerequisite_sha256": request.get("prerequisite_sha256"),
            }
        pages.append(page)
    return {
        "baseline_run": manifest["baseline_run_id"],
        "candidate_profile_sha256": matrix["profile_sha256"],
        "matrix_sha256": sha256((archive / "matrix.json").read_bytes()).hexdigest(),
        "budget": {
            "slots_consumed": count,
            "slots_settled": sum(state == "settled" for state, _ in ledger.values()),
            "reserved_usd": str(Decimal(reserved or 0) / 1_000_000),
            "cap_usd": "17.20",
        },
        "aggregates": {
            arm: {stage: aggregates(pages, arm, stage) for stage in stages}
            for arm in ("baseline", "candidate")
        },
        "pages": pages,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("baseline", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.archive, read(args.baseline)), indent=2, sort_keys=True))
