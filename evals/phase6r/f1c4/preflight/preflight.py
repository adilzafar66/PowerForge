"""Freeze exact Responses request bodies. Offline only."""

import argparse
import json
from pathlib import Path

import pymupdf
from harness import HERE, deterministic, digest, index, load, reduce, retrieve, score, summary, wire


def response_schema(packet):
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["proposals"],
        "properties": {
            "proposals": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["candidate", "action", "witnesses", "basis"],
                    "properties": {
                        "candidate": {"type": "string", "enum": list(retrieve(packet))},
                        "action": {
                            "type": "string",
                            "enum": [
                                "SAME",
                                "DISTINCT",
                                "COMPARABLE",
                                "SEPARATE",
                                "INAPPLICABLE",
                            ],
                        },
                        "witnesses": {
                            "type": "array",
                            "items": {
                                "type": "string",
                                "enum": [w["id"] for w in packet["witnesses"]],
                            },
                        },
                        "basis": {"type": "string"},
                    },
                },
            }
        },
    }


def provider_body(packet):
    # Keep source text and claim context; reference only bounded candidate IDs.
    view = {key: packet[key] for key in ("occurrences", "assertions", "witnesses", "roles")}
    view = {
        k: [
            {x: y for x, y in row.items() if x not in {"archive_ref", "fixture_perturbation"}}
            for row in v
        ]
        if isinstance(v, list)
        else v
        for k, v in view.items()
    }
    return {
        "model": "gpt-6-luna",
        "service_tier": "default",
        "store": False,
        "reasoning": {"effort": "medium"},
        "max_output_tokens": 16384,
        "instructions": (HERE / "prompt.txt").read_text(),
        "input": [
            {"role": "user", "content": wire(view | {"candidates": retrieve(packet)}).decode()}
        ],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "f1_c4_downstream_proposals",
                "strict": True,
                "schema": response_schema(packet),
            }
        },
    }


def verify_packet(packet, source_dirs, private):
    path = next(
        folder / packet["document"]
        for folder in source_dirs
        if (folder / packet["document"]).is_file()
    )
    assert digest(path.read_bytes()) == packet["pdf_sha256"]
    with pymupdf.open(path) as pdf:
        for w in packet["witnesses"]:
            assert 1 <= w["page"] <= len(pdf)
            if w["method"] == "native text":
                assert w["text"] in " ".join(pdf[w["page"] - 1].get_text().split())
    index(packet)
    # Compare frozen projection fields to original response ordinals where they exist.
    for k, collection in (("equipment", "occurrences"), ("assertions", "assertions")):
        for record in packet[collection]:
            pointer = record.get("archive_ref")
            if not pointer:
                continue
            campaign, slot, ordinal = pointer
            if campaign == "p2":
                entries = json.loads((HERE.parents[1] / "f1c4p1/p2-results.json").read_bytes())[
                    "slots"
                ]
                path = private / "f1c4-p2" / f"{slot:02}.response"
                assert digest(path.read_bytes()) == entries[slot - 1]["output_sha256"]
                original = json.loads(path.read_bytes())[k][ordinal - 1]
                if k == "assertions":
                    assert original["attribute"] == record["key"]
                    assert original["proposal"] == record["proposal"]
                    assert original["origin"] == record["origin"]
                    owner = next(e for e in packet["occurrences"] if e["id"] == record["owner"])
                    assert owner["archive_ref"][:2] == ["p2", slot - 1]
                    parent = json.loads((private / "f1c4-p2" / f"{slot - 1:02}.json").read_bytes())[
                        "result"
                    ]["equipment"]
                    assert digest(wire(parent)) == entries[slot - 1]["parent_sha256"]
                    assert original["owner_mode"] == record["owner_mode"]
                    assert original["owner_refs"] == [parent[owner["archive_ref"][2] - 1]["ref"]]
                    assert original["condition"] == record["condition"]
                else:
                    assert original["type"] == record["type"] and original["tag"] == record["tag"]
            else:
                entries = json.loads((HERE.parents[1] / "f1c4g1/g2_results.json").read_bytes())[
                    "slots"
                ]
                path = private / "f1c4-g2" / f"{slot:02}.result"
                result = json.loads(path.read_bytes())["result"]
                assert digest(wire(result)) == entries[slot - 1]["result_sha256"]
                original = result["equipment"][ordinal - 1]
                assert original["type"] == record["type"] and original["tag"] == record["tag"]


def freeze(source_dirs, private):
    packets = load("packets.json")
    gold = load("gold.json")
    slots = []
    baselines = {}
    for p in packets:
        verify_packet(p, source_dirs, private)
        raw = wire(provider_body(p))
        if len(raw) > 128 * 1024:
            raise ValueError("Packet body exceeds byte budget")
        slots.append(
            {
                "slot": p["id"],
                "cohort": p["cohort"],
                "source_sha256": p["pdf_sha256"],
                "pages": sorted({w["page"] for w in p["witnesses"]}),
                "body_sha256": digest(raw),
                "body_bytes": len(raw),
            }
        )
        result = reduce(p, deterministic(p))
        rows = score(p, gold[p["id"]], result)
        baselines[p["id"]] = {"result": result, "scores": rows, "summary": summary(rows)}
    return {
        "version": "f1-c4-autonomous-preflight-v1",
        "endpoint": "https://api.openai.com/v1/responses",
        "model": "gpt-6-luna",
        "service_tier": "default",
        "reasoning_effort": "medium",
        "timeout_seconds": 180,
        "max_context_tokens_per_call": 1050000,
        "max_output_tokens_per_call": 16384,
        "retries": 0,
        "max_paid_admissions": 6,
        "strict_order": True,
        "manifest_sha256": {
            name: digest((HERE / name).read_bytes())
            for name in (
                "packets.json",
                "gold.json",
                "prompt.txt",
                "harness.py",
                "preflight.py",
                "gates.json",
            )
        },
        "tariff": {"reserved_per_call_usd": "0.537288", "proposed_hard_cap_usd": "3.35"},
        "slots": slots,
    }, baselines


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("source_dirs", type=Path, nargs="+")
    args = parser.parse_args()
    manifest, baseline = freeze(args.source_dirs, args.archive)
    print(json.dumps({"manifest": manifest, "baseline": baseline}, indent=2))
