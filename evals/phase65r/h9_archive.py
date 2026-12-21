"""H.9B archived compatibility projection and exact H.9C offline previews."""

import argparse
import base64
import json
import re
from collections import Counter
from dataclasses import asdict
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pymupdf
from PIL import Image

from powerforge_document_processing.native_spatial import rasterize_pdf
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.stage_contracts import ImageRecognitionRequest

from .attribute_supplement_preview import COUNT_FIELDS
from .direct_review import private_destination
from .h9_contract import Coverage, EngineeringReview, FocusedReview
from .h9_pipeline import (
    FocusScope,
    admit_review,
    apply_focus_reply,
    consolidate,
    rank_targets,
    source_signals,
    targeting,
)
from .h9_promotion import resolve_sightings
from .ledger import locked_run, publish, read_json, unique_keys
from .requests import estimate_text, sha
from .review_recovery import recover_review
from .targeted_recognition import (
    admit_pinned_preview,
    recognition_body,
    select_targets,
    source_context,
)

PROMPTS = Path(__file__).parent / "prompts"
REVIEW_GATE = 200_000
TARGET_GATE = 48_000
FOCUS_GATE = 12_000
REVIEW_OUTPUT = 32_768
TARGET_OUTPUT = 16_384
FOCUS_OUTPUT = 8192
REVIEW_MAX = 8
TARGET_MAX = 8
FOCUS_MAX = 4
CONTROL_MAX = 2
CEILING = Decimal("0.515")
BODY_MAX = 20 * 1024 * 1024


def reservation(gate, output, *, caching=False):
    return (
        Decimal(gate) * Decimal("0.25" if caching else "0.10") + Decimal(output) * Decimal("0.50")
    ) / 1_000_000


def candidate_envelope(payload):
    return {
        "model": "gpt-6-luna",
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": canonical_json(payload)}],
            }
        ],
    }


def adapt_review(proposal, page_count):
    """Project the old provider vocabulary without upgrading its role or authority."""
    evidence, nodes, routes, relationships = [], [], [], []
    for item in proposal.get("subjects", []):
        by_page = {}
        subject = item["subject_id"]
        for old, role in (
            ("primary_pages", "primary"),
            ("selection_sources", "selection"),
            ("supporting_pages", "supporting"),
        ):
            for locator in item[old]:
                ref = f"e{len(evidence)}"
                # The old anchor is descriptive and is not automatically an exact quote.
                evidence.append(
                    {
                        "id": ref,
                        "page": locator["page"],
                        "modality": "visual",
                        "text": locator["anchor"],
                        "context": locator["reason"],
                        "region": None,
                    }
                )
                routes.append(
                    {"node": subject, "role": role, "evidence": ref, "rationale": locator["reason"]}
                )
                by_page.setdefault(locator["page"], ref)
        if not by_page:
            continue
        first = next(iter(by_page.values()))
        scope = item["scope"]
        kind = "group" if item["granularity"] == "group" else "principal"
        if kind == "principal" and item["equipment_type"] == "BUS":
            kind = "assembly"
        nodes.append(
            {
                "id": subject,
                "kind": kind,
                "registry_type": item["equipment_type"],
                "scope": "supplied" if scope == "assembly_member" else scope,
                "identity": [
                    {"role": role, "value": item[role], "evidence": first}
                    for role in ("tag", "model")
                    if item.get(role)
                ],
                "evidence": list(by_page.values()),
                "quantity": None,
                "position": None,
            }
        )
        if item.get("parent_subject_id"):
            relationships.append(
                {
                    "id": f"r{len(relationships)}",
                    "kind": "physical_parent",
                    "source": subject,
                    "target": item["parent_subject_id"],
                    "evidence": [first],
                    "rationale": "Archived immediate-parent proposal requires source verification.",
                }
            )
        for link in item["dependencies"]:
            if (
                link["kind"] != "selection_to_reference"
                or not {link["source"], link["target"]} <= by_page.keys()
            ):
                continue
            reference = by_page[link["target"]]
            target = f"ref-{reference}-{len(nodes)}"
            nodes.append(
                {
                    "id": target,
                    "kind": "configuration",
                    "registry_type": item["equipment_type"],
                    "scope": "reference",
                    "identity": [],
                    "evidence": [reference],
                    "quantity": None,
                    "position": None,
                }
            )
            relationships.append(
                {
                    "id": f"r{len(relationships)}",
                    "kind": "technical_reference",
                    "source": subject,
                    "target": target,
                    "evidence": [by_page[link["source"]], reference],
                    "rationale": link["reason"],
                }
            )
    return admit_review(
        candidate_envelope(
            {
                "document_kind": proposal.get("document_type", "UNKNOWN"),
                "evidence": evidence,
                "nodes": nodes,
                "associations": routes,
                "relationships": relationships,
                "coverage": [],
                "unresolved": [],
            }
        ),
        page_count,
    )


