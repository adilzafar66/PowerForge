"""Replay a private P2 archive offline and emit only measurements and digests."""

import json
import sqlite3
import sys
from pathlib import Path

from preflight import HERE, encoded, freeze, frozen_sources
from preflight import body as build_body
from preflight import digest as sha
from screen import Screen, admit

root = Path(sys.argv[1])
private, archive, *source_dirs = map(Path, sys.argv[2:])
matrix = json.loads((HERE / "preflight.json").read_bytes())
assert freeze(private, archive, source_dirs) == matrix
images = frozen_sources(private, archive, source_dirs)[2]


def read(file):
    return json.loads(file.read_bytes())


def audit(slot, reservation, state, body, parent, response_id):
    prefix = root / f"{slot:02}"
    spec = matrix["slots"][slot - 1]
    row = {
        **{k: spec[k] for k in ("slot", "arm", "workload", "pages", "task")},
        "state": state,
        "reserved_microusd": reservation,
    }
    if state not in ("settled", "recovered"):
        return row
    assert reservation == spec["reservation_microusd"]
    req = prefix.with_suffix(".request").read_bytes()
    record = read(prefix.with_suffix(".json"))
    env_bytes = prefix.with_suffix(".envelope").read_bytes()
    env = json.loads(env_bytes)
    assert sha(req) == record["body_sha256"] == body
    assert parent == record["parent_hash"] and env["id"] == response_id
    prerequisite = None
    if spec["task"] == "attributes":
        prior = read(root / f"{slot - 1:02}.json")
        prerequisite = prior["result"]["equipment"]
        assert prerequisite and sha(encoded(prerequisite)) == parent
    else:
        assert parent is None
    parsed_request = build_body(spec["task"], spec["pages"], images, prerequisite)
    assert req == encoded(parsed_request)
    assert env["model"] == "gpt-6-luna" and env["service_tier"] == "default"
    if spec["binding"] == "EXACT":
        assert body == spec["body_sha256"]
    assert record["stage_status"] == env["status"]
    if state == "settled":
        transport = read(root / f"{slot:02}.transport.json")
        assert transport["envelope_sha256"] == sha(env_bytes)
        assert transport["duration_ms"] == record["duration_ms"]
        assert transport["status"] == 200
    else:
        pin = Screen.recovery_pins()[slot]
        assert pin["envelope_sha256"] == sha(env_bytes)
        assert pin["response_id_sha256"] == sha(response_id.encode())
        assert record["duration_ms"] is None and record["start"] is None
    admission_issue = None
    if record["output_sha256"] is not None:
        output = prefix.with_suffix(".response").read_bytes()
        assert sha(output) == record["output_sha256"]
        parts = [
            part["text"].encode()
            for item in env.get("output", [])
            if item.get("type") == "message"
            for part in item.get("content", [])
            if part.get("type") == "output_text"
        ]
        assert parts == [output]
        if env.get("status") == "completed":
            try:
                replay = admit(
                    output,
                    parsed_request["text"]["format"]["schema"],
                    spec["pages"],
                    prerequisite or [],
                )
            except (ValueError, RecursionError) as exc:
                replay = None
                admission_issue = (
                    "EVIDENCE_OUTSIDE_BOUND_PAGE"
                    if str(exc) == "Evidence outside bound page"
                    else "INVALID_EXPERIMENTAL_RESPONSE"
                )
            assert encoded(replay) == encoded(record["result"])
    usage = record["usage"]
    if env.get("usage"):
        assert usage["input_tokens"] == env["usage"]["input_tokens"]
        assert usage["output_tokens"] == env["usage"]["output_tokens"]
    spend = None
    if env.get("usage"):
        in_tokens, out_tokens = usage["input_tokens"], usage["output_tokens"]
        ed = env["usage"]["input_tokens_details"]
        cached, writes = ed["cached_tokens"], ed["cache_write_tokens"]
        ttl = ed.get("cache_write_tokens_details") or {}
        short, long = ttl.get("ttl_30m_tokens", 0), ttl.get("ttl_12h_tokens", 0)
        if short + long == writes:
            factor = 2 if in_tokens > 272000 else 1
            ordinary = in_tokens - cached - writes
            assert ordinary >= 0
            spend = factor * (ordinary * 0.10 + cached * 0.01 + short * 0.125 + long * 0.25)
            spend += out_tokens * (0.75 if factor == 2 else 0.50)
        row["ttl_30m_tokens"], row["ttl_12h_tokens"] = short, long
    result = record["result"]
    row.update(
        body_sha256=body,
        parent_sha256=parent,
        envelope_sha256=sha(env_bytes),
        output_sha256=record["output_sha256"],
        request_bytes=len(req),
        duration_ms=record["duration_ms"],
        provider_status=record["stage_status"],
        start=record["start"],
        usage=usage,
        estimated_cost_usd=round(spend / 1000000, 9) if spend is not None else None,
        admitted=result is not None,
        admission_issue=admission_issue,
    )
    if result is not None:
        row.update(
            equipment=len(result["equipment"]),
            accepted=len(result["assertions"]),
            quarantined=len(result["quarantined_indices"]),
            unassigned=sum(a["owner_mode"] == "UNASSIGNED" for a in result["assertions"]),
            uncertain=sum(a["owner_mode"] == "UNCERTAIN" for a in result["assertions"]),
        )
    return row


with sqlite3.connect(f"file:{root / 'ledger.sqlite'}?mode=ro", uri=True) as db:
    rows = [
        audit(*r)
        for r in db.execute(
            "select slot,reservation,state,receipt,parent_hash,response_id from slots order by slot"
        )
    ]
baseline = min((r["start"] for r in rows if r.get("start") is not None), default=0)
for row in rows:
    start = row.pop("start", None)
    row["offset_seconds"] = round(start - baseline, 3) if start is not None else None
groups = []
for work, arm in dict.fromkeys((r["workload"], r["arm"]) for r in rows):
    group = [r for r in rows if r["workload"] == work and r["arm"] == arm]
    label = root / f"{work}-{arm}"
    timing = label.with_suffix(".time")
    split = label.with_suffix(".continuation.json")
    markers = sorted(
        (r["offset_seconds"] + dt, sign)
        for r in group
        if r["offset_seconds"] is not None
        for dt, sign in ((0, 1), (r["duration_ms"] / 1000, -1))
    )
    active = peak = 0
    for _, sign in markers:
        active += sign
        peak = max(peak, active)
    duration = round(float(timing.read_text()), 3) if timing.exists() else None
    pages = {page for r in group for page in r["pages"]}
    groups.append(
        dict(
            workload=work,
            arm=arm,
            slots=[r["slot"] for r in group],
            end_to_end_seconds=duration,
            source_pages_per_minute=round(60 * len(pages) / duration, 3) if duration else None,
            interruption=read(split) if split.exists() else None,
            measured_peak_overlap=peak,
            estimated_cost_usd=round(sum(r.get("estimated_cost_usd") or 0 for r in group), 9),
            cost_unknown_slots=[
                r["slot"]
                for r in group
                if r["state"] != "skipped" and r.get("estimated_cost_usd") is None
            ],
        )
    )
print(json.dumps(dict(version="f1-c4-p2-results-v1", slots=rows, groups=groups), indent=2))
