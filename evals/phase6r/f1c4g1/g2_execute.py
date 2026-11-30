"""One-shot G2 evaluation adapter. No production dispatch or recovery path."""

import argparse
import os
import time
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx2
from g2_preflight import HERE, reserve_verified, verified_matrix
from inventory import admit_inventory, page_parent
from live_driver import Campaign, response_metadata
from preflight import digest, encoded
from screen import MAX_ENVELOPE, MAX_OUTPUT

from powerforge_extraction.response_diagnostics import read_response_json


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


def run_slot(campaign, client, dest, slot, wire):
    spec = campaign.slots[slot]
    attempt = str(uuid4())
    req = client.build_request(
        "POST",
        campaign.matrix["endpoint"],
        content=wire,
        headers={"Content-Type": "application/json", "X-Client-Request-Id": attempt},
    )
    if req.headers["X-Client-Request-Id"] != attempt:
        raise ValueError("Wrong request correlation")
    reserve_verified(
        campaign,
        slot,
        req.content,
        attempt,
        endpoint=str(req.url),
        method=req.method,
    )
    prefix = dest / f"{list(campaign.slots).index(slot) + 1:02d}"
    retain(prefix.with_suffix(".request"), req.content)
    started = time.monotonic()
    response = client.send(req, stream=True)
    try:
        if (
            response.request.content != wire
            or response.request.headers.get("X-Client-Request-Id") != attempt
        ):
            raise ValueError("Response bound to a different dispatch")
        decoded = bytearray()
        for chunk in response.iter_bytes():
            if len(decoded) + len(chunk) > MAX_ENVELOPE:
                raise ValueError("Provider envelope exceeds audit capacity")
            decoded.extend(chunk)
        raw = bytes(decoded)
        status = response.status_code
        headers = {
            k: response.headers[k]
            for k in ("x-request-id", "x-client-request-id")
            if k in response.headers
        }
    finally:
        response.close()
    envelope_hash = retain(prefix.with_suffix(".envelope"), raw)
    elapsed = round(time.monotonic() - started, 6)
    retain(
        prefix.with_suffix(".transport"),
        encoded(
            {
                "status": status,
                "correlation": attempt,
                "headers": headers,
                "seconds": elapsed,
                "envelope_sha256": envelope_hash,
                "body_sha256": spec["body_sha256"],
            }
        ),
    )
    if status != 200:
        raise ValueError(f"Provider HTTP {status}")
    envelope = read_response_json(raw)
    meta = response_metadata(httpx2.Response(status, content=raw, headers=headers))
    usage = meta["usage"]
    actual = envelope.get("usage") or {}
    if not meta["provider_request_id"] or any(
        usage[k] is None or usage[k] != actual.get(k) for k in ("input_tokens", "output_tokens")
    ):
        raise ValueError("Missing provider identity or trustworthy usage")
    parts = [
        part
        for item in envelope.get("output", [])
        if item.get("type") == "message"
        for part in item.get("content", [])
    ]
    output_parts = [part["text"].encode() for part in parts if part.get("type") == "output_text"]
    state = envelope.get("status")
    refused = any(p.get("type") == "refusal" for p in parts)
    if state not in {"completed", "incomplete"}:
        raise ValueError("Unexpected provider envelope status")
    if len(output_parts) > 1 or (not output_parts and state == "completed" and not refused):
        raise ValueError("Unexpected provider output envelope")
    output = output_parts[0] if output_parts else None
    if output is not None:
        if len(output) > MAX_OUTPUT:
            raise ValueError("Provider output exceeds audit capacity")
        audit_hash = retain(prefix.with_suffix(".output"), output)
    else:
        # Incomplete/refused envelope without output text is itself the exact audit witness.
        audit_hash = envelope_hash
        meta = meta | {"output_hash": envelope_hash}
    cost = estimated_cost(actual, usage)
    campaign.verify_response(slot, attempt, meta, audit_hash)

    result, issue = None, None
    if state == "incomplete":
        reason = (envelope.get("incomplete_details") or {}).get("reason")
        issue = "OUTPUT_CAPACITY" if reason == "max_output_tokens" else "INCOMPLETE"
    elif refused:
        issue = "REFUSED"
    else:
        pages = set(spec["pages"])
        manifest = {
            p["id"]: p["image_sha256"]
            for p in campaign.matrix["documents"][spec["document"]]["pages"]
            if p["id"] in pages
        }
        try:
            subject_list = read_response_json(output)
            if spec["arm"] == "page" and isinstance(subject_list, dict):
                for eq in subject_list.get("equipment", []):
                    if isinstance(eq, dict):
                        if "relevant_pages" in eq:
                            raise ValueError("Unexpected page association field")
                        eq["relevant_pages"] = spec["pages"]
            result = admit_inventory(subject_list, manifest, max_pages=17)
            for page in manifest:
                page_parent(result, page)
        except (ValueError, TypeError, RecursionError) as exc:
            issue = (
                "INVENTORY_CAPACITY"
                if str(exc) in {"Inventory capacity exceeded", "Invalid equipment collection"}
                else (
                    "INVALID_ASSOCIATION"
                    if str(exc) == "Invalid subject page association"
                    else "INVALID_RECOGNITION"
                )
            )
    record = {
        "slot": slot,
        "attempt": attempt,
        "body_sha256": spec["body_sha256"],
        "envelope_sha256": envelope_hash,
        "output_sha256": digest(output) if output else None,
        "response_id_sha256": digest(meta["response_id"].encode()),
        "usage": usage,
        "estimated_cost_usd": cost,
        "seconds": elapsed,
        "issue": issue,
        "result": result,
    }
    retain(prefix.with_suffix(".result"), encoded(record))
    campaign.finish(slot)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("private", "archive", "destination"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("source_dirs", type=Path, nargs="+")
    args = parser.parse_args()
    if os.environ.get("F1C4_G2_AUTHORIZATION") != "G2_25_STANDARD_13_75_SOURCE_RIGHTS_CONFIRMED":
        raise SystemExit("Explicit G2 source and billing authorization required")
    matrix_path = HERE / "g2_preflight.json"
    approved = os.environ["F1C4_G2_MATRIX_SHA256"]
    if digest(matrix_path.read_bytes()) != approved:
        raise SystemExit("Unapproved G2 matrix")
    wires = verified_matrix(matrix_path, args.private, args.archive, args.source_dirs)
    os.umask(0o077)
    args.destination.mkdir(mode=0o700)
    campaign = Campaign(matrix_path, args.destination / "ledger.sqlite", approved, wires)
    try:
        with httpx2.Client(
            headers={"Authorization": f"Bearer {os.environ['F1C4_G2_API_KEY']}"},
            trust_env=False,
            follow_redirects=False,
            timeout=campaign.matrix["timeout_seconds"],
        ) as client:
            for slot, wire in wires.items():
                run_slot(campaign, client, args.destination, slot, wire)
    finally:
        campaign.db.close()


if __name__ == "__main__":
    main()
