"""Prepare offline page-supplement trials without changing the archived extraction contract."""

from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_coverage import reopen_admission
from .attribute_trial_admission import admit_provider_response
from .attribute_trial_preview import PROFILE, build_preview
from .direct_review import BODY_LIMIT, private_destination
from .ledger import locked_run, publish, read_json
from .requests import sha

SUPPLEMENT_PROFILE = replace(PROFILE, output_limit=32_768)
MAX_ATTEMPTS = 3
SPENDING_CEILING = Decimal("0.062")
COUNT_FIELDS = ("model", "input", "instructions", "reasoning", "text", "truncation")


@dataclass(frozen=True)
class Supplement:
    baseline_previews: Path
    request_number: int
    baseline_result: Path
    page: int


def verified_baseline(spec, parent, proposal_identity):
    manifest = read_json(spec.baseline_previews / "manifest.json")
    rows = manifest["requests"]
    if (
        manifest["request_batch_identity"] != identity_hash(rows)
        or manifest["parent_request_identity"] != parent["request_identity"]
        or manifest["parent_proposal_identity"] != proposal_identity
        or manifest["source_sha256"] != parent["source_sha256"]
        or type(spec.request_number) is not int
        or not 1 <= spec.request_number <= len(rows)
    ):
        raise ValueError("Baseline manifest does not bind the verified review archive")
    entry = rows[spec.request_number - 1]
    path = spec.baseline_previews / f"request-{spec.request_number:02}.json"
    wire = path.read_bytes()
    if sha(wire) != entry["body_sha256"] or len(wire) != entry["bytes"]:
        raise ValueError("Baseline request body fingerprint mismatch")

    directory = spec.baseline_result
    attempt = read_json(directory / "attempt.json")
    provider = directory / "provider-response.bin"
    receipt = directory / "settlement/receipt.json"
    settled = read_json(directory / "settlement/admission.json")
    if (
        attempt["state"] != "recorded"
        or attempt["request_body_sha256"] != entry["body_sha256"]
        or attempt["response_sha256"] != sha(provider.read_bytes())
        or settled["receipt_sha256"] != sha(receipt.read_bytes())
        or settled["request_identity"] != entry["body_sha256"]
    ):
        raise ValueError("Baseline result fingerprint mismatch")
    raw = read_json(provider)
    envelope = read_json(receipt)
    rebuilt = admit_provider_response(raw, PROFILE.model, entry, set(entry["original_pages"]))
    if (
        envelope["request_identity"] != entry["body_sha256"]
        or envelope["response"] != raw
        or rebuilt["status"] not in {"completed", "partial"}
        or settled
        != rebuilt
        | {
            "receipt_sha256": sha(receipt.read_bytes()),
            "request_identity": entry["body_sha256"],
        }
    ):
        raise ValueError("Baseline receipt and independently admitted assertions differ")
    return entry, read_json(path), attempt


def supplement_body(original, parent, subject, baseline, baseline_pages, page):
    old_pages = set(baseline_pages)
    if type(page) is not int or page in old_pages or baseline_pages != sorted(old_pages):
        raise ValueError("Supplement must add one distinct original page")
    all_pages = old_pages | {page}
    generated, preview = build_preview(original, parent, subject, all_pages)
    parts = generated["input"][0]["content"]
    offset = 1 + 2 * sorted(all_pages).index(page)
    previous_input = [{"role": "user", "content": parts[:offset] + parts[offset + 2 :]}]
    if baseline != generated | {
        "input": previous_input,
        "max_output_tokens": baseline["max_output_tokens"],
    }:
        raise ValueError("Supplement would change archived request content or configuration")
    body = generated | {"max_output_tokens": SUPPLEMENT_PROFILE.output_limit}
    wire = canonical_json(body).encode()
    if len(wire) > BODY_LIMIT:
        raise ValueError("Supplement exceeds the payload limit")
    scenarios = preview["hypothetical_input_tokens"]
    if max(scenarios) > SUPPLEMENT_PROFILE.context_gate:
        raise ValueError("Supplement exceeds the approved planning input gate")
    return wire, preview | {
        "body_sha256": sha(wire),
        "bytes": len(wire),
        "count_body_sha256": identity_hash({key: body[key] for key in COUNT_FIELDS}),
        "hypothetical_cost_at_output_cap_usd": [
            SUPPLEMENT_PROFILE.cost(tokens, SUPPLEMENT_PROFILE.output_limit) for tokens in scenarios
        ],
    }


def prepare_supplement_previews(preflight, review_archive, specs, directory):
    if not 1 <= len(specs) <= MAX_ATTEMPTS:
        raise ValueError("Select up to three independently reviewed supplements")
    parent, admission = reopen_admission(preflight, review_archive)
    proposal_identity = identity_hash(admission["proposal"])
    subjects = {row["subject_id"]: row for row in admission["proposal"]["subjects"]}
    original = read_json(preflight / "request.json")
    wires, entries = [], []
    for spec in specs:
        entry, baseline, attempt = verified_baseline(spec, parent, proposal_identity)
        subject = subjects[entry["subject_id"]]
        if subject["equipment_type"] != entry["equipment_type"]:
            raise ValueError("Baseline equipment type differs from the admitted occurrence")
        wire, updated = supplement_body(
            original, parent, subject, baseline, entry["original_pages"], spec.page
        )
        wires.append(wire)
        entries.append(
            updated
            | {
                "arm": "supplemented",
                "subject_id": entry["subject_id"],
                "equipment_type": entry["equipment_type"],
                "additional_page": spec.page,
                "baseline": {
                    "request_body_sha256": entry["body_sha256"],
                    "response_sha256": attempt["response_sha256"],
                    "request_number": spec.request_number,
                    "arm": entry["arm"],
                    "pages": entry["original_pages"],
                    "max_output_tokens": baseline["max_output_tokens"],
                    "latency_ms": attempt["latency_ms"],
                    "usage": attempt["usage"],
                    "price_estimate_usd": attempt["price_estimate_usd"],
                },
            }
        )
    if len({row["subject_id"] for row in entries}) != len(entries):
        raise ValueError("Provide one supplement per reviewed occurrence")
    reserve = len(entries) * Decimal(
        str(
            SUPPLEMENT_PROFILE.cost(
                SUPPLEMENT_PROFILE.context_gate, SUPPLEMENT_PROFILE.output_limit
            )
        )
    )
    if reserve > SPENDING_CEILING:
        raise ValueError("Reservation exceeds the proposed ceiling")
    result = {
        "requests": entries,
        "source_sha256": parent["source_sha256"],
        "parent_request_identity": parent["request_identity"],
        "parent_proposal_identity": proposal_identity,
        "request_batch_identity": identity_hash(entries),
        "generation_attempts": len(entries),
        "max_in_flight": 1,
        "automatic_retries": 0,
        "max_output_tokens_per_request": SUPPLEMENT_PROFILE.output_limit,
        "input_gate_per_request": SUPPLEMENT_PROFILE.context_gate,
        "proposed_count_attempts": len(entries),
        "proposed_count_reservation_usd": "0",
        "requires_live_approval": True,
        "proposed_spending_ceiling_usd": str(SPENDING_CEILING),
        "reservation_at_verified_gates_usd": str(reserve),
    }
    target = private_destination(directory)
    with locked_run(target):
        if any(f.name != ".lock" for f in target.iterdir()):
            raise ValueError("Supplement previews already exist")
        for index, wire in enumerate(wires, 1):
            (target / f"request-{index:02}.json").write_bytes(wire)
        publish(target / "manifest.json", result)
    return result
