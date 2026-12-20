"""Offline construction of the hybrid arm from the exact H.3C request bytes."""

import argparse
from decimal import Decimal
from pathlib import Path

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_supplement_preview import COUNT_FIELDS
from .direct_review import BODY_LIMIT, private_destination
from .hybrid_investigation import _archived
from .ledger import locked_run, publish, read_json
from .requests import estimate_text, sha
from .stage4_hybrid_contract import provider_schema
from .stage4_preview import CEILING, MAX_REQUESTS, PROFILE

PROMPT_PATH = Path(__file__).with_name("prompts") / "stage4_hybrid_attribute_engineering.txt"
SCHEMA_NAME = "stage4_hybrid_attribute_assertions_v1"


def build_request(
    baseline,
    entry,
    response_identity,
    *,
    prompt_path=PROMPT_PATH,
    schema_name=SCHEMA_NAME,
    schema_builder=provider_schema,
):
    body = baseline | {
        "instructions": prompt_path.read_text(),
        "text": {
            "format": {
                "type": "json_schema",
                "name": schema_name,
                "strict": True,
                "schema": schema_builder(),
            }
        },
    }
    encoded = canonical_json(body).encode()
    if len(encoded) > BODY_LIMIT:
        raise ValueError("Hybrid request exceeds the Stage 4 body limit")
    content = body["input"][0]["content"]
    text = "\n".join(
        [body["instructions"], canonical_json(body["text"])]
        + [item["text"] for item in content if item["type"] == "input_text"]
    )
    non_image = estimate_text(text.encode()) + 64 * len(content)
    patches = entry["reference_32px_patches"]
    estimates = [non_image + factor * patches for factor in (1, 2)]
    return encoded, {
        "body_sha256": sha(encoded),
        "bytes": len(encoded),
        "instructions_sha256": sha(body["instructions"].encode()),
        "schema_sha256": identity_hash(body["text"]["format"]["schema"]),
        "count_body_sha256": identity_hash({key: body[key] for key in COUNT_FIELDS}),
        "occurrence": entry["occurrence"],
        "subject_id": entry["subject_id"],
        "equipment_type": entry["equipment_type"],
        "original_pages": entry["original_pages"],
        "baseline_body_sha256": entry["body_sha256"],
        "baseline_response_sha256": response_identity,
        "reference_32px_patches": patches,
        "estimated_non_image_tokens": non_image,
        "hypothetical_input_tokens": estimates,
        "hypothetical_cost_at_output_cap_usd": [
            PROFILE.cost(tokens, PROFILE.output_limit) for tokens in estimates
        ],
    }


def prepare_hybrid_previews(baseline, archive, directory):
    previous = read_json(baseline / "manifest.json")
    entries = previous["requests"]
    if (
        identity_hash(entries) != previous["request_batch_identity"]
        or not 1 <= len(entries) <= MAX_REQUESTS
        or len({entry["subject_id"] for entry in entries}) != len(entries)
    ):
        raise ValueError("Invalid H.3C baseline batch")
    previews = []
    for number, entry in enumerate(entries, 1):
        _, _, response = _archived(baseline, archive, number, entry, stage4=True)
        body = read_json(baseline / f"request-{number:02}.json")
        if (
            body["model"] != PROFILE.model
            or body["reasoning"] != {"effort": "high"}
            or body["max_output_tokens"] != PROFILE.output_limit
            or body["service_tier"] != "default"
            or body["truncation"] != "disabled"
            or body["prompt_cache_options"] != {"mode": "explicit"}
            or body["store"] is not False
            or body["text"]["format"]["name"] != "stage4_attribute_assertions_v1"
            or body.get("tools")
        ):
            raise ValueError("H.3C request differs from the approved comparison profile")
        previews.append(build_request(body, entry, response))
    return write_previews(previous, previews, directory)


def write_previews(previous, previews, directory):
    reserve = len(previews) * Decimal(str(PROFILE.cost(PROFILE.context_gate, PROFILE.output_limit)))
    if reserve > CEILING:
        raise ValueError("Proposed reservation exceeds the spending ceiling")
    requests = [entry for _, entry in previews]
    manifest = {
        "source_sha256": previous["source_sha256"],
        "baseline_batch_identity": previous["request_batch_identity"],
        "request_batch_identity": identity_hash(requests),
        "requests": requests,
        "generation_attempts": len(previews),
        "proposed_count_attempts": len(previews),
        "input_gate_per_request": PROFILE.context_gate,
        "max_output_tokens_per_request": PROFILE.output_limit,
        "reservation_at_verified_gates_usd": str(reserve),
        "proposed_spending_ceiling_usd": str(CEILING),
        "automatic_retries": 0,
        "max_in_flight": 1,
        "requires_live_approval": True,
    }
    directory = private_destination(directory)
    with locked_run(directory):
        if any(item.name != ".lock" for item in directory.iterdir()):
            raise ValueError("Hybrid request previews already exist")
        for number, (wire, _) in enumerate(previews, 1):
            (directory / f"request-{number:02}.json").write_bytes(wire)
        publish(directory / "manifest.json", manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("baseline", "archive", "output"):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    manifest = prepare_hybrid_previews(args.baseline, args.archive, args.output)
    print(manifest["request_batch_identity"])


if __name__ == "__main__":
    main()
