"""Execute the approved I.7B.1 manifest once, or reproduce its receipts offline."""

import argparse
import os
from pathlib import Path

import httpx
from dotenv import dotenv_values

from .direct_review import private_destination
from .h6_batch import run_batch
from .h6_scoring import verify_receipts
from .i7b1_stress_preview import NEW_LIMITS, SPENDING_CEILING, freeze_or_check, preview
from .i7b_qualification import INPUT_LIMIT, OUTPUT_LIMIT, settle
from .ledger import publish, read_json

BINDING = "fa807a30af1bf142a05933df442c68e4a2b278272bfcfdccda4f084bb34eb514"
CALL_LIMIT = 7


def execute(requests, live):
    key = os.getenv("OPENAI_API_KEY") or dotenv_values(".env").get("OPENAI_API_KEY")
    if not key:
        raise SystemExit("Local provider credential unavailable")
    with httpx.Client(
        base_url="https://api.openai.com",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        timeout=httpx.Timeout(600, connect=30),
        follow_redirects=False,
        trust_env=False,
        transport=httpx.HTTPTransport(retries=0, trust_env=False),
    ) as client:
        return run_batch(
            requests,
            live,
            lambda wire: client.post("/v1/responses/input_tokens", content=wire).content,
            lambda wire: client.post("/v1/responses", content=wire).content,
            limits={arm: (limit, OUTPUT_LIMIT) for arm, limit in NEW_LIMITS.items()},
            count_limit=CALL_LIMIT,
            input_limit=INPUT_LIMIT,
            ceiling=SPENDING_CEILING,
            all_within_capacity=True,
            settle=settle,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("execute", "replay"))
    parser.add_argument("sources", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    target = private_destination(args.target)
    requests, preview_manifest = preview(args.sources, args.archive)
    manifest = freeze_or_check(requests, preview_manifest, target)
    if (
        manifest["binding"] != BINDING
        or manifest["count_limit"] != CALL_LIMIT
        or manifest["generation_limit"] != CALL_LIMIT
        or len(requests) != CALL_LIMIT
    ):
        raise ValueError("Frozen authorization does not match the rebuilt requests")
    print(f"Verified frozen authorization {BINDING}", flush=True)
    if args.mode == "execute":
        execute(requests, target / "live")
    receipts, admissions = verify_receipts(
        requests, target / "live", input_limit=INPUT_LIMIT, ceiling=SPENDING_CEILING, settle=settle
    )
    data = {"receipts": receipts, "admissions": admissions}
    replay = target / "replay.json"
    if replay.exists():
        if read_json(replay) != data:
            raise ValueError("Replayed responses differ from prior verification")
    else:
        publish(replay, data)
    print(f"Reproduced {len(receipts)} receipts and {len(admissions)} admissions", flush=True)


if __name__ == "__main__":
    main()
