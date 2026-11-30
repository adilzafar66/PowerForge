"""Isolated one-shot execution of the frozen F1-C4 downstream screen."""

import argparse
import os
import time
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx2
from harness import HERE, digest, finalize, load, score, summary, wire
from live_driver import Campaign, response_metadata
from preflight import freeze, provider_body

from powerforge_extraction.response_diagnostics import read_response_json

AUTHORIZATION = "F1C4_SIX_STANDARD_335_SOURCE_RIGHTS_CONFIRMED"

MAX_ENVELOPE = 8 * 1024 * 1024
MAX_OUTPUT = 2 * 1024 * 1024


def retain(path, data):
    with path.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    if path.read_bytes() != data:
        raise ValueError("Audit readback differs")
    return digest(data)


def estimated_cost(actual, usage):
    details = actual.get("input_tokens_details") or {}
    ttl = details.get("cache_write_tokens_details") or {}
    reads = usage["cache_read_tokens"] or 0
    writes = usage["cache_write_tokens"] or 0
    short = ttl.get("ttl_30m_tokens", 0)
    long = ttl.get("ttl_12h_tokens", 0)
    if any(type(n) is not int or n < 0 for n in (short, long)):
        raise ValueError("Invalid cache write counts")
    ordinary = usage["input_tokens"] - reads - writes
    if ordinary < 0 or (usage["reasoning_tokens"] or 0) > usage["output_tokens"]:
        raise ValueError("Provider token breakdown exceeds totals")
    if short + long != writes:
        return None
    is_long = usage["input_tokens"] > 272000
    charge = (
        ordinary * Decimal("0.10")
        + reads * Decimal("0.01")
        + short * Decimal("0.125")
        + long * Decimal("0.25")
    ) * (2 if is_long else 1)
    charge += usage["output_tokens"] * Decimal("0.75" if is_long else "0.50")
    return str(charge / 1_000_000)


def run_slot(campaign, client, dest, packet):
    slot = packet["id"]
    spec = campaign.slots[slot]
    attempt = str(uuid4())
    endpoint = campaign.matrix["endpoint"]
    req = client.build_request(
        "POST",
        endpoint,
        content=wire(provider_body(packet)),
        headers={"Content-Type": "application/json", "X-Client-Request-Id": attempt},
    )
    request_hash = digest(req.content)
    if (
        request_hash != spec["body_sha256"]
        or packet["pdf_sha256"] != spec["source_sha256"]
        or str(req.url) != endpoint
        or req.method != "POST"
    ):
        raise ValueError("Frozen request binding differs")
    campaign.reserve(slot, attempt, spec["source_sha256"], request_hash)
    retain(dest / f"{slot}.request", req.content)

    start = time.monotonic()
    response = client.send(req, stream=True)
    try:
        if (
            digest(response.request.content) != request_hash
            or response.request.headers.get("X-Client-Request-Id") != attempt
        ):
            raise ValueError("Response dispatch binding differs")
        payload = bytearray()
        for chunk in response.iter_bytes():
            if len(payload) + len(chunk) > MAX_ENVELOPE:
                raise ValueError("Provider envelope exceeds audit capacity")
            payload.extend(chunk)
        headers = {
            k: response.headers[k]
            for k in ("x-request-id", "x-client-request-id")
            if k in response.headers
        }
        status = response.status_code
    finally:
        response.close()
    duration = time.monotonic() - start
    envelope = bytes(payload)
    envelope_hash = retain(dest / f"{slot}.envelope", envelope)
    retain(
        dest / f"{slot}.transport",
        wire(
            {
                "status": status,
                "headers": headers,
                "attempt": attempt,
                "seconds": duration,
                "body_sha256": request_hash,
                "envelope_sha256": envelope_hash,
            }
        ),
    )
    if status != 200:
        raise ValueError(f"Provider HTTP {status}")
    body = read_response_json(envelope)
    meta = response_metadata(httpx2.Response(status, content=envelope, headers=headers))
    api_usage = body.get("usage") or {}
    if not meta["provider_request_id"] or any(
        meta["usage"][key] is None or meta["usage"][key] != api_usage.get(key)
        for key in ("input_tokens", "output_tokens")
    ):
        raise ValueError("Missing correlation or trustworthy usage")
    message_parts = [
        part
        for item in body.get("output", [])
        if item.get("type") == "message"
        for part in item.get("content", [])
    ]
    outputs = [part["text"].encode() for part in message_parts if part["type"] == "output_text"]
    refusal = any(part["type"] == "refusal" for part in message_parts)
    state = body.get("status")
    if (
        state not in {"completed", "incomplete"}
        or len(outputs) > 1
        or (state == "completed" and not refusal and not outputs)
    ):
        raise ValueError("Unexpected provider envelope")
    output = outputs[0] if outputs else None
    if output is not None and len(output) > MAX_OUTPUT:
        raise ValueError("Provider output exceeds audit capacity")
    output_hash = retain(dest / f"{slot}.output", output) if output is not None else None
    audited_hash = output_hash or envelope_hash
    if output_hash is None:
        meta = meta | {"output_hash": envelope_hash}
    cost = estimated_cost(api_usage, meta["usage"])
    campaign.verify_response(slot, attempt, meta, audited_hash)
    final = finalize(packet, output if state == "completed" and not refusal else None)
    rows = score(packet, load("gold.json")[slot], final)
    result = {
        "slot": slot,
        "state": state,
        "refusal": refusal,
        "seconds": round(duration, 6),
        "body_sha256": request_hash,
        "envelope_sha256": envelope_hash,
        "output_sha256": output_hash,
        "usage": meta["usage"],
        "estimated_cost_usd": cost,
        "result": final,
        "scores": rows,
        "summary": summary(rows),
    }
    retain(dest / f"{slot}.result", wire(result))
    campaign.finish(slot)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("source_dirs", type=Path, nargs="+")
    args = parser.parse_args()
    if os.getenv("F1C4_LIVE_AUTHORIZATION") != AUTHORIZATION:
        raise SystemExit("Explicit F1-C4 source rights and billing confirmation required")
    path = HERE / "manifest.json"
    approved = os.environ["F1C4_LIVE_MANIFEST_SHA256"]
    manifest, baseline = freeze(args.source_dirs, args.archive)
    if (
        manifest != load("manifest.json")
        or baseline != load("baseline.json")
        or digest(path.read_bytes()) != approved
    ):
        raise SystemExit("Freeze differs from approved manifest")
    packets = {p["id"]: p for p in load("packets.json")}
    os.umask(0o077)
    args.destination.mkdir(mode=0o700)
    campaign = Campaign(path, args.destination / "ledger.sqlite", approved, packets)
    try:
        with httpx2.Client(
            headers={"Authorization": f"Bearer {os.environ['F1C4_LIVE_API_KEY']}"},
            trust_env=False,
            follow_redirects=False,
            timeout=manifest["timeout_seconds"],
        ) as client:
            for record in manifest["slots"]:
                run_slot(campaign, client, args.destination, packets[record["slot"]])
    finally:
        campaign.db.close()


if __name__ == "__main__":
    main()