def bind_targeted(folder):
    receipt = read_json(folder / "attempt.json")
    body, raw = (
        (folder / "request.json").read_bytes(),
        (folder / "provider-response.bin").read_bytes(),
    )
    context = ImageRecognitionRequest.model_validate_json(
        (
            folder.parent.parent.parent
            / "r13h5c-final"
            / receipt["entry"]["document"]
            / f"page-{receipt['entry']['page']:03d}.context.json"
        ).read_bytes()
    )
    if sha(raw) != receipt["response_sha256"]:
        raise ValueError("Targeted archive response differs")
    admission = admit_pinned_preview(
        receipt["entry"],
        body,
        context,
        receipt
        | {
            "response": json.loads(raw, object_pairs_hook=unique_keys),
            "context_sha256": receipt["entry"]["context_sha256"],
        },
    )
    active = admission.result
    if active is None:
        raise ValueError("Archived targeted response did not admit")
    stored = read_json(folder / "admission.json")
    if (
        active.model_dump(mode="json") != stored["result"]
        or identity_hash(stored) != receipt["admission_sha256"]
    ):
        raise ValueError("Targeted admission does not reproduce")
    return receipt, stored["result"]["equipment"]


def append_targeted(review, page, observations, page_count):
    """Keep sightings and parent proposals separate from stable physical identity."""
    payload = review.model_dump(mode="json")
    local = {item["local_ref"]: f"p{page}-{i}" for i, item in enumerate(observations)}
    for item in observations:
        node = local[item["local_ref"]]
        locators = []
        for fragment in item["evidence"]:
            if fragment["role"] not in {"EQUIPMENT", "TAG", "PARENT"}:
                continue
            ref = f"t{page}-{len(payload['evidence'])}"
            region = None
            if fragment["kind"] == "REGION":
                coords = fragment["region"]
                x, y, width, height = (
                    Decimal(coords[key]) for key in ("x", "y", "width", "height")
                )
                region = list(map(float, (x, y, x + width, y + height)))
            payload["evidence"].append(
                {
                    "id": ref,
                    "page": page,
                    "modality": "visual",
                    "text": fragment["role"],
                    "context": "Original page recognition sighting",
                    "region": region,
                }
            )
            locators.append((fragment["role"], ref))
        if not locators:
            continue
        tags = [
            {"role": "tag", "value": item["tag"], "evidence": ref}
            for role, ref in locators
            if role == "TAG" and item["tag"]
        ]
        refs = [ref for role, ref in locators if role == "EQUIPMENT"] or [locators[0][1]]
        payload["nodes"].append(
            {
                "id": node,
                "kind": "assembly" if item["registry_type"] == "BUS" else "principal",
                "registry_type": item["registry_type"],
                "scope": "unresolved",
                "identity": tags,
                "evidence": refs,
                "quantity": None,
                "position": None,
            }
        )
        payload["associations"] += [
            {
                "node": node,
                "role": "identification",
                "evidence": ref,
                "rationale": "Targeted sighting, pending physical identity and scope.",
            }
            for ref in refs
        ]
        if item["parent_ref"] in local:
            payload["relationships"].append(
                {
                    "id": f"parent-{node}",
                    "kind": "physical_parent",
                    "source": node,
                    "target": local[item["parent_ref"]],
                    "evidence": [ref for role, ref in locators if role == "PARENT"] or refs,
                    "rationale": "Provider-local parent proposal.",
                }
            )
    return admit_review(candidate_envelope(payload), page_count)


