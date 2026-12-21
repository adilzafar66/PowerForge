"""Verify and settle only the six authorized H.9D recognition requests."""

import json
from dataclasses import dataclass
from functools import partial

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_supplement_preview import COUNT_FIELDS
from .h6_batch import run_batch
from .h6_scoring import verify_receipts
from .inventory_admission import project
from .inventory_trial import CEILING, DOCUMENTS, GATE, LUNA, OUTPUT, RATES, TERRA, full_output_cost
from .ledger import read_json, unique_keys
from .requests import sha

BINDING = "87e6d4d370611837c4d86f1ef06769c53b89c327841068624a16af45c28a5a09"
MODELS = {"C": LUNA, "D": TERRA}
LIMITS = {arm: (3, OUTPUT) for arm in MODELS}


@dataclass(frozen=True)
class Pinned:
    entry: dict
    wire: bytes
    count_wire: bytes

    @property
    def arm(self):
        return self.entry["arm"]

    @property
    def key(self):
        return f"{self.arm}-{self.entry['document']}"

    def reserve(self, tokens):
        return (
            full_output_cost(self.entry["model"], tokens)
            if tokens
            else RATES[self.entry["model"]][1] * OUTPUT / 1_000_000
        )


def verify(source, preview, reproduced):
    manifest = read_json(preview / "manifest.json")
    if (
        manifest != read_json(reproduced / "manifest.json")
        or manifest["binding"] != BINDING
        or identity_hash(manifest["entries"]) != BINDING
        or manifest["max_new_generations"] != 6
        or manifest["max_optional_exact_counts"] != 6
    ):
        raise ValueError("H.9D preview differs from the approved package")
    requests = []
    for row in manifest["entries"]:
        arm, name = row["arm"], row["document"]
        if arm not in MODELS:
            continue
        stem = f"{arm}-{name}"
        wire, count = [(preview / f"{stem}{suffix}.json").read_bytes() for suffix in ("", "-count")]
        parsed = json.loads(wire, object_pairs_hook=unique_keys)
        if (
            row["status"] != "proposed"
            or row["model"] != MODELS[arm]
            or parsed["model"] != MODELS[arm]
            or parsed["max_output_tokens"] != OUTPUT
            or parsed["prompt_cache_options"] != {"mode": "explicit"}
            or parsed["service_tier"] != "default"
            or row["max_input_tokens"] != GATE
            or sha(wire) != row["request_sha256"]
            or sha(count) != row["count_sha256"]
            or sha((source / f"{name}.pdf").read_bytes()) != row["source_sha256"]
            or count
            != canonical_json({key: parsed[key] for key in COUNT_FIELDS if key in parsed}).encode()
            or wire != (reproduced / f"{stem}.json").read_bytes()
            or count != (reproduced / f"{stem}-count.json").read_bytes()
        ):
            raise ValueError(f"H.9D request binding differs for {stem}")
        requests.append(Pinned(row, wire, count))
    if (
        len(requests) != 6
        or {(item.arm, item.entry["document"]) for item in requests}
        != {(arm, name) for arm in MODELS for name in DOCUMENTS}
        or sum(item.reserve(GATE) for item in requests) > CEILING
    ):
        raise ValueError("H.9D request inventory or budget differs")
    return requests


def settle(item, data, exact):
    raw = json.loads(data, object_pairs_hook=unique_keys)
    model = item.entry["model"]
    usage = raw["usage"]
    inp, out = usage["input_tokens"], usage["output_tokens"]
    details = usage.get("input_tokens_details") or {}
    cached = details.get("cached_tokens", 0)
    if (
        raw.get("model") != model
        or raw.get("service_tier", "default") != "default"
        or any(type(tokens) is not int for tokens in (inp, out, cached))
        or not 0 <= cached <= inp <= exact <= GATE
        or not 0 <= out <= OUTPUT
        or details.get("cache_write_tokens", 0)
    ):
        raise ValueError("Unverified H.9D model, tier or billing")
    rate_in, rate_out = RATES[model]
    rate_cached = rate_in / (10 if model == LUNA else 20)
    cost = ((inp - cached) * rate_in + cached * rate_cached + out * rate_out) / 1_000_000
    admission = project(raw, item.entry["pages"], model=model, simplified=True)
    return usage, cost, admission


run = partial(
    run_batch,
    limits=LIMITS,
    count_limit=6,
    input_limit=GATE,
    ceiling=CEILING,
    all_within_capacity=True,
    settle=settle,
)
replay = partial(verify_receipts, input_limit=GATE, ceiling=CEILING, settle=settle)
