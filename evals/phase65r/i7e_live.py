"""Execute the authorized I.7E manifest once, or verify its receipts offline."""

import argparse
import os
from collections import Counter
from decimal import Decimal
from pathlib import Path

import httpx
from dotenv import dotenv_values

from powerforge_extraction.identities import identity_hash

from .direct_review import private_destination
from .h6_batch import run_batch
from .h6_scoring import verify_receipts
from .i7b1_stress_preview import freeze_or_check
from .i7b_qualification import INPUT_LIMIT, OUTPUT_LIMIT, settle
from .i7e_preview import CEILING_USD, preview, verify_reference
from .ledger import publish, read_json

BINDING = "a20e9c3e8bce7747ed34bc23fc5cac1baaba3b320ad7d5db15db3bf99e572e0a"
COUNT_LIMIT = 12
GENERATION_LIMIT = 12


def execute(requests, target):
    credential = os.getenv("OPENAI_API_KEY") or dotenv_values(".env").get("OPENAI_API_KEY")
    if not credential:
        raise SystemExit("Local provider credential unavailable")
    with httpx.Client(
        base_url="https://api.openai.com",
        headers={"Authorization": f"Bearer {credential}", "Content-Type": "application/json"},
        timeout=httpx.Timeout(600, connect=30),
        follow_redirects=False,
        trust_env=False,
        transport=httpx.HTTPTransport(retries=0, trust_env=False),
    ) as client:
        return run_batch(
            requests,
            target,
            lambda wire: client.post("/v1/responses/input_tokens", content=wire).content,
            lambda wire: client.post("/v1/responses", content=wire).content,
            limits={"individual": (8, OUTPUT_LIMIT), "batch": (4, OUTPUT_LIMIT)},
            count_limit=COUNT_LIMIT,
            input_limit=INPUT_LIMIT,
            ceiling=CEILING_USD,
            all_within_capacity=True,
            settle=settle,
        )


def replay(requests, fresh, manifest, archive, target):
    receipts, admissions = verify_receipts(
        fresh, target / "live", input_limit=INPUT_LIMIT, ceiling=CEILING_USD, settle=settle
    )
    archived = archive / "i7b/live"
    old = {item["key"]: item for item in read_json(archived / "results.json")}
    controls = {item.key: item for item in requests}
    for pin in manifest["reused"]:
        key = pin["comparison_key"]
        row = old[pin["receipt_key"]]
        control = controls[key]
        raw = (archived / row["key"] / "provider-response.bin").read_bytes()
        usage, cost, admission = settle(control, raw, row["input_tokens_exact"])
        member = control.entry["members"][0]
        if (
            pin["member_map"]
            != [[member["equipment_id"], member["equipment_id"], member["ordinal"]]]
            or identity_hash(admission) != row["admission_sha256"]
            or usage != row["usage"]
            or cost != Decimal(row["cost_usd"])
        ):
            raise ValueError("Reused admission differs from the pinned individual receipt")
        admissions[key] = admission
        receipts.append(row | {"key": key, "entry": control.entry, "reused": True})
    result = {"receipts": receipts, "admissions": admissions}
    output = target / "replay.json"
    if output.exists():
        if read_json(output) != result:
            raise ValueError("Replayed receipts differ from the prior verification")
    else:
        publish(output, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("execute", "replay"))
    parser.add_argument("sources", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--binding")
    args = parser.parse_args()
    target = private_destination(args.target)
    requests, expected = preview(args.sources, args.archive)
    verify_reference(requests, read_json(target / "reference.json"))
    manifest = freeze_or_check(requests, expected, target)
    keys = [entry["key"] for entry in manifest["new"]]
    fresh = [item for item in requests if item.key in keys]
    if (
        manifest["binding"] != BINDING
        or [item.key for item in fresh] != keys
        or len(fresh) != GENERATION_LIMIT
        or manifest["generation_limit"] != GENERATION_LIMIT
        or manifest["count_limit"] != COUNT_LIMIT
        or Counter(item.arm for item in fresh) != {"individual": 8, "batch": 4}
        or manifest["one_in_flight"] is not True
        or manifest["automatic_retries"] != 0
        or manifest["input_limit"] != INPUT_LIMIT
        or manifest["output_limit"] != OUTPUT_LIMIT
        or manifest["ceiling_usd"] != str(CEILING_USD)
    ):
        raise ValueError("Verified manifest differs from the authorized trial")
    print(f"Verified {len(fresh)} new requests at binding {BINDING}", flush=True)
    if args.mode == "execute":
        if args.binding != BINDING:
            raise SystemExit("Execution requires the approved manifest binding")
        execute(fresh, target / "live")
    data = replay(requests, fresh, manifest, args.archive, target)
    print(f"Verified {len(data['receipts'])} receipts including four reused controls")


if __name__ == "__main__":
    main()
