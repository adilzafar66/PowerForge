"""Draw retained F1-C6 provider rectangles over the exact pinned analysis rasters."""

import argparse
import json
import sqlite3
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

CASES = {
    "F03": (10, "Schneider JGL36250 | UL interrupting rating", (0.03, 0.40, 0.88, 0.51)),
    "F02": (61, "STAMFORD S1L2-J | Open-circuit field time constant", (0.10, 0.75, 0.89, 0.88)),
    "F01": (14, "ABB Baldor-Reliance | Typical full-load current", (0.035, 0.64, 0.96, 0.86)),
}
COLORS = [(206, 51, 52), (101, 56, 187)]


def digest(data):
    return sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def locator_regions(items):
    return [item["region"] for item in items if item and item["region"] is not None]


def saved_regions(archive, case, assertion_ordinal):
    slot = case + "A"
    output = (archive / f"{slot}.output").read_bytes()
    settlement = read(archive / f"{slot}.settlement.json")
    if digest(output) != settlement["audit_sha256"]:
        raise ValueError(f"{slot}: audit hash mismatch")
    ref = f"attribute-{assertion_ordinal}"
    claim = next(row for row in settlement["result"]["assertions"] if row["local_ref"] == ref)
    candidate = next(row for row in settlement["candidates"] if row["local_ref"] == ref)
    rows = sorted(
        (
            row
            for row in settlement["extraction_evidence"]
            if row["candidate_id"] == candidate["id"] and row["role"] == "ATTRIBUTE"
        ),
        key=lambda row: row["ordinal"],
    )
    original = json.loads(output)["assertions"][assertion_ordinal - 1]
    raw_boxes = locator_regions(original["evidence"])
    admitted_boxes = locator_regions([row["locator"] for row in claim["evidence"]])
    published_boxes = locator_regions(rows)
    if not raw_boxes or raw_boxes != admitted_boxes or admitted_boxes != published_boxes:
        raise ValueError(f"{slot}/{ref}: raw, admitted and published locators differ")
    if len({row["page_image_id"] for row in rows}) != 1 or any(
        row["document_page_id"] != candidate["document_page_id"] for row in rows
    ):
        raise ValueError(f"{slot}/{ref}: inconsistent evidence page binding")
    return claim, candidate, rows, raw_boxes


def pixel_edges(region, width, height):
    x, y, w, h = (Decimal(region[key]) for key in ("x", "y", "width", "height"))
    return [x * width, y * height, (x + w) * width, (y + h) * height]


def render(archive, images, output):
    matrix_path = archive / "validation-matrix.json"
    frozen = Path(__file__).resolve().parent.parent / "f1c6/validation-matrix.json"
    if matrix_path.read_bytes() != frozen.read_bytes():
        raise ValueError("Archived matrix differs from the frozen matrix")
    matrix = read(matrix_path)
    with sqlite3.connect(
        f"{(archive / 'dispatch.sqlite').resolve().as_uri()}?mode=ro", uri=True
    ) as ledger:
        dispatches = {
            slot: (receipt, wire, state)
            for slot, receipt, wire, state in ledger.execute(
                "SELECT slot, request_hash, wire_hash, state FROM dispatch"
            )
        }
    result = {}
    for case, (ordinal, title, crop) in CASES.items():
        slot = case + "A"
        pin = next(row for row in matrix["slots"] if row["slot"] == slot)
        request_hash = read(archive / f"{slot}.request-pin.json")["body_sha256"]
        if dispatches[slot] != (request_hash, request_hash, "settled"):
            raise ValueError(f"{slot}: settled request binding differs from its receipt")
        path = images / f"{case}-pinned.png"
        if (digest(path.read_bytes()), path.stat().st_size) != (
            pin["image_sha256"],
            pin["image_bytes"],
        ):
            raise ValueError(f"{case}: pinned image verification failed")
        with Image.open(path) as original:
            image = original.convert("RGB")
        if list(image.size) != pin["dimensions"]:
            raise ValueError(f"{case}: pinned dimensions changed")
        w, h = image.size
        claim, candidate, rows, regions = saved_regions(archive, case, ordinal)
        edges = [pixel_edges(region, w, h) for region in regions]
        draw = ImageDraw.Draw(image)
        for i, coords in enumerate(edges):
            # Render border on the extent. Source and unrounded edges remain separate.
            draw.rectangle(tuple(map(round, coords)), outline=COLORS[i], width=3)
        left, top, right, bottom = crop
        detail = image.crop((round(left * w), round(top * h), round(right * w), round(bottom * h)))
        heading = f"{case} / {claim['local_ref']}  |  {title}"
        proposal = claim["proposal"]
        value = f"{proposal['value']} {proposal['unit']}  |  {claim['condition']}"
        for kind, visual in (("full", image), ("detail", detail)):
            band = Image.new("RGB", (visual.width, visual.height + 115), "#f0f4fa")
            band.paste(visual, (0, 115))
            draw = ImageDraw.Draw(band)
            draw.text((18, 11), heading, fill="#172d48", font=ImageFont.load_default(size=25))
            draw.text((18, 47), value, fill="#172d48", font=ImageFont.load_default(size=20))
            for i, _ in enumerate(edges):
                x = 18 + i * 207
                draw.rectangle((x, 82, x + 15, 97), fill=COLORS[i])
                draw.text(
                    (x + 24, 78),
                    f"Provider locator {i + 1}",
                    fill="#172d48",
                    font=ImageFont.load_default(size=18),
                )
            band.save(output / f"{case}-{kind}.png")
        result[case] = {
            "assertion": claim["local_ref"],
            "candidate_ordinal": candidate["ordinal"],
            "dimensions": [w, h],
            "image_sha256": pin["image_sha256"],
            "regions": regions,
            "pixel_edges": [[str(n) for n in coords] for coords in edges],
            "localization": [row["localization"] for row in rows],
            "source_support": claim["source_support"],
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "images", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(render(args.archive, args.images, args.output), indent=2))
