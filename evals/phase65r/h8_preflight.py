"""Build four exact, offline H.8A request arms from verified H.6 receipts."""

import argparse
import base64
import json
from decimal import Decimal
from io import BytesIO
from math import ceil
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from powerforge_document_processing.native_spatial import rasterize_pdf
from powerforge_engineering_model.enums import EquipmentType
from powerforge_extraction.extraction_profile import STAGES, extraction_profile
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.pinned_sources import rendition_bytes
from powerforge_extraction.provider_body import encode_request
from powerforge_extraction.recognition import MISSING_LOCATIONS, ImageRecognitionResult
from powerforge_extraction.stage_contracts import contract_hash
from powerforge_extraction.stage_execution import _build_request
from powerforge_shared.config import Settings

from .attribute_supplement_preview import COUNT_FIELDS
from .direct_review import BODY_LIMIT, private_destination, verify_preflight
from .h6_batch import verify_bundle
from .h6_scoring import verify_receipts
from .h7d_evidence import proposed_ancestors
from .h8_text_contract import SCHEMA_NAME, instructions, provider_schema
from .ledger import locked_run, publish, read_json
from .multidocument import REVIEW_PROFILE
from .requests import estimate_text, sha
from .shared_applicability import context_packet
from .stage4_preview import build_request
from .targeted_recognition import source_context

CASES = {
    "extraction-generator_drawings_teksan_2-001": (3, 5, 7, 16, 18),
    "extraction-dist_drawings_schneider-006": (2, 9),
    "extraction-ups_mixed_drawings-006": (5, 8, 38, 39),
}
INPUT_GATE = 48_000
MAX_GENERATIONS = 20
CEILING = Decimal("0.42")


def production_page(pdf, number, subject, profile):
    """Use a synthetic prerequisite record, the real raster and the production builder."""
    original, width, height = rasterize_pdf(pdf, number)
    image = rendition_bytes(original, profile)
    fixture = source_context(sha(pdf), number, original, width, height)
    page = fixture.page
    source = SimpleNamespace(
        image=image,
        layout=page.layout,
        bodies={},
        prepared=SimpleNamespace(
            original=SimpleNamespace(sha256=page.source_sha256),
            identity_hash=page.preparation_sha256,
        ),
        snapshot=SimpleNamespace(
            image=SimpleNamespace(
                id=page.page_image_id,
                sha256=page.image_sha256,
                size_bytes=page.image_bytes,
                width_px=width,
                height_px=height,
            )
        ),
    )
    # Construct the hash from the same projected page the production builder consumes.
    from powerforge_extraction.stage_execution import project_page

    page_hash = contract_hash(project_page(source))
    evidence = [
        {"kind": "UNRESOLVED", "role": role, "reason_code": reason}
        for role, reason in MISSING_LOCATIONS.items()
        if role != "TAG" or subject["tag"] is not None
    ]
    upstream = ImageRecognitionResult.model_validate(
        {
            "page_context_hash": page_hash,
            "equipment": (
                {
                    "local_ref": "equipment-1",
                    "registry_type": EquipmentType(subject["equipment_type"]),
                    "tag": subject["tag"],
                    "evidence": tuple(evidence),
                },
            ),
        }
    )
    parent = SimpleNamespace(
        payload=upstream.model_dump(mode="json"),
        stage=upstream.stage,
        outcome="RESULT",
        result_hash=contract_hash(upstream),
        page_context_hash=page_hash,
    )
    unit = SimpleNamespace(
        id=page.layout.producer_work_unit_id,
        unit_key=f"h8a-standard-page-{number:03}",
        attempt_number=1,
        stage=STAGES[1],
    )
    claim = SimpleNamespace(
        profile=profile, unit_id=unit.id, unit_key=unit.unit_key, attempt_number=unit.attempt_number
    )
    wire, request, _ = _build_request(unit, parent, page.owner, source, claim)
    return encode_request(request).content, wire.model_dump(mode="json")


