"""Rebuild final candidate request fingerprints from the restricted archives, offline."""

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from pin_milestone_3c import FRAME_ADD, TAG_NEW, TAG_OLD, digest, encode, read_upstream, undo
from score_live_adjudication import HERE, load

from powerforge_extraction.extraction_profile import STAGES, extraction_profile
from powerforge_extraction.stage_contracts import attribute_catalog
from powerforge_extraction.stage_execution import provider_input
from powerforge_shared.config import Settings


def verified_profile(frozen, targeted):
    profile = extraction_profile(Settings(_env_file=None, extraction_max_attempts=1))
    candidate = profile.model_dump(mode="json")
    before = frozen["isolated_profile"]["profile"]
    runtime_keys = before.keys() - {"prompt_hash", "schema_hash", "manifest"}
    if {key: candidate[key] for key in runtime_keys} != {key: before[key] for key in runtime_keys}:
        raise ValueError("Final candidate operating settings changed")
    if candidate.keys() != before.keys() or profile.manifest["stages"] != [
        targeted["profile"]["manifest"]["stages"][0],
        before["manifest"]["stages"][1],
    ]:
        raise ValueError(
            "Final candidate does not combine the reviewed Stage 1 and Stage 2 manifests"
        )
    permitted = before["manifest"].keys() - {"prompt_hash", "stages"}
    if any(before["manifest"][key] != profile.manifest[key] for key in permitted):
        raise ValueError("Final candidate changed an unrelated resource")
    return profile


def projection(profile, archive, live, case, page, image, *, from_3c):
    (parent,) = page["recognition_slots"]
    slot = page["attribute_slot"]
    prior = live["slots"][slot]
    upstream = read_upstream(archive, parent, prior["prerequisite_sha256"])
    context = provider_input(
        SimpleNamespace(upstream=upstream, attribute_catalog=attribute_catalog(upstream))
    )
    instructions = profile.instructions_for(STAGES[1])
    final = encode(profile, 1, page["page"], image, instructions, context)
    replay_context = context
    if from_3c:
        guidance = context["equipment_extraction_guidance"]
        if "LV_BREAKER" not in guidance:
            raise ValueError(f"{case}: expected LV breaker guidance in the archived context")
        restored = guidance["LV_BREAKER"].replace(
            "A manufacturer's table", FRAME_ADD + "A manufacturer's table", 1
        )
        replay_context = context | {
            "equipment_extraction_guidance": guidance
            | {
                "LV_BREAKER": restored,
            }
        }
    archived = encode(profile, 1, page["page"], image, instructions, replay_context)
    if archived.sha256 != prior["request_sha256"]:
        raise ValueError(f"{case}: archived Stage 2 body did not reproduce")
    return {
        "slot": slot,
        "prerequisite_sha256": prior["prerequisite_sha256"],
        "archived_body_sha256": archived.sha256,
        "final_body_sha256": final.sha256,
        "final_body_bytes": len(final.content),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("restricted_root", type=Path)
    opts = parser.parse_args()
    root = opts.restricted_root
    baseline_archive = root / "authorized-live"
    frozen = load(HERE / "milestone-1-pins.json")
    targeted = load(HERE / "milestone-3c-proposed-pins.json")
    targeted_results = load(HERE / "milestone-3c-live-results.json")["operational"]
    baseline_results = load(HERE / "milestone-3-live-results.json")
    profile = verified_profile(frozen, targeted)
    exact_targeted = {
        slot["case"]: slot for slot in targeted["slots"] if slot["stage"] == STAGES[0]
    }
    report = {}
    for case, page in frozen["pages"].items():
        image = (baseline_archive / "review" / "pinned-images" / f"{case}.png").read_bytes()
        if digest(image) != page["provider_png_sha256"]:
            raise ValueError(f"{case}: original raster fingerprint changed")
        instructions = profile.instructions_for(STAGES[0])
        baseline = encode(
            profile, 0, page["page"], image, undo(instructions, TAG_NEW, TAG_OLD), None
        )
        if baseline.sha256 != page["recognition_body_sha256"]:
            raise ValueError(f"{case}: archived Stage 1 body did not reproduce")
        final = encode(profile, 0, page["page"], image, instructions, None)
        recorded = exact_targeted.get(case)
        if recorded and (
            final.sha256 != recorded["candidate_body_sha256"]
            or final.sha256 != targeted_results["slots"][recorded["slot"]]["request_sha256"]
        ):
            raise ValueError(f"{case}: final Stage 1 body differs from 3C live body")
        result = report[case] = {
            "image_sha256": digest(image),
            "final_stage1_body_sha256": final.sha256,
            "final_stage1_body_bytes": len(final.content),
            "stage1_observed_live_in_3c": bool(recorded),
        }
        if page["attribute_slot"]:
            result["stage2_with_m3_prerequisite"] = projection(
                profile, baseline_archive, baseline_results, case, page, image, from_3c=False
            )
            if recorded and page["attribute_slot"] in targeted_results["slots"]:
                result["stage2_with_m3c_prerequisite"] = projection(
                    profile,
                    root / "milestone-3c",
                    targeted_results,
                    case,
                    page,
                    image,
                    from_3c=True,
                )
    print(
        json.dumps(
            {
                "version": "phase6r-final-candidate-requests-v1",
                "one_attempt_profile_sha256": profile.identity_hash,
                "default_profile_sha256": extraction_profile(
                    Settings(_env_file=None)
                ).identity_hash,
                "profile": profile.model_dump(mode="json"),
                "pages": report,
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
