"""Freeze the seven image-only C3 comparison requests without provider transport."""

import argparse
import base64
import json
from pathlib import Path

from investigation_a import HERE, checked_gold, digest

from powerforge_extraction.provider_body import encoded_body


def prepare(source_dir, rasters, c3, private):
    previous, _, gold_sha = checked_gold(source_dir)
    c_manifest = json.loads((HERE / "c-preflight.json").read_bytes())
    original = c_manifest["requests"]["C3"]
    if digest(c3) != original["body_sha256"] or gold_sha != c_manifest["gold_sha256"]:
        raise ValueError("C3 request or revised gold differs from the approved campaign")
    control = json.loads(c3)
    image = control["input"][0]["content"][0]
    f1b_manifest = (HERE.parent / "f1b" / "preflight.json").read_bytes()
    source_pins = {
        (row["pdf"], row["page"]): row["arms"]["positioned_only"]["image_sha256"]
        for row in json.loads(f1b_manifest)
        if row["split"] == "development"
    }
    rows = []
    for doc in previous.development:
        for page in doc.pages:
            number = page.pdf_page
            png = (rasters / f"{doc.sha256}-{number}.png").read_bytes()
            sha = digest(png)
            if sha != source_pins[doc.pdf, number]:
                raise ValueError("Raster differs from the verified historical source")
            content = image | {
                "image_url": "data:image/png;base64," + base64.b64encode(png).decode()
            }
            body = encoded_body(control | {"input": [{"role": "user", "content": [content]}]})
            if doc.pdf == c_manifest["pdf"] and body != c3:
                raise ValueError("Schneider request is not byte-identical to C3")
            (private / f"{Path(doc.pdf).stem}-{number}-C3.json").write_bytes(body)
            rows.append(
                {
                    "pdf": doc.pdf,
                    "pdf_page": number,
                    "pdf_sha256": doc.sha256,
                    "image_sha256": sha,
                    "body_sha256": digest(body),
                    "body_bytes": len(body),
                }
            )
    return {
        "version": "f1b3-c-c-preflight-v1",
        "gold_sha256": gold_sha,
        "historical_raster_manifest_sha256": digest(f1b_manifest),
        "instructions": control["instructions"],
        "prompt_sha256": original["prompt_sha256"],
        "format": control["text"]["format"],
        "schema_sha256": original["schema_sha256"],
        "model": control["model"],
        "service_tier": control["service_tier"],
        "max_output_tokens": control["max_output_tokens"],
        "timeout_seconds": 100,
        "provider_calls": 0,
        "max_calls": 7,
        "retries": 0,
        "hard_cap_usd": "3.85",
        "pages": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for label in ("source_dir", "rasters", "c3", "private", "manifest"):
        parser.add_argument(label, type=Path)
    args = parser.parse_args()
    args.private.mkdir(mode=0o700, exist_ok=True)
    if args.private.is_symlink() or args.private.stat().st_mode & 0o077:
        raise ValueError("Private review directory required")
    result = prepare(args.source_dir, args.rasters, args.c3.read_bytes(), args.private)
    args.manifest.write_text(json.dumps(result, indent=2) + "\n")
