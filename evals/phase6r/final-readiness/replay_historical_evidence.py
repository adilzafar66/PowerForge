"""Replay E2 evidence from read-only archives onto byte-identical dispatch rasters."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

from powerforge_document_model.profile import DEFAULT_PROFILE
from powerforge_document_processing.rendering import _render_pdf_page
from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.pinned_sources import rendition_bytes
from powerforge_shared.config import Settings

HERE = Path(__file__).resolve().parent
CASES = {
    "D03": "live",
    "D04": "live",
    "D05": "live",
    "D07": "live-continuation-2",
    "H02": "live-continuation-2",
}
COLORS = ["#d22e42", "#673cb3", "#017c75", "#1459aa"]
# Crop edges in the upright raster. Cropping never changes a locator.
VIEWS = {
    "D03-main": ("D03", (0.06, 0.18, 0.94, 0.35), {"A": [13, 14], "B": [18, 19, 22]}),
    "D04-reactance": ("D04", (0.09, 0.44, 0.998, 0.94), {"A": [8, 19], "B": [9, 15, 20]}),
    "D05-time": ("D05", (0.08, 0.12, 0.97, 0.30), {"A": [3, 4], "B": [6, 7]}),
    "D05-resistance": ("D05", (0.08, 0.22, 0.97, 0.46), {"A": [5, 6, 7], "B": [3, 4, 5]}),
    "D07-breakers": (
        "D07",
        (0.02, 0.21, 0.99, 0.46),
        {"A": [18, 24, 30, 36], "B": [18, 24, 29, 34]},
    ),
    "D07-dc-rating": ("D07", (0.23, 0.83, 1, 0.92), {"A": [45], "B": [41]}),
    "H02-transformer": ("H02", (0.04, 0.58, 0.80, 0.99), {"A": [5, 7, 11], "B": [5, 7, 11]}),
}


def digest(raw):
    return sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def region_key(region):
    return tuple(Decimal(region[key]) for key in ("x", "y", "width", "height"))


def locator_groups(claim):
    yield "ATTRIBUTE", None, claim["evidence"]
    for i, item in enumerate(claim["inputs"], 1):
        yield "CALCULATION_INPUT", i, item["evidence"]


def regions(claim, admitted=False):
    return [
        (role, i, locator["region"])
        for role, i, items in locator_groups(claim)
        for item in items
        if (locator := item["locator"] if admitted else item) and locator["region"]
    ]


def region_bag(items):
    return Counter((role, ordinal, region_key(region)) for role, ordinal, region in items)


def in_bounds(region):
    x, y, width, height = region_key(region)
    return x >= 0 and y >= 0 and width > 0 and height > 0 and x + width <= 1 and y + height <= 1


def assert_replay(archive, ledger_path, case, arm, frozen, original_review):
    box = archive / arm / "audit"
    slot = case + arm
    request = read(box / f"{slot}.request-pin.json")
    raw = (box / f"{slot}.output").read_bytes()
    settled = read(box / f"{slot}.settlement.json")
    parent = read(box / f"{case}R.settlement.json")
    assert digest((box / f"{case}R.output").read_bytes()) == parent["audit_sha256"], slot
    assert digest(raw) == settled["audit_sha256"] and settled["status"] == "COMPLETED", slot
    assert settled["result"]["upstream_hash"] == request["prerequisite_sha256"], slot
    assert identity_hash(parent["result"]) == request["prerequisite_sha256"], slot
    with closing(sqlite3.connect(f"{ledger_path.resolve().as_uri()}?mode=ro", uri=True)) as ledger:
        row = ledger.execute(
            "SELECT request_hash, wire_hash, state FROM dispatch WHERE slot=?", (slot,)
        ).fetchone()
    assert row == (request["body_sha256"], request["body_sha256"], "settled"), slot
    pin = next(row for row in read(archive / "matrix.json")["slots"] if row["slot"] == slot)
    assert (pin["pdf_sha256"], pin["page"], pin["image_sha256"]) == (
        frozen["pdf_sha256"],
        frozen["page"],
        frozen["provider_png_sha256"],
    ), slot

    claims = json.loads(raw)["assertions"]
    assert len(claims) == len(settled["result"]["assertions"]) == len(original_review), slot
    candidates = {row["local_ref"]: row for row in settled["candidates"]}
    palette = []
    for admitted in settled["result"]["assertions"]:
        ref = admitted["local_ref"]
        original = claims[admitted["ordinal"] - 1]
        previous = original_review[admitted["ordinal"] - 1]
        assert previous["assertion_ref"] == ref and previous["audit_sha256"] == digest(raw), ref
        candidate = candidates[ref]
        published = [
            row for row in settled["extraction_evidence"] if row["candidate_id"] == candidate["id"]
        ]
        normalized = regions(original)
        valid = [item for item in normalized if in_bounds(item[2])]
        invalid = [item for item in normalized if not in_bounds(item[2])]
        stored = [
            (row["role"], row["input_ordinal"], row["region"]) for row in published if row["region"]
        ]
        assert region_bag(valid) == region_bag(regions(admitted, True)), (slot, ref)
        assert region_bag(valid) == region_bag(stored), (slot, ref)
        if invalid:
            assert sum(
                row["reason_code"] == "invalid_attribute_locator" and row["region"] is None
                for row in published
            ) == len(invalid), (slot, ref)
        assert all(row["document_page_id"] == candidate["document_page_id"] for row in published)
        palette.append(
            {
                "assertion_ref": ref,
                "original": original,
                "admitted": admitted,
                "published_evidence": published,
                "historical_evidence_verdict": previous["evidence"],
                "owner_links": previous["owner_links"],
                "regions": normalized,
                "invalid_regions": invalid,
            }
        )
    image_ids = {
        row["page_image_id"]
        for item in palette
        for row in item["published_evidence"]
        if row["region"]
    }
    assert len(image_ids) == 1, slot
    return {"request": request, "audit_sha256": digest(raw), "assertions": palette}


def overlay(path, png, case, arm, ordinals, bounds, replay):
    with Image.open(png) as original:
        image = original.convert("RGB")
    width, height = image.size
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=18)
    crop_edges = tuple(
        round(fraction * size)
        for fraction, size in zip(bounds, (width, height, width, height), strict=True)
    )
    marks = {}
    lines = []
    for n, ordinal in enumerate(ordinals):
        item = replay["assertions"][ordinal - 1]
        color = COLORS[n]
        for j, (_, _, region) in enumerate(item["regions"], 1):
            x, y, w, h = region_key(region)
            edges = tuple(map(round, (x * width, y * height, (x + w) * width, (y + h) * height)))
            marks.setdefault(edges, []).append((f"{arm}{ordinal}.{j}", color))
        assertion = item["admitted"]
        value = assertion["proposal"] or assertion["source"] or {}
        printed = value.get("value", value.get("expression", ""))
        unit = (value.get("unit") or "").replace("Ω", "ohm")
        invalid = "  [out of bounds]" if item["invalid_regions"] else ""
        label = f"{arm}{ordinal}  {assertion['attribute_key']}  {printed} {unit}{invalid}"
        lines.append((label.rstrip(), color))
    for edges, labels in marks.items():
        color = labels[0][1]
        label = "/".join(ref for ref, _ in labels)
        label_width = round(draw.textlength(label, font=font))
        px = edges[2] + 6
        if px + label_width >= crop_edges[2]:
            px = max(crop_edges[0] + 3, edges[0] - label_width - 6)
        draw.rectangle(edges, outline=color, width=3)
        draw.text((px, edges[1]), label, font=font, fill=color, stroke_width=2, stroke_fill="white")
    crop = image.crop(crop_edges)
    header = 34 + 26 * len(lines)
    sheet = Image.new("RGB", (crop.width, crop.height + header), "#f4f6fb")
    sheet.paste(crop, (0, header))
    draw = ImageDraw.Draw(sheet)
    draw.text((12, 7), f"{case} · Arm {arm} · Original regions", font=font, fill="#202b43")
    for j, (line, color) in enumerate(lines):
        draw.text((12, 34 + 26 * j), line, font=font, fill=color)
    sheet.save(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_e2_root", type=Path)
    parser.add_argument("private_output", type=Path)
    parser.add_argument("source_directories", nargs="+", type=Path)
    args = parser.parse_args()
    archive_root = args.private_e2_root / "e2-run"
    stages = read(HERE.parent / "stage2-e1/historical-pages.json")
    keys = read(archive_root / "live-eaton-continuation/engineering-review/unblinding-key.json")
    reviews = read(args.private_e2_root / "e3/e3-r-adjudications.json")
    profile = extraction_profile(Settings(_env_file=None, extraction_max_attempts=1))
    output = args.private_output
    output.mkdir(mode=0o700, exist_ok=False)
    bundle = {}
    for case, run in CASES.items():
        pin = next(page for page in stages["pages"] if page["id"] == case)
        paths = (directory / pin["pdf"] for directory in args.source_directories)
        source = next(
            path
            for path in paths
            if path.is_file() and digest(path.read_bytes()) == pin["pdf_sha256"]
        )
        with pymupdf.open(source) as document:
            page = document[pin["page"] - 1]
            raster = _render_pdf_page(page, pin["page"], DEFAULT_PROFILE)
            geometry = {"rotation": page.rotation, "cropbox": list(page.cropbox)}
        assert digest(raster.analysis_png) == pin["analysis_png_sha256"], case
        exact = rendition_bytes(raster.analysis_png, profile)
        assert digest(exact) == pin["provider_png_sha256"], case
        assert [raster.width_px, raster.height_px] == pin["dimensions"], case
        raster_path = output / f"{case}-pinned.png"
        raster_path.write_bytes(exact)
        bundle[case] = {
            "provider_image_sha256": digest(exact),
            "source_sha256": pin["pdf_sha256"],
            "dimensions": pin["dimensions"],
            **geometry,
            "arms": {
                arm: assert_replay(
                    archive_root / run,
                    archive_root / "live-eaton-continuation/dispatch.sqlite",
                    case,
                    arm,
                    pin,
                    reviews[case]["arms"][keys[arm]]["claims"],
                )
                for arm in "AB"
            },
        }
    for name, (case, crop, pairs) in VIEWS.items():
        for arm, ordinals in pairs.items():
            overlay(
                output / f"{name}-{arm}.png",
                output / f"{case}-pinned.png",
                case,
                arm,
                ordinals,
                crop,
                bundle[case]["arms"][arm],
            )
    (output / "replay.json").write_text(json.dumps(bundle, indent=2) + "\n")
    for case, result in bundle.items():
        arms = result["arms"]
        print(
            case,
            result["dimensions"],
            *(
                (
                    arm,
                    len(arms[arm]["assertions"]),
                    sum(len(row["regions"]) for row in arms[arm]["assertions"]),
                )
                for arm in "AB"
            ),
        )


if __name__ == "__main__":
    main()