def adapt_target_coverage(packet, original_targets):
    """Translate admitted legacy targeting observations into ordinary coverage rows."""
    coverage = [
        Coverage(
            page=page,
            role="selection" if "scope_selection_conflict" in reasons else "inventory",
            completeness="uncertain",
            depicted_count=None,
            evidence=[item.id for item in packet.evidence if item.page == page],
        )
        for page, reasons in sorted(original_targets.items())
    ]
    return packet.model_copy(update={"coverage": coverage})


def archive_reviews(source_root, archive):
    h4 = archive / "r13h4"
    output = {}
    for row in read_json(h4 / "live" / "results.json"):
        name = row["document"]
        path = source_root / f"{name}.pdf"
        receipt = row["review"]
        preview = h4 / "previews" / name
        original = (preview / "request.json").read_bytes()
        manifest = read_json(preview / "manifest.json")
        settled = h4 / "live" / name / "review"
        raw = (settled / "provider-response.bin").read_bytes()
        if (
            sha(raw) != receipt["response_sha256"]
            or sha(original) != receipt["body_sha256"]
            or receipt["body_sha256"] != manifest["body_sha256"]
            or (settled / "request.json").read_bytes() != original
            or sha(path.read_bytes()) != manifest["source_sha256"]
            or identity_hash(read_json(settled / "admission.json")) != receipt["admission_sha256"]
        ):
            raise ValueError("Historical whole-document receipt differs")
        admitted = recover_review(
            manifest, json.loads(raw, object_pairs_hook=unique_keys), receipt["latency_ms"]
        )
        packet, diagnostics = adapt_review(admitted.get("proposal") or {}, manifest["page_count"])
        with pymupdf.open(path) as doc:
            signals = source_signals(doc)
            pages = {page.number + 1: page.get_text() for page in doc}
        original_targets = select_targets({"status": admitted["status"]}, admitted)
        # Translate the old coverage vocabulary, then run the same planner as a new response.
        # References are only original admitted source evidence on the legacy target page.
        packet = adapt_target_coverage(packet, original_targets)
        targets = targeting(packet, signals, limit=len(pages))
        output[name] = {
            "path": path,
            "receipt": receipt,
            "manifest": manifest,
            "original": original,
            "packet": packet,
            "diagnostics": diagnostics,
            "admission": admitted,
            "pages": pages,
            "targets": targets,
            "original_targets": sorted(original_targets),
            "signals": [asdict(item) for item in signals],
        }
    return output


def replay_stage1_fixture(pdf, wire, pin, raw):
    """Admit a future exact-body fixture and produce independent local coverage signals."""
    if (
        sha(pdf) != pin["source_sha256"]
        or sha(wire) != pin["request_sha256"]
        or sha(raw) != pin["response_sha256"]
    ):
        raise ValueError("Stage 1 fixture differs from source, request or response binding")
    parsed = json.loads(wire, object_pairs_hook=unique_keys)
    if parsed["text"]["format"]["schema"] != EngineeringReview.model_json_schema():
        raise ValueError("Stage 1 fixture uses a different response contract")
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        if pin["pages"] != list(range(1, document.page_count + 1)):
            raise ValueError("Stage 1 fixture does not cover the original PDF")
        signals = source_signals(document)
        pages = {page.number + 1: page.get_text() for page in document}
    review, diagnostics = admit_review(json.loads(raw, object_pairs_hook=unique_keys), len(pages))
    return (
        review,
        diagnostics,
        targeting(review, signals),
        consolidate(pin["source_sha256"], review, pages),
    )


def body_with_contract(original, prompt, contract, name, output):
    body = json.loads(original, object_pairs_hook=unique_keys)
    body.update(
        instructions=prompt,
        max_output_tokens=output,
        text={
            "format": {
                "type": "json_schema",
                "name": name,
                "strict": True,
                "schema": contract.model_json_schema(),
            },
        },
    )
    return body


