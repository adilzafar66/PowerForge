"""Freeze or reproduce the offline Strategy D qualification previews."""

import argparse
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from itertools import combinations
from pathlib import Path

from powerforge_engineering_model.registry import normalize_attribute_value
from powerforge_extraction.unified.batching import BatchRequest, plan_batches
from powerforge_extraction.unified.launch import limits
from powerforge_extraction.unified.profile import PROFILE
from powerforge_extraction.unified.provider import INPUT, MILLION, OUTPUT, reserve_cost
from powerforge_extraction.unified.source import digest
from powerforge_shared.config import Settings

from .direct_review import private_destination
from .h6_scoring import verify_receipts
from .i7a_batching_replay import _estimate, archived_plan
from .i7b1_stress_preview import PARENT_BINDING, _verify_reuse, freeze_or_check
from .i7b_qualification import (
    CEILING,
    INPUT_LIMIT,
    OUTPUT_LIMIT,
    Trial,
    freeze_or_verify,
    settle,
    trials,
)
from .ledger import read_json

CASES = {
    "same-parent": ("mixed_drawings_schneider", (2, 7, 8, 9)),
    "different-parent": ("mixed_drawings_schneider", (24, 26)),
    "transformers": ("mixed_drawings_eaton_4", (1, 2)),
    "meter-centres": ("mixed_drawings_schneider", (37, 38, 39, 40)),
}
CEILING_USD = Decimal("2.69")
COHORT = "r13h11b"


def build_trials(sources, archive):
    live = archive / COHORT / "live"
    receipts = {row["key"]: row for row in read_json(live / "results.json")}
    documents = {}
    for document, _ in CASES.values():
        if document not in documents:
            source, recognition, plan = archived_plan(
                sources, live, COHORT, receipts[document], limits(Settings(_env_file=None))
            )
            documents[document] = (
                source,
                {row.occurrence_id: row for row in recognition.occurrences},
                plan_batches(source, recognition, plan),
            )
    requests = []
    for case, (document, ordinals) in CASES.items():
        source, rows, plan = documents[document]
        (batch,) = (
            request
            for request in plan.requests
            if isinstance(request, BatchRequest)
            and tuple(rows[m.control.unit.unit_id].ordinal for m in request.members) == ordinals
        )
        members = []
        for member in batch.members:
            control = member.control
            row = rows[control.unit.unit_id]
            members.append(
                {
                    "equipment_id": member.equipment_id,
                    "ordinal": row.ordinal,
                    "tag": row.tag,
                    "position": row.position,
                    "pages": list(control.pages),
                    "control_identity": control.identity,
                }
            )
        page_sets = [set(member["pages"]) for member in members]
        common = {
            "case": case,
            "document": document,
            "equipment_type": batch.members[0].control.unit.equipment_type,
            "source_sha256": source.binding.source_sha256,
            "recognition_response_sha256": receipts[document]["response_sha256"],
        }
        for member, row in zip(batch.members, members, strict=True):
            requests.append(
                Trial(
                    f"{case}-{member.equipment_id}",
                    "individual",
                    common | {"members": [row], "identity": member.control.identity},
                    member.control,
                )
            )
        requests.append(
            Trial(
                f"{case}-batch",
                "batch",
                common
                | {
                    "members": members,
                    "identity": batch.identity,
                    "reported_parents": [
                        rows[member.control.unit.unit_id].parent_assembly
                        for member in batch.members
                    ],
                    "minimum_jaccard": str(
                        min(Fraction(len(a & b), len(a | b)) for a, b in combinations(page_sets, 2))
                    ),
                },
                batch.request,
                batch,
            )
        )
    return requests, documents


