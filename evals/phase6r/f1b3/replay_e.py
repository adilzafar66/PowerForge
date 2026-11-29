"""Replay approved grouping proposals without provider access."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from equivalence_e import grouping_metrics
from investigation_a import HERE, digest, revised_gold


def proposal_groups(raw, occurrence_refs):
    reply = json.loads(raw)
    if not isinstance(reply, dict) or reply.keys() != {"groups"}:
        raise ValueError("Invalid group response envelope")
    rows = reply["groups"]
    if not isinstance(rows, list) or len(rows) > len(occurrence_refs) // 2:
        raise ValueError("Invalid group count")
    used = set()
    proposals = []
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"members", "source_basis"}:
            raise ValueError("Invalid group object")
        refs, basis = row["members"], row["source_basis"]
        if (
            not isinstance(refs, list)
            or len(refs) < 2
            or len(refs) > len(occurrence_refs)
            or any(not isinstance(ref, str) or ref not in occurrence_refs for ref in refs)
            or len(set(refs)) != len(refs)
            or used.intersection(refs)
        ):
            raise ValueError("Invalid group membership")
        if not isinstance(basis, str) or not basis.strip() or len(basis) > 1024:
            raise ValueError("Invalid group basis")
        used.update(refs)
        proposals.append([occurrence_refs[ref] for ref in refs])
    return proposals


def replay(bundle, audit):
    from live_a import estimate
    from live_b import trial_slots

    manifest = json.loads((HERE / "e-b-group-preflight.json").read_bytes())
    _, gold, gold_sha = revised_gold()
    if gold_sha != manifest["gold_sha256"]:
        raise ValueError("Revised gold differs from the approved grouping manifest")
    cc = json.loads((HERE / "c-c-results.json").read_bytes())
    reviews_raw = (HERE / "c-c-adjudication.json").read_bytes()
    if digest(reviews_raw) != cc["adjudication_sha256"]:
        raise ValueError("C-C adjudication differs from its verified export")
    reviews = json.loads(reviews_raw)["slots"]
    expected = dict(trial_slots(manifest))
    pages = {Path(page["pdf"]).stem: page for page in manifest["pages"]}
    with closing(
        sqlite3.connect(f"{(audit / 'dispatches.sqlite3').as_uri()}?mode=ro", uri=True)
    ) as db:
        rows = db.execute(
            "SELECT slot, work_unit, digest, result FROM dispatches ORDER BY rowid"
        ).fetchall()
    if {row[0] for row in rows} != expected.keys():
        raise ValueError("Ledger does not contain the approved grouping trials")
    attempts = []
    for slot, unit, sha, encoded in rows:
        name = slot.split("/")[0]
        body = (bundle / f"{name}-group.json").read_bytes()
        if digest(body) != sha or expected[slot] != sha:
            raise ValueError("Group request fails approved digest")
        result = json.loads(encoded) if encoded else {"state": "UNKNOWN_PROVIDER_OUTCOME"}
        record = result | {
            "slot": slot,
            "request_sha256": sha,
            "request_bytes": len(body),
            "usage_based_usd": estimate(result.get("usage")),
            "metrics": None,
        }
        if result["state"] == "CAPTURED":
            receipt = result["audit"]
            raw = (audit / f"{unit}.response").read_bytes()
            if (digest(raw), len(raw)) != (receipt["sha256"], receipt["size"]):
                raise ValueError("Group response fails audit receipt")
            if datetime.now(UTC) >= datetime.fromisoformat(receipt["expires_at"]):
                raise ValueError("Group response retention period expired")
            source = reviews[f"{name}/1/C3"]
            if source["output_sha256"] != pages[name]["recognition_response_sha256"]:
                raise ValueError("Group attribution differs from the prerequisite response")
            refs = {
                f"o{i}": f"1/{item['anchor']}"
                for i, item in enumerate(source["observations"], start=1)
            }
            try:
                groups = proposal_groups(raw, refs)
            except (ValueError, RecursionError):
                record["state"] = "ADMISSION_FAILED"
            else:
                configurations = gold["documents"][pages[name]["pdf"]]["configurations"]
                target = [
                    item["members"]
                    for item in configurations
                    if item["equivalence"] == "established"
                ]
                possible = [
                    item["members"]
                    for item in configurations
                    if item["equivalence"] == "unresolved"
                ]
                record.update(
                    state="ADMITTED",
                    proposed_groups=groups,
                    retained_occurrences=len(refs),
                    metrics=grouping_metrics(target, groups, possible),
                )
        attempts.append(record)
    return {"version": "f1b3-e-b-group-results-v1", "gold_sha256": gold_sha, "attempts": attempts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bundle", "audit", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    output = replay(args.bundle.resolve(), args.audit.resolve())
    args.output.write_text(json.dumps(output, indent=2) + "\n")
