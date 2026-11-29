"""Freeze the two E-B preliminary grouping probes from C-C audit material."""

import argparse
import json
from pathlib import Path

from evidence_c import admit_evidence
from investigation_a import HERE, digest, revised_gold
from investigation_c import strict_object

from powerforge_extraction.provider_body import encoded_body
from powerforge_extraction.stage_contracts import equipment_catalog

NAMES = ("eaton-panel-drawing", "schneider-panel-drawing")
PROMPT = (
    "Review the supplied page and its already identified equipment occurrences. Propose a "
    "non-overlapping group of existing occurrences only when the drawing provides affirmative "
    "evidence that they share the same supported equipment type, exact equipment tag or no tag, "
    "and the same configuration. Similar family names or equal ratings alone are insufficient. "
    "Consider differences in schedule rows, shared schedule specifications and notes. "
    "Leave uncertain or distinct members ungrouped. Do not invent occurrence IDs, remove "
    "occurrences, copy attributes to other occurrences, or group across equipment types. "
    "For each proposed group, give its member IDs and a concise source basis. Return an empty "
    "groups array if none can be proposed."
)


def build(c3, items):
    occurrences = [
        {"occurrence_id": f"o{index}", **item} for index, item in enumerate(items, start=1)
    ]
    content = c3["input"][0]["content"]
    group = strict_object(
        members={"type": "array", "items": {"type": "string"}},
        source_basis={"type": "string"},
    )
    return c3 | {
        "instructions": PROMPT,
        "input": [
            {
                "role": "user",
                "content": [
                    *content,
                    {"type": "input_text", "text": json.dumps(occurrences, separators=(",", ":"))},
                ],
            }
        ],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "f1b3_e_group_proposals_v1",
                "strict": True,
                "schema": strict_object(groups={"type": "array", "items": group}),
            }
        },
    }


def prepare(cc, private):
    manifest_path = HERE / "c-c-preflight.json"
    manifest = json.loads(manifest_path.read_bytes())
    results = json.loads((HERE / "c-c-results.json").read_bytes())
    gold_sha = revised_gold()[2]
    if gold_sha != manifest["gold_sha256"] or gold_sha != results["gold_sha256"]:
        raise ValueError("Revised gold does not match C-C")
    allowed = {item.key for item in equipment_catalog()}
    pages = []
    for name in NAMES:
        slot = f"{name}/1/C3"
        result = next(item for item in results["attempts"] if item["slot"] == slot)
        page = next(page for page in manifest["pages"] if page["pdf"] == name + ".pdf")
        body = (cc / f"{name}-1-C3.json").read_bytes()
        raw = (cc / "audit" / f"{result['work_unit']}.response").read_bytes()
        if digest(body) != result["request_sha256"] or digest(body) != page["body_sha256"]:
            raise ValueError("C-C request digest differs")
        if (digest(raw), len(raw)) != (result["audit"]["sha256"], result["audit"]["size"]):
            raise ValueError("C-C response fails audit receipt")
        items = admit_evidence(raw, allowed)
        request = build(json.loads(body), items)
        encoded = encoded_body(request)
        (private / f"{name}-group.json").write_bytes(encoded)
        pages.append(
            page
            | {
                "group_body_sha256": digest(encoded),
                "group_body_bytes": len(encoded),
                "recognition_response_sha256": digest(raw),
                "occurrence_count": len(items),
            }
        )
    return {
        "version": "f1b3-e-b-group-preflight-v1",
        "gold_sha256": gold_sha,
        "cc_manifest_sha256": digest(manifest_path.read_bytes()),
        "instructions": PROMPT,
        "format": request["text"]["format"],
        "model": request["model"],
        "service_tier": request["service_tier"],
        "max_output_tokens": request["max_output_tokens"],
        "timeout_seconds": 100,
        "max_calls": 2,
        "retries": 0,
        "hard_cap_usd": "1.10",
        "provider_calls": 0,
        "pages": pages,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cc", "private", "manifest"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    args.private.mkdir(mode=0o700, exist_ok=True)
    if args.private.is_symlink() or args.private.stat().st_mode & 0o077:
        raise ValueError("Private review directory required")
    result = prepare(args.cc, args.private)
    args.manifest.write_text(json.dumps(result, indent=2) + "\n")
