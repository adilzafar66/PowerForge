"""H.9C exact archived-preview qualification. HTTP transport is caller-supplied."""

import json
from collections import Counter
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path

from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.stage_contracts import ImageRecognitionRequest

from .attribute_supplement_preview import COUNT_FIELDS
from .h6_batch import run_batch, settle_generation
from .h6_scoring import verify_receipts
from .h9_archive import CEILING, admit_focused_fixture, admit_review, reservation
from .h9_contract import EngineeringReview, FocusedReview
from .ledger import read_json, unique_keys
from .requests import sha
from .review_recovery import completed_payload
from .targeted_recognition import admit_targeted_response

BINDING = "22ec94d4b5127ebd939ee2f5dbba38c41c03893265b3df12966b619a68d07ad1"
REPLAY = "6a76eea9de8c8155af6daabea6da7ad78aa1d1c23fda0b972c447dd24db73da7"
LUNA = "gpt-6-luna"

FAMILIES = {
    "stage1": (8, 32_768, 200_000),
    "stage2_graphical": (8, 16_384, 48_000),
    "stage2_control": (2, 16_384, 48_000),
    "stage3_focus": (4, 8_192, 12_000),
}
LIMITS = {key: values[:2] for key, values in FAMILIES.items()}
NONWRITING = ("stage1", "stage3_focus")


def check_schema(node):
    if isinstance(node, dict):
        if node.get("type") == "object" and (
            node.get("additionalProperties") is not False
            or sorted(node.get("required", [])) != sorted(node.get("properties", {}))
        ):
            raise ValueError("Pinned Structured Outputs object is not closed and fully required")
        if {
            "allOf",
            "not",
            "dependentRequired",
            "dependentSchemas",
            "if",
            "then",
            "else",
        } & node.keys():
            raise ValueError("Pinned schema contains unsupported composition")
        for value in node.values():
            check_schema(value)
    elif isinstance(node, list):
        for value in node:
            check_schema(value)


@dataclass(frozen=True)
class Pinned:
    entry: dict
    wire: bytes
    count_wire: bytes
    source: Path
    replay: dict
    context: ImageRecognitionRequest | None

    @property
    def key(self):
        return self.entry["key"]

    @property
    def arm(self):
        return self.entry["role"]

    @property
    def gate(self):
        return FAMILIES[self.arm][2]

    def reserve(self, count):
        return reservation(count, FAMILIES[self.arm][1], caching=self.arm not in NONWRITING)

    def admit(self, data):
        raw = json.loads(data, object_pairs_hook=unique_keys)
        if completed_payload(raw) is None:
            return {"status": "invalid_envelope"}
        if self.arm == "stage1":
            packet, problems = admit_review(raw, len(self.entry["pages"]))
            status = (
                "invalid"
                if any(row["code"] == "invalid_envelope" for row in problems)
                else ("partial" if problems else "admitted")
            )
            return {
                "status": status,
                "packet": packet.model_dump(mode="json"),
                "diagnostics": problems,
            }
        if self.context is not None:
            result = admit_targeted_response(raw, self.context)
            return {
                "status": "admitted" if result.result is not None else "invalid",
                "result": result.result.model_dump(mode="json") if result.result else None,
                "diagnostics": result.diagnostics,
                "fatal": [issue.model_dump(mode="json") for issue in result.fatal],
                "counters": {
                    key: value
                    for key, value in asdict(result).items()
                    if key not in {"result", "diagnostics", "fatal"}
                },
            }
        decoded = admit_focused_fixture(
            self.source.read_bytes(),
            self.wire,
            {
                "source_sha256": self.entry["source_sha256"],
                "request_sha256": sha(self.wire),
                "response_sha256": sha(data),
            },
            data,
            EngineeringReview.model_validate(
                self.replay[self.entry["document"]]["admitted_packet"]
            ),
        )
        return {
            "status": "partial" if decoded.diagnostics else "admitted",
            "packet": decoded.packet.model_dump(mode="json"),
            "findings": list(decoded.findings),
            "diagnostics": list(decoded.diagnostics),
        }


