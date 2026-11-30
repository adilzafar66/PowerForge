"""Build and verify the G2 authorization matrix offline. Contains no provider dispatch."""

import base64
import json
import sys
from pathlib import Path

import pymupdf
from inventory import recognition_body
from live_driver import Campaign
from preflight import digest, encoded, frozen_sources

HERE = Path(__file__).resolve().parent
MAX_PAGES = 17
BODY_LIMIT = 16 * 1024 * 1024
ENDPOINT = "https://api.openai.com/v1/responses"


def build(private, archive, directories):
    old_gold, cases, images, sources, _ = frozen_sources(private, archive, directories)
    file = next(
        folder / "schneider-drawings.pdf"
        for folder in directories
        if (folder / "schneider-drawings.pdf").is_file()
    )
    raw = file.read_bytes()
    source_hash = digest(raw)
    pages = []
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        if len(pdf) != MAX_PAGES:
            raise ValueError("Unexpected full-document page count")
        for number, page in enumerate(pdf, 1):
            key = f"S{number:02}"
            scale = 2200 / max(page.rect.width, page.rect.height)
            pix = page.get_pixmap(
                matrix=pymupdf.Matrix(scale, scale),
                colorspace=pymupdf.csRGB,
                alpha=False,
                annots=True,
            )
            png = pix.tobytes("png")
            images[key] = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
            sources[key] = {
                "pdf": file.name,
                "page": number,
                "pdf_sha256": source_hash,
                "image_sha256": digest(png),
                "image_bytes": len(png),
                "pixels": [pix.width, pix.height],
            }
            pages.append(key)
    documents = {name: cases[name]["pages"] for name in ("Simson", "Schneider", "Siemens")} | {
        "Schneider-package": pages
    }
    pins = {
        name: {
            "pdf_sha256": sources[ids[0]]["pdf_sha256"],
            "pages": [{"id": key, **sources[key]} for key in ids],
        }
        for name, ids in documents.items()
    }
    for document in pins.values():
        entries = document["pages"]
        filename = entries[0]["pdf"]
        path = next(folder / filename for folder in directories if (folder / filename).is_file())
        with pymupdf.open(path) as pdf:
            if [page["page"] for page in entries] != list(range(1, len(pdf) + 1)) or any(
                page["pdf"] != filename or page["pdf_sha256"] != document["pdf_sha256"]
                for page in entries
            ):
                raise ValueError("G2 requires exact ordered complete PDFs")
    requests, slots = {}, []
    for name, ids in documents.items():
        for global_scope, scope in [(True, ids), *((False, [page]) for page in ids)]:
            arm = "global" if global_scope else "page"
            slot = f"{name}:{arm}:{'+'.join(scope) if not global_scope else 'all'}"
            request = recognition_body(
                scope,
                images,
                global_scope=global_scope,
                max_pages=MAX_PAGES,
                max_body_bytes=BODY_LIMIT,
            )
            wire = encoded(request)
            requests[slot] = wire
            slots.append(
                {
                    "slot": slot,
                    "document": name,
                    "arm": arm,
                    "pages": scope,
                    "manifest_sha256": digest(encoded(pins[name])),
                    "body_sha256": digest(wire),
                    "body_bytes": len(wire),
                }
            )
    return {
        "version": "f1-c4-g2-preflight-v1",
        "endpoint": ENDPOINT,
        "model": "gpt-6-luna",
        "service_tier": "default",
        "reasoning_effort": "medium",
        "max_output_tokens_per_call": 16384,
        "max_context_tokens_per_call": 1050000,
        "timeout_seconds": 180,
        "retries": 0,
        "max_paid_admissions": len(slots),
        "strict_order": True,
        "full_package_renderer": {
            "engine": "MuPDF",
            "python_binding": pymupdf.VersionBind,
            "renderer_version": pymupdf.VersionFitz,
            "long_edge": 2200,
            "colorspace": "RGB",
            "annotations": True,
        },
        "manifest_sha256": {"g2_gold.json": digest((HERE / "g2_gold.json").read_bytes())},
        "old_gold_sha256": digest(old_gold),
        "tariff": {
            "basis": "GPT-6 Luna Standard, no regional surcharge; verify again before live",
            "reserved_per_call_usd": "0.537288",
            "proposed_hard_cap_usd": "13.75",
        },
        "documents": pins,
        "slots": slots,
    }, requests


def verified_matrix(matrix_path, private, archive, directories):
    matrix, requests = build(private, archive, directories)
    if matrix != json.loads(matrix_path.read_bytes()):
        raise ValueError("Frozen G2 document, page, image or body drift")
    return requests


def reserve_verified(campaign: Campaign, slot, wire, dispatch_id, *, endpoint, method):
    """Reserve the exact submitted bytes immediately before a future transport send."""
    spec = campaign.slots[slot]
    document = campaign.matrix["documents"][spec["document"]]
    if endpoint != campaign.matrix["endpoint"] or method != "POST":
        raise ValueError("Provider endpoint or method differs")
    if digest(encoded(document)) != spec["manifest_sha256"] or digest(wire) != spec["body_sha256"]:
        raise ValueError("Document or request receipt differs")
    expected = (
        [page["id"] for page in document["pages"]] if spec["arm"] == "global" else spec["pages"]
    )
    items = json.loads(wire)["input"][0]["content"][1:]
    if len(items) != 2 * len(expected):
        raise ValueError("Wrong ordered page count")
    pins = {page["id"]: page for page in document["pages"]}
    for page, label, image in zip(expected, items[::2], items[1::2], strict=True):
        if (
            label != {"type": "input_text", "text": page}
            or image["type"] != "input_image"
            or image["detail"] != "high"
            or not image["image_url"].startswith("data:image/png;base64,")
            or digest(base64.b64decode(image["image_url"].split(",", 1)[1], validate=True))
            != pins[page]["image_sha256"]
        ):
            raise ValueError("Ordered raster receipt differs")
    campaign.reserve(slot, dispatch_id, spec["manifest_sha256"], spec["body_sha256"])


if __name__ == "__main__":
    private, archive, *directories = map(Path, sys.argv[1:])
    print(json.dumps(build(private, archive, directories)[0], indent=2))
