"""Build the compact comparison arm from the archived H.3E requests."""

import argparse
from pathlib import Path

from powerforge_extraction.identities import identity_hash

from .ledger import read_json
from .requests import sha
from .stage4_compact import SCHEMA_NAME, provider_schema
from .stage4_hybrid_preview import SCHEMA_NAME as BASELINE_SCHEMA
from .stage4_hybrid_preview import build_request, write_previews
from .stage4_preview import MAX_REQUESTS, PROFILE

PROMPT = Path(__file__).with_name("prompts") / "stage4_compact_attribute_engineering.txt"


def prepare_previews(baseline, archive, target):
    previous = read_json(baseline / "manifest.json")
    entries = previous["requests"]
    if (
        len(entries) != MAX_REQUESTS
        or len({entry["subject_id"] for entry in entries}) != MAX_REQUESTS
        or identity_hash(entries) != previous["request_batch_identity"]
    ):
        raise ValueError("H.3E comparison batch does not bind three occurrences")
    previews = []
    for n, entry in enumerate(entries, 1):
        file = baseline / f"request-{n:02}.json"
        evidence = archive / "generations" / f"{n:02}"
        attempt = read_json(evidence / "attempt.json")
        receipt = read_json(evidence / "receipt-envelope.json")
        response = evidence / "provider-response.bin"
        body = read_json(file)
        digest = entry["body_sha256"]
        if (
            sha(file.read_bytes()) != digest
            or receipt["request_identity"] != digest
            or attempt["request_body_sha256"] != digest
            or attempt["response_sha256"] != sha(response.read_bytes())
            or receipt["response"] != read_json(response)
            or body["text"]["format"]["name"] != BASELINE_SCHEMA
            or body["model"] != PROFILE.model
            or body["reasoning"] != {"effort": "high"}
            or body["max_output_tokens"] != PROFILE.output_limit
            or body["service_tier"] != "default"
            or body["prompt_cache_options"] != {"mode": "explicit"}
            or body["store"] is not False
            or body.get("tools")
        ):
            raise ValueError("H.3E archive or comparison profile does not bind the pinned request")
        previews.append(
            build_request(
                body,
                entry,
                attempt["response_sha256"],
                prompt_path=PROMPT,
                schema_name=SCHEMA_NAME,
                schema_builder=provider_schema,
            )
        )
    return write_previews(previous, previews, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "archive", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(prepare_previews(args.baseline, args.archive, args.output)["request_batch_identity"])


if __name__ == "__main__":
    main()
