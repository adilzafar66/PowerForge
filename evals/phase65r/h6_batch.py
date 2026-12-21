"""Pinned R1.3H.6 live batch preparation, settlement and receipt verification."""

import base64
import json
from dataclasses import asdict, dataclass
from decimal import Decimal
from time import monotonic

import pymupdf

from powerforge_document_processing.native_spatial import rasterize_pdf
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.stage_contracts import ImageRecognitionRequest

from .attribute_supplement_preview import COUNT_FIELDS
from .attribute_trial_admission import admit_provider_response
from .direct_review import LUNA, private_destination, verify_preflight
from .ledger import locked_run, publish, read_json, unique_keys
from .multidocument import REVIEW_PROFILE
from .requests import sha
from .targeted_recognition import (
    admit_pinned_preview,
    recognition_body,
    select_targets,
    source_context,
)

LIMITS = {"extraction": (19, 32_768), "targeted": (8, 16_384)}
COUNT_LIMIT = 27
INPUT_LIMIT = 48_000
CEILING = Decimal("0.51")


@dataclass(frozen=True)
class Preview:
    arm: str
    entry: dict
    wire: bytes
    subject: dict | None = None
    context: ImageRecognitionRequest | None = None

    @property
    def key(self):
        page = self.entry.get("page", self.entry.get("ordinal"))
        return f"{self.arm}-{self.entry['document']}-{page:03}"

    @property
    def count_wire(self):
        body = json.loads(self.wire, object_pairs_hook=unique_keys)
        return canonical_json({key: body[key] for key in COUNT_FIELDS if key in body}).encode()

    def reserve(self, count):
        # Production recognition uses implicit caching. Reserve the highest documented
        # cache-write rate on its entire input until exact settlement.
        return Decimal(
            str(
                REVIEW_PROFILE.cost(
                    count,
                    LIMITS[self.arm][1],
                    cache_write_12h=count if self.arm == "targeted" else 0,
                )
            )
        )

    def admit(self, raw):
        if self.context is not None:
            result = admit_pinned_preview(
                self.entry,
                self.wire,
                self.context,
                {
                    "request_sha256": self.entry["body_sha256"],
                    "context_sha256": self.entry["context_sha256"],
                    "response": raw,
                },
            )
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
        return admit_provider_response(raw, LUNA, self.subject, set(self.entry["pages"]))


