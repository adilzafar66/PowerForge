"""H.10D offline instruction variants on pinned H.10B/H.10C extraction inputs."""

import argparse
import json
import tomllib
from decimal import ROUND_UP, Decimal
from pathlib import Path

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_supplement_preview import COUNT_FIELDS
from .attribute_trial_preview import INSTRUCTIONS
from .direct_review import BODY_LIMIT, private_destination
from .h10_preflight import INPUT_GATE, OUTPUT, admit_h10_response
from .inventory_trial import LUNA, full_output_cost
from .ledger import locked_run, publish, read_json, unique_keys
from .requests import estimate_text, sha

TEXT = Path(__file__).with_name("prompts")
PROMPT = TEXT / "h10d_attribute_extraction.txt"
OVERRIDES = TEXT / "h10d_registry_overrides.toml"
GUIDANCE = "\nEquipment guidance\n"
FIELDS = "\nRegistry fields\n"
H10C_BINDING = "d2ef6c1e849b17b93e4c339b0c9f91fd9c0c69748287a9733d6d75580851f476"
COHORT = (
    "mv_transformer_delta-01",
    "mv_transformer_triton-01",
    "mixed_drawings_eaton_2-01",
    "dist_drawings_schneider-02",
    "dist_drawings_schneider-23",
    "dist_drawings_schneider-18",
    "mixed_drawings_eaton_2-06",
    "mixed_drawings_eaton_2-09",
    "mixed_drawings_eaton_2-12",
    "mixed_drawings_eaton_2-13",
    "mixed_drawings_eaton_2-15",
    "generator_drawings_teksan_2-01",
    "generator_drawings_teksan_2-05",
    "ups_mixed_drawings-03",
    "ups_mixed_drawings-12",
    "ups_mixed_drawings-01",
)


def variants(body, equipment_type, prompt, overrides):
    general, delimiter, sections = body["instructions"].partition(GUIDANCE)
    guidance, registry_delimiter, registry = sections.partition(FIELDS)
    if general != INSTRUCTIONS or not delimiter or not registry_delimiter:
        raise ValueError("Control must contain the original H.3B instructions and dynamic sections")
    refined = prompt + GUIDANCE + sections
    arms = {"B": body | {"instructions": refined}}
    specification = overrides.get(equipment_type)
    if specification is None:
        return arms
    notes = specification.get("notes", {})
    if "replace_guidance" in specification:
        guidance = specification["replace_guidance"]
    elif "append_guidance" in specification:
        guidance += "\n" + specification["append_guidance"]
    fields = json.loads(registry, object_pairs_hook=unique_keys)
    if not notes.keys() <= {field["key"] for field in fields}:
        raise ValueError("Experimental notes target an unknown registry attribute")
    fields = [
        field | {"notes": notes[field["key"]]} if field["key"] in notes else field
        for field in fields
    ]
    combined = prompt + GUIDANCE + guidance + FIELDS + canonical_json(fields)
    if combined != refined:
        arms["C"] = body | {"instructions": combined}
    return arms


def reopen_control(private, entry):
    if "case" in entry:
        folder = private / "r13h10b" / "live" / entry["case"]
    else:
        folder = private / "r13h10c" / "live" / entry["key"]
    receipt = read_json(folder / "attempt.json")
    wire, count, response, counted = [
        (folder / name).read_bytes()
        for name in (
            "request.json",
            "count-request.json",
            "provider-response.bin",
            "count-response.bin",
        )
    ]
    body = json.loads(wire, object_pairs_hook=unique_keys)
    admission = admit_h10_response(
        json.loads(response, object_pairs_hook=unique_keys),
        "A",
        entry["subject"],
        set(entry["original_pages"]),
    )
    if (
        sha(wire) != entry["body_sha256"]
        or sha(wire) != receipt["request_sha256"]
        or sha(count) != entry["count_sha256"]
        or sha(count) != receipt["count_sha256"]
        or count != canonical_json({key: body[key] for key in COUNT_FIELDS}).encode()
        or sha(counted) != receipt["count_response_sha256"]
        or json.loads(counted)["input_tokens"] != receipt["input_tokens_exact"]
        or sha(response) != receipt["response_sha256"]
        or identity_hash(admission) != receipt["admission_sha256"]
        or admission != read_json(folder / "admission.json")
        or (
            "case" in entry
            and (
                entry["response_sha256"] != receipt["response_sha256"]
                or entry["admission_sha256"] != receipt["admission_sha256"]
            )
        )
        or body["model"] != LUNA
        or body["reasoning"] != {"effort": "high"}
        or body["max_output_tokens"] != OUTPUT
        or body["truncation"] != "disabled"
        or body["store"] is not False
        or body["service_tier"] != "default"
        or body["prompt_cache_options"] != {"mode": "explicit"}
    ):
        raise ValueError(f"Control bytes or settlement differ for {entry['key']}")
    return body, receipt


