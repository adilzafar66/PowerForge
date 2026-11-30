"""Replay frozen P2 replies with independent locator admission and exact integer NUMBERs."""

import json
import subprocess
import sys
from collections import Counter
from copy import deepcopy
from pathlib import Path

from check_examples import verify_scalar
from preflight import HERE, check_references, encoded, read
from screen import admit, validate

from powerforge_engineering_model.errors import EngineeringModelError
from powerforge_engineering_model.registry import get_attribute_definition
from powerforge_extraction.response_diagnostics import read_response_json


def alternative(original, contract, pages, parent):
    working = deepcopy(original)
    fields = contract["properties"]
    diagnostics, integer_indices = [], []
    if not isinstance(working, dict) or working.keys() != fields.keys():
        raise ValueError("Invalid envelope")

    def locators(row, role, schema, path):
        locations = row.get(role)
        if isinstance(locations, list) and len(locations) > 1024:
            raise ValueError("Locator collection exceeds replay capacity")
        if not isinstance(locations, list):
            diagnostics.append(
                {"path": [*path, role], "reason": "Missing or malformed locator collection"}
            )
            row[role] = []
            return
        valid = []
        for index, location in enumerate(locations, 1):
            try:
                if not validate(location, schema["items"]):
                    raise ValueError("Invalid locator shape or page")
                check_references(
                    {
                        "assertions": [
                            {
                                "owner_refs": [],
                                "owner_mode": "UNASSIGNED",
                                "evidence": [location],
                                "inputs": [],
                            }
                        ]
                    },
                    pages,
                )
            except ValueError as exc:
                diagnostics.append({"path": [*path, role, index], "reason": str(exc)})
            else:
                valid.append(location)
        row[role] = valid

    equipment = working.get("equipment", [])
    if not isinstance(equipment, list) or len(equipment) > 128 * len(pages):
        raise ValueError("Invalid equipment collection")
    for index, row in enumerate(equipment, 1):
        if not isinstance(row, dict):
            raise ValueError("Invalid equipment identity")
        eq_fields = fields["equipment"]["items"]["properties"]
        identity = {
            key: value
            for key, value in row.items()
            if key not in {"type_locations", "tag_locations"}
        }
        identity_schema = {
            "type": "object",
            "properties": {
                key: value
                for key, value in eq_fields.items()
                if key not in {"type_locations", "tag_locations"}
            },
        }
        if not validate(identity, identity_schema) or ("ref" in row and not row["ref"].strip()):
            raise ValueError("Invalid equipment identity")
        for role in ("type_locations", "tag_locations"):
            locators(
                row, role, fields["equipment"]["items"]["properties"][role], ["equipment", index]
            )
    owners = {row["ref"]: row["type"] for row in parent}
    owners.update(
        (row.get("ref", f"equipment-{i}"), row.get("type")) for i, row in enumerate(equipment, 1)
    )
    attributes = working.get("assertions", [])
    if not isinstance(attributes, list) or len(attributes) > 512 * len(pages):
        raise ValueError("Invalid assertion collection")
    for index, row in enumerate(attributes, 1):
        if not isinstance(row, dict):
            continue
        schema = fields["assertions"]["items"]["properties"]
        path = ["assertions", index]
        locators(row, "evidence", schema["evidence"], path)
        for n, item in (
            enumerate(row.get("inputs") or [], 1) if isinstance(row.get("inputs"), list) else ()
        ):
            if isinstance(item, dict):
                locators(
                    item,
                    "evidence",
                    schema["inputs"]["items"]["properties"]["evidence"],
                    [*path, "inputs", n],
                )
        proposal = row.get("proposal")
        refs = row.get("owner_refs")
        if not (
            isinstance(proposal, dict)
            and type(proposal.get("value")) is int
            and isinstance(refs, list)
            and all(isinstance(ref, str) and ref in owners for ref in refs)
            and isinstance(row.get("attribute"), str)
        ):
            continue
        types = {owners[ref] for ref in refs} if refs else set(owners.values())
        kinds = set()
        for typ in types:
            try:
                kinds.add(get_attribute_definition(typ, row["attribute"]).value_type)
            except (EngineeringModelError, TypeError, ValueError):
                if refs:
                    kinds.add(None)
        if kinds == {"NUMBER"}:
            proposal["value"] = str(proposal["value"])
            integer_indices.append(index)
    result = admit(encoded(working), contract, pages, parent)
    for claim in result["assertions"]:
        index = int(claim["assertion_ref"].split("-")[-1])
        claim["proposal"] = deepcopy(original["assertions"][index - 1]["proposal"])
    return (
        result,
        diagnostics,
        sorted(set(integer_indices) - {i + 1 for i in result["quarantined_indices"]}),
    )