def verify_bundle(source, h4, original, original_recovery, recovery, binding):
    """Validate the complete original allowlist and emit only still-eligible exact bytes."""
    manifest = read_json(original / "manifest.json")
    replay = read_json(recovery / "replay.json")
    older = read_json(original_recovery / "replay.json")
    if (
        manifest["binding"] != binding
        or binding != identity_hash({k: v for k, v in manifest.items() if k != "binding"})
        or replay["binding"] != identity_hash(replay["documents"])
        or older["binding"] != identity_hash(older["documents"])
        or manifest["recovery_binding"] != older["binding"]
        or [row["document"] for row in replay["documents"]]
        != [row["document"] for row in older["documents"]]
    ):
        raise ValueError("Manifest or replay binding mismatch")
    documents = {row["document"]: row for row in replay["documents"]}
    previous = {row["document"]: row for row in older["documents"]}
    candidates = {}
    for name, row in documents.items():
        review = read_json(recovery / name / "admission.json")
        if (
            row["admission_sha256"] != identity_hash(review)
            or row["response_sha256"] != previous[name]["response_sha256"]
            or row["source_sha256"] != previous[name]["source_sha256"]
        ):
            raise ValueError("Corrected review does not bind the original response")
        candidates[name] = select_targets(row, review)

    requests, omissions = [], []
    for arm, (limit, output) in LIMITS.items():
        if len(manifest[arm]) > limit:
            raise ValueError("Original manifest exceeds live authorization")
        for entry in manifest[arm]:
            name = entry["document"]
            if entry["exact_input_gate"] != INPUT_LIMIT or entry["max_output_tokens"] != output:
                raise ValueError("Pinned request exceeds authorized settings")
            if arm == "targeted":
                page = entry["page"]
                folder = original / name
                wire = (folder / f"page-{page:03}.json").read_bytes()
                context = ImageRecognitionRequest.model_validate_json(
                    (folder / f"page-{page:03}.context.json").read_bytes()
                )
                pdf = (source / f"{name}.pdf").read_bytes()
                source_sha = sha(pdf)
                parent = verify_preflight(h4 / name)
                if (
                    source_sha != parent["source_sha256"]
                    or source_sha != documents[name]["source_sha256"]
                    or source_sha != entry["source_sha256"]
                    or not 1 <= page <= parent["page_count"]
                ):
                    raise ValueError("Targeted request is bound to a different source PDF or page")
                image = png(wire)
                regenerated, width, height = rasterize_pdf(pdf, page)
                fresh_context = source_context(source_sha, page, image, width, height)
                if (
                    context != fresh_context
                    or entry["context_sha256"] != context.page_context_hash
                    or entry["dimensions"] != [width, height]
                    or recognition_body(image, context) != wire
                    or pixels(image) != pixels(regenerated)
                ):
                    raise ValueError("Unresolved targeted raster, page or request discrepancy")
                if sha(wire) != entry["body_sha256"] or len(wire) != entry["bytes"]:
                    raise ValueError("Exact authorized recognition bytes differ")
                if page not in candidates[name]:
                    omissions.append(entry | {"reason": "target_no_longer_eligible"})
                    continue
                requests.append(Preview(arm, entry, wire, context=context))
            else:
                ordinal = entry["ordinal"]
                old = previous[name]["requests"][ordinal - 1]
                new = documents[name]["requests"][ordinal - 1]
                wire = (original_recovery / name / f"request-{ordinal:03}.json").read_bytes()
                if (
                    (old["subject"], old["pages"]) != (new["subject"], new["pages"])
                    or old["pages"] != entry["pages"]
                    or old["body_sha256"] != entry["body_sha256"]
                ):
                    raise ValueError(
                        "Material change to recovered occurrence, pages or authorized hash"
                    )
                if sha(wire) != entry["body_sha256"] or len(wire) != entry["bytes"]:
                    raise ValueError("Exact authorized extraction bytes differ")
                if new["status"] != "preview_only":
                    omissions.append(entry | {"reason": new["status"]})
                    continue
                if (recovery / name / f"request-{ordinal:03}.json").read_bytes() != wire or new[
                    "body_sha256"
                ] != entry["body_sha256"]:
                    raise ValueError("Recovered generation body changed")
                requests.append(Preview(arm, entry, wire, subject=new["subject"]))
            if sha(wire) != entry["body_sha256"] or len(wire) != entry["bytes"]:
                raise ValueError("Exact authorized generation bytes differ")
            body = json.loads(wire)
            if body["model"] != LUNA or body["max_output_tokens"] != output or body["store"]:
                raise ValueError("Generation configuration is outside authorization")
    if len(requests) > COUNT_LIMIT or len({item.key for item in requests}) != len(requests):
        raise ValueError("Duplicate request or excessive count capacity")
    pinned = {(entry["document"], entry["page"]) for entry in manifest["targeted"]}
    additional = [
        {"document": doc, "page": page, "reasons": reasons}
        for doc, pages in candidates.items()
        for page, reasons in pages.items()
        if (doc, page) not in pinned
    ]
    return requests, omissions, additional


def png(wire):
    part = json.loads(wire)["input"][0]["content"][0]
    prefix, _, encoded = part["image_url"].partition(",")
    if prefix != "data:image/png;base64" or part["detail"] != "high":
        raise ValueError("Pinned high-detail PNG required")
    return base64.b64decode(encoded, validate=True)


def pixels(image):
    pixmap = pymupdf.Pixmap(image)
    return pixmap.width, pixmap.height, pixmap.n, sha(pixmap.samples)


def settle_generation(
    item, data, exact_input, *, limits=LIMITS, nonwriting_arms=("extraction",), admit_bytes=None
):
    reserved = item.reserve(exact_input)
    raw = json.loads(data, object_pairs_hook=unique_keys)
    usage = raw["usage"]
    inp, out = (usage[key] for key in ("input_tokens", "output_tokens"))
    if (
        type(inp) is not int
        or type(out) is not int
        or not 0 <= inp <= exact_input
        or not 0 <= out <= limits[item.arm][1]
    ):
        raise ValueError("Unverified usage or pricing deviation")
    details = usage.get("input_tokens_details") or {}
    writes = details.get("cache_write_tokens", 0)
    breakdown = details.get("cache_write_tokens_details") or {}
    long_writes = breakdown.get("ttl_12h_tokens", 0)
    short_writes = breakdown.get("ttl_30m_tokens", writes - long_writes)
    if writes != short_writes + long_writes or (item.arm in nonwriting_arms and writes):
        raise ValueError("Unexpected cache-write usage for the pinned profile")
    cost = Decimal(
        str(
            REVIEW_PROFILE.cost(
                inp,
                out,
                cached_input=details.get("cached_tokens", 0),
                cache_write_30m=short_writes,
                cache_write_12h=long_writes,
            )
        )
    )
    if cost > reserved:
        raise ValueError("Billing exceeds the exact input and output reservation")
    if raw.get("status") != "completed":
        admission = {"status": "provider_" + str(raw.get("status")), "result": None}
    else:
        try:
            admission = item.admit(raw) if admit_bytes is None else admit_bytes(data)
        except ValueError as exc:
            admission = {"status": "invalid", "problem": str(exc)}
    return usage, cost, admission


