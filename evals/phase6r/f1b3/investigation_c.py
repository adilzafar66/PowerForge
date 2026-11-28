"""Build Investigation C approval artifacts from the frozen Investigation B inputs."""

import argparse
import json
from pathlib import Path

from investigation_a import HERE, build_body, digest, revised_gold

from powerforge_extraction.provider_body import encoded_body

PROMPT = (
    "Identify each independent item of equipment supplied within the scope shown on this page. "
    "Read schedule rows, accessory entries, notes, quantity summaries and diagram symbols together "
    "before deciding what is supplied. A row may specify a device family, rating or poles for an "
    "empty provision. Include a device only when the combined source supports that the device "
    "itself is supplied. Exclude empty provisions, reference-only equipment, unselected "
    "alternatives and generic legends. Keep subordinate components and accessories "
    "with their parent equipment. "
    "Use the exact supported registry key for the type, using supported engineering inference; "
    "omit equipment that cannot be classified. Preserve the equipment tag exactly as shown, "
    "including capitalization. Use null if no tag is shown. Schedule positions and model numbers "
    "are not equipment tags."
)
C2_OUTPUT = (
    " Return one row per occurrence. In identification, briefly identify the occurrence by its "
    "position or source identifier."
)
EVIDENCE_OUTPUT = (
    " Return one row per occurrence. Give locations for the source that states the equipment "
    "type or supports its inference, and for the tag if present. Prefer occurrence-specific "
    "locations when available. Use decimal strings between 0 and 1 for approximate region "
    "coordinates x, y, width and height, with the origin at the top left of the page. "
    "Use a reading identifier only if supplied in the input. Use a whole-page reference only "
    "when the identification relies on distributed page context, and explain that basis briefly. "
    "Use an empty list when there is no support for a role. Do not quote the source or supply "
    "text offsets."
)


def strict_object(**properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def evidence_schema(keys):
    string = {"type": "string"}
    region = strict_object(**{key: string for key in ("x", "y", "width", "height")})
    locator = {
        "anyOf": [
            strict_object(kind={"type": "string", "enum": ["REGION"]}, region=region),
            strict_object(kind={"type": "string", "enum": ["PAGE"]}, basis=string),
            strict_object(kind={"type": "string", "enum": ["READING"]}, reading_ref=string),
        ],
    }
    return strict_object(
        equipment={
            "type": "array",
            "items": strict_object(
                type={"type": "string", "enum": keys},
                tag={"type": ["string", "null"]},
                type_locations={"type": "array", "items": locator},
                tag_locations={"type": "array", "items": locator},
            ),
        }
    )


def build(control, arm, supplement=None):
    if arm == "C1":
        return control
    if arm not in {"C2", "C3", "C4"} or (arm == "C4") != (supplement is not None):
        raise ValueError("Invalid Investigation C arm or supplement")
    catalog = control["instructions"].split("If none applies, use null.\n", 1)[1]
    output = C2_OUTPUT if arm == "C2" else EVIDENCE_OUTPUT
    body = control | {"instructions": PROMPT + output + "\n" + catalog}
    if arm in {"C3", "C4"}:
        body["text"] = {
            "format": {
                "type": "json_schema",
                "name": "f1b3_recognition_c_evidence_v1",
                "strict": True,
                "schema": evidence_schema(
                    [line.split(" | ", 1)[0] for line in catalog.splitlines()]
                ),
            }
        }
    if arm == "C4":
        content = control["input"][0]["content"]
        body["input"] = [{"role": "user", "content": [supplement, *content]}]
    return body


def prepare(bundle, private):
    path = HERE / "b-preflight.json"
    manifest = json.loads(path.read_bytes())
    if (bundle / "manifest.json").read_bytes() != path.read_bytes():
        raise ValueError("Frozen B manifest differs")
    _, _, gold_sha = revised_gold()
    if gold_sha != manifest["gold_sha256"]:
        raise ValueError("Revised ground truth differs from the baseline")
    page = next(page for page in manifest["pages"] if page["pdf"].startswith("schneider-"))
    name = Path(page["pdf"]).stem

    def load(arm):
        raw = (bundle / f"{name}-{arm}.json").read_bytes()
        if digest(raw) != page["requests"][arm]["body_sha256"]:
            raise ValueError("Frozen B request differs")
        return json.loads(raw)

    control = load("B1")
    if control["instructions"] != build_body("A3", b"")["instructions"]:
        raise ValueError("Frozen recognition instructions differ from A3")
    supplement = load("B2")["input"][0]["content"][0]
    requests = {}
    for arm in ("C1", "C2", "C3", "C4"):
        body = build(control, arm, supplement if arm == "C4" else None)
        raw = encoded_body(body)
        (private / f"{name}-{arm}.json").write_bytes(raw)
        requests[arm] = {
            "body_sha256": digest(raw),
            "body_bytes": len(raw),
            "instructions": body["instructions"],
            "prompt_sha256": digest(body["instructions"].encode()),
            "format": body["text"]["format"],
            "schema_sha256": digest(encoded_body(body["text"]["format"]["schema"])),
            "source_projection_sha256": (
                page["requests"]["B2"]["source_projection_sha256"] if arm == "C4" else digest(b"")
            ),
            "phase": "C-A" if arm in {"C1", "C2"} else "C-B conditional",
        }
    if requests["C1"]["body_sha256"] != page["requests"]["B1"]["body_sha256"]:
        raise ValueError("C1 is not byte-identical to B1")
    return {
        "version": "f1b3-investigation-c-preflight-v1",
        "gold_sha256": gold_sha,
        "pdf": page["pdf"],
        "pdf_page": page["pdf_page"],
        "pdf_sha256": page["pdf_sha256"],
        "image_sha256": page["image_sha256"],
        "provider_calls": 0,
        "phase_a_order": ["C1", "C2", "C2", "C1"],
        "requests": requests,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("b_bundle", type=Path)
    parser.add_argument("private", type=Path)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    args.private.mkdir(mode=0o700, exist_ok=True)
    if args.private.is_symlink() or args.private.stat().st_mode & 0o077:
        raise ValueError("Private review directory required")
    result = prepare(args.b_bundle, args.private)
    args.manifest.write_text(json.dumps(result, indent=2) + "\n")
