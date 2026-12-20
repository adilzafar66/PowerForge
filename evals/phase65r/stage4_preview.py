"""Prepare and bind offline Stage 4 previews against settled experimental baselines."""

import base64
import io
from dataclasses import replace
from decimal import Decimal
from math import ceil, floor
from pathlib import Path

from PIL import Image

from powerforge_engineering_model.enums import EquipmentType
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.stage_contracts import attribute_catalog_for_types, consolidated_catalog

from .attribute_coverage import reopen_admission
from .attribute_supplement_preview import (
    COUNT_FIELDS,
    SUPPLEMENT_PROFILE,
    Supplement,
    verified_baseline,
)
from .attribute_trial_preview import build_preview
from .direct_review import BODY_LIMIT, private_destination
from .ledger import locked_run, publish, read_json
from .requests import estimate_text, sha
from .stage4_contract import PageLocator, admit_provider_response, provider_schema

PROMPT_PATH = Path(__file__).with_name("prompts") / "stage4_attribute_engineering.txt"
PROFILE = replace(SUPPLEMENT_PROFILE, reservation_input_limit=48_000)
CEILING = Decimal("0.064")
MAX_REQUESTS = 3


def build_request(baseline, occurrence, parent, archive, archived, settlement):
    identity = {
        key: occurrence[key]
        for key in ("subject_id", "equipment_type", "tag", "model", "distinguishing_identity")
    }
    recognized = baseline["input"][0]["content"][0]["text"]
    if recognized != "Recognized occurrence\n" + canonical_json(identity):
        raise ValueError("Baseline extraction identity differs from the admitted occurrence")
    previous_body, sizing = build_preview(
        archive, parent, occurrence, set(archived["original_pages"])
    )
    if baseline != previous_body | {"max_output_tokens": PROFILE.output_limit}:
        raise ValueError("Baseline pages or configuration do not match the verified archive")
    context = {
        "upstream": {
            "equipment": [
                {
                    "local_ref": identity["subject_id"],
                    "registry_type": identity["equipment_type"],
                    "tag": identity["tag"],
                    "model": identity["model"],
                    "distinguishing_identity": identity["distinguishing_identity"],
                    "parent_ref": occurrence["parent_subject_id"],
                    "parent_tag": None,
                    "type_locations": [],
                    "tag_locations": [],
                }
            ]
        },
        **consolidated_catalog(
            attribute_catalog_for_types({EquipmentType(identity["equipment_type"])})
        ),
    }
    content = [
        {"type": "input_text", "text": canonical_json(context)},
        *baseline["input"][0]["content"][1:],
    ]
    body = baseline | {
        "instructions": PROMPT_PATH.read_text(),
        "input": [{"role": "user", "content": content}],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "stage4_attribute_assertions_v1",
                "strict": True,
                "schema": provider_schema(),
            }
        },
    }
    wire = canonical_json(body).encode()
    if len(wire) > BODY_LIMIT:
        raise ValueError("Stage 4 preview exceeds payload limit")
    text = "\n".join(
        [body["instructions"], canonical_json(body["text"])]
        + [part["text"] for part in content if part["type"] == "input_text"]
    )
    text_tokens = estimate_text(text.encode()) + 64 * len(content)
    scenario = [text_tokens + n * sizing["reference_32px_patches"] for n in (1, 2)]
    if max(scenario) > PROFILE.context_gate:
        raise ValueError("Stage 4 input estimate exceeds the proposed count gate")
    return wire, {
        "body_sha256": sha(wire),
        "bytes": len(wire),
        "instructions_sha256": sha(body["instructions"].encode()),
        "schema_sha256": identity_hash(body["text"]["format"]["schema"]),
        "count_body_sha256": identity_hash({key: body[key] for key in COUNT_FIELDS}),
        "original_pages": archived["original_pages"],
        "occurrence": identity,
        "equipment_type": identity["equipment_type"],
        "subject_id": identity["subject_id"],
        "baseline_body_sha256": archived["body_sha256"],
        "baseline_response_sha256": settlement["response_sha256"],
        "baseline_actual_input_tokens": settlement["usage"]["input_tokens"],
        "reference_32px_patches": sizing["reference_32px_patches"],
        "estimated_non_image_tokens": text_tokens,
        "hypothetical_input_tokens": scenario,
        "hypothetical_cost_at_output_cap_usd": [
            PROFILE.cost(n, PROFILE.output_limit) for n in scenario
        ],
    }