def replay(args):
    # Reuse the existing full source, transport, body, upstream and audit replay first.
    checked = subprocess.check_output([sys.executable, str(HERE / "summarize_p2.py"), *args])
    baseline = json.loads(checked)
    if baseline != read(HERE / "p2-results.json"):
        raise ValueError("Frozen P2 results differ")
    root = Path(args[0])
    rows = []
    admitted, frozen = {}, {}
    for slot in baseline["slots"]:
        n = slot["slot"]
        if slot["state"] not in {"settled", "recovered"}:
            raise ValueError("Unexpected unsettled slot")
        prefix = root / f"{n:02}"
        raw = read_response_json(prefix.with_suffix(".response").read_bytes())
        request = read(prefix.with_suffix(".request"))
        parent = (
            read(root / f"{n - 1:02}.json")["result"]["equipment"]
            if slot["task"] == "attributes"
            else []
        )
        if request["reasoning"] != {"effort": "medium"}:
            raise ValueError("Unexpected frozen reasoning configuration")
        result, diagnostics, integers = alternative(
            raw, request["text"]["format"]["schema"], slot["pages"], parent
        )
        admitted[n] = result
        frozen[n] = read(prefix.with_suffix(".json"))["result"]
        rows.append(
            {
                "slot": n,
                "workload": slot["workload"],
                "pages": slot["pages"],
                "arm": slot["arm"],
                "original_equipment": len(raw.get("equipment", [])),
                "original_assertions": len(raw.get("assertions", [])),
                "frozen_equipment": slot.get("equipment", 0),
                "frozen_assertions": slot.get("accepted", 0),
                "replay_equipment": len(result["equipment"]),
                "replay_assertions": len(result["assertions"]),
                "replay_quarantined_ordinals": [i + 1 for i in result["quarantined_indices"]],
                "missing_usable_type_location_ordinals": [
                    i for i, eq in enumerate(result["equipment"], 1) if not eq["type_locations"]
                ],
                "missing_usable_tag_location_ordinals": [
                    i
                    for i, eq in enumerate(result["equipment"], 1)
                    if eq["tag"] is not None and not eq["tag_locations"]
                ],
                "lossless_integer_ordinals": integers,
                "invalid_locator_diagnostics": diagnostics,
            }
        )
    throughput = []
    by_slot = {slot["slot"]: slot for slot in baseline["slots"]}
    for group in baseline["groups"]:
        duration = group["end_to_end_seconds"]
        group_slots = [by_slot[n] for n in group["slots"]]
        source_pages = {p for slot in group_slots for p in slot["pages"]}
        counts = {
            "processed": len(source_pages),
            "frozen_admitted": sum(
                all(frozen[s["slot"]] is not None for s in group_slots if page in s["pages"])
                for page in source_pages
            ),
            "alternative_admitted": sum(
                all(admitted[s["slot"]] is not None for s in group_slots if page in s["pages"])
                for page in source_pages
            ),
        }
        throughput.append(
            {
                "workload": group["workload"],
                "arm": group["arm"],
                "wall_seconds": duration,
                "page_counts": counts,
                "pages_per_minute": {
                    k: round(60 * v / duration, 3) if duration else None for k, v in counts.items()
                },
            }
        )
    return {
        "version": "f1-c4-p2-r-v1",
        "reasoning_effort": "medium",
        "slots": rows,
        "throughput": throughput,
        "engineering_scores": score(rows, admitted, frozen, Path(args[1])),
    }


