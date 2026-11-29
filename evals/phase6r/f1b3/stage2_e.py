"""Prepare isolated Wave 2 requests and validate reversible assertion ownership."""

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from investigation_a import HERE, digest, revised_gold
from investigation_c import strict_object
from investigation_e import NAMES
from replay_e import proposal_groups

from powerforge_engineering_model.enums import EquipmentType
from powerforge_engineering_model.extraction_descriptions import ATTRIBUTE_NOTES_VERSION
from powerforge_extraction.extraction_profile import prompt_bundle, structured_schema
from powerforge_extraction.provider_body import encoded_body
from powerforge_extraction.server_owned_output import ServerOwnedAttributeResponse
from powerforge_extraction.stage_contracts import attribute_catalog, consolidated_catalog

KEYS = frozenset(
    {
        "model",
        "pole_count",
        "frame_rating",
        "trip_rating",
        "interrupting_rating",
        "continuous_current_rating",
        "short_circuit_current_rating",
    }
)
SUPPLEMENT = """
## Investigation E focused extraction

The supplied catalog is a focused subset. Evaluate only its keys. Keep every listed equipment
occurrence, even if its attributes remain unresolved. Use its occurrence_id as equipment_ref.
Do not infer group membership or equal
attributes from repeated ratings, similar models, or missing details.

Wrap each ordinary registry assertion as {"assertion": ..., "other_member_refs": [...]}; its
equipment_ref remains the primary member. With no preliminary groups, other_member_refs must
be empty. When a preliminary group is supplied, use other_member_refs only if the cited
source establishes that the exact assertion, including qualifiers, applies to every listed
member. Identify the shared source statement or schedule and cite any member-specific context
necessary for that applicability. Similar values and proximity do not establish shared ownership.
For member-specific values, different values, or unresolved applicability, return separate
assertions or leave the value unresolved. Preserve independently supported values and citations.
Never assume the other members inherit an assertion automatically. Record unresolved registry
keys by equipment_ref and attribute_key only where the source presents ambiguity or a conflict;
omit simply absent attributes. Keep raw-unmapped assertions in their existing member-level form.
The evaluator retains all original members and can separate any preliminary group.
""".strip()


def output_format():
    original = structured_schema(ServerOwnedAttributeResponse.model_json_schema())
    original["properties"]["attributes"]["items"] = strict_object(
        assertion=original["properties"]["attributes"]["items"],
        other_member_refs={"type": "array", "items": {"type": "string"}},
    )
    original["properties"]["unresolved"] = {
        "type": "array",
        "items": strict_object(
            equipment_ref={"type": "string"},
            attribute_key={"type": "string"},
        ),
    }
    original["required"].append("unresolved")
    return {
        "type": "json_schema",
        "name": "f1b3_wave2_attributes_v1",
        "strict": True,
        "schema": original,
    }


def catalog_for(occurrences):
    upstream = SimpleNamespace(
        equipment=[
            SimpleNamespace(registry_type=EquipmentType(item["type"]), qualification=None)
            for item in occurrences
        ]
    )
    return consolidated_catalog(
        tuple(
            item
            for item in attribute_catalog(upstream, ATTRIBUTE_NOTES_VERSION)
            if item.key in KEYS
        )
    )


def paired_requests(group_request, groups):
    content = group_request["input"][0]["content"]
    occurrences = json.loads(content[1]["text"])
    _, prompts = prompt_bundle("image-only-v1", "core-catalog-v1", "server-owned-assertions-v1")
    fixed = group_request | {
        "instructions": prompts["ATTRIBUTE_EXTRACTION"].rstrip() + "\n\n" + SUPPLEMENT,
        "text": {"format": output_format()},
        "reasoning": {"effort": "medium"},
    }
    catalog = catalog_for(occurrences)
    if not groups:
        raise ValueError("Expected retained preliminary group proposals")
    requests = {}
    for arm, proposal in (("E1", []), ("E3", groups)):
        source = {
            "equipment": occurrences,
            **catalog,
            "preliminary_groups": proposal,
        }
        requests[arm] = fixed | {
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": json.dumps(source, separators=(",", ":"))},
                        content[0],
                    ],
                }
            ]
        }
    return requests


