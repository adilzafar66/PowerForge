"""Offline preparation for the four-arm whole-document recognition comparison."""

import argparse
import base64
import json
from collections import Counter
from decimal import Decimal
from io import BytesIO
from math import ceil
from pathlib import Path
from typing import Literal

from PIL import Image

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_supplement_preview import COUNT_FIELDS
from .contracts import Page, RegistryType, WireModel
from .direct_review import private_destination
from .h9_archive import BODY_MAX, body_with_contract
from .h9_live import LUNA, check_schema, verify_live, verify_preview
from .ledger import locked_run, publish, read_json, unique_keys
from .multidocument import Request, admit_review, review_input_gate
from .multidocument_scoring import verified_attempt, verify_admission
from .requests import estimate_text, sha

TERRA = "gpt-6.1-terra"
DOCUMENTS = ("dist_drawings_schneider", "mv_transformer_triton", "ups_mixed_drawings")
PROMPT = Path(__file__).parent / "prompts" / "inventory_review.txt"
GATE = 200_000
OUTPUT = 32_768
CEILING = Decimal("1.21")
RATES = {LUNA: (Decimal("0.10"), Decimal("0.50")), TERRA: (Decimal("1"), Decimal("5"))}
REGISTRY_HEADER = "\n\nRegistry guidance:\n"


class Source(WireModel):
    page: Page
    role: Literal["identification", "technical", "selection", "parent"]
    description: str


class Item(WireModel):
    equipment_type: RegistryType
    kind: Literal["individual", "group", "context"]
    scope: Literal["supplied", "reference", "auxiliary", "unresolved"]
    tag: str | None
    manufacturer: str | None
    model_or_code: str | None
    position: str | None
    phase: str | None
    parent_assembly: str | None
    quantity: int | None
    sources: list[Source]
    uncertainties: list[str]


class Inventory(WireModel):
    equipment: list[Item]
    unresolved: list[str]


def instructions(control):
    # Reuse the exact current recognition descriptions and type set. Omit attribute names.
    preamble, guide = control.split(REGISTRY_HEADER, 1)
    if not preamble:
        raise ValueError("Missing pinned control instructions")
    definitions = {row["type"]: row["description"] for row in json.loads(guide)}
    lines = [f"{kind}: {description}" for kind, description in definitions.items()]
    return (
        PROMPT.read_text().strip()
        + REGISTRY_HEADER
        + "\n".join(lines)
        + "\nOTHER: Unclassified or contextual equipment. Keep its eligibility unresolved."
    )


def arm_bodies(control, historical):
    body = json.loads(control, object_pairs_hook=unique_keys)
    earlier = json.loads(historical, object_pairs_hook=unique_keys)
    design_fields = {"instructions", "text"}
    if {key: val for key, val in body.items() if key not in design_fields} != {
        key: val for key, val in earlier.items() if key not in design_fields
    } or body["instructions"].split(REGISTRY_HEADER, 1)[1] != earlier["instructions"].split(
        REGISTRY_HEADER, 1
    )[1]:
        raise ValueError(
            "Historical controls differ in source representation, settings or registry"
        )
    simple = body_with_contract(
        control, instructions(body["instructions"]), Inventory, "engineering_inventory", OUTPUT
    )
    check_schema(simple["text"]["format"]["schema"])
    return {
        "A": control,
        "B": historical,
        "C": canonical_json(simple).encode(),
        "D": canonical_json(simple | {"model": TERRA}).encode(),
    }


def full_output_cost(model, input_tokens):
    if not 0 < input_tokens <= GATE:
        raise ValueError("Input exceeds the short-context trial gate")
    rate_in, rate_out = RATES[model]
    return (rate_in * input_tokens + rate_out * OUTPUT) / 1_000_000


def describe_input(body, pages):
    content = body["input"][0]["content"]
    if len(content) != 1 + pages * 2:
        raise ValueError("Whole-document page pairs are incomplete")
    dimensions = Counter()
    native = []
    patches, largest_image = 0, 0
    for page in range(1, pages + 1):
        text, image = content[2 * page - 1 : 2 * page + 1]
        heading = f"Original PDF page {page} of {pages}.\nNative PDF text follows:\n"
        prefix = "data:image/webp;base64,"
        if (
            text["type"] != "input_text"
            or not text["text"].startswith(heading)
            or image["type"] != "input_image"
            or image["detail"] != "original"
            or not image["image_url"].startswith(prefix)
        ):
            raise ValueError("Expected the pinned numbered WebP and native text pair")
        native.append(text["text"].removeprefix(heading))
        file = base64.b64decode(image["image_url"].removeprefix(prefix), validate=True)
        largest_image = max(largest_image, len(image["image_url"]))
        with Image.open(BytesIO(file)) as item:
            if item.format != "WEBP" or not 1152 <= max(item.size) <= 1153:
                raise ValueError("Unexpected whole-document image representation")
            width, height = item.size
        dimensions[(width, height)] += 1
        patches += ceil(width / 32) * ceil(height / 32)
    return {
        "page_input_sha256": identity_hash(content),
        "image_dimensions": [[*size, n] for size, n in sorted(dimensions.items())],
        "reference_patches": patches,
        "largest_image_url_bytes": largest_image,
        "native_pages_nonblank": sum(bool(text.strip()) for text in native),
        "native_pages_with_control_characters": sum(
            any(ord(char) < 32 and char not in "\t\r\n" for char in text) for text in native
        ),
        "native_text_bytes": sum(len(text.encode()) for text in native),
    }


