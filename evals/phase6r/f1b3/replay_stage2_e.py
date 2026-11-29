"""Offline Wave 2 replay using production assertion validation and evidence localization."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from investigation_a import HERE, digest, revised_gold
from stage1_preflight import ExperimentOCR, Recipe, as_request
from stage2_e import assert_covered_members, catalog_for

from extraction_worker.spatial_evaluation import render
from extraction_worker.tesseract import TesseractProvider
from powerforge_extraction.evidence_localization import EvidenceLocalizer
from powerforge_extraction.stage_contracts import (
    AttributeDefinitionView,
    InferredAssertion,
    RawUnmappedAssertion,
    RegistryAssertion,
)
from powerforge_extraction.value_proposal import normalize_proposal


def score_assertions(raw, request, localizer):
    payload = json.loads(raw)
    if (
        not isinstance(payload, dict)
        or payload.keys() != {"attributes", "raw_unmapped", "unresolved"}
        or any(
            not isinstance(payload[key], list) or len(payload[key]) > limit
            for key, limit in (("attributes", 512), ("raw_unmapped", 16), ("unresolved", 512))
        )
    ):
        raise ValueError("Invalid Wave 2 response envelope")
    members = {item["occurrence_id"]: (item["type"], item["tag"]) for item in request["equipment"]}
    groups = request["preliminary_groups"]
    catalog = {
        (item.equipment_type, item.key): item
        for item in (
            AttributeDefinitionView.model_validate_json(
                json.dumps({"extraction_guidance": None, **definition})
            )
            for definition in catalog_for(request["equipment"])["attribute_catalog"]
        )
    }
    rows = []
    for index, wrapper in enumerate(payload["attributes"]):
        try:
            if not isinstance(wrapper, dict) or wrapper.keys() != {
                "assertion",
                "other_member_refs",
            }:
                raise ValueError("Invalid registry assertion wrapper")
            data = wrapper["assertion"]
            if not isinstance(data, dict) or "local_ref" in data:
                raise ValueError("Invalid assertion envelope")
            model = {"INFERRED": InferredAssertion, "EXTRACTED": RegistryAssertion}.get(
                data["origin"]
            )
            if model is None:
                raise ValueError("Invalid origin")
            assertion = model.model_validate_json(json.dumps(data | {"local_ref": f"a-{index}"}))
            refs = assert_covered_members(
                assertion.equipment_ref, wrapper["other_member_refs"], members, groups
            )
            if len(refs) > 1 and assertion.association != "ASSERTED":
                raise ValueError("Uncertain claims cannot be shared")
            fragments = [
                {
                    "role": "VALUE",
                    "localization": "UNRESOLVED",
                    "reason_code": "INFERRED_VALUE_CITATION",
                }
                if isinstance(assertion, InferredAssertion) and citation.role == "VALUE"
                else localizer.locate((citation,), "VALUE")[0]
                for citation in assertion.evidence
            ]
            definition = (
                catalog.get((members[refs[0]][0], assertion.attribute_key)) if refs else None
            )
            if definition is None:
                status, reason, normalized = "UNMAPPED", "NO_ELIGIBLE_OWNER_OR_KEY", {}
            else:
                status, reason, normalized = normalize_proposal(assertion, definition, fragments)
            rows.append(
                {
                    "index": index,
                    "primary": assertion.equipment_ref,
                    "members": list(refs),
                    "key": assertion.attribute_key,
                    "origin": assertion.origin,
                    "mapping_status": status,
                    "reason": reason,
                    "normalized": {
                        key: str(value) if key == "value_number" else value
                        for key, value in normalized.items()
                    },
                    "evidence_states": dict(
                        Counter(fragment["localization"] for fragment in fragments)
                    ),
                    "citation_count": len(assertion.evidence),
                    "evidence_roles": [
                        {
                            "role": fragment["role"],
                            "state": fragment["localization"],
                            "reason": fragment.get("reason_code"),
                        }
                        for fragment in fragments
                    ],
                }
            )
        except (ValueError, KeyError, TypeError):
            rows.append({"index": index, "mapping_status": "ADMISSION_FAILED"})
    raw_failed = 0
    for index, item in enumerate(payload["raw_unmapped"]):
        try:
            parsed = RawUnmappedAssertion.model_validate_json(
                json.dumps(item | {"local_ref": f"r-{index}"})
            )
            assert_covered_members(parsed.equipment_ref, [], members, groups)
        except (ValueError, TypeError):
            raw_failed += 1
    unresolved = []
    unresolved_invalid = 0
    for item in payload["unresolved"]:
        if not isinstance(item, dict) or item.keys() != {"equipment_ref", "attribute_key"}:
            unresolved_invalid += 1
            continue
        ref, key = item["equipment_ref"], item["attribute_key"]
        if (
            not isinstance(ref, str)
            or ref not in members
            or not isinstance(key, str)
            or (members[ref][0], key) not in catalog
        ):
            unresolved_invalid += 1
        else:
            unresolved.append(item)
    return {
        "attributes": rows,
        "raw_unmapped_count": len(payload["raw_unmapped"]),
        "raw_unmapped_invalid": raw_failed,
        "unresolved": unresolved,
        "unresolved_invalid": unresolved_invalid,
    }


def replay(source_dir, rasters, bundle):
    manifest = json.loads((HERE / "e-wave2-preflight.json").read_bytes())
    if revised_gold()[2] != manifest["gold_sha256"]:
        raise ValueError("Revised gold differs")
    pins = {
        f"{Path(page['pdf']).stem}/1/{arm}": req["body_sha256"]
        for page in manifest["pages"]
        for arm, req in page["requests"].items()
    }
    engine = TesseractProvider("/usr/bin/tesseract", "/usr/share/tesseract-ocr/5/tessdata")
    layouts = {}
    for page in manifest["pages"]:
        path = source_dir / page["pdf"]
        data = path.read_bytes()
        png = (rasters / f"{page['pdf_sha256']}-1.png").read_bytes()
        if (digest(data), digest(png)) != (page["pdf_sha256"], page["image_sha256"]):
            raise ValueError("Pinned source differs")
        hybrid = path.name.startswith("schneider")
        provider = ExperimentOCR(engine, Recipe(preprocess="remove_lines")) if hybrid else engine
        recipe = "hybrid_300_line_removal" if hybrid else "native"
        rendered = replace(render(path, data, 1), analysis_png=png)
        _, _, pinned = as_request(path, data, rendered, 1, recipe, provider, "positioned_only")
        layouts[path.stem] = EvidenceLocalizer(pinned, "image-only-v1")
    uri = f"{(bundle / 'audit' / 'dispatches.sqlite3').as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute(
            "SELECT slot,work_unit,digest,result FROM dispatches ORDER BY rowid"
        ).fetchall()
    if {row[0] for row in rows} != pins.keys():
        raise ValueError("Wave 2 audit does not contain all approved slots")
    results = []
    for slot, unit, sha, encoded in rows:
        name, _, arm = slot.split("/")
        body = (bundle / f"{name}-{arm}.json").read_bytes()
        if pins[slot] != sha or digest(body) != sha:
            raise ValueError("Wave 2 request fails approved digest")
        result = json.loads(encoded) if encoded else {"state": "UNKNOWN_PROVIDER_OUTCOME"}
        record = result.copy()
        if result["state"] == "CAPTURED":
            receipt = result["audit"]
            raw = (bundle / "audit" / f"{unit}.response").read_bytes()
            if (digest(raw), len(raw)) != (receipt["sha256"], receipt["size"]):
                raise ValueError("Wave 2 response fails audit receipt")
            if datetime.now(UTC) >= datetime.fromisoformat(receipt["expires_at"]):
                raise ValueError("Wave 2 response retention period expired")
            source = json.loads(json.loads(body)["input"][0]["content"][0]["text"])
            try:
                record["validation"] = score_assertions(raw, source, layouts[name])
            except (ValueError, RecursionError):
                record["state"] = "ADMISSION_FAILED"
            else:
                record["state"] = "ADMITTED"
        results.append(record)
    return {
        "version": "f1b3-e-wave2-replay-v1",
        "gold_sha256": manifest["gold_sha256"],
        "attempts": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source_dir", "rasters", "bundle", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    output = replay(args.source_dir, args.rasters, args.bundle.resolve())
    args.output.write_text(json.dumps(output, indent=2) + "\n")