def stage1_body(original):
    body = json.loads(original)
    guide = body["instructions"].split("\n\nRegistry guidance:\n", 1)[1]
    prompt = (PROMPTS / "h9_review.txt").read_text().strip() + "\n\nRegistry guidance:\n" + guide
    return canonical_json(
        body_with_contract(
            original, prompt, EngineeringReview, "h9_engineering_review", REVIEW_OUTPUT
        )
    ).encode()


TARGET_QUESTIONS = {
    "scope_selection_conflict": (
        "Which equipment, if any, is actually selected or supplied? Cite the project marking "
        "and distinguish the package from optional or internal parts."
    ),
    "review_coverage_gap": (
        "Which occupied equipment positions in this inventory have distinct source evidence? "
        "Report each supported position once and keep grouped or ambiguous positions unresolved."
    ),
    "declared_group": (
        "Can the group be separated into distinguishable installed devices from this page? "
        "Cite a specific position for each supported device."
    ),
    "adjacent_inventory_continuation": (
        "Inspect this page independently for occupied equipment positions and cross-view "
        "references. Identify only positions with distinguishing evidence. Record uncertainty "
        "when a view may repeat equipment shown elsewhere."
    ),
    "corroborated_inventory_neighbor": (
        "Check the occupied rows and drawing references on this page for distinct positions "
        "and for repeated views or a continued inventory."
    ),
    "independent_inventory_gap": (
        "Does the page contain an actual equipment inventory or merely a heading or reference? "
        "Locate distinct installed positions only where supported."
    ),
    "text_poor_drawing_check": (
        "Inspect the drawing for distinguishable supplied equipment and its physical positions. "
        "Keep unlabelled or unclear graphical marks unresolved."
    ),
    "missing_tag_with_source": (
        "Check the equipment's own source label. Copy an installed tag exactly when it is "
        "shown and use null when it is absent or ambiguous."
    ),
    "ambiguous_tag_with_source": (
        "Which printed label belongs to this equipment position? Separate the tag from "
        "parent labels, schedule positions and catalogue codes."
    ),
    "unresolved_identity_with_source": (
        "Resolve the conflicting or incomplete identity using the source position, exact role "
        "of each label and any clearly supported physical parent."
    ),
}


def project_endpoint(node, visible):
    row = node.model_dump(mode="json")
    row["evidence"] = [key for key in row["evidence"] if key in visible]
    row["identity"] = [item for item in row["identity"] if item["evidence"] in visible]
    has_position_claim = any(item.role == "position" for item in node.identity)
    scoped_position = any(item["role"] == "position" for item in row["identity"])
    if not scoped_position and (has_position_claim or not row["evidence"]):
        row["position"] = None
    return row


def graphical_context(target, packet):
    page = target["page"]
    reasons = target["reasons"]
    questions = [TARGET_QUESTIONS[reason] for reason in reasons if reason in TARGET_QUESTIONS]
    if not questions:
        raise ValueError("Target has no actionable recognition question")
    visible = {loc.id: loc for loc in packet.evidence if loc.page == page}
    prior = []
    for node in packet.nodes:
        if node.scope not in {"supplied", "unresolved"} or node.kind not in {
            "principal",
            "component",
            "assembly",
            "group",
        }:
            continue
        row = project_endpoint(node, visible)
        if not row["evidence"] and not row["identity"]:
            continue
        # Neighboring inventory and group quantities are excluded from discovery context.
        if node.kind == "group" and "adjacent_inventory_continuation" in reasons:
            continue
        identity_refs = {item["evidence"] for item in row["identity"]}
        refs = list(dict.fromkeys(row["evidence"] + [item["evidence"] for item in row["identity"]]))
        prior.append(
            {
                "occurrence_id": node.id,
                "kind": node.kind,
                "registry_type": node.registry_type,
                "proposed_scope": node.scope,
                "physical_discriminator": row["position"],
                "identity_observations": row["identity"],
                "same_page_locators": [
                    {
                        "id": ref,
                        "page": page,
                        "modality": visible[ref].modality,
                        "region": visible[ref].region,
                        "proposed_visual_anchor": visible[ref].text[:160]
                        if visible[ref].modality == "visual"
                        else None,
                        "literal": visible[ref].text[:160]
                        if ref in identity_refs and visible[ref].modality == "literal"
                        else None,
                    }
                    for ref in refs
                ],
            }
        )
    return {
        "original_pdf_page": page,
        "recognition_questions": questions,
        "stage1_proposals_to_check": prior[:8],
    }


