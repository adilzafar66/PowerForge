"""H.9E refined inventory contract and offline qualification previews."""

import argparse
import json
from difflib import unified_diff
from pathlib import Path
from typing import Literal

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_supplement_preview import COUNT_FIELDS
from .contracts import Page, RegistryType, WireModel
from .direct_review import private_destination
from .h9_archive import BODY_MAX, body_with_contract
from .h9_live import check_schema, verify_preview
from .inventory_admission import admit_inventory, rows
from .inventory_live import BINDING as H9D_BINDING
from .inventory_trial import GATE, OUTPUT, REGISTRY_HEADER, TERRA, describe_input, full_output_cost
from .ledger import locked_run, publish, read_json
from .requests import sha
from .review_recovery import completed_payload

REPLACEMENTS = (
    (
        "Read schedules, bills of materials, one-lines, layouts, nameplates and marked selections "
        "together.",
        "Review schedules, bills of materials, equipment specifications, nameplates, summaries, "
        "standalone notes and marked equipment selections. Use populated panel schedules and "
        "equipment tables even when presented on drawing sheets. Do not establish equipment solely "
        "from schematic symbols, wiring diagrams, electrical connections or graphical callouts.",
    ),
    (
        "For each item, record the exact printed equipment tag if established, manufacturer, model "
        "or order code, and distinguishing physical position or electrical phase where visible.",
        "For each item, record the exact printed equipment tag if established and distinguishing "
        "physical position or schedule designation where established.",
    ),
    (
        "Cite the one-based original PDF page and a short source description for each useful "
        "identification, parent, applicable technical or selection source. Describe the relevant "
        "row, heading, symbol, mark or exact wording. Assign a role for what the evidence "
        "establishes for this item.",
        "Identify all original PDF pages containing information relevant to each equipment item, "
        "including its identification, technical specifications, applicable manufacturer data, "
        "project-specific selections and assembly relationships. Provide the one-based original "
        "PDF page number and a concise description of the relevant information on each page.",
    ),
)


class RefinedSource(WireModel):
    page: Page
    description: str


class RefinedItem(WireModel):
    equipment_type: RegistryType
    kind: Literal["individual", "group", "context"]
    scope: Literal["supplied", "reference", "auxiliary", "unresolved"]
    tag: str | None
    position: str | None
    parent_assembly: str | None
    quantity: int | None
    sources: list[RefinedSource]
    uncertainties: list[str]


class RefinedInventory(WireModel):
    equipment: list[RefinedItem]
    unresolved: list[str]


def refined_instructions(original):
    preamble, separator, guidance = original.partition(REGISTRY_HEADER)
    if not separator or not guidance:
        raise ValueError("Missing original registry guide")
    for old, replacement in REPLACEMENTS:
        if preamble.count(old) != 1:
            raise ValueError("Original instruction text differs")
        preamble = preamble.replace(old, replacement, 1)
    return preamble + separator + guidance


def admit_refined(raw, page_count):
    payload = completed_payload(raw)
    if not isinstance(payload, dict) or raw.get("model") != TERRA:
        return {"status": "unavailable", "submitted": None, "admitted": [], "diagnostics": []}
    admitted, issues = admit_inventory(
        payload, page_count, item_contract=RefinedItem, source_contract=RefinedSource
    )
    unresolved = rows(payload, "unresolved")
    if set(payload) != {"equipment", "unresolved"}:
        issues.append({"ordinal": None, "code": "unexpected_inventory_fields"})
    return {
        "status": "partial" if issues else "admitted",
        "submitted": rows(payload, "equipment"),
        "admitted": admitted,
        "unresolved": [note for note in unresolved if isinstance(note, str) and note.strip()],
        "diagnostics": issues,
    }


def pinned_instructions(h9d):
    manifest = read_json(h9d / "manifest.json")
    if manifest["binding"] != H9D_BINDING or identity_hash(manifest["entries"]) != H9D_BINDING:
        raise ValueError("Unexpected H.9D manifest")
    rows = [row for row in manifest["entries"] if row["arm"] == "D"]
    instructions = set()
    for row in rows:
        wire = (h9d / f"D-{row['document']}.json").read_bytes()
        if sha(wire) != row["request_sha256"]:
            raise ValueError("H.9D instruction baseline does not bind")
        instructions.add(json.loads(wire)["instructions"])
    if len(rows) != 3 or len(instructions) != 1:
        raise ValueError("H.9D Terra instructions differ between documents")
    return instructions.pop()


def preview(source, frozen, reproduced, h9d, out):
    original = pinned_instructions(h9d)
    revised = refined_instructions(original)
    schema = RefinedInventory.model_json_schema()
    check_schema(schema)
    out = private_destination(out)
    entries = []
    with locked_run(out):
        for item in verify_preview(source, frozen, reproduced):
            if item.arm != "stage1":
                continue
            body = body_with_contract(
                item.wire, revised, RefinedInventory, "refined_engineering_inventory", OUTPUT
            )
            body["model"] = TERRA
            wire = canonical_json(body).encode()
            count = canonical_json({key: body[key] for key in COUNT_FIELDS if key in body}).encode()
            name = item.entry["document"]
            representation = describe_input(body, len(item.entry["pages"]))
            if len(wire) > BODY_MAX or representation["largest_image_url_bytes"] > BODY_MAX:
                raise ValueError(f"Unchanged source representation exceeds transport gate: {name}")
            (out / f"{name}.json").write_bytes(wire)
            (out / f"{name}-count.json").write_bytes(count)
            entries.append(
                dict(
                    document=name,
                    source_sha256=item.entry["source_sha256"],
                    pages=item.entry["pages"],
                    body_sha256=sha(wire),
                    count_sha256=sha(count),
                    bytes=len(wire),
                    max_input_tokens=GATE,
                    max_output_tokens=OUTPUT,
                    **representation,
                )
            )
        if len(entries) != 8:
            raise ValueError("Expected the eight existing evaluation documents")
        (out / "instructions.txt").write_text(revised)
        (out / "instructions.diff").write_text(
            "".join(
                unified_diff(
                    (original + "\n").splitlines(keepends=True),
                    (revised + "\n").splitlines(keepends=True),
                    fromfile="H.9D instructions",
                    tofile="H.9E instructions",
                )
            )
        )
        publish(out / "response-schema.json", schema)
        publish(
            out / "manifest.json",
            {
                "binding": identity_hash(entries),
                "entries": entries,
                "model": TERRA,
                "instructions_sha256": sha(revised.encode()),
                "generation_limit": 8,
                "count_limit": 8,
                "max_in_flight": 1,
                "retries": 0,
                "reservation_usd": str(8 * full_output_cost(TERRA, GATE)),
            },
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("source", "frozen", "reproduced", "h9d", "out"):
        parser.add_argument(field, type=Path)
    preview(**vars(parser.parse_args()))
