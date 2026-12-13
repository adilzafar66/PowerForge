"""Verify the private historical source bundle and export non-sensitive page pins."""

import argparse
import hashlib
import json
from pathlib import Path
from uuid import UUID

import PIL
import pymupdf

from powerforge_ai.extraction import ExtractionRequest
from powerforge_document_model.profile import DEFAULT_PROFILE
from powerforge_document_processing.rendering import _render_pdf_page
from powerforge_extraction.extraction_profile import STAGES, extraction_profile
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.pinned_sources import rendition_bytes
from powerforge_extraction.provider_body import encode_request
from powerforge_shared.config import Settings

HERE = Path(__file__).resolve().parent


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def checked_stage_one_profile():
    arm_pins = read(HERE / "arm-pins.json")
    stage1 = arm_pins["A"]["profile"]["manifest"]["stages"][0]
    assert stage1 == arm_pins["B"]["profile"]["manifest"]["stages"][0]
    profile = extraction_profile(Settings(_env_file=None, extraction_max_attempts=1))
    assert profile.manifest["stages"][0] == stage1
    for key in (
        "image_rendition",
        "max_input_bytes",
        "max_image_pixels",
        "max_transport_bytes",
        "max_output_tokens",
        "model",
        "timeout_seconds",
    ):
        assert getattr(profile, key) == arm_pins["A"]["profile"][key]
    return profile


def page_pin(path, number, profile):
    stage = STAGES[0]
    stage1 = profile.manifest["stages"][0]
    assert path.read_bytes().startswith(b"%PDF-")
    with pymupdf.open(path) as document:
        assert document.is_pdf and not document.needs_pass and 1 <= number <= len(document)
        page = _render_pdf_page(document[number - 1], number, DEFAULT_PROFILE)
    raster_digest = digest(page.analysis_png)
    image = rendition_bytes(page.analysis_png, profile)
    assert len(image) <= profile.max_input_bytes
    assert page.width_px * page.height_px <= profile.max_image_pixels
    body = encode_request(
        ExtractionRequest(
            work_unit_id=UUID(int=0),
            unit_key=f"{stage}:page:{number:06d}",
            attempt_number=1,
            stage=stage,
            model=profile.model,
            instructions=profile.instructions_for(stage),
            schema_version=stage1["version"],
            timeout_seconds=profile.timeout_seconds,
            max_output_tokens=profile.max_output_tokens,
            input_version=stage1["input_version"],
            request_digest_version=profile.request_digest_for(stage),
            image=image,
            image_mime_type="image/png",
            image_detail="high",
            response_model=profile.response_model_for(stage),
        )
    )
    assert len(body.content) <= profile.max_transport_bytes
    return {
        "page": number,
        "pdf_sha256": digest(path.read_bytes()),
        "analysis_png_sha256": raster_digest,
        "provider_png_sha256": digest(image),
        "recognition_body_sha256": body.sha256,
        "recognition_body_bytes": len(body.content),
        "dimensions": [page.width_px, page.height_px],
        "raster_bytes": len(page.analysis_png),
    }


def inventory(archive, source_directories):
    historical = archive / "approved-h04"
    pins = read(historical / "source-pins.json")
    annotations = historical / "engineering-opportunities.json"
    gold = read(annotations)["pages"]
    profile = checked_stage_one_profile()
    stage1 = profile.manifest["stages"][0]
    can_reuse_profile = stage1 == pins["stage_identities"][0]
    assert not can_reuse_profile, "Review exact source, result and audit binding before reuse"
    rows = []
    for case in pins["source_pins"]:
        key = case["id"]
        marks = gold[key]
        assert (case["page"], case["pdf_sha256"]) == (marks["page"], marks["pdf_sha256"])
        path = next(
            root / case["pdf"]
            for root in [*source_directories, archive / "sources"]
            if (root / case["pdf"]).is_file()
            and digest((root / case["pdf"]).read_bytes()) == case["pdf_sha256"]
        )
        source = page_pin(path, case["page"], profile)
        archive_digest = case["image_sha256"]
        original = historical / "live"
        raw = (original / f"{key}R.output").read_bytes()
        recorded = read(original / f"{key}R.settlement.json")
        old_parent = read(original / f"{key}A.request-pin.json")["prerequisite_sha256"]
        assert digest(raw) == recorded["audit_sha256"]
        assert identity_hash(recorded["result"]) == old_parent
        rows.append(
            {
                "id": key,
                "pdf": case["pdf"],
                **source,
                "archived_analysis_png_sha256": archive_digest,
                "archive_raster_match": archive_digest == source["analysis_png_sha256"],
                "historical_prerequisite_sha256": old_parent,
                "recognition_plan": "FRESH_SHARED_STAGE_1",
                "owner_anchors": len(marks["owners"]),
                "attribute_opportunities": len(marks["opportunities"]),
                "arm_order": ["A", "B"] if len(rows) % 2 == 0 else ["B", "A"],
                "sharing": "REQUIRES_E2_AUTHORIZATION",
            }
        )
    assert len(rows) == 11 and sum(row["attribute_opportunities"] for row in rows) == 102
    assert rows[-1]["pdf_sha256"] == (
        "42b1635d9e0adc76f5402be2fb94801548edb0e721dd465930cdf15d9f2911be"
    )
    return {
        "state": "OFFLINE_HISTORICAL_COHORT_ONLY",
        "historical_source_pins_sha256": digest((historical / "source-pins.json").read_bytes()),
        "annotation_sha256": digest(annotations.read_bytes()),
        "renderer": {
            "pymupdf": pymupdf.VersionBind,
            "pillow": PIL.__version__,
            "processing_profile_sha256": DEFAULT_PROFILE.profile_hash,
        },
        "pages": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("source_directories", type=Path, nargs="+")
    args = parser.parse_args()
    print(json.dumps(inventory(args.archive, args.source_directories), indent=2, sort_keys=True))
