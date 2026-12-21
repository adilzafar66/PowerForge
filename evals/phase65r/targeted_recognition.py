"""R1.3H.5C offline production-shaped page recognition and conservative merging."""

import argparse
import base64
import json
import re
from collections import defaultdict
from math import ceil
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from powerforge_ai.extraction import ExtractionRequest
from powerforge_document_processing.native_spatial import rasterize_pdf
from powerforge_extraction.extraction_profile import BODY_DIGEST_VERSION, manifest
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.provider_body import encode_request
from powerforge_extraction.recognition import (
    INPUT_VERSION,
    VERSION,
    ImageRecognitionProviderResponse,
    instructions,
)
from powerforge_extraction.recognition_admission import admit_recognition
from powerforge_extraction.stage_contracts import ImageRecognitionRequest, PinnedPageContext
from powerforge_provenance.layout_observations import SpatialLayout
from powerforge_provenance.spatial_layout import EnrichmentResultRef
from powerforge_provenance.spatial_sources import PageOwner

from .direct_review import LUNA, private_destination, verify_preflight
from .direct_review_contract import IN_SCOPE
from .ledger import locked_run, publish, read_json
from .multidocument import ATTRIBUTE_INPUT_GATE, REVIEW_PROFILE
from .requests import estimate_text, sha
from .review_recovery import completed_payload

INPUT_GATE = 48_000
OUTPUT_CAP = 16_384
PAGE_CAP = 12
TRANSPORT_CAP = 20 * 1024 * 1024
MARKED_SELECTION = re.compile(r"(?i)\b(?:highlight\w*|marked|ordering|bom|bill of materials)\b")
TABLE_SOURCE = re.compile(r"(?i)\b(?:parts list|bom|bill of materials|schedule|populated)\b")
SCHEDULE = re.compile(r"(?i)\b(?:schedule|panel layout|branch device|populated)\b")


def select_targets(entry, admission):
    """Route on unresolved source proposals, using no expected occurrence or label."""
    if entry["status"] not in {"completed", "partial"}:
        return {}
    targets = defaultdict(set)
    subjects = {row["subject_id"]: row for row in admission["proposal"]["subjects"]}

    def add(pages, label):
        for page in pages:
            targets[page].add(label)

    for subject in subjects.values():
        kind = subject["equipment_type"]
        sid = subject["subject_id"]
        primary = subject["primary_pages"]
        if (
            subject["scope"] in IN_SCOPE | {"unresolved"}
            and subject["granularity"] == "group"
            and kind != "OTHER"
        ):
            evidence = primary or subject["selection_sources"] or subject["supporting_pages"]
            textual = [item for item in evidence if TABLE_SOURCE.search(item["anchor"])]
            add((item["page"] for item in textual or evidence), "unresolved_enumeration")
        if "child_tag_matches_parent" in admission.get("extraction_holds", {}).get(sid, []):
            add(
                (item["page"] for item in primary if SCHEDULE.search(item["anchor"])),
                "child_identity_collision",
            )
        # A grouped branch schedule can coexist with partially enumerated sister panels.
        # Only consider a shared parent page already used to identify a breaker.
        parent = subjects.get(subject["parent_subject_id"])
        if (
            kind == "LV_BREAKER"
            and parent
            and parent["equipment_type"] == "BUS"
            and subject["scope"] in IN_SCOPE
            and subject["granularity"] == "occurrence"
            and any(
                row["equipment_type"] == "LV_BREAKER" and row["granularity"] == "group"
                for row in subjects.values()
            )
        ):
            add(
                {item["page"] for item in primary}
                & {item["page"] for item in parent["primary_pages"]},
                "assembly_schedule_completeness",
            )

    findings = admission.get("recovery_diagnostics", []) if entry["status"] == "partial" else []
    for finding in findings:
        if finding["reason"] != "scope_conflict":
            continue
        subject = subjects.get(finding["subject_id"])
        if not subject or not subject["selection_sources"] or subject["equipment_type"] == "OTHER":
            continue
        pages = {item["page"] for item in finding["entry"] if "page" in item}
        selected = {
            item["page"]
            for item in subject["selection_sources"]
            if MARKED_SELECTION.search(item["anchor"])
        }
        add(pages & selected, "scope_selection_conflict")
    return {page: sorted(labels) for page, labels in sorted(targets.items())}