def preview(sources, archive):
    requests, documents = build_trials(sources, archive)
    previous = archive / "i7b"
    old = trials(sources, archive)
    if freeze_or_verify(old, previous / "frozen", previous / "reference.json") != PARENT_BINDING:
        raise ValueError("Unexpected I.7B controls")
    receipts, _ = verify_receipts(
        old, previous / "live", input_limit=INPUT_LIMIT, ceiling=CEILING, settle=settle
    )
    old = {item.key: item for item in old}
    receipts = {item["key"]: item for item in receipts}
    reuse, fresh = [], []
    for item in requests:
        if item.arm == "individual" and item.entry["case"] == "meter-centres":
            key = f"bus-{item.entry['members'][0]['equipment_id']}"
            reuse.append(_verify_reuse(item, old[key], receipts[key]))
        else:
            fresh.append(item)
    # Use observed output as a planning illustration, and reserve the full output cap.
    observations = [
        receipt["usage"]["output_tokens"]
        for receipt in receipts.values()
        if receipt["arm"] == "individual"
    ]
    per_owner_output = max(observations)
    entries = []
    for item in fresh:
        source = documents[item.entry["document"]][0]
        input_range = _estimate(item.request, source)
        output_estimate = per_owner_output * len(item.entry["members"])
        entries.append(
            item.entry
            | {
                "key": item.key,
                "arm": item.arm,
                "pages": list(item.request.pages),
                "body_sha256": digest(item.wire),
                "count_sha256": digest(item.count_wire),
                "generation_bytes": len(item.wire),
                "input_sensitivity": list(input_range),
                "output_allowance_estimate": output_estimate,
                "estimated_cost_usd": [
                    str((INPUT * tokens + OUTPUT * output_estimate) / MILLION)
                    for tokens in input_range
                ],
            }
        )
    reservation = len(fresh) * reserve_cost(INPUT_LIMIT)
    if (
        Counter(item.arm for item in fresh) != {"individual": 8, "batch": 4}
        or len(reuse) != 4
        or reservation > CEILING_USD
        or PROFILE.attribute_input_limit != INPUT_LIMIT
        or PROFILE.max_output_tokens != OUTPUT_LIMIT
        or PROFILE.model != "gpt-6.1-terra"
        or PROFILE.generation_envelope()["reasoning"] != {"effort": "low"}
    ):
        raise ValueError("Unexpected cohort, model, capacity or reservation")
    return requests, {
        "control_binding": PARENT_BINDING,
        "profile_fingerprint": PROFILE.fingerprint,
        "generation_limit": len(fresh),
        "count_limit": len(fresh),
        "input_limit": INPUT_LIMIT,
        "output_limit": OUTPUT_LIMIT,
        "ceiling_usd": str(CEILING_USD),
        "maximum_reservation_usd": str(reservation),
        "estimated_cost_usd": [
            str(sum(Decimal(row["estimated_cost_usd"][i]) for row in entries)) for i in range(2)
        ],
        "one_in_flight": True,
        "automatic_retries": 0,
        "new": entries,
        "reused": reuse,
    }


def verify_reference(requests, reference):
    """Confirm the scoring targets bind the owners and are in scope for both arms."""
    batches = {request.entry["case"]: request for request in requests if request.batch is not None}
    if set(reference["cases"]) != set(batches) or set(reference["provenance"]) != set(batches):
        raise ValueError("Reference cases differ from frozen request cases")
    for case, batch in batches.items():
        owners = reference["cases"][case]
        if (
            set(owners) != {member["equipment_id"] for member in batch.entry["members"]}
            or reference["provenance"][case]["source_sha256"] != batch.entry["source_sha256"]
            or len({owner["source_id"] for owner in owners.values()}) != len(owners)
        ):
            raise ValueError(f"Reference owners or source differ for {case}")
        for member in batch.entry["members"]:
            owner = owners[member["equipment_id"]]
            pages = set(member["pages"])
            core = owner["fields"]
            supplemental = owner["supplemental_targets"]
            if (
                not core
                or len({item["key"] for item in core}) != len(core)
                or len({item["id"] for item in supplemental}) != len(supplemental)
            ):
                raise ValueError(f"Missing or duplicate scoring targets for {case}")
            for field in [*core, *supplemental]:
                paths = (
                    [set(field["pages"])]
                    if "pages" in field
                    else [
                        {loc["page"] for loc in path["facts"] + path["prerequisites"]}
                        for path in field["paths"]
                    ]
                )
                if not any(path and path <= pages for path in paths):
                    raise ValueError(
                        f"Reference evidence for {case}/{field['key']} is out of scope"
                    )
                normalize_attribute_value(
                    batch.entry["equipment_type"], field["key"], field["value"], field["unit"]
                )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "verify"))
    parser.add_argument("sources", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    bundle = preview(args.sources, args.archive)
    target = private_destination(args.target)
    verify_reference(bundle[0], read_json(target / "reference.json"))
    manifest = freeze_or_check(*bundle, target, freeze=args.mode == "freeze")
    print(f"Verified frozen Strategy D qualification binding {manifest['binding']}")


if __name__ == "__main__":
    main()