def score(rows, admitted, frozen, private):
    review = read(HERE / "p2-r-adjudication.json")
    workloads = read(HERE / "benchmark.json")["workloads"]
    pages = read(private / "holdout-source-review.json")["pages"]
    tags = {f"@{p['id']}/{e['id']}": e["tag"] for p in pages for e in p["equipment"]}
    subjects = {
        workload: {s[0]: s[1:] for s in gold["subjects"]} for workload, gold in workloads.items()
    }
    mapping = {row["slot"]: row for row in review["equipment"]}
    by_slot = {row["slot"]: row for row in rows}
    scores = {}
    for name, results in (("frozen", frozen), ("alternative", admitted)):
        scores[name] = {}
        for arm in "ABCD":
            count = Counter()
            scores[name][arm] = count
            for row in rows:
                if row["arm"] != arm:
                    continue
                n, case = row["slot"], row["workload"]
                result = results[n]
                if n in mapping:
                    gold = subjects[case]
                    allowed_pages = set(by_slot[n]["pages"])
                    for _, tag, source_pages in gold.values():
                        if allowed_pages.intersection(source_pages):
                            count["recognition_opportunities"] += 1
                            count["required_tags"] += tag is not None
                    if result:
                        count["recognition_claims"] += len(result["equipment"])
                        matches = mapping[n]["subject_ordinals"]
                        if len(matches) != len(set(s for s in matches if s)) + matches.count(None):
                            raise ValueError("Duplicate adjudicated subject within slot")
                        for eq, subject in zip(result["equipment"], matches, strict=True):
                            if subject is None:
                                continue
                            typ, tag, _ = gold[subject]
                            count["recognition_correct"] += 1
                            count["registry_type_correct"] += eq["type"] == typ
                            count["required_tags_correct"] += tag is not None and eq[
                                "tag"
                            ] == tags.get(tag, tag)
            for item in review["probes"]:
                if item["arm"] != arm:
                    continue
                case = item["workload"]
                subject, key, value, unit, page, origin, _ = workloads[case]["probes"][
                    item["probe_ordinal"] - 1
                ]
                if subject != item["subject"] or key != item["attribute"]:
                    raise ValueError("Adjudication drift")
                if origin == "ABSTAIN":
                    count["abstentions_correct"] += item["engineering_verdict"] == "ABSTAINED"
                    continue
                count["attribute_opportunities"] += 1
                if item["engineering_verdict"] != "CORRECT":
                    continue
                n = item["slot"]
                if by_slot[n]["arm"] != arm or page not in by_slot[n]["pages"]:
                    raise ValueError("Wrong adjudicated arm or page")
                result = results[n]
                claim = (
                    next(
                        (
                            r
                            for r in result["assertions"]
                            if r["assertion_ref"] == f"attr-{item['assertion_ordinal']}"
                        ),
                        None,
                    )
                    if result
                    else None
                )
                if claim is None:
                    continue
                parents = mapping[n if n in mapping else n - 1]["subject_ordinals"]
                refs = [f"equipment-{i}" for i, ident in enumerate(parents, 1) if ident == subject]
                typ = subjects[case][subject][0]
                expected = verify_scalar(typ, key, {"value": value, "unit": unit})[2]
                if (
                    claim["attribute"] != key
                    or claim["origin"] != origin
                    or claim["owner_refs"] != refs
                    or not refs
                    or expected is None
                    or claim["normalized"] != expected
                ):
                    raise ValueError(f"Incorrect credited assertion in slot {n}")
                count["attribute_correct"] += 1
                verdict = item["evidence_verdict"]
                if verdict != "NOT_REVIEWED":
                    count["focused_evidence_reviewed"] += 1
                    count["focused_evidence_sufficient"] += verdict == "SUFFICIENT"
    return scores


if __name__ == "__main__":
    print(json.dumps(replay(sys.argv[1:]), indent=2))