def source_context(source_sha, page_number, image, width, height):
    """Bind an image-only fixture context for the production response validator."""
    key = f"{source_sha}:{page_number}:{sha(image)}"

    def identifier(role):
        return uuid5(NAMESPACE_URL, f"powerforge-h5c:{key}:{role}")

    owner = PageOwner(
        document_id=uuid5(NAMESPACE_URL, source_sha),
        processing_run_id=identifier("run"),
        document_page_id=identifier("page"),
        page_number=page_number,
    )
    binding = identity_hash({"image_sha256": sha(image), "source_sha256": source_sha})
    prepared = EnrichmentResultRef(
        id=identifier("preparation"),
        owner=owner,
        producer_run_id=identifier("run"),
        producer_work_unit_id=identifier("work"),
        result_kind="PREPARED",
        manifest_sha256=binding,
        producer_sha256=binding,
    )
    layout = SpatialLayout(
        id=identifier("layout"),
        owner=owner,
        producer_run_id=identifier("run"),
        producer_work_unit_id=identifier("work"),
        algorithm_sha256=binding,
        prepared=prepared,
        readings=(),
        overlaps=(),
        order=(),
        tables=(),
        unresolved=(),
    )
    page = PinnedPageContext(
        owner=owner,
        source_sha256=source_sha,
        page_image_id=identifier("image"),
        image_sha256=sha(image),
        image_bytes=len(image),
        image_width=width,
        image_height=height,
        preparation_sha256=binding,
        layout_sha256=identity_hash(layout.model_dump(mode="json")),
        layout=layout,
        readings=(),
    )
    return ImageRecognitionRequest(
        registry_version=manifest()["registry_version"],
        page=page,
        page_context_hash=identity_hash(page.model_dump(mode="json")),
    )


def recognition_body(image, context):
    if sha(image) != context.page.image_sha256 or len(image) != context.page.image_bytes:
        raise ValueError("Recognition image differs from pinned source")
    request = ExtractionRequest(
        work_unit_id=context.page.layout.producer_work_unit_id,
        unit_key=f"h5c-page-{context.page.owner.page_number}",
        attempt_number=1,
        model=LUNA,
        instructions=instructions(),
        schema_version=VERSION,
        timeout_seconds=100,
        max_output_tokens=OUTPUT_CAP,
        input_version=INPUT_VERSION,
        request_digest_version=BODY_DIGEST_VERSION,
        image=image,
        image_mime_type="image/png",
        response_model=ImageRecognitionProviderResponse,
        stage="EQUIPMENT_RECOGNITION",
        image_detail="high",
    )
    body = encode_request(request).content
    if len(body) > TRANSPORT_CAP:
        raise ValueError("Recognition request exceeds transport capacity")
    return body


def admit_targeted_response(raw, context):
    """Reuse production recognition admission behind a strict provider envelope."""
    parsed = completed_payload(raw)
    if parsed is None or raw.get("model") != LUNA:
        raise ValueError("Targeted recognition response is unavailable")
    return admit_recognition(context, canonical_json(parsed).encode())


def admit_pinned_preview(entry, wire, context, receipt):
    """Bind any future offline response to the exact preview, rendition and original page."""
    digest = sha(wire)
    if (
        entry["body_sha256"] != digest
        or receipt["request_sha256"] != digest
        or receipt["context_sha256"] != context.page_context_hash
        or entry["context_sha256"] != context.page_context_hash
        or context.page_context_hash != identity_hash(context.page.model_dump(mode="json"))
        or entry["source_sha256"] != context.page.source_sha256
        or entry["page"] != context.page.owner.page_number
    ):
        raise ValueError("Recognition receipt does not bind the pinned preview")
    body = json.loads(wire)
    encoded_image = body["input"][0]["content"][0]["image_url"]
    image = base64.b64decode(encoded_image.split(",", 1)[1], validate=True)
    if recognition_body(image, context) != wire:
        raise ValueError("Recognition body does not reproduce from pinned page evidence")
    return admit_targeted_response(receipt["response"], context)


