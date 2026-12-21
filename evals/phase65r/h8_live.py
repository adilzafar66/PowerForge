"""Pinned H.8B settlement. Network transport is deliberately supplied by the caller."""

import json
from dataclasses import dataclass
from decimal import Decimal
from functools import partial
from pathlib import Path

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_supplement_preview import COUNT_FIELDS
from .h6_batch import run_batch, settle_generation
from .h8_comparison import admit_archived
from .h8_preflight import CASES, CEILING, INPUT_GATE, MAX_GENERATIONS, sizing
from .ledger import read_json, unique_keys
from .multidocument import REVIEW_PROFILE
from .requests import sha

BINDING = "827f4ed1fbee77dcee53f94325d6e05e24957f808c90ab57fec53d033b33f297"
LIMITS = {"A": (11, 16_384), "B": (3, 32_768), "C": (3, 32_768), "D": (3, 32_768)}


@dataclass(frozen=True)
class PinnedRequest:
    entry: dict
    wire: bytes
    subject: dict
    preflight: Path

    @property
    def arm(self):
        return self.entry["arm"]

    @property
    def key(self):
        return f"{self.entry['case']}-{self.entry['request']}"

    @property
    def count_wire(self):
        body = json.loads(self.wire, object_pairs_hook=unique_keys)
        return canonical_json({key: body[key] for key in COUNT_FIELDS if key in body}).encode()

    def reserve(self, count):
        return Decimal(
            str(
                REVIEW_PROFILE.cost(
                    count,
                    LIMITS[self.arm][1],
                    cache_write_12h=count if self.arm == "A" else 0,
                )
            )
        )

    def admit_bytes(self, data):
        return admit_archived(
            self.preflight,
            self.entry,
            self.subject,
            data,
            {"request_sha256": sha(self.wire), "response_sha256": sha(data)},
        )


def verified_requests(preflight, reproduced, subjects):
    manifest = read_json(preflight / "manifest.json")
    if (
        manifest != read_json(reproduced / "manifest.json")
        or manifest["binding"] != BINDING
        or identity_hash(manifest["entries"]) != BINDING
        or len(manifest["entries"]) != MAX_GENERATIONS
        or set(subjects) != CASES.keys()
    ):
        raise ValueError("Frozen H.8A manifest binding differs")
    requests = []
    for entry in manifest["entries"]:
        rel = f"{entry['case']}/{entry['request']}"
        wire = (preflight / f"{rel}.json").read_bytes()
        request = PinnedRequest(entry, wire, subjects[entry["case"]], preflight)
        body = json.loads(wire, object_pairs_hook=unique_keys)
        if (
            wire != (reproduced / f"{rel}.json").read_bytes()
            or sha(request.count_wire) != entry["count_sha256"]
            or body["store"] is not False
            or body["max_output_tokens"] != LIMITS[request.arm][1]
            or any(entry[k] != v for k, v in sizing(request.arm, wire).items())
            or body["service_tier"] != "default"
        ):
            raise ValueError("Exact authorized H.8A body differs")
        if request.arm == "A":
            binding = read_json(preflight / f"{rel}-binding.json")
            if (
                binding != read_json(reproduced / f"{rel}-binding.json")
                or identity_hash(binding) != entry["production_binding_sha256"]
            ):
                raise ValueError("Frozen production recognition prerequisite differs")
        requests.append(request)
    if sum(item.reserve(INPUT_GATE) for item in requests) > CEILING:
        raise ValueError("Full maximum reservation exceeds authorization")
    return requests


def settle_h8(item, data, tokens):
    raw = json.loads(data, object_pairs_hook=unique_keys)
    if raw.get("model") != item.entry["model"] or raw.get("service_tier", "default") != "default":
        raise ValueError("Unverified provider model or service tier")
    return settle_generation(
        item,
        data,
        tokens,
        limits=LIMITS,
        nonwriting_arms=("B", "C", "D"),
        admit_bytes=item.admit_bytes,
    )


run_h8 = partial(
    run_batch,
    limits=LIMITS,
    count_limit=MAX_GENERATIONS,
    input_limit=INPUT_GATE,
    ceiling=CEILING,
    all_within_capacity=True,
    settle=settle_h8,
)