def structured_context(subject, pages, subjects, document_review):
    """Construct guidance entirely from admitted review fields."""
    parent = subjects.get(subject["parent_subject_id"])
    result = context_packet(subject, pages, parent)
    result["principal_equipment_proposal"] = {
        "subject_id": subject["subject_id"],
        "equipment_type": subject["equipment_type"],
        "reported_tag": subject["tag"],
        "reported_model_unparsed": subject["model"],
    }
    result["component_identity_proposals"] = {
        "reported_distinguishing_identity_unparsed": subject["distinguishing_identity"],
        "selection_notes": result["page_roles"]["selection_sources"],
        "reported_child_proposals": [
            {key: row[key] for key in ("subject_id", "description", "tag", "model", "scope")}
            for row in subjects.values()
            if row["parent_subject_id"] == subject["subject_id"]
        ],
    }
    result["assembly_ancestry_proposals"] = [
        {key: subjects[ancestor][key] for key in ("subject_id", "tag", "model", "description")}
        for ancestor in proposed_ancestors(subjects, subject["subject_id"])
    ]
    result["system_proposal"] = {
        "basis": "document_review_context",
        "document_type": document_review["document_type"],
        "description": document_review["overview"],
    }
    result["document_unresolved_context"] = [
        issue | {"all_pages_supplied": set(issue["pages"]) <= set(pages)}
        for issue in document_review["unresolved"]
    ]
    return result


def text_variants(standard_derived, added_context):
    original = json.loads(standard_derived)
    first, *pages = original["input"][0]["content"]
    common = original | {
        "instructions": instructions(),
        "text": {
            "format": {
                "type": "json_schema",
                "name": SCHEMA_NAME,
                "strict": True,
                "schema": provider_schema(),
            }
        },
    }
    with_context = first | {
        "text": canonical_json(
            json.loads(first["text"]) | {"upstream_document_review": added_context}
        )
    }
    return tuple(
        canonical_json(common | {"input": [{"role": "user", "content": [header, *pages]}]}).encode()
        for header in (first, with_context)
    )


def sizing(arm, wire):
    body = json.loads(wire)
    content = body["input"][0]["content"]
    dimensions = []
    patches = 0
    for item in content:
        if item["type"] == "input_image":
            with Image.open(BytesIO(base64.b64decode(item["image_url"].split(",", 1)[1]))) as image:
                dimensions.append(list(image.size))
                patches += ceil(image.width / 32) * ceil(image.height / 32)
    visible = "\n".join(
        [
            body["instructions"],
            canonical_json(body["text"]),
            *[item["text"] for item in content if item["type"] == "input_text"],
        ]
    )
    text = estimate_text(visible.encode()) + 64 * len(content)
    output = body["max_output_tokens"]
    if body["model"] != "gpt-6-luna" or len(wire) > BODY_LIMIT or text > INPUT_GATE:
        raise ValueError("H.8A request differs from the capacity/pricing plan")
    return {
        "sha256": sha(wire),
        "count_sha256": sha(
            canonical_json({k: body[k] for k in COUNT_FIELDS if k in body}).encode()
        ),
        "prompt_sha256": sha(body["instructions"].encode()),
        "schema_sha256": identity_hash(body["text"]["format"]["schema"]),
        "bytes": len(wire),
        "model": body["model"],
        "reasoning": body["reasoning"]["effort"],
        "image_dimensions": dimensions,
        "estimated_non_image_tokens": text,
        "input_sensitivity": [text + patches, text + 2 * patches],
        "max_output_tokens": output,
        "max_input_tokens": INPUT_GATE,
        "full_reservation_usd": str(
            Decimal(
                str(
                    REVIEW_PROFILE.cost(
                        INPUT_GATE, output, cache_write_12h=INPUT_GATE if arm == "A" else 0
                    )
                )
            )
        ),
    }