def recognition_observations(admission, context, established):
    """Carry provider positions and original page scope into a local reconciliation."""
    result = admission.result
    if result is None or result.page_context_hash != context.page_context_hash:
        raise ValueError("Recognition result is unavailable or covers a different source page")
    source = context.page.source_sha256
    by_ref = {item.local_ref: item for item in result.equipment}
    observations = []
    for item in result.equipment:
        parent = by_ref.get(item.parent_ref)
        parent_tag = parent.tag if parent else item.parent_tag
        candidates = {
            row["subject_id"]
            for row in established
            if row["source_sha256"] == source
            and parent_tag
            and row["tag"] == parent_tag
            and (parent is None or row["equipment_type"] == parent.registry_type)
        }
        observations.append(
            {
                "source_sha256": source,
                "page": context.page.owner.page_number,
                "local_ref": item.local_ref,
                "equipment_type": item.registry_type.value,
                "tag": item.tag,
                "parent_id": next(iter(candidates)) if len(candidates) == 1 else None,
                "unresolved_parent": bool(item.parent_ref or item.parent_tag)
                and len(candidates) != 1,
                "provider_parent_ref": item.parent_ref,
                "provider_parent_tag": parent_tag,
                "evidence": [fragment.model_dump(mode="json") for fragment in item.evidence],
            }
        )
    return observations


def reconcile_candidates(established, observations):
    """Use source, type, exact tag and known assembly for stable identity.

    Keep untagged/ambiguous rows pending with their evidence. A model family, order
    number, page, or repeated rating cannot independently identify a cross-page match.
    """
    known = defaultdict(set)
    tagged = defaultdict(set)
    for item in established:
        if item["tag"]:
            key = (item["source_sha256"], item["equipment_type"], item["tag"])
            folded = (*key[:2], key[2].casefold())
            tagged[folded].add(item["subject_id"])
            known[(*key, item["parent_id"])].add(item["subject_id"])
    bundles = {}
    pending = []
    seen_positions = defaultdict(set)
    for item in observations:
        supported = {
            fragment["role"] for fragment in item["evidence"] if fragment["kind"] == "REGION"
        }
        position_key = (item["source_sha256"], item["page"], item["equipment_type"])
        positions = {
            identity_hash(fragment["region"])
            for fragment in item["evidence"]
            if fragment["kind"] == "REGION" and fragment["role"] == "EQUIPMENT"
        }
        if not item["tag"] or not {"TAG", "EQUIPMENT"} <= supported:
            pending.append(item | {"reason": "identity_requires_source_adjudication"})
            continue
        tag = (item["source_sha256"], item["equipment_type"], item["tag"])
        folded = (*tag[:2], tag[2].casefold())
        key = (*tag, item["parent_id"])
        same = known[key]
        if (
            len(same) > 1
            or (not same and tagged[folded])
            or item.get("unresolved_parent", False)
            or (item["parent_id"] is not None and "PARENT" not in supported)
        ):
            pending.append(item | {"reason": "ambiguous_parent_or_tag"})
            continue
        if seen_positions[position_key] & {(identity_hash(key), pos) for pos in positions}:
            pending.append(item | {"reason": "repeated_same_page_identity"})
            continue
        seen_positions[position_key].update((identity_hash(key), pos) for pos in positions)
        bundles.setdefault(
            key, {"existing_subject_id": next(iter(same), None), "observations": []}
        )["observations"].append(item)
    # If one tag and claimed parent have distinct regions on the same page, keep
    # the complete set for review instead of silently merging two physical rows.
    variants = defaultdict(set)
    for key in bundles:
        variants[(*key[:2], key[2].casefold())].add(key[2:])
    admitted = []
    for key, bundle in bundles.items():
        page_positions = defaultdict(set)
        for item in bundle["observations"]:
            page_positions[item["page"]].add(
                identity_hash(
                    [
                        entry["region"]
                        for entry in item["evidence"]
                        if entry["kind"] == "REGION" and entry["role"] == "EQUIPMENT"
                    ]
                )
            )
        if len(variants[(*key[:2], key[2].casefold())]) > 1 or any(
            len(positions) > 1 for positions in page_positions.values()
        ):
            pending.extend(
                item | {"reason": "distinct_positions_share_identity"}
                for item in bundle["observations"]
            )
        else:
            admitted.append(bundle)
    return {"identity_bundles": admitted, "pending": pending}


