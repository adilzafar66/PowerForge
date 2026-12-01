"""Diagnose selected locator and lexical witness gates using native PDF lines.

This is an independent geometry check. It does not reconstruct the historical
PowerForge prepared/OCR artifacts or change any source-support outcome.
"""

import argparse
import json
from hashlib import sha256
from pathlib import Path

import pymupdf

from powerforge_engineering_model.registry import get_attribute_definition
from powerforge_extraction.evidence_localization import _field_label, _field_witness
from powerforge_extraction.stage_contracts import AdmittedAttributeAssertion

# Identify the source lines before comparing them to the model's cited rectangles.
PROBES = (
    ("D03", 15, "rating plug"),
    ("D03", 18, "catalog number"),
    ("D04", 7, "xd dir. axis synchronous"),
    ("D05", 6, "negative sequence resistance"),
    ("D05", 7, "zero sequence resistance"),
    ("H03", 8, "prospective line isc"),
)


def probe(root, development, holdout):
    pins = {
        row["id"]: row
        for row in json.loads((root / "source-pins.json").read_bytes())["source_pins"]
    }
    results = []
    for case, ordinal, anchor in PROBES:
        pin = pins[case]
        path = next(
            p / pin["pdf"]
            for p in (development, holdout, root / "sources")
            if (p / pin["pdf"]).exists()
        )
        if sha256(path.read_bytes()).hexdigest() != pin["pdf_sha256"]:
            raise ValueError(f"{case} original source changed")
        record = json.loads((root / "live" / f"{case}A.settlement.json").read_bytes())
        data = next(x for x in record["result"]["assertions"] if x["ordinal"] == ordinal)
        claim = AdmittedAttributeAssertion.model_validate(data, strict=False)
        ref = claim.definitions[0]
        definition = get_attribute_definition(ref.equipment_type, ref.attribute_key)
        display_name = definition.display_name
        if definition.canonical_unit:
            display_name = display_name.removesuffix(f" ({definition.canonical_unit})")
        labels = set(map(_field_label, (display_name, definition.key, definition.display_name)))
        with pymupdf.open(path) as pdf:
            page = pdf[pin["page"] - 1]
            x, y = page.rect.width, page.rect.height
            lines = []
            for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
                for row in block["lines"]:
                    literal = " ".join(" ".join(s["text"].split()) for s in row["spans"]).strip()
                    if anchor in literal.casefold():
                        lines.append((pymupdf.Rect(row["bbox"]), literal))
            regions = []
            for decision in claim.evidence:
                if decision.locator and decision.locator.region:
                    region = decision.locator.region
                    left, top, width, height = map(
                        float, (region.x, region.y, region.width, region.height)
                    )
                    regions.append(
                        pymupdf.Rect(left * x, top * y, (left + width) * x, (top + height) * y)
                    )
            if not lines:
                raise ValueError(f"{case} source anchor missing from the native-text check")
            results.append(
                {
                    "case": case,
                    "ordinal": ordinal,
                    "attribute": claim.attribute_key,
                    "native_label_lines": len(lines),
                    "one_line_field_outside_geometry_gate": [
                        status[0]
                        for _, literal in lines
                        if (status := _field_witness(claim, literal, labels, definition.value_type))
                        is not None
                    ],
                    "label_intersects_citation": any(
                        region.intersects(box) for region in regions for box, _ in lines
                    ),
                    "label_wholly_inside_citation": any(
                        region.contains(box) for region in regions for box, _ in lines
                    ),
                    "persisted_source_support": claim.source_support,
                }
            )
    return {"version": "f1c6-native-probes-v1", "probes": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("root", "development", "holdout"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    print(json.dumps(probe(args.root, args.development, args.holdout), indent=2))