def preview(source, frozen, reproduced, live, h4, out):
    pins = verify_preview(source, frozen, reproduced)
    receipts, _ = verify_live(pins, live)
    by_key = {row["key"]: row for row in receipts}
    h4_receipts = {
        row["document"]: row["review"] for row in read_json(h4 / "live" / "results.json")
    }
    manifest = []
    out = private_destination(out)
    with locked_run(out):
        for item in pins:
            name = item.entry["document"]
            if item.arm != "stage1" or name not in DOCUMENTS:
                continue
            receipt = by_key[item.key]
            archive = live / item.key
            if (archive / "request.json").read_bytes() != item.wire:
                raise ValueError("Archived control is a different request")
            original = json.loads(item.wire)
            pages = len(item.entry["pages"])
            representation = describe_input(original, pages)
            earlier = h4_receipts[name]
            h4_preview, h4_live = h4 / "previews" / name, h4 / "live" / name / "review"
            original_h4 = (h4_preview / "request.json").read_bytes()
            manifest_h4 = read_json(h4_preview / "manifest.json")
            if (
                manifest_h4["source_sha256"] != item.entry["source_sha256"]
                or manifest_h4["body_sha256"] != sha(original_h4)
                or manifest_h4["page_count"] != pages
            ):
                raise ValueError("H.4 archive is not bound to the same source")
            raw_h4 = verified_attempt(
                h4_live, Request(original_h4, review_input_gate(name)), earlier
            )
            verify_admission(
                h4_live, admit_review(manifest_h4, raw_h4, earlier["latency_ms"]), earlier
            )
            for arm, wire in arm_bodies(item.wire, original_h4).items():
                body = json.loads(wire)
                if (
                    body["input"] != original["input"]
                    or body["reasoning"] != {"effort": "high"}
                    or body["prompt_cache_options"] != {"mode": "explicit"}
                    or body["max_output_tokens"] != OUTPUT
                    or len(wire) > BODY_MAX
                    or representation["largest_image_url_bytes"] > BODY_MAX
                ):
                    raise ValueError("Trial differs from the controlled delivery contract")
                count = canonical_json(
                    {key: body[key] for key in COUNT_FIELDS if key in body}
                ).encode()
                filename = f"{arm}-{name}"
                (out / f"{filename}.json").write_bytes(wire)
                (out / f"{filename}-count.json").write_bytes(count)
                schema = canonical_json(body["text"]["format"]["schema"])
                base = sum(
                    len(part["image_url"])
                    for part in body["input"][0]["content"]
                    if part["type"] == "input_image"
                )
                est = ceil((len(wire) - base) / 3) + 256 + 32 * (2 * pages + 1)
                manifest.append(
                    {
                        "arm": arm,
                        "status": "archived_only" if arm in {"A", "B"} else "proposed",
                        "document": name,
                        "source_sha256": item.entry["source_sha256"],
                        "request_sha256": sha(wire),
                        "count_sha256": sha(count),
                        "request_bytes": len(wire),
                        "pages": pages,
                        "model": body["model"],
                        "max_input_tokens": GATE,
                        "max_output_tokens": OUTPUT,
                        "estimated_input_scenarios": [
                            est + factor * representation["reference_patches"] for factor in (1, 2)
                        ],
                        "instruction_bytes": len(body["instructions"].encode()),
                        "instruction_tokens_estimate": estimate_text(body["instructions"].encode())
                        - estimate_text(b""),
                        "schema_bytes": len(schema.encode()),
                        "schema_tokens_estimate": estimate_text(schema.encode())
                        - estimate_text(b""),
                        "schema_sha256": sha(schema.encode()),
                        **representation,
                        "reservation_usd": str(
                            full_output_cost(body["model"], GATE)
                            if arm in {"C", "D"}
                            else Decimal(0)
                        ),
                        "archived_receipt": {"A": receipt, "B": earlier}.get(arm),
                    }
                )
                (out / f"{arm}-instructions.txt").write_bytes(body["instructions"].encode())
                (out / f"{arm}-schema.json").write_bytes(schema.encode())
        total = sum(Decimal(row["reservation_usd"]) for row in manifest)
        if len(manifest) != 12 or total > CEILING:
            raise ValueError("Unexpected trial inventory or reservation")
        result = {
            "binding": identity_hash(manifest),
            "max_new_generations": 6,
            "max_optional_exact_counts": 6,
            "ceiling_usd": str(CEILING),
            "reservation_usd": str(total),
            "entries": manifest,
        }
        publish(out / "manifest.json", result)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("source", "frozen", "reproduced", "live", "h4", "out"):
        parser.add_argument(field, type=Path)
    preview(**vars(parser.parse_args()))