def assert_covered_members(primary, additional, members, groups):
    """Validate mechanical eligibility. Engineering evidence still needs independent review."""
    if not isinstance(additional, list) or any(not isinstance(ref, str) for ref in additional):
        raise ValueError("Invalid coverage references")
    refs = [primary, *additional]
    if primary is None and not additional:
        return ()
    if any(ref not in members for ref in refs) or len(set(refs)) != len(refs):
        raise ValueError("Invalid coverage references")
    if additional and (
        not any(set(refs) <= set(group) for group in groups)
        or len({members[ref] for ref in refs}) != 1
    ):
        raise ValueError("Shared assertion differs in type, tag or preliminary membership")
    return tuple(refs)


def prepare(bundle, private):
    manifest_path = HERE / "e-b-group-preflight.json"
    manifest_data = manifest_path.read_bytes()
    prior = json.loads(manifest_data)
    results_path = HERE / "e-b-group-results.json"
    results_data = results_path.read_bytes()
    results = json.loads(results_data)
    gold_sha = revised_gold()[2]
    if gold_sha != prior["gold_sha256"] or gold_sha != results["gold_sha256"]:
        raise ValueError("Revised gold differs from Wave 1")
    rows = []
    for name in NAMES:
        page = next(page for page in prior["pages"] if page["pdf"] == name + ".pdf")
        result = next(row for row in results["attempts"] if row["slot"] == f"{name}/1/GROUP")
        known = (bundle / f"{name}-group.json").read_bytes()
        if digest(known) != page["group_body_sha256"] or digest(known) != result["request_sha256"]:
            raise ValueError("Wave 1 request differs")
        raw = (bundle / "audit" / f"{result['work_unit']}.response").read_bytes()
        if result["state"] != "ADMITTED" or (digest(raw), len(raw)) != (
            result["audit"]["sha256"],
            result["audit"]["size"],
        ):
            raise ValueError("Wave 1 output is not the admitted response")
        request = json.loads(known)
        items = json.loads(request["input"][0]["content"][1]["text"])
        refs = {item["occurrence_id"]: item["occurrence_id"] for item in items}
        groups = proposal_groups(raw, refs)
        members = {item["occurrence_id"]: (item["type"], item["tag"]) for item in items}
        for first, *others in groups:
            assert_covered_members(first, others, members, groups)
        requests = paired_requests(request, groups)
        row = {
            "pdf": page["pdf"],
            "pdf_page": 1,
            "pdf_sha256": page["pdf_sha256"],
            "image_sha256": page["image_sha256"],
            "recognition_response_sha256": page["recognition_response_sha256"],
            "group_response_sha256": digest(raw),
            "member_count": len(items),
            "groups": groups,
            "requests": {},
        }
        for arm, body in requests.items():
            encoded = encoded_body(body)
            (private / f"{name}-{arm}.json").write_bytes(encoded)
            row["requests"][arm] = {"body_sha256": digest(encoded), "body_bytes": len(encoded)}
        rows.append(row)
    return {
        "version": "f1b3-e-wave2-preflight-v1",
        "gold_sha256": gold_sha,
        "wave1_manifest_sha256": digest(manifest_data),
        "wave1_results_sha256": digest(results_data),
        "instructions": body["instructions"],
        "format": body["text"]["format"],
        "prompt_sha256": digest(body["instructions"].encode()),
        "schema_sha256": digest(encoded_body(body["text"]["format"]["schema"])),
        "attribute_keys": sorted(KEYS),
        "model": body["model"],
        "service_tier": body["service_tier"],
        "reasoning_effort": body["reasoning"]["effort"],
        "max_output_tokens": body["max_output_tokens"],
        "timeout_seconds": 100,
        "order": ["E1", "E3", "E3", "E1"],
        "max_calls": 4,
        "retries": 0,
        "hard_cap_usd": "2.20",
        "provider_calls": 0,
        "pages": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bundle", "private", "manifest"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    args.private.mkdir(mode=0o700, exist_ok=True)
    if args.private.is_symlink() or args.private.stat().st_mode & 0o077:
        raise ValueError("Private review directory required")
    result = prepare(args.bundle, args.private)
    args.manifest.write_text(json.dumps(result, indent=2) + "\n")
