"""One-shot prompt-only comparison using the audited G2 global request."""

import argparse
import json
import os
from pathlib import Path

import httpx2
from g2_execute import run_slot
from g2_preflight import BODY_LIMIT, HERE
from live_driver import Campaign
from preflight import digest, encoded, read

MATRIX = HERE / "g2r-preflight.json"
SLOT = "Schneider-package:global:revised-prompt"


def derive(original_wire):
    old_path = HERE / "g2_preflight.json"
    old = read(old_path)
    slot = next(s for s in old["slots"] if s["slot"] == "Schneider-package:global:all")
    if digest(original_wire) != slot["body_sha256"]:
        raise ValueError("Original G2 audit does not match the frozen pin")
    prompt = (HERE / "g2r-prompt.txt").read_bytes()
    request = json.loads(original_wire)
    request["instructions"] = prompt.decode("utf-8")
    wire = encoded(request)
    if len(wire) > BODY_LIMIT:
        raise ValueError("Request exceeds G2 capacity")
    matrix = old | {
        "version": "f1-c4-g2-r-v1",
        "max_paid_admissions": 1,
        "documents": {slot["document"]: old["documents"][slot["document"]]},
        "slots": [slot | {"slot": SLOT, "body_sha256": digest(wire), "body_bytes": len(wire)}],
        "manifest_sha256": old["manifest_sha256"]
        | {
            "g2_preflight.json": digest(old_path.read_bytes()),
            "g2r-prompt.txt": digest(prompt),
        },
        "original_body_sha256": slot["body_sha256"],
        "tariff": old["tariff"] | {"proposed_hard_cap_usd": "0.60"},
    }
    return matrix, wire


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original_request", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    if os.environ.get("F1C4_G2R_AUTHORIZATION") != "ONE_SCHNEIDER_STANDARD_060_ZERO_RETRIES":
        raise SystemExit("Explicit G2-R authorization required")
    approved = os.environ["F1C4_G2R_MATRIX_SHA256"]
    matrix, wire = derive(args.original_request.read_bytes())
    if matrix != read(MATRIX) or approved != digest(MATRIX.read_bytes()):
        raise SystemExit("Unapproved G2-R matrix")
    os.umask(0o077)
    args.destination.mkdir(mode=0o700)
    campaign = Campaign(MATRIX, args.destination / "ledger.sqlite", approved, [SLOT])
    try:
        with httpx2.Client(
            headers={"Authorization": f"Bearer {os.environ['F1C4_G2_API_KEY']}"},
            trust_env=False,
            follow_redirects=False,
            timeout=matrix["timeout_seconds"],
        ) as client:
            run_slot(campaign, client, args.destination, SLOT, wire)
    finally:
        campaign.db.close()


if __name__ == "__main__":
    main()
