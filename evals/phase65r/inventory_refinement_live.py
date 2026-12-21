"""Frozen H.9E request verification and settlement. Transport is injected separately."""

import json
from dataclasses import dataclass
from decimal import Decimal
from functools import partial

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_supplement_preview import COUNT_FIELDS
from .h6_batch import run_batch
from .h6_scoring import verify_receipts
from .inventory_refinement import admit_refined
from .inventory_trial import GATE, OUTPUT, TERRA, full_output_cost
from .ledger import read_json, unique_keys
from .requests import sha

BINDING = "20a31d7c961d28fb51cee868069d4fd0a2f307343dec23f3eec42e484431a921"
INSTRUCTIONS = "cd15ef2a7cbb9301c0775c499b2aad20795c4d337a308344aab4c17ca238d96f"
CEILING = Decimal("2.92")
LIMITS = {"H9E": (8, OUTPUT)}


@dataclass(frozen=True)
class Pinned:
    entry: dict
    wire: bytes
    count_wire: bytes
    arm = "H9E"

    @property
    def key(self):
        return self.entry["document"]

    def reserve(self, count):
        return full_output_cost(TERRA, count) if count else Decimal(OUTPUT) * 5 / 1_000_000


def verify(source, preview, reproduced):
    manifest = read_json(preview / "manifest.json")
    if (
        manifest != read_json(reproduced / "manifest.json")
        or manifest["binding"] != BINDING
        or identity_hash(manifest["entries"]) != BINDING
        or manifest["model"] != TERRA
        or manifest["instructions_sha256"] != INSTRUCTIONS
        or (manifest["count_limit"], manifest["generation_limit"]) != (8, 8)
        or (manifest["max_in_flight"], manifest["retries"]) != (1, 0)
    ):
        raise ValueError("H.9E preview differs from the authorized package")
    requests = []
    for row in manifest["entries"]:
        name = row["document"]
        wire, count = [(preview / f"{name}{suffix}.json").read_bytes() for suffix in ("", "-count")]
        body = json.loads(wire, object_pairs_hook=unique_keys)
        if (
            sha(wire) != row["body_sha256"]
            or sha(count) != row["count_sha256"]
            or count
            != canonical_json({key: body[key] for key in COUNT_FIELDS if key in body}).encode()
            or wire != (reproduced / f"{name}.json").read_bytes()
            or count != (reproduced / f"{name}-count.json").read_bytes()
            or sha((source / f"{name}.pdf").read_bytes()) != row["source_sha256"]
            or sha(body["instructions"].encode()) != INSTRUCTIONS
            or (row["max_input_tokens"], row["max_output_tokens"]) != (GATE, OUTPUT)
            or body["model"] != TERRA
            or body["max_output_tokens"] != OUTPUT
            or body["service_tier"] != "default"
            or body["prompt_cache_options"] != {"mode": "explicit"}
        ):
            raise ValueError(f"Frozen H.9E request differs for {name}")
        requests.append(Pinned(row, wire, count))
    reserved = sum(request.reserve(GATE) for request in requests)
    if len({item.key for item in requests}) != 8 or len(requests) != 8 or reserved > CEILING:
        raise ValueError("Frozen batch exceeds authorized attempts or budget")
    return requests


def settle(item, data, exact):
    raw = json.loads(data, object_pairs_hook=unique_keys)
    usage = raw["usage"]
    inp, out = usage["input_tokens"], usage["output_tokens"]
    details = usage.get("input_tokens_details") or {}
    cached = details.get("cached_tokens", 0)
    if (
        raw.get("model") != TERRA
        or raw.get("service_tier", "default") != "default"
        or any(type(tokens) is not int for tokens in (inp, out, cached))
        or not 0 <= cached <= inp <= exact <= GATE
        or not 0 <= out <= OUTPUT
        or details.get("cache_write_tokens", 0)
        or any((details.get("cache_write_tokens_details") or {}).values())
    ):
        raise ValueError("Unverified H.9E model, service tier or billing")
    cost = ((inp - cached) + cached * Decimal("0.05") + out * 5) / 1_000_000
    return usage, cost, admit_refined(raw, len(item.entry["pages"]))


run = partial(
    run_batch, limits=LIMITS, count_limit=8, input_limit=GATE, ceiling=CEILING, settle=settle
)
replay = partial(verify_receipts, input_limit=GATE, ceiling=CEILING, settle=settle)