def graphical_body(control, target, packet):
    """Preserve the qualified image/schema and supply only page-bound Stage 1 context."""
    body = json.loads(control, object_pairs_hook=unique_keys)
    body["instructions"] = (PROMPTS / "h9_graphical_recognition.txt").read_text().strip()
    context = graphical_context(target, packet)
    body["input"][0]["content"].append({"type": "input_text", "text": canonical_json(context)})
    return canonical_json(body).encode()


def focused_context(packet, edge):
    """Project the evidence graph onto the authorized original pages."""
    evidence = {loc.id: loc for loc in packet.evidence}
    pages = {evidence[ref].page for ref in edge.evidence}
    endpoints = [node for node in packet.nodes if node.id in {edge.source, edge.target}]
    nearby = [
        node
        for node in packet.nodes
        if node.id not in {edge.source, edge.target}
        and node.kind in {"assembly", "system", "component", "configuration"}
        and any(evidence[key].page in pages for key in node.evidence)
    ]
    endpoints.extend(nearby[:4])
    visible = {ref: loc for ref, loc in evidence.items() if loc.page in pages}
    projected = [project_endpoint(node, visible) for node in endpoints]
    refs = sorted(
        {
            *edge.evidence,
            *(ref for row in projected for ref in row["evidence"]),
            *(item["evidence"] for row in projected for item in row["identity"]),
        }
    )
    kinds = (
        ["physical_parent", "system_member"]
        if edge.kind == "physical_parent"
        else ["selected_component", "technical_reference"]
    )
    return {
        "question": edge.model_dump(mode="json"),
        "allowed_pages": sorted(pages),
        "allowed_relationship_kinds": kinds,
        "source_locators": [visible[ref].model_dump(mode="json") for ref in refs],
        "endpoints": projected,
    }


PAGE_LABEL = re.compile(r"Original PDF page ([1-9][0-9]*) of ([1-9][0-9]*)\.")


def focus_page_pairs(content, pages):
    pairs = {}
    for index, item in enumerate(content):
        if item["type"] != "input_text":
            continue
        lines = item["text"].splitlines()
        label = PAGE_LABEL.fullmatch(lines[0]) if lines else None
        if label is None:
            continue
        page = int(label[1])
        if page in pages:
            if (
                page in pairs
                or index + 1 == len(content)
                or content[index + 1]["type"] != "input_image"
            ):
                raise ValueError("Focused page has missing or duplicate source items")
            pairs[page] = (item, content[index + 1])
    if pairs.keys() != set(pages):
        raise ValueError("Focused source pages are unavailable")
    return [item for page in sorted(pairs) for item in pairs[page]]


def focus_body(original, packet, edge):
    context = focused_context(packet, edge)
    pages = context["allowed_pages"]
    prompt = (PROMPTS / "h9_focus.txt").read_text().strip()
    body = body_with_contract(
        original, prompt, FocusedReview, "h9_focused_relationship", FOCUS_OUTPUT
    )
    selected = focus_page_pairs(body["input"][0]["content"], pages)
    body["input"][0]["content"] = [
        {"type": "input_text", "text": canonical_json(context)},
        *selected,
    ]
    return canonical_json(body).encode(), pages