def run_batch(
    requests,
    target,
    count,
    generate,
    *,
    limits=LIMITS,
    count_limit=COUNT_LIMIT,
    input_limit=INPUT_LIMIT,
    ceiling=CEILING,
    all_within_capacity=False,
    settle=settle_generation,
):
    """Count all inputs before committing any generation. A pending attempt is never retried."""
    target = private_destination(target)
    with locked_run(target):
        if (target / "started.json").exists():
            raise ValueError("R1.3H.6 execution directory already used")
        if (
            len(requests) > count_limit
            or len({item.key for item in requests}) != len(requests)
            or sum(item.reserve(0) for item in requests) > ceiling
            or any(
                sum(item.arm == arm for item in requests) > bound[0]
                for arm, bound in limits.items()
            )
        ):
            raise ValueError("R1.3H.6 worst-case reservation exceeds authorization")
        pin = [
            {
                "key": item.key,
                "request_sha256": sha(item.wire),
                "count_sha256": sha(item.count_wire),
                "arm": item.arm,
                "entry": item.entry,
            }
            for item in requests
        ]
        publish(target / "started.json", {"requests": pin, "binding": identity_hash(pin)})
        states = []
        for item, row in zip(requests, pin, strict=True):
            folder = target / item.key
            folder.mkdir(mode=0o700)
            (folder / "request.json").write_bytes(item.wire)
            (folder / "count-request.json").write_bytes(item.count_wire)
            publish(folder / "attempt.json", row | {"status": "count_pending"})
            started = monotonic()
            try:
                data = count(item.count_wire)
                (folder / "count-response.bin").write_bytes(data)
                tokens = json.loads(data, object_pairs_hook=unique_keys)["input_tokens"]
                if type(tokens) is not int or tokens < 1:
                    raise ValueError("Invalid provider input count")
            except Exception as exc:
                publish(
                    folder / "attempt.json",
                    row | {"status": "count_failed", "error_type": type(exc).__name__},
                )
                raise ValueError("Exact-input count failed before generation") from None
            gate = input_limit(item) if callable(input_limit) else input_limit
            state = row | {
                "status": "counted" if tokens <= gate else "input_capacity",
                "input_tokens_exact": tokens,
                "count_response_sha256": sha(data),
                "count_latency_seconds": monotonic() - started,
            }
            publish(folder / "attempt.json", state)
            states.append(state)
        reservations = sum(
            item.reserve(state["input_tokens_exact"])
            for item, state in zip(requests, states, strict=True)
            if state["status"] == "counted"
        )
        if reservations > ceiling:
            raise ValueError("Exact full-output reservation exceeds authorization")
        publish(target / "reservations.json", {"total_usd": str(reservations), "attempts": states})
        if all_within_capacity and any(state["status"] != "counted" for state in states):
            raise ValueError("At least one frozen input exceeds the exact-input gate")
        for item, state in zip(requests, states, strict=True):
            if state["status"] != "counted":
                continue
            folder = target / item.key
            reserved = item.reserve(state["input_tokens_exact"])
            state |= {"status": "generation_pending", "reservation_usd": str(reserved)}
            publish(folder / "attempt.json", state)
            started = monotonic()
            try:
                data = generate(item.wire)
                (folder / "provider-response.bin").write_bytes(data)
                usage, cost, admission = settle(item, data, state["input_tokens_exact"])
            except Exception as exc:
                publish(
                    folder / "attempt.json",
                    state | {"status": "generation_unsettled", "error_type": type(exc).__name__},
                )
                raise ValueError(
                    "Unknown generation settlement. Original bytes retained."
                ) from None
            publish(folder / "admission.json", admission)
            state |= {
                "status": admission["status"],
                "response_sha256": sha(data),
                "admission_sha256": identity_hash(admission),
                "usage": usage,
                "cost_usd": str(cost),
                "latency_seconds": monotonic() - started,
            }
            publish(folder / "attempt.json", state)
        publish(target / "results.json", states)
    return states
