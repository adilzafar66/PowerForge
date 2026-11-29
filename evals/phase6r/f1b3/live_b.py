"""Run the approved frozen Investigation B requests with the existing audit ledger."""

import argparse
import json
import os
from pathlib import Path

import httpx
from dotenv import dotenv_values
from investigation_a import HERE, TIMEOUT_SECONDS, digest
from live_a import REPO, ApprovedLedger, send


def trial_slots(manifest):
    if manifest["version"] == "f1b3-investigation-c-preflight-v1":
        name = Path(manifest["pdf"]).stem
        for index, arm in enumerate(manifest["phase_a_order"]):
            yield f"{name}/{index // 2 + 1}/{arm}", manifest["requests"][arm]["body_sha256"]
        return
    if manifest["version"] in {"f1b3-d1-preflight-v1", "f1b3-d1-high-preflight-v1"}:
        name = Path(manifest["pdf"]).stem
        for index, arm in enumerate(manifest["initial_order"]):
            yield f"{name}/{index // 2 + 1}/{arm}", manifest["arms"][arm]["request_sha256"]
        return
    if manifest["version"] == "f1b3-c-b-preflight-v1":
        name = Path(manifest["pdf"]).stem
        for index, arm in enumerate(manifest["order"]):
            yield f"{name}/{index // 2 + 1}/{arm}", manifest["requests"][arm]["body_sha256"]
        return
    if manifest["version"] == "f1b3-c-c-preflight-v1":
        for page in manifest["pages"]:
            name = Path(page["pdf"]).stem
            yield f"{name}/{page['pdf_page']}/C3", page["body_sha256"]
        return
    if manifest["version"] == "f1b3-e-b-group-preflight-v1":
        for page in manifest["pages"]:
            yield f"{Path(page['pdf']).stem}/1/GROUP", page["group_body_sha256"]
        return
    if manifest["version"] == "f1b3-e-wave2-preflight-v1":
        for index, arm in enumerate(manifest["order"]):
            page = manifest["pages"][index // 2]
            yield f"{Path(page['pdf']).stem}/1/{arm}", page["requests"][arm]["body_sha256"]
        return
    for repeat in (1, 2):
        for page in manifest["pages"]:
            name = Path(page["pdf"]).stem
            order = manifest["orders"][name.split("-")[0].capitalize()][repeat - 1]
            for arm in order:
                yield f"{name}/{repeat}/{arm}", page["requests"][arm]["body_sha256"]


def run(bundle, work, campaign="b"):
    manifest_path = HERE / f"{campaign}-preflight.json"
    if (
        campaign not in {"c", "c-b", "c-c", "d1", "d1-high", "e-b-group", "e-wave2"}
        and (bundle / "manifest.json").read_bytes() != manifest_path.read_bytes()
    ):
        raise ValueError("Frozen manifest differs from approved manifest")
    manifest = json.loads(manifest_path.read_bytes())
    trials = []
    for slot, sha in trial_slots(manifest):
        name, number, arm = slot.split("/")
        filename = f"{arm}.json" if campaign in {"d1", "d1-high"} else f"{name}-{arm}.json"
        if campaign == "c-c":
            filename = f"{name}-{number}-{arm}.json"
        if campaign == "e-b-group":
            filename = f"{name}-group.json"
        if campaign == "e-wave2":
            filename = f"{name}-{arm}.json"
        body = (bundle / filename).read_bytes()
        if digest(body) != sha:
            raise ValueError("Frozen request digest differs")
        trials.append((slot, arm, body, sha))
    maximum = {"c": 4, "c-b": 4, "c-c": 7, "d1": 4, "d1-high": 6, "e-b-group": 2, "e-wave2": 4}.get(
        campaign, 12
    )
    if len(trials) != maximum or len({trial[0] for trial in trials}) != maximum:
        raise ValueError("Unexpected approved slot count")
    if campaign in {"c", "c-b", "c-c", "d1", "d1-high", "e-b-group", "e-wave2"}:
        from investigation_a import revised_gold

        if revised_gold()[2] != manifest["gold_sha256"]:
            raise ValueError("Revised ground truth differs from approved manifest")
    work.mkdir(mode=0o700, exist_ok=True)
    if work.is_symlink() or work.resolve().is_relative_to(REPO) or work.stat().st_mode & 0o077:
        raise ValueError("Private audit directory required")
    ledger = ApprovedLedger(work, {"pages": [], "arm_orders": []})
    ledger.allowed = {slot: sha for slot, _, _, sha in trials}
    key = os.getenv("OPENAI_API_KEY") or dotenv_values(REPO / ".env").get("OPENAI_API_KEY")
    if not key:
        raise ValueError("OpenAI API credential unavailable")
    with httpx.Client(
        trust_env=False,
        follow_redirects=False,
        timeout=TIMEOUT_SECONDS,
        transport=httpx.HTTPTransport(retries=0, trust_env=False),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    ) as client:
        for slot, arm, body, sha in trials:
            result = send(client, ledger, slot, arm, body, sha)
            if result.get("http_status") in {400, 401, 403, 404, 429}:
                break


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument(
        "--approval",
        required=True,
        choices=[
            "F1B3-B-12-USD6.60",
            "F1B3-B-TRANSFORMERS-12-USD6.60",
            "F1B3-C-A-4-USD2.20",
            "F1B3-C-B-4-USD2.20",
            "F1B3-C-C-7-USD3.85",
            "F1B3-E-GROUP-2-USD1.10",
            "F1B3-E-WAVE2-4-USD2.20",
            "F1B3-D1-4-USD2.20",
            "F1B3-D1-HIGH-6-USD3.30",
        ],
    )
    args = parser.parse_args()
    campaign = "b-transformers" if args.approval.startswith("F1B3-B-TRANSFORMERS") else "b"
    if args.approval == "F1B3-C-A-4-USD2.20":
        campaign = "c"
    if args.approval == "F1B3-D1-4-USD2.20":
        campaign = "d1"
    if args.approval == "F1B3-D1-HIGH-6-USD3.30":
        campaign = "d1-high"
    if args.approval == "F1B3-C-B-4-USD2.20":
        campaign = "c-b"
    if args.approval == "F1B3-C-C-7-USD3.85":
        campaign = "c-c"
    if args.approval == "F1B3-E-GROUP-2-USD1.10":
        campaign = "e-b-group"
    if args.approval == "F1B3-E-WAVE2-4-USD2.20":
        campaign = "e-wave2"
    run(args.bundle, args.work, campaign)
