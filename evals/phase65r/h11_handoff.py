"""Offline H.11 Stage 2 previews from a frozen source-review packet."""

import argparse
import json
import tomllib
from pathlib import Path

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_trial_preview import build_preview
from .direct_review import BODY_LIMIT, private_destination
from .h10_preflight import INPUT_GATE, handoff
from .h10d_preflight import OVERRIDES, PROMPT, variants
from .h11_preflight import count_wire
from .inventory_trial import LUNA, OUTPUT, TERRA, full_output_cost
from .ledger import locked_run, publish, read_json
from .requests import estimate_text, sha


def prepare(previews, projection, review, output):
    projection, review = map(read_json, (projection, review))
    if (
        projection["binding"] != identity_hash(projection["documents"])
        or review["projection_binding"] != projection["binding"]
        or review["binding"] != identity_hash({k: v for k, v in review.items() if k != "binding"})
        or review["documents"].keys() != projection["documents"].keys()
    ):
        raise ValueError("Reviewed handoff differs from the original projection")
    source = read_json(previews / "manifest.json")
    if source["binding"] != identity_hash({k: v for k, v in source.items() if k != "binding"}):
        raise ValueError("Source preview manifest differs")
    prompt, overrides = PROMPT.read_text(), tomllib.loads(OVERRIDES.read_text())
    entries, pending, held = [], [], []
    for row in source["entries"]:
        document = Path(row["filename"]).stem
        admission = projection["documents"][document]
        notes = review["documents"][document]
        if set(notes) != {str(i) for i in range(1, len(admission["submitted"] or []) + 1)}:
            raise ValueError("Every raw row must have a review disposition")
        raw = (previews / f"{document}.json").read_bytes()
        if sha(raw) != row["body_sha256"] or sha(raw) != admission["receipt"]["request_sha256"]:
            raise ValueError("Reviewed source bytes differ from the Stage 1 request")
        # Stage 1 used the unchanged Luna 1152 hybrid renderer before applying the Terra envelope.
        original = json.loads(raw)
        manifest = row | {"profile": {"model": LUNA, "representation": "hybrid", "long_edge": 1152}}
        for ordinal, note in notes.items():
            if note["disposition"] != "match" or not note["ready_pages"]:
                continue
            subject, pages = handoff(
                document, int(ordinal), note["identity_pages"], admission, note
            )
            if not set(note["ready_pages"]) <= pages:
                raise ValueError("Readiness cannot rely on an unreviewed page")
            body, sizing = build_preview(original, manifest, subject, pages)
            refined = variants(body, subject["equipment_type"], prompt, overrides)
            request = refined.get("C", refined["B"]) | {
                "model": TERRA,
                "reasoning": {"effort": "low"},
                "max_output_tokens": OUTPUT,
            }
            wire, count = canonical_json(request).encode(), count_wire(request)
            key = f"{document}-{int(ordinal):02d}"
            # Keep all reviewed pages. Sensitivity is advisory; only an exact count can clear input.
            if len(wire) > BODY_LIMIT or sizing["non_image_tokens_estimate"] > INPUT_GATE:
                held.append({"key": key, "pages": sorted(pages), "reason": "offline_capacity"})
                continue
            # Count only instruction changes since H.3B when estimating the refined request.
            delta = estimate_text(request["instructions"].encode()) - estimate_text(
                body["instructions"].encode()
            )
            pending.append((key, wire, count))
            entries.append(
                {
                    "key": key,
                    "document": document,
                    "ordinal": int(ordinal),
                    "subject": subject,
                    "pages": sorted(pages),
                    "source_sha256": row["sha256"],
                    "body_sha256": sha(wire),
                    "count_sha256": sha(count),
                    "recognition_response_sha256": admission["receipt"]["response_sha256"],
                    "review_sha256": identity_hash(note),
                    "input_sensitivity": [i + delta for i in sizing["hypothetical_input_tokens"]],
                }
            )
    package = {
        "review_binding": review["binding"],
        "entries": entries,
        "held": held,
        "maximum_counts": len(entries),
        "maximum_generations": len(entries),
        "max_in_flight": 1,
        "retries": 0,
        "max_input_tokens": INPUT_GATE,
        "max_output_tokens": OUTPUT,
        "maximum_reservation_usd": str(len(entries) * full_output_cost(TERRA, INPUT_GATE)),
        "requires_live_approval": True,
    }
    target = private_destination(output)
    with locked_run(target):
        if any(path.name != ".lock" for path in target.iterdir()):
            raise ValueError("Use a fresh preview directory")
        for key, wire, count in pending:
            (target / f"{key}.json").write_bytes(wire)
            (target / f"{key}-count.json").write_bytes(count)
        publish(target / "manifest.json", package | {"binding": identity_hash(package)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("previews", "projection", "review", "output"):
        parser.add_argument(name, type=Path)
    prepare(**vars(parser.parse_args()))
