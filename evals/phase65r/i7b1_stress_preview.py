"""Offline-only I.7B.1 preview construction and archive compatibility verification."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from powerforge_extraction.identities import identity_hash
from powerforge_extraction.unified.batching import BatchRequest, plan_batches
from powerforge_extraction.unified.launch import limits
from powerforge_extraction.unified.profile import PROFILE
from powerforge_extraction.unified.provider import INPUT, MILLION, OUTPUT, reserve_cost
from powerforge_extraction.unified.source import digest
from powerforge_shared.config import Settings

from .direct_review import private_destination
from .h6_scoring import verify_receipts
from .i7a_batching_replay import _estimate, archived_plan
from .i7b_qualification import (
    CEILING,
    INPUT_LIMIT,
    OUTPUT_LIMIT,
    Trial,
    freeze_or_verify,
    settle,
    trials,
)
from .ledger import locked_run, publish, read_json

PARENT_BINDING = "a17889ddd9f40bc2d0f6fc48a60c658dfb3018fe1584b147d3fae5a463dde1cb"
DOCUMENT = "dist_drawings_schneider"
BREAKER_ORDINALS = tuple(range(4, 12))
NEW_LIMITS = {"individual": 4, "four": 1, "eight": 1, "bus": 1}
SPENDING_CEILING = Decimal("1.57")


def _breaker_trials(sources, archive):
    live = archive / "r13h9f/live"
    receipt = next(item for item in read_json(live / "results.json") if item["key"] == DOCUMENT)
    source, recognition, plan = archived_plan(
        sources, live, "r13h9f", receipt, limits(Settings(_env_file=None))
    )
    ordinals = {row.occurrence_id: row.ordinal for row in recognition.occurrences}
    rows = {row.ordinal: row for row in recognition.occurrences}

    def members(batch):
        return tuple(ordinals[member.control.unit.unit_id] for member in batch.members)

    four = [
        item
        for item in plan_batches(source, recognition, plan).requests
        if isinstance(item, BatchRequest)
        and members(item) in (BREAKER_ORDINALS[:4], BREAKER_ORDINALS[4:])
    ]
    (eight,) = [
        item
        for item in plan_batches(
            source, recognition, plan, experimental_eight_breakers=True
        ).requests
        if isinstance(item, BatchRequest) and members(item) == BREAKER_ORDINALS
    ]
    if [members(batch) for batch in four] != [BREAKER_ORDINALS[:4], BREAKER_ORDINALS[4:]]:
        raise ValueError("The four-member controls differ from the unchanged production routing")
    if [m.control for batch in four for m in batch.members] != [m.control for m in eight.members]:
        raise ValueError("The four- and eight-member requests do not use identical owner controls")

    common = {
        "document": DOCUMENT,
        "equipment_type": "LV_BREAKER",
        "source_sha256": source.binding.source_sha256,
        "recognition_response_sha256": receipt["response_sha256"],
    }

    def entry(owner_id, control):
        row = rows[ordinals[control.unit.unit_id]]
        if row.equipment_type != "LV_BREAKER":
            raise ValueError("Unexpected type in the stress set")
        return {
            "equipment_id": owner_id,
            "ordinal": row.ordinal,
            "tag": row.tag,
            "position": row.position,
            "pages": list(control.pages),
            "control_identity": control.identity,
        }

    individual = [
        Trial(
            f"breaker-individual-{n}",
            "individual",
            common | {"members": [entry("E1", m.control)], "identity": m.control.identity},
            m.control,
        )
        for n, m in zip(BREAKER_ORDINALS, eight.members, strict=True)
    ]
    batched = [
        Trial(
            f"breaker-{arm}-{members(batch)[0]}",
            arm,
            common
            | {
                "members": [entry(m.equipment_id, m.control) for m in batch.members],
                "identity": batch.identity,
            },
            batch.request,
            batch,
        )
        for arm, batch in (("four", four[0]), ("four", four[1]), ("eight", eight))
    ]
    return source, individual, batched


def _verify_reuse(new, old, receipt):
    if (
        old.wire != new.wire
        or old.count_wire != new.count_wire
        or receipt["status"] not in {"completed", "partial"}
        or old.entry["identity"] != new.entry["identity"]
        or [
            {key: value for key, value in member.items() if key != "equipment_id"}
            for member in old.entry["members"]
        ]
        != [
            {key: value for key, value in member.items() if key != "equipment_id"}
            for member in new.entry["members"]
        ]
    ):
        raise ValueError(f"Archived receipt is incompatible with {new.key}")
    return {
        "comparison_key": new.key,
        "receipt_key": old.key,
        "request_sha256": receipt["request_sha256"],
        "count_sha256": receipt["count_sha256"],
        "response_sha256": receipt["response_sha256"],
        "admission_sha256": receipt["admission_sha256"],
        "receipts": {
            key: receipt[key]
            for key in ("usage", "cost_usd", "latency_seconds", "input_tokens_exact")
        },
        "member_map": [
            [current["equipment_id"], previous["equipment_id"], current["ordinal"]]
            for current, previous in zip(new.entry["members"], old.entry["members"], strict=True)
        ],
    }


def preview(sources, archive):
    previous = archive / "i7b"
    old_requests = trials(sources, archive)
    binding = freeze_or_verify(old_requests, previous / "frozen", previous / "reference.json")
    if binding != PARENT_BINDING:
        raise ValueError("Unexpected I.7B parent binding")
    old_receipts, _ = verify_receipts(
        old_requests,
        previous / "live",
        input_limit=INPUT_LIMIT,
        ceiling=CEILING,
        settle=settle,
    )
    old = {item.key: item for item in old_requests}
    receipts = {item["key"]: item for item in old_receipts}

    source, individual, (first, second, eight) = _breaker_trials(sources, archive)
    reuse = [
        _verify_reuse(item, old[f"overlap-E{index}"], receipts[f"overlap-E{index}"])
        for index, item in enumerate(individual[4:], 1)
    ]
    reuse.append(_verify_reuse(second, old["overlap-batch"], receipts["overlap-batch"]))
    reuse.extend(
        _verify_reuse(old[key], old[key], receipts[key])
        for key in ("bus-E1", "bus-E2", "bus-E3", "bus-E4", "bus-batch")
    )
    bus = old["bus-batch"]
    bus_repeat = Trial("bus-repeat", "bus", bus.entry, bus.request, bus.batch)
    fresh = [*individual[:4], first, eight, bus_repeat]
    if Counter(item.arm for item in fresh) != NEW_LIMITS:
        raise ValueError("Unexpected stress trial request count")
    reservation = sum(reserve_cost(INPUT_LIMIT) for item in fresh)
    if reservation > SPENDING_CEILING:
        raise ValueError("Worst-case reservation exceeds the proposed ceiling")

    # Carry over both measured bus usage and the output observed for the four overlapping
    # breakers. For four similarly sized new subjects, double that batch's observed output.
    batch_output = receipts["overlap-batch"]["usage"]["output_tokens"]
    entries = []
    for index, item in enumerate(fresh):
        body = json.loads(item.wire)
        if (
            any(body[key] != value for key, value in PROFILE.generation_envelope().items())
            or item.request.input_limit != INPUT_LIMIT
            or body["max_output_tokens"] != OUTPUT_LIMIT
        ):
            raise ValueError("Profile or token gates differ from the qualified configuration")
        if item.arm == "bus":
            inp = receipts[bus.key]["input_tokens_exact"]
            input_sensitivity = (inp, inp)
            output_estimate = receipts[bus.key]["usage"]["output_tokens"]
        else:
            input_sensitivity = _estimate(item.request, source)
            output_estimate = (
                receipts[f"overlap-E{index + 1}"]["usage"]["output_tokens"]
                if item.arm == "individual"
                else batch_output * (2 if item.arm == "eight" else 1)
            )
        cost = [
            str((INPUT * inp + OUTPUT * output_estimate) / MILLION) for inp in input_sensitivity
        ]
        entries.append(
            item.entry
            | {
                "key": item.key,
                "arm": item.arm,
                "pages": list(item.request.pages),
                "body_sha256": digest(item.wire),
                "count_sha256": digest(item.count_wire),
                "generation_bytes": len(item.wire),
                "input_sensitivity": list(input_sensitivity),
                "output_estimate": output_estimate,
                "estimated_cost_usd": cost,
            }
        )
    return fresh, {
        "parent_binding": binding,
        "generation_limit": len(fresh),
        "count_limit": len(fresh),
        "input_limit": INPUT_LIMIT,
        "output_limit": OUTPUT_LIMIT,
        "ceiling_usd": str(SPENDING_CEILING),
        "maximum_reservation_usd": str(reservation),
        "estimated_cost_usd": [
            str(sum(Decimal(entry["estimated_cost_usd"][i]) for entry in entries)) for i in range(2)
        ],
        "one_in_flight": True,
        "automatic_retries": 0,
        "new": entries,
        "reused": reuse,
    }


def freeze_or_check(requests, manifest, target, *, freeze=False):
    data = manifest | {"reference_sha256": digest((target / "reference.json").read_bytes())}
    data["binding"] = identity_hash(data)
    destination = target / "frozen"
    with locked_run(destination):
        if freeze:
            if (destination / "manifest.json").exists():
                raise ValueError("Stress previews already frozen")
            for item in requests:
                (destination / f"{item.key}.json").write_bytes(item.wire)
                (destination / f"{item.key}-count.json").write_bytes(item.count_wire)
            publish(destination / "manifest.json", data)
        elif read_json(destination / "manifest.json") != data or any(
            (destination / f"{item.key}.json").read_bytes() != item.wire
            or (destination / f"{item.key}-count.json").read_bytes() != item.count_wire
            for item in requests
        ):
            raise ValueError("Stress trial differs from the frozen evidence or request bindings")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "verify"))
    parser.add_argument("sources", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    requests, manifest = preview(args.sources, args.archive)
    target = private_destination(args.target)
    data = freeze_or_check(requests, manifest, target, freeze=args.mode == "freeze")
    print(json.dumps(data, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
