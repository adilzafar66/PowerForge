"""Offline Stage 1 previews using the frozen H.9F and H.10E controls."""

import argparse
import json
import tomllib
from pathlib import Path

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_supplement_preview import COUNT_FIELDS
from .direct_review import document_content, preflight_profile, private_destination
from .h9_archive import BODY_MAX
from .h10d_preflight import OVERRIDES, PROMPT, reopen_control, variants
from .inventory_trial import GATE, OUTPUT, TERRA, describe_input, full_output_cost
from .ledger import locked_run, publish, read_json, unique_keys
from .requests import estimate_text, sha

CONTROL = "mv_transformer_delta"
EXTRACTION_CONTROL = f"{CONTROL}-01"
LOW_BINDING = "d02bce0352507353914ceb43a1d7e072088caa3a9be5cf8f7873483b82637fd3"
EXTRACTION_BINDING = "7b35fe31bc34844085fb29305da7c96234c7a015e2195c968272d0ac372a3fcf"


def count_wire(body):
    return canonical_json({key: body[key] for key in COUNT_FIELDS}).encode()


def recognition_body(template, pdf):
    content, pages = document_content(pdf, preflight_profile())
    if content[0] != template["input"][0]["content"][0]:
        raise ValueError("The original numbered-page input preamble differs")
    return template | {"input": [{"role": "user", "content": content}]}, pages


def verify_controls(source, private):
    low = private / "r13h9f" / "live"
    high = private / "r13h9e" / "previews"
    receipt = read_json(low / CONTROL / "attempt.json")
    pins = read_json(low / "started.json")["requests"]
    archived = (low / CONTROL / "request.json").read_bytes()
    template = json.loads(archived, object_pairs_hook=unique_keys)
    high_body = read_json(high / f"{CONTROL}.json")
    regenerated, _ = recognition_body(template, (source / f"{CONTROL}.pdf").read_bytes())
    if (
        identity_hash([row["entry"] for row in pins]) != LOW_BINDING
        or archived != canonical_json(high_body | {"reasoning": {"effort": "low"}}).encode()
        or archived != canonical_json(regenerated).encode()
        or sha(archived) != receipt["request_sha256"]
        or count_wire(template) != (low / CONTROL / "count-request.json").read_bytes()
        or sha(count_wire(template)) != receipt["count_sha256"]
    ):
        raise ValueError("H.9F recognition control did not reproduce")
    h10c = read_json(private / "r13h10c" / "qualification" / "manifest.json")
    entry = next(row for row in h10c["entries"] if row["key"] == EXTRACTION_CONTROL)
    control, _ = reopen_control(private, entry)
    combined = variants(
        control,
        entry["subject"]["equipment_type"],
        PROMPT.read_text(),
        tomllib.loads(OVERRIDES.read_text()),
    )["C"]
    terra = combined | {"model": TERRA, "reasoning": {"effort": "low"}}
    live = private / "r13h10e" / "live" / EXTRACTION_CONTROL
    extraction_receipt = read_json(live / "attempt.json")
    h10e = read_json(private / "r13h10e" / "previews" / "manifest.json")
    if (
        h10e["binding"] != EXTRACTION_BINDING
        or identity_hash({k: v for k, v in h10e.items() if k != "binding"}) != EXTRACTION_BINDING
        or canonical_json(terra).encode() != (live / "request.json").read_bytes()
        or sha(canonical_json(terra).encode()) != extraction_receipt["request_sha256"]
        or count_wire(terra) != (live / "count-request.json").read_bytes()
        or sha(count_wire(terra)) != extraction_receipt["count_sha256"]
    ):
        raise ValueError("H.10E extraction control did not reproduce")
    return template, {
        "recognition_sha256": receipt["request_sha256"],
        "extraction_sha256": extraction_receipt["request_sha256"],
    }


def prepare(source, private, inputs, output):
    # The source list contains only approved file bindings, never reference observations.
    rows = read_json(inputs)
    if not rows or len({row["filename"] for row in rows}) != len(rows):
        raise ValueError("Expected distinct source bindings")
    template, controls = verify_controls(source, private)
    entries, files = [], []
    for row in rows:
        filename = row["filename"]
        if (
            set(row) != {"filename", "page_count", "sha256"}
            or Path(filename).name != filename
            or not filename.endswith(".pdf")
        ):
            raise ValueError("Expected a source-only PDF binding")
        pdf = (source / filename).read_bytes()
        if sha(pdf) != row["sha256"]:
            raise ValueError("Bound source PDF differs")
        body, pages = recognition_body(template, pdf)
        if len(pages) != row["page_count"]:
            raise ValueError("Bound source page count differs")
        material = describe_input(body, len(pages))
        wire = canonical_json(body).encode()
        count = count_wire(body)
        if len(wire) > BODY_MAX:
            raise ValueError("Complete request exceeds existing transport gate")
        content = body["input"][0]["content"]
        estimated_text = estimate_text(
            "\n".join(
                [
                    body["instructions"],
                    canonical_json(body["text"]),
                    *(part["text"] for part in content if part["type"] == "input_text"),
                ]
            ).encode()
        ) + 64 * len(content)
        files.append((Path(filename).stem, wire, count))
        entries.append(
            row
            | material
            | {
                "body_sha256": sha(wire),
                "count_sha256": sha(count),
                "bytes": len(wire),
                "estimated_input_tokens": [
                    estimated_text + multiplier * material["reference_patches"]
                    for multiplier in (1, 2)
                ],
                "pages": pages,
            }
        )
    allowed = {
        "entries": entries,
        "controls": controls,
        "model": TERRA,
        "reasoning": "low",
        "max_input_tokens": GATE,
        "max_output_tokens": OUTPUT,
        "max_in_flight": 1,
        "retries": 0,
        "maximum_counts": len(entries),
        "maximum_generations": len(entries),
        "maximum_reservation_usd": str(len(entries) * full_output_cost(TERRA, GATE)),
        "requires_live_approval": True,
    }
    target = private_destination(output)
    with locked_run(target):
        if any(path.name != ".lock" for path in target.iterdir()):
            raise ValueError("Use a fresh preview directory")
        for name, wire, count in files:
            (target / f"{name}.json").write_bytes(wire)
            (target / f"{name}-count.json").write_bytes(count)
        publish(target / "manifest.json", allowed | {"binding": identity_hash(allowed)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "private", "inputs", "output"):
        parser.add_argument(name, type=Path)
    prepare(**vars(parser.parse_args()))