def admit_focused_fixture(pdf, wire, pin, response, packet):
    """Reopen a focused fixture using the pages and candidate IDs pinned in the request."""
    if (
        sha(pdf) != pin["source_sha256"]
        or sha(wire) != pin["request_sha256"]
        or sha(response) != pin["response_sha256"]
    ):
        raise ValueError("Focused response does not bind input, source and output")
    body = json.loads(wire, object_pairs_hook=unique_keys)
    if body["text"]["format"]["schema"] != FocusedReview.model_json_schema():
        raise ValueError("Unexpected focused response contract")
    content = body["input"][0]["content"]
    context = json.loads(content[0]["text"], object_pairs_hook=unique_keys)
    edge = next((row for row in packet.relationships if row.id == context["question"]["id"]), None)
    if edge is None or context != focused_context(packet, edge):
        raise ValueError("Focused context contains unavailable or inconsistent references")
    if content[1:] != focus_page_pairs(content[1:], context["allowed_pages"]):
        raise ValueError("Focused request contains out-of-scope source items")
    scope = FocusScope(
        frozenset(row["id"] for row in context["endpoints"]),
        frozenset(context["allowed_pages"]),
        frozenset(row["id"] for row in context["source_locators"]),
        frozenset(context["allowed_relationship_kinds"]),
    )
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        if not scope.pages or not all(1 <= page <= len(doc) for page in scope.pages):
            raise ValueError("Focused source page is unavailable")
        native = {page: doc[page - 1].get_text() for page in scope.pages}
    return apply_focus_reply(
        packet, json.loads(response, object_pairs_hook=unique_keys), scope, native
    )