def verify_preview(source_root, frozen, reproduced):
    manifest = read_json(frozen / "manifest.json")
    replay = read_json(frozen / "replay.json")
    if (
        manifest != read_json(reproduced / "manifest.json")
        or replay != read_json(reproduced / "replay.json")
        or manifest["binding"] != BINDING
        or identity_hash(manifest["entries"]) != BINDING
        or manifest["replay_binding"] != REPLAY
        or identity_hash(replay) != REPLAY
    ):
        raise ValueError("Frozen H.9B qualification inventory differs")
    requests = []
    source_digests = {}
    for entry in manifest["entries"]:
        key, role, name = (entry[field] for field in ("key", "role", "document"))
        wire, count = [(frozen / f"{key}{suffix}.json").read_bytes() for suffix in ("", "-count")]
        source = source_root / f"{name}.pdf"
        if name not in source_digests:
            source_digests[name] = sha(source.read_bytes())
        body = json.loads(wire, object_pairs_hook=unique_keys)
        fmt = body["text"]["format"]
        cache = body.get("prompt_cache_options")
        if (
            wire != (reproduced / f"{key}.json").read_bytes()
            or count != (reproduced / f"{key}-count.json").read_bytes()
            or count
            != canonical_json({key: body[key] for key in COUNT_FIELDS if key in body}).encode()
            or sha(wire) != entry["body_sha256"]
            or sha(count) != entry["count_sha256"]
            or source_digests[name] != entry["source_sha256"]
            or entry["status"] != "preview"
            or (entry["max_output_tokens"], entry["max_input_tokens"]) != FAMILIES[role][1:]
            or body["max_output_tokens"] != entry["max_output_tokens"]
            or len(wire) != entry["bytes"]
            or body["model"] != LUNA
            or body["store"] is not False
            or body.get("service_tier", "default") != "default"
            or fmt["type"] != "json_schema"
            or fmt["strict"] is not True
            or (role in NONWRITING and cache != {"mode": "explicit"})
            or (role not in NONWRITING and cache is not None)
        ):
            raise ValueError(f"Frozen request contract differs for {key}")
        check_schema(fmt["schema"])
        expected_schema = {"stage1": EngineeringReview, "stage3_focus": FocusedReview}.get(role)
        if expected_schema and fmt["schema"] != expected_schema.model_json_schema():
            raise ValueError("Frozen local response contract differs")
        context = None
        if role not in NONWRITING:
            context_path = f"{key}-context.json"
            raw = (frozen / context_path).read_bytes()
            context = ImageRecognitionRequest.model_validate_json(raw)
            if (
                raw != (reproduced / context_path).read_bytes()
                or context.page.source_sha256 != entry["source_sha256"]
                or entry["pages"] != [context.page.owner.page_number]
                or identity_hash(context.page.model_dump(mode="json")) != context.page_context_hash
            ):
                raise ValueError(f"Frozen original-page recognition context differs for {key}")
        item = Pinned(entry, wire, count, source, replay, context)
        if item.reserve(item.gate) != type(CEILING)(entry["reservation_usd"]):
            raise ValueError("Frozen reservation differs from approved manifest")
        requests.append(item)
    by_key = {item.key: item for item in requests}
    target = by_key["target-mv_transformer_triton-002"]
    control = by_key["control-mv_transformer_triton-002"]
    left, right = (json.loads(item.wire) for item in (target, control))
    if (
        target.entry["pages"] != [2]
        or target.context != control.context
        or left["input"][0]["content"][0] != right["input"][0]["content"][0]
        or left["text"] != right["text"]
        or left["instructions"] == right["instructions"]
        or len(by_key) != 22
        or Counter(item.arm for item in requests)
        != {key: values[0] for key, values in FAMILIES.items()}
        or sum(item.reserve(item.gate) for item in requests) > CEILING
    ):
        raise ValueError("Frozen Triton pair or batch limit differs")
    order = {"stage1": 0, "stage2_graphical": 1, "stage2_control": 1, "stage3_focus": 2}
    return sorted(requests, key=lambda item: order[item.arm])


def settle_h9(item, data, exact_input):
    raw = json.loads(data, object_pairs_hook=unique_keys)
    if raw.get("model") != LUNA or raw.get("service_tier", "default") != "default":
        raise ValueError("Unverified provider model or pricing tier")
    return settle_generation(
        item, data, exact_input, limits=LIMITS, nonwriting_arms=NONWRITING, admit_bytes=item.admit
    )


def gate(item):
    return item.gate


run_h9 = partial(
    run_batch, limits=LIMITS, count_limit=22, input_limit=gate, ceiling=CEILING, settle=settle_h9
)
verify_live = partial(verify_receipts, input_limit=gate, ceiling=CEILING, settle=settle_h9)