def prepare_previews(preflight, archive, baseline_previews, baseline_results, directory):
    if not 1 <= len(baseline_results) <= MAX_REQUESTS:
        raise ValueError("Select up to three settled occurrence baselines")
    parent, admitted = reopen_admission(preflight, archive)
    proposal_identity = identity_hash(admitted["proposal"])
    source = read_json(preflight / "request.json")
    subjects = {row["subject_id"]: row for row in admitted["proposal"]["subjects"]}
    previews = []
    for number, result in baseline_results:
        entry, baseline, attempt = verified_baseline(
            Supplement(baseline_previews, number, result, 0), parent, proposal_identity
        )
        previews.append(
            build_request(baseline, subjects[entry["subject_id"]], parent, source, entry, attempt)
        )
    entries = [entry for _, entry in previews]
    if len({entry["subject_id"] for entry in entries}) != len(entries):
        raise ValueError("Each comparison must bind a distinct occurrence")
    reserve = len(entries) * Decimal(str(PROFILE.cost(PROFILE.context_gate, PROFILE.output_limit)))
    if reserve > CEILING:
        raise ValueError("Stage 4 reservation exceeds the proposed ceiling")
    manifest = {
        "source_sha256": parent["source_sha256"],
        "parent_request_identity": parent["request_identity"],
        "parent_proposal_identity": proposal_identity,
        "baseline_batch_identity": read_json(baseline_previews / "manifest.json")[
            "request_batch_identity"
        ],
        "request_batch_identity": identity_hash(entries),
        "requests": entries,
        "generation_attempts": len(entries),
        "input_gate_per_request": PROFILE.context_gate,
        "max_output_tokens_per_request": PROFILE.output_limit,
        "proposed_count_attempts": len(entries),
        "automatic_retries": 0,
        "max_in_flight": 1,
        "proposed_spending_ceiling_usd": str(CEILING),
        "reservation_at_verified_gates_usd": str(reserve),
        "requires_live_approval": True,
    }
    target = private_destination(directory)
    with locked_run(target):
        if any(item.name != ".lock" for item in target.iterdir()):
            raise ValueError("Stage 4 previews already exist")
        for number, (wire, _) in enumerate(previews, 1):
            (target / f"request-{number:02}.json").write_bytes(wire)
        publish(target / "manifest.json", manifest)
    return manifest


def page_crop(body, locator: PageLocator):
    """Return the cited region from its own archived upright image for private review."""
    parts = body["input"][0]["content"][1:]
    for heading, image in zip(parts[::2], parts[1::2], strict=True):
        page = int(heading["text"].splitlines()[0].split()[3])
        if page != locator.page:
            continue
        with Image.open(
            io.BytesIO(base64.b64decode(image["image_url"].split(",", 1)[1]))
        ) as source:
            if locator.region is None:
                return source.copy()
            x, y, w, h = (
                Decimal(getattr(locator.region, field)) for field in ("x", "y", "width", "height")
            )
            return source.crop(
                (
                    floor(x * source.width),
                    floor(y * source.height),
                    ceil((x + w) * source.width),
                    ceil((y + h) * source.height),
                )
            )
    raise ValueError("Locator page is outside the supplied request")


def admit_recorded_receipt(previews, number, receipt, directory):
    """Settle a local receipt against the exact Stage 4 request; this has no dispatch path."""
    manifest = read_json(previews / "manifest.json")
    requests = manifest["requests"]
    if (
        identity_hash(requests) != manifest["request_batch_identity"]
        or type(number) is not int
        or not 1 <= number <= len(requests)
    ):
        raise ValueError("Invalid Stage 4 request batch")
    entry = requests[number - 1]
    request = previews / f"request-{number:02}.json"
    raw = receipt.read_bytes()
    envelope = read_json(receipt)
    if (
        sha(request.read_bytes()) != entry["body_sha256"]
        or envelope["request_identity"] != entry["body_sha256"]
    ):
        raise ValueError("Stage 4 receipt does not bind the exact request")
    body = read_json(request)
    context = body["input"][0]["content"]
    scope = [int(item["text"].splitlines()[0].split()[3]) for item in context[1::2]]
    if scope != entry["original_pages"]:
        raise ValueError("Stage 4 occurrence page scope changed")
    result = admit_provider_response(
        envelope.get("response"), body["model"], entry["occurrence"], set(scope)
    ) | {"request_identity": entry["body_sha256"], "receipt_sha256": sha(raw)}
    target = private_destination(directory)
    with locked_run(target):
        if any(item.name != ".lock" for item in target.iterdir()):
            raise ValueError("Stage 4 receipt already settled")
        (target / "receipt.json").write_bytes(raw)
        publish(target / "admission.json", result)
    return result