def previews(source, original, recovered, output):
    replay = read_json(recovered / "replay.json")
    if replay["binding"] != identity_hash(replay["documents"]):
        raise ValueError("Targeted planning requires the bound partial-admission replay")
    target = private_destination(output)
    with locked_run(target):
        if (target / "manifest.json").exists():
            raise ValueError("Use a new targeted preview directory")
        plan = []
        supplements = []
        for entry in replay["documents"]:
            name = entry["document"]
            admission = read_json(recovered / name / "admission.json")
            if identity_hash(admission) != entry["admission_sha256"]:
                raise ValueError("Recovered page selection differs from the pinned admission")
            original_manifest = verify_preflight(original / name)
            pdf = (source / f"{name}.pdf").read_bytes()
            if sha(pdf) != entry["source_sha256"] or sha(pdf) != original_manifest["source_sha256"]:
                raise ValueError("Targeted page source differs from the original")
            directory = target / name
            directory.mkdir(mode=0o700)
            for page, reasons in select_targets(entry, admission).items():
                image, width, height = rasterize_pdf(pdf, page)
                context = source_context(entry["source_sha256"], page, image, width, height)
                wire = recognition_body(image, context)
                (directory / f"page-{page:03}.json").write_bytes(wire)
                publish(directory / f"page-{page:03}.context.json", context.model_dump(mode="json"))
                body = json.loads(wire)
                text = estimate_text((body["instructions"] + canonical_json(body["text"])).encode())
                patches = ceil(width / 32) * ceil(height / 32)
                plan.append(
                    {
                        "document": name,
                        "page": page,
                        "reasons": reasons,
                        "source_sha256": sha(pdf),
                        "body_sha256": sha(wire),
                        "context_sha256": context.page_context_hash,
                        "dimensions": [width, height],
                        "bytes": len(wire),
                        "input_scenarios": [text + patches, text + 2 * patches],
                        "exact_input_gate": INPUT_GATE,
                        "max_output_tokens": OUTPUT_CAP,
                    }
                )
            for index, trial in enumerate(entry["requests"], 1):
                if trial["status"] != "preview_only":
                    continue
                wire = (recovered / name / f"request-{index:03}.json").read_bytes()
                if sha(wire) != trial["body_sha256"]:
                    raise ValueError("Recovered attribute preview binding mismatch")
                body = json.loads(wire)
                content = body["input"][0]["content"]
                text = estimate_text(
                    "\n".join(
                        [
                            body["instructions"],
                            canonical_json(body["text"]),
                            *[part["text"] for part in content if part["type"] == "input_text"],
                        ]
                    ).encode()
                ) + 64 * len(content)
                grid = sum(
                    original_manifest["pages"][page - 1]["reference_32px_patches"]
                    for page in trial["pages"]
                )
                supplements.append(
                    {
                        "document": name,
                        "ordinal": index,
                        "pages": trial["pages"],
                        "body_sha256": trial["body_sha256"],
                        "bytes": len(wire),
                        "input_scenarios": [text + grid, text + 2 * grid],
                        "exact_input_gate": ATTRIBUTE_INPUT_GATE,
                        "max_output_tokens": body["max_output_tokens"],
                    }
                )
        if len(plan) > PAGE_CAP:
            raise ValueError("Targeted recognition exceeds the proposed page budget")
        reservation = sum(
            REVIEW_PROFILE.cost(item["exact_input_gate"], item["max_output_tokens"])
            for item in [*plan, *supplements]
        )
        data = {
            "recovery_binding": replay["binding"],
            "targeted": plan,
            "extraction": supplements,
            "full_reservation_usd": round(reservation, 8),
            "max_generation_attempts": len(plan) + len(supplements),
        }
        publish(target / "manifest.json", data | {"binding": identity_hash(data)})
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "original", "recovered", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    previews(args.source, args.original, args.recovered, args.output)
