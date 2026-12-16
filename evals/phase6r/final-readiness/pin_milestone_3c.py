"""Prepare the proposed 3C request fingerprints offline, with no provider transport."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

from score_live_adjudication import HERE, load

from powerforge_ai.extraction import ExtractionRequest
from powerforge_extraction.extraction_profile import STAGES, extraction_profile
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.provider_body import encode_request
from powerforge_extraction.recognition import ImageRecognitionResult
from powerforge_extraction.stage_contracts import attribute_catalog, contract_hash
from powerforge_extraction.stage_execution import provider_input
from powerforge_shared.config import Settings

TAG_OLD = "Preserve the tag exactly as shown, including capitalization."
TAG_NEW = (
    "Preserve the equipment tag exactly, including capitalization and meaningful punctuation, "
    "while excluding surrounding notation that is not part of the identifier."
)
FRAME_ADD = (
    "Distinguish breaker frame ratings from trip ratings. Where a reported current rating is not "
    "explicitly identified as either, use the equipment configuration, source context and "
    "established model-specific knowledge to determine its engineering role. "
)
ORDER = (
    ("N02", "05R"),
    ("R02", "02R"),
    ("R02", "02A"),
    ("R03", "03R"),
    ("R03", "03A"),
    ("N01", "04R"),
    ("N01", "04A"),
)


def digest(raw):
    return sha256(raw).hexdigest()


def undo(text, candidate, old):
    if text.count(candidate) != 1:
        raise ValueError("Expected approved instruction exactly once")
    return text.replace(candidate, old)


def encode(profile, stage_index, page, image, instructions, context):
    stage = STAGES[stage_index]
    identity = profile.manifest["stages"][stage_index]
    request = ExtractionRequest(
        work_unit_id=UUID(int=0),
        unit_key=f"{stage}:page:{page:06d}",
        attempt_number=1,
        model=profile.model,
        instructions=instructions,
        schema_version=identity["version"],
        timeout_seconds=profile.timeout_seconds,
        max_output_tokens=profile.max_output_tokens,
        text=None if context is None else canonical_json(context),
        input_version=identity["input_version"],
        request_digest_version=identity["request_digest_version"],
        image=image,
        image_mime_type="image/png",
        image_detail="high",
        stage=stage,
        response_model=profile.response_model_for(stage),
        reasoning_effort=profile.reasoning_effort_for(stage),
    )
    body = encode_request(request)
    if len(body.content) > profile.max_transport_bytes:
        raise ValueError("Request exceeds the unchanged body limit")
    return body


def verify_resources(profile, prior):
    before = prior["profile"]
    candidate = profile.model_dump(mode="json")
    changed = {key for key, old in before.items() if old != candidate[key]}
    if changed != {"prompt_hash", "schema_hash", "manifest"}:
        raise ValueError(f"Unexpected operating setting changes: {changed}")
    expected = {
        "manifest": {"stages", "prompt_hash"},
        "recognition": {"prompt_hash"},
        "attributes": {"registry_hash", "equipment_guidance_version"},
    }
    for key, old, new in (
        ("manifest", before["manifest"], candidate["manifest"]),
        ("recognition", before["manifest"]["stages"][0], candidate["manifest"]["stages"][0]),
        ("attributes", before["manifest"]["stages"][1], candidate["manifest"]["stages"][1]),
    ):
        if old.keys() != new.keys() or {k for k in old if old[k] != new[k]} != expected[key]:
            raise ValueError(f"Unexpected delta in {key}")
    # Restore only the LV entry to verify the full catalog digest. This checks
    # every other guidance entry, attribute note and transmitted definition.
    from powerforge_extraction.stage_contracts import (
        attribute_catalog_for_types,
        consolidated_catalog,
        equipment_catalog,
    )

    catalog = consolidated_catalog(
        attribute_catalog_for_types({item.key for item in equipment_catalog()})
    )
    guidance = catalog["equipment_extraction_guidance"]
    guidance["LV_BREAKER"] = undo(guidance["LV_BREAKER"], FRAME_ADD, "")
    if identity_hash(catalog) != before["manifest"]["stages"][1]["registry_hash"]:
        raise ValueError(
            "Reverting LV guidance did not restore the complete frozen Stage 2 catalog"
        )


def read_upstream(archive, parent, expected):
    d = load(archive / "live" / f"{parent}.settlement.json")
    upstream = ImageRecognitionResult.model_validate_json(canonical_json(d["result"]))
    if contract_hash(upstream) != expected:
        raise ValueError("Archived prerequisite hash differs")
    return upstream


def pin_requests(root, frozen, live, profile):
    archive = root / "authorized-live"
    slots = []
    for case, slot in ORDER:
        page = frozen["pages"][case]
        image = (archive / "review" / "pinned-images" / f"{case}.png").read_bytes()
        image_digest = digest(image)
        if image_digest != page["provider_png_sha256"] or len(image) != page["raster_bytes"]:
            raise ValueError(f"{case}: retained image differs from dispatched image")
        if page["dimensions"][0] * page["dimensions"][1] > profile.max_image_pixels:
            raise ValueError(f"{case}: exceeds unchanged pixel cap")
        if len(image) > profile.max_input_bytes:
            raise ValueError(f"{case}: exceeds unchanged image byte cap")
        old = live["slots"][slot]
        stage_index = int(slot.endswith("A"))
        instructions = profile.instructions_for(STAGES[stage_index])
        replay_instructions = instructions
        context = replay_context = None
        extra = {}
        if stage_index == 0:
            replay_instructions = undo(instructions, TAG_NEW, TAG_OLD)
            if old["request_sha256"] != page["recognition_body_sha256"]:
                raise ValueError(f"{case}: archived Stage 1 body differs from frozen pin")
        else:
            (parent,) = page["recognition_slots"]
            upstream = read_upstream(archive, parent, old["prerequisite_sha256"])
            context = provider_input(
                SimpleNamespace(upstream=upstream, attribute_catalog=attribute_catalog(upstream))
            )
            guidance = context["equipment_extraction_guidance"]
            replay_context = context | {
                "equipment_extraction_guidance": guidance
                | {"LV_BREAKER": undo(guidance["LV_BREAKER"], FRAME_ADD, "")}
            }
            extra = {
                "conditional_on": parent,
                "reference_prerequisite_sha256": old["prerequisite_sha256"],
                "reference_provider_context_sha256": identity_hash(context),
                "candidate_live_identity": "pin settled prerequisite and exact body before send",
            }
        archived = encode(
            profile, stage_index, page["page"], image, replay_instructions, replay_context
        )
        if archived.sha256 != old["request_sha256"]:
            raise ValueError(f"{case}: failed to reconstruct exact archived request {slot}")
        candidate = encode(profile, stage_index, page["page"], image, instructions, context)
        hash_key = "candidate_reference_body_sha256" if stage_index else "candidate_body_sha256"
        slots.append(
            {
                "case": case,
                "slot": slot,
                "stage": STAGES[stage_index],
                "source": page["source"],
                "page": page["page"],
                "pdf_sha256": page["pdf_sha256"],
                "analysis_png_sha256": page["analysis_png_sha256"],
                "image_sha256": image_digest,
                "archived_body_sha256": archived.sha256,
                hash_key: candidate.sha256,
                "candidate_reference_body_bytes": len(candidate.content),
                **extra,
            }
        )
    return slots


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("restricted_root", type=Path)
    args = parser.parse_args()
    frozen = load(HERE / "milestone-1-pins.json")
    live = load(HERE / "milestone-3-live-results.json")
    profile = extraction_profile(Settings(_env_file=None, extraction_max_attempts=1))
    verify_resources(profile, frozen["isolated_profile"])
    slots = pin_requests(args.restricted_root, frozen, live, profile)
    print(
        json.dumps(
            {
                "version": "phase6r-milestone-3c-proposed-pins-v1",
                "baseline_matrix_sha256": live["matrix_sha256"],
                "source_profile": frozen["renderer"],
                "operating_settings": frozen["campaign_operating_settings"],
                "profile_sha256": profile.identity_hash,
                "profile": profile.model_dump(mode="json"),
                "slots": slots,
                "budget": frozen["budget"]
                | {
                    "max_calls": 7,
                    "recognition_slots": 4,
                    "conditional_attribute_slots": 3,
                    "reservation_usd": "3.761016",
                    "hard_cap_usd": "3.80",
                },
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
