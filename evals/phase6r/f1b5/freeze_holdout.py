"""Fingerprint source-reviewed holdout pages and build exact Stage 1 bodies offline."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from powerforge_ai.extraction import ExtractionRequest
from powerforge_document_model.profile import DEFAULT_PROFILE
from powerforge_document_processing.rendering import open_rendered_pages
from powerforge_engineering_model.enums import EquipmentType
from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.provider_body import dispatch_hash, encoded_body, responses_body
from powerforge_extraction.recognition import INPUT_VERSION
from powerforge_extraction.stage_contracts import stage_schema_version
from powerforge_shared.config import Settings

STAGE = "EQUIPMENT_RECOGNITION"


def sha(data):
    return sha256(data).hexdigest()


def stage1_body(profile, image):
    request = ExtractionRequest(
        work_unit_id=UUID(int=0),
        unit_key=f"{STAGE}:page:000001",
        attempt_number=1,
        stage=STAGE,
        model=profile.model,
        instructions=profile.instructions_for(STAGE),
        schema_version=stage_schema_version(STAGE),
        timeout_seconds=profile.timeout_seconds,
        max_output_tokens=profile.max_output_tokens,
        input_version=INPUT_VERSION,
        request_digest_version=profile.request_digest_for(STAGE),
        image=image,
        image_mime_type="image/png",
        image_detail="high",
        response_model=profile.response_model_for(STAGE),
    )
    body = encoded_body(responses_body(request, request.response_model), recognition=True)
    if sha(body) != dispatch_hash(request) or len(body) > profile.max_transport_bytes:
        raise ValueError("Recognition request exceeds its pin or transport bounds")
    return body


def validate_annotation(row):
    occurrences = row["equipment"]
    refs = {item["id"] for item in occurrences}
    if len(refs) != len(occurrences):
        raise ValueError("Duplicate occurrence in gold")
    areas = [anchor["box"] for anchor in row["exclusions"]]
    for item in occurrences:
        EquipmentType(item["registry_type"])
        if not item["type_boxes"] or bool(item["tag"]) != bool(item["tag_boxes"]):
            raise ValueError("Evidence and expected tag disagree")
        areas.extend(item["type_boxes"] + item["tag_boxes"])
    for probe in row["ownership_probes"]:
        if probe["owner"] is not None and probe["owner"] not in refs:
            raise ValueError("Foreign owner in gold")
        if not set(probe["competing_owners"]) <= refs:
            raise ValueError("Foreign competing owner in gold")
        areas.append(probe["target_box"])
    if any(
        not (0 <= left < right <= 1 and 0 <= top < bottom <= 1)
        for left, top, right, bottom in areas
    ):
        raise ValueError("Evidence lies outside the upright source frame")


def freeze(source_dir, private, gold_path, corpus_result):
    if private.is_symlink() or private.stat().st_mode & 0o077:
        raise ValueError("Use a private directory with mode 0700")
    source_gold = gold_path.read_bytes()
    gold = json.loads(source_gold)
    manifest = sorted(gold["pages"], key=lambda row: row["id"])
    if len(manifest) != 8 or len({(r["pdf"], r["page"]) for r in manifest}) != 8:
        raise ValueError("Expected eight distinct holdout pages")
    profile_pin = json.loads(corpus_result.read_bytes())["offline_profile_sha256"]
    profile = extraction_profile(
        Settings(
            _env_file=None,
            extraction_use_fake_provider=False,
            extraction_model="gpt-6-luna",
            extraction_max_attempts=1,
            extraction_backoff_seconds=0,
            extraction_timeout_seconds=100,
            extraction_max_output_tokens=16384,
            extraction_attribute_input_version="compact-page-v1",
            extraction_attribute_prompt_variant="core-catalog-v1",
            extraction_attribute_output_version="server-owned-assertions-v1",
            extraction_attribute_reasoning_effort="medium",
        )
    )
    if profile.identity_hash != profile_pin:
        raise ValueError("Holdout and verified development profiles differ")
    rows = []
    for row in manifest:
        validate_annotation(row)
        source = source_dir / row["pdf"]
        with open_rendered_pages(source, ".pdf", DEFAULT_PROFILE, 600_000_000, 1000) as document:
            page = next(p for p in document if p.page_number == row["page"])
        image = page.analysis_png
        if (
            len(image) > profile.max_input_bytes
            or page.width_px * page.height_px > profile.max_image_pixels
        ):
            raise ValueError(f"Holdout image exceeds bounds for {row['id']}")
        body = stage1_body(profile, image)
        path = private / f"{row['id']}-stage1.json"
        path.write_bytes(body)
        path.chmod(0o600)
        rows.append(
            {
                "id": row["id"],
                "pdf": row["pdf"],
                "page": row["page"],
                "pdf_sha256": sha(source.read_bytes()),
                "image_sha256": sha(image),
                "body_sha256": sha(body),
                "dimensions": [page.width_px, page.height_px],
                "body_bytes": len(body),
                "representation": row["representation"],
                "supplied_occurrences": len(row["equipment"]),
                "expected_tags": sum(item["tag"] is not None for item in row["equipment"]),
                "occurrence_specific_opportunities": sum(
                    item["specificity"] in {"OCCURRENCE", "SHARED_TYPE_DISTINCT_TAG"}
                    for item in row["equipment"]
                ),
                "ownership_probes": len(row["ownership_probes"]),
                "trial_count": 2,
                "external_processing_approved": False,
            }
        )
    return {
        "version": "f1b5-holdout-preflight-v1",
        "private_annotations_sha256": sha(source_gold),
        "profile_sha256": profile_pin,
        "production_render_profile_sha256": DEFAULT_PROFILE.profile_hash,
        "pages": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for parameter in ("source_dir", "private", "gold", "corpus_result", "output"):
        parser.add_argument(parameter, type=Path)
    args = parser.parse_args()
    result = freeze(args.source_dir, args.private, args.gold, args.corpus_result)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
