"""Freeze the D1 reasoning comparison from the exact Investigation C2 request."""

import argparse
import json
from pathlib import Path

from investigation_a import HERE, digest, revised_gold

from powerforge_extraction.provider_body import encoded_body


def prepare(c2, private, *, effort="medium"):
    if effort not in {"medium", "high"}:
        raise ValueError("Unsupported D1 comparison effort")
    manifest_bytes = (HERE / "c-preflight.json").read_bytes()
    prior = json.loads(manifest_bytes)
    expected = prior["requests"]["C2"]
    if digest(c2) != expected["body_sha256"] or revised_gold()[2] != prior["gold_sha256"]:
        raise ValueError("C2 body or revised ground truth differs from its approved pin")
    control = json.loads(c2)
    if "reasoning" in control or control["model"] != "gpt-6-luna":
        raise ValueError("Expected the frozen GPT-6 Luna provider-default configuration")
    explicit = encoded_body(control | {"reasoning": {"effort": effort}})
    arms = {}
    for name, raw, requested in (("default", c2, None), (effort, explicit, effort)):
        (private / f"{name}.json").write_bytes(raw)
        arms[name] = {
            "request_sha256": digest(raw),
            "request_bytes": len(raw),
            "reasoning_effort_requested": requested,
        }
    high = effort == "high"
    order = ["default", effort, effort, "default"]
    if high:
        order.extend(("default", effort))
    return {
        "version": "f1b3-d1-high-preflight-v1" if high else "f1b3-d1-preflight-v1",
        "c_manifest_sha256": digest(manifest_bytes),
        "gold_sha256": prior["gold_sha256"],
        "pdf": prior["pdf"],
        "pdf_page": prior["pdf_page"],
        "pdf_sha256": prior["pdf_sha256"],
        "image_sha256": prior["image_sha256"],
        "prompt_sha256": expected["prompt_sha256"],
        "schema_sha256": expected["schema_sha256"],
        "model": control["model"],
        "timeout_seconds": 100,
        "max_output_tokens": control["max_output_tokens"],
        "service_tier": control["service_tier"],
        "provider_calls": 0,
        "initial_order": order,
        "initial_max_calls": len(order),
        "retries": 0,
        "initial_hard_cap_usd": "3.30" if high else "2.20",
        "arms": arms,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("c2_body", type=Path)
    parser.add_argument("private", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--effort", choices=["medium", "high"], default="medium")
    args = parser.parse_args()
    args.private.mkdir(mode=0o700, exist_ok=True)
    if args.private.is_symlink() or args.private.stat().st_mode & 0o077:
        raise ValueError("Private output directory required")
    result = prepare(args.c2_body.read_bytes(), args.private, effort=args.effort)
    args.manifest.write_text(json.dumps(result, indent=2) + "\n")