def prepare(source, private, output):
    h4, h6 = private / "r13h4", private / "r13h6"
    live = h6 / "live"
    approved = read_json(live / "authorization.json")
    trials, omitted, additional = verify_bundle(
        source,
        h4 / "previews",
        private / "r13h5c-final",
        private / "r13h5b-reviewed",
        h6 / "recovery",
        approved["authorized_original_binding"],
    )
    receipts, _ = verify_receipts(trials, live)
    if approved["requests"] != [
        {"key": trial.key, "body_sha256": sha(trial.wire)} for trial in trials
    ] or (approved["omitted"], approved["additional_undispatched"]) != (omitted, additional):
        raise ValueError("H.6 eligibility differs from the approved manifest")
    profile = extraction_profile(Settings.model_construct())
    previews = {}
    for trial, receipt in zip(trials, receipts, strict=True):
        if trial.key not in CASES:
            continue
        name = trial.entry["document"]
        occurrence = trial.subject
        pages = CASES[trial.key]
        if tuple(trial.entry["pages"]) != pages:
            raise ValueError("H.8 source bundle differs from the H.7 comparison proposal")
        preflight = h4 / "previews" / name
        manifest = verify_preflight(preflight)
        document_review = read_json(h6 / "recovery" / name / "admission.json")["proposal"]
        subjects = {row["subject_id"]: row for row in document_review["subjects"]}
        if occurrence != subjects[occurrence["subject_id"]]:
            raise ValueError("Reviewed occurrence differs from the verified H.6 proposal")
        b = trial.wire
        derived, _ = build_request(
            json.loads(b),
            occurrence,
            manifest,
            read_json(preflight / "request.json"),
            {"original_pages": list(pages), "body_sha256": sha(b)},
            receipt,
        )
        context = structured_context(occurrence, pages, subjects, document_review)
        c, d = text_variants(derived, context)
        pdf = (source / f"{name}.pdf").read_bytes()
        if sha(pdf) != manifest["source_sha256"]:
            raise ValueError("Original source PDF differs from the pinned whole-document review")
        requests = []
        for page in pages:
            a, binding = production_page(pdf, page, occurrence, profile)
            requests.append(("A", f"A-{page:03}", [page], a, binding))
        requests.extend(
            (arm, arm, list(pages), data, None) for arm, data in zip("BCD", (b, c, d), strict=True)
        )
        previews[trial.key] = (receipt, requests, context)
    if set(previews) != CASES.keys():
        raise ValueError("All three H.8 cases are required")
    entries = []
    for case, (receipt, requests, _) in previews.items():
        for arm, name, pages, wire, binding in requests:
            entries.append(
                sizing(arm, wire)
                | {
                    "arm": arm,
                    "production_binding_sha256": identity_hash(binding) if binding else None,
                    "case": case,
                    "request": name,
                    "pages": pages,
                    "archived_h6_request_sha256": receipt["request_sha256"],
                    "archived_h6_response_sha256": receipt["response_sha256"],
                    "archived_actual_input_tokens": receipt["usage"]["input_tokens"]
                    if arm == "B"
                    else None,
                }
            )
    reservation = sum(Decimal(row["full_reservation_usd"]) for row in entries)
    if len(entries) != MAX_GENERATIONS or reservation > CEILING:
        raise ValueError("H.8A requests exceed the proposal")
    target = private_destination(output)
    with locked_run(target):
        if (target / "manifest.json").exists():
            raise ValueError("Use a fresh preflight directory")
        for case, (_, requests, context) in previews.items():
            folder = target / case
            folder.mkdir()
            publish(folder / "D-context.json", context)
            for _, name, _, wire, binding in requests:
                (folder / f"{name}.json").write_bytes(wire)
                if binding is not None:
                    publish(folder / f"{name}-binding.json", binding)
        publish(
            target / "manifest.json",
            {
                "entries": entries,
                "binding": identity_hash(entries),
                "production_profile": profile.model_dump(mode="json"),
                "full_reservation_usd": str(reservation),
                "proposed_ceiling_usd": str(CEILING),
                "maximum_generations": MAX_GENERATIONS,
                "maximum_input_counts": MAX_GENERATIONS,
                "concurrency": 1,
                "retries": 0,
            },
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "private", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    prepare(args.source, args.private, args.output)