def prepare(private, output):
    source = private / "r13h10c" / "qualification"
    manifest = read_json(source / "manifest.json")
    coverage = read_json(source / "coverage.json")
    if (
        manifest["binding"] != H10C_BINDING
        or identity_hash({k: v for k, v in manifest.items() if k != "binding"}) != H10C_BINDING
        or coverage["manifest_binding"] != H10C_BINDING
    ):
        raise ValueError("Expected the frozen H.10C package")
    prompt = PROMPT.read_text()
    overrides = tomllib.loads(OVERRIDES.read_text())
    pinned = {entry["key"]: entry for entry in manifest["entries"] + manifest["reused"]}
    requests, entries, controls = [], [], []
    for key in COHORT:
        entry = pinned[key]
        body, receipt = reopen_control(private, entry)
        controls.append(
            {k: entry[k] for k in ("key", "document", "subject", "original_pages", "source_sha256")}
            | {k: receipt[k] for k in ("request_sha256", "response_sha256", "admission_sha256")}
            | {"archive_case": entry.get("case", key), "arm": "A"}
        )
        for arm, variant in variants(
            body, entry["subject"]["equipment_type"], prompt, overrides
        ).items():
            if variant == body or variant | {"instructions": body["instructions"]} != body:
                raise ValueError("A refined arm must change only the instructions")
            wire = canonical_json(variant).encode()
            count = canonical_json({key: variant[key] for key in COUNT_FIELDS}).encode()
            adjustment = estimate_text(variant["instructions"].encode()) - estimate_text(
                body["instructions"].encode()
            )
            sensitivity = [n + adjustment for n in entry["hypothetical_input_tokens"]]
            if len(wire) > BODY_LIMIT or max(sensitivity) > INPUT_GATE:
                raise ValueError(f"Preview exceeds the proposed gate for {key}")
            requests.append((f"{key}-{arm}", wire, count))
            entries.append(
                {
                    name: entry[name]
                    for name in ("key", "document", "subject", "original_pages", "source_sha256")
                }
                | {
                    "arm": arm,
                    "control_request_sha256": receipt["request_sha256"],
                    "request_sha256": sha(wire),
                    "count_sha256": sha(count),
                    "bytes": len(wire),
                    "instructions_sha256": sha(variant["instructions"].encode()),
                    "schema_sha256": identity_hash(variant["text"]["format"]["schema"]),
                    "estimated_input_tokens": sensitivity,
                    "estimated_full_output_cost_usd": [
                        str(full_output_cost(LUNA, n)) for n in sensitivity
                    ],
                }
            )
    reserve = full_output_cost(LUNA, INPUT_GATE) * len(entries)
    package = {
        "controls": controls,
        "entries": entries,
        "source_manifest_binding": H10C_BINDING,
        "coverage_sha256": sha((source / "coverage.json").read_bytes()),
        "prompt_sha256": sha(PROMPT.read_bytes()),
        "override_sha256": sha(OVERRIDES.read_bytes()),
        "maximum_counts": len(entries),
        "maximum_generations": len(entries),
        "max_in_flight": 1,
        "retries": 0,
        "max_input_tokens": INPUT_GATE,
        "max_output_tokens": OUTPUT,
        "full_reservation_usd": str(reserve),
        "proposed_ceiling_usd": str(reserve.quantize(Decimal("0.01"), rounding=ROUND_UP)),
        "requires_live_approval": True,
    }
    target = private_destination(output)
    with locked_run(target):
        if any(path.name != ".lock" for path in target.iterdir()):
            raise ValueError("Use a fresh qualification directory")
        for key, wire, count in requests:
            (target / f"{key}.json").write_bytes(wire)
            (target / f"{key}-count.json").write_bytes(count)
        publish(target / "manifest.json", package | {"binding": identity_hash(package)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private", type=Path)
    parser.add_argument("output", type=Path)
    prepare(**vars(parser.parse_args()))
