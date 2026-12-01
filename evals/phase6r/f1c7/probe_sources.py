"""Offline F1-C7 diagnostic. Rebuild source representations for pinned F1-C6 pages."""

import argparse
import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from extraction_worker.tesseract import TesseractProvider
from powerforge_document_model.profile import DEFAULT_PROFILE
from powerforge_document_processing.layout_readings import selected_readings
from powerforge_document_processing.rendering import open_rendered_pages
from powerforge_extraction.enrichment_prepare import prepare_page
from powerforge_extraction.enrichment_profiles import preparation_profile
from powerforge_provenance.spatial_sources import OriginalDocument, PageArtifactRef, PageOwner
from powerforge_shared.config import Settings

PAGES = ("D02", "D03", "D07", "F01", "F02", "F03")


def digest(data):
    return sha256(data).hexdigest()


def reconstruct(path, pin, profile, engine, force):
    raw = path.read_bytes()
    if digest(raw) != pin["pdf_sha256"]:
        raise ValueError("Frozen PDF changed")
    with open_rendered_pages(path, ".pdf", DEFAULT_PROFILE, 600_000_000, 1000) as doc:
        rendered = next(row for row in doc if row.page_number == pin["page"])
    image = rendered.analysis_png
    size = rendered.width_px, rendered.height_px
    if (digest(image), len(image), list(size)) != (
        pin["image_sha256"],
        pin["image_bytes"],
        pin["dimensions"],
    ):
        raise ValueError("Frozen analysis image changed")
    owner = PageOwner(
        document_id=uuid4(),
        processing_run_id=uuid4(),
        document_page_id=uuid4(),
        page_number=pin["page"],
    )
    original = OriginalDocument(
        document_id=owner.document_id, sha256=digest(raw), size_bytes=len(raw), format="pdf"
    )
    base = PageArtifactRef(
        id=uuid4(),
        owner=owner,
        role="ANALYSIS_IMAGE",
        sha256=digest(image),
        size_bytes=len(image),
        width_px=size[0],
        height_px=size[1],
    )
    prepared = prepare_page(
        owner,
        original,
        raw,
        (base,),
        {base.id: image},
        uuid4(),
        uuid4(),
        "0" * 64,
        profile,
        force,
        lambda: engine,
    )
    geometry = {
        row.ref: prepared.blobs[row.geometry_artifact.id][1]
        for row in prepared.manifest.representations
    }
    text = {
        row.ref: prepared.blobs[row.text_artifact.id][1]
        for row in prepared.manifest.representations
    }
    readings, _ = selected_readings(prepared.manifest, geometry, text)
    words = defaultdict(list)
    w = prepared.manifest.page_frame.width
    h = prepared.manifest.page_frame.height
    for row in readings:
        if row.box and not row.model.issues:
            x0, y0, x1, y1 = row.box
            words[row.kind].append(
                [
                    row.text,
                    *map(float, (x0 / w, y0 / h, x1 / w, y1 / h)),
                ]
            )
    return dict(words), prepared.manifest.ocr_decision


def collect(archive, sources):
    matrix = (archive / "validation-matrix.json").read_bytes()
    public = Path(__file__).resolve().parent.parent / "f1c6/validation-matrix.json"
    if matrix != public.read_bytes():
        raise ValueError("Archived matrix differs from the frozen matrix")
    pins = {
        row["id"]: row
        for row in json.loads(matrix)["slots"]
        if row["stage"] == "EQUIPMENT_RECOGNITION"
    }
    engine = TesseractProvider()
    profile = preparation_profile(
        Settings(
            _env_file=None,
            enrichment_enabled=True,
            enrichment_ocr_configuration=json.dumps(
                {
                    "identity": engine.identity.model_dump(mode="json"),
                    "settings": engine.settings.model_dump(mode="json"),
                }
            ),
        )
    )
    results = {}
    for case in PAGES:
        pin = pins[case]
        path = next(p / pin["pdf"] for p in sources if (p / pin["pdf"]).is_file())
        auto, decision = reconstruct(path, pin, profile, engine, False)
        modalities = dict(auto)
        if "OCR" not in auto:
            forced, _ = reconstruct(path, pin, profile, engine, True)
            modalities["OCR"] = forced.get("OCR", [])
        results[case] = {
            "automatic_ocr_decision": decision,
            "automatic_modalities": sorted(auto),
            "modalities": modalities,
        }
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("sources", nargs="+", type=Path)
    args = parser.parse_args()
    # Contains source readings. Use a private destination outside version control.
    with args.output.open("x") as stream:
        json.dump(collect(args.archive, args.sources), stream)