def write_preview(
    directory, key, wire, document, role, pages, gate, output, *, caching=False, context=None
):
    parsed = json.loads(wire)
    content = parsed["input"][0]["content"]
    text_bytes = len(wire) - sum(
        len(item["image_url"]) for item in content if item["type"] == "input_image"
    )
    tiles = 0
    for item in content:
        if item["type"] == "input_image":
            image = base64.b64decode(item["image_url"].split(",", 1)[1], validate=True)
            with Image.open(BytesIO(image)) as decoded:
                tiles += -(-decoded.width // 32) * -(-decoded.height // 32)
    estimate = estimate_text(b"x" * text_bytes) + len(content) * 32
    count_wire = canonical_json(
        {key: parsed[key] for key in COUNT_FIELDS if key in parsed}
    ).encode()
    entry = {
        "key": key,
        "count_sha256": sha(count_wire),
        "document": document,
        "role": role,
        "pages": pages,
        "body_sha256": sha(wire),
        "bytes": len(wire),
        "max_input_tokens": gate,
        "max_output_tokens": output,
        "estimated_input_scenarios": [estimate + tiles, estimate + 2 * tiles],
        "reservation_usd": str(reservation(gate, output, caching=caching)),
        "capacity": "requires_exact_count"
        if estimate + 2 * tiles <= gate
        else "estimate_crosses_gate",
        "status": "preview" if len(wire) <= BODY_MAX else "transport_hold",
    }
    (directory / f"{key}.json").write_bytes(wire)
    (directory / f"{key}-count.json").write_bytes(count_wire)
    if context is not None:
        publish(directory / f"{key}-context.json", context)
    return entry


def select_review_targets(archived, include_coverage=True):
    rows = [
        target | {"document": name}
        for name, doc in archived.items()
        for target in doc["targets"]
        if include_coverage or target["page"] in doc["original_targets"]
    ]
    return rank_targets(rows, TARGET_MAX)


def run(source, archive, output):
    output = private_destination(output)
    with locked_run(output):
        archived = archive_reviews(source, archive)
        if len(archived) != REVIEW_MAX:
            raise ValueError("H.9B requires the original eight-document corpus")
        entries = []
        queue = select_review_targets(archived)
        eligible = queue[:TARGET_MAX]
        exploration = [
            row for row in eligible if "adjacent_inventory_continuation" in row["reasons"]
        ]
        controls = set()
        for row in exploration + eligible:
            if len(controls) == CONTROL_MAX:
                break
            controls.add((row["document"], row["page"]))
        replay = {}
        optional_foci = []
        for name, doc in archived.items():
            pages = doc["pages"]
            packet = doc["packet"]
            src = doc["manifest"]["source_sha256"]
            entries.append(
                write_preview(
                    output,
                    f"review-{name}",
                    stage1_body(doc["original"]),
                    name,
                    "stage1",
                    sorted(pages),
                    REVIEW_GATE,
                    REVIEW_OUTPUT,
                )
            )
            handoff = consolidate(src, packet, pages)
            before = handoff
            projections = []
            sightings = set()
            for target in eligible:
                if target["document"] != name:
                    continue
                n = target["page"]
                image, width, height = rasterize_pdf(doc["path"].read_bytes(), n)
                context = source_context(src, n, image, width, height)
                control = recognition_body(image, context)
                projected_context = context.model_dump(mode="json")
                entries.append(
                    write_preview(
                        output,
                        f"target-{name}-{n:03d}",
                        graphical_body(control, target, doc["packet"]),
                        name,
                        "stage2_graphical",
                        [n],
                        TARGET_GATE,
                        TARGET_OUTPUT,
                        caching=True,
                        context=projected_context,
                    )
                )
                if (name, n) in controls:
                    entries.append(
                        write_preview(
                            output,
                            f"control-{name}-{n:03d}",
                            control,
                            name,
                            "stage2_control",
                            [n],
                            TARGET_GATE,
                            TARGET_OUTPUT,
                            caching=True,
                            context=projected_context,
                        )
                    )
                folder = archive / "r13h6" / "live" / f"targeted-{name}-{n:03d}"
                if folder.exists():
                    receipt, observations = bind_targeted(folder)
                    if receipt["request_sha256"] != sha(control):
                        raise ValueError(
                            "Archived targeted response is for a different H.9B preview"
                        )
                    initial_ids = {node.id for node in packet.nodes}
                    packet, diagnostics = append_targeted(packet, n, observations, len(pages))
                    sightings.update(node.id for node in packet.nodes if node.id not in initial_ids)
                    projections.append(
                        {"page": n, "rows": len(observations), "diagnostics": diagnostics}
                    )
            promotion = resolve_sightings(src, packet, sightings, pages)
            handoff = promotion["handoff"]
            for edge in packet.relationships:
                if (
                    edge.kind in {"technical_reference", "physical_parent"}
                    and handoff["relationships"][edge.id] == "review"
                ):
                    optional_foci.append((name, doc, packet, edge))
                    break
            replay[name] = {
                "source_sha256": src,
                "response_sha256": doc["receipt"]["response_sha256"],
                "status": doc["admission"]["status"],
                "admission_diagnostics": doc["diagnostics"],
                "historical_quarantines": len(doc["admission"].get("recovery_diagnostics", [])),
                "original_targets": doc["original_targets"],
                "signals": doc["signals"],
                "historical_targeted_reuse": projections,
                "stage1_handoff": before,
                "final_handoff": handoff,
                "promotion_decisions": promotion["decisions"],
                "admitted_packet": packet.model_dump(mode="json"),
            }
        for name, doc, packet, edge in optional_foci[:FOCUS_MAX]:
            wire, pages = focus_body(doc["original"], packet, edge)
            entries.append(
                write_preview(
                    output,
                    f"focus-{name}",
                    wire,
                    name,
                    "stage3_focus",
                    pages,
                    FOCUS_GATE,
                    FOCUS_OUTPUT,
                )
            )
        for entry in entries:
            entry["source_sha256"] = archived[entry["document"]]["manifest"]["source_sha256"]
        full_reservation = sum(Decimal(item["reservation_usd"]) for item in entries)
        if full_reservation > CEILING:
            raise ValueError("H.9C full reservation exceeds the planning ceiling")
        publish(output / "replay.json", replay)
        publish(
            output / "manifest.json",
            {
                "entries": entries,
                "binding": identity_hash(entries),
                "replay_binding": identity_hash(replay),
                "limits": {
                    "stage1": REVIEW_MAX,
                    "stage2_graphical": TARGET_MAX,
                    "stage2_control": CONTROL_MAX,
                    "stage3_focus": FOCUS_MAX,
                    "max_parallel": 1,
                    "retries": 0,
                    "estimated_hard_ceiling_usd": str(CEILING),
                },
                "target_queue": [
                    row | {"state": "preview" if i < TARGET_MAX else "held_budget"}
                    for i, row in enumerate(queue)
                ],
                "archived_target_pool": select_review_targets(archived, include_coverage=False),
                "full_reservation_usd": str(
                    sum(Decimal(item["reservation_usd"]) for item in entries)
                ),
                "call_counts": dict(Counter(item["role"] for item in entries)),
            },
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("archive", type=Path)
    cli.add_argument("output", type=Path)
    run(**vars(cli.parse_args()))
