"""Reproduce H.9C receipts and compare fresh routing with frozen diagnostics offline."""

import argparse
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import pymupdf

from powerforge_document_processing.native_spatial import rasterize_pdf
from powerforge_extraction.identities import identity_hash

from .direct_review import private_destination
from .h9_archive import FOCUS_MAX, focus_body, graphical_body
from .h9_contract import EngineeringReview
from .h9_live import verify_live, verify_preview
from .h9_pipeline import EMPTY, consolidate, rank_targets, source_signals, targeting
from .ledger import locked_run, publish
from .requests import sha
from .review_recovery import completed_payload
from .targeted_recognition import recognition_body, source_context


def fresh_routing(requests, admitted, live):
    decisions, candidates = {}, []
    by_page = {
        (item.entry["document"], item.entry["pages"][0]): item
        for item in requests
        if item.arm == "stage2_graphical"
    }
    for item in requests:
        if item.arm != "stage1":
            continue
        name = item.entry["document"]
        response = admitted.get(item.key, {})
        packet = (
            EngineeringReview.model_validate(response["packet"]) if "packet" in response else EMPTY
        )
        with pymupdf.open(item.source) as doc:
            signals = source_signals(doc)
            native = {page.number + 1: page.get_text() for page in doc}
        queue = targeting(packet, signals, limit=len(native)) if "packet" in response else []
        candidates.extend(row | {"document": name} for row in queue)
        response_path = live / item.key / "provider-response.bin"
        raw = (
            completed_payload(json.loads(response_path.read_bytes()))
            if response_path.exists()
            else None
        )
        if isinstance(raw, dict):
            offered = {
                kind: len(raw[kind])
                for kind in (
                    "evidence",
                    "nodes",
                    "relationships",
                    "associations",
                    "coverage",
                    "unresolved",
                )
                if isinstance(raw.get(kind), list)
            }
        else:
            offered = {}
        decisions[name] = {
            "offered_counts": offered,
            "status": response.get("status", "unavailable"),
            "packet": packet.model_dump(mode="json"),
            "diagnostics": response.get("diagnostics", []),
            "consolidation": consolidate(item.entry["source_sha256"], packet, native),
        }
    proposed = rank_targets(candidates, 8)
    for row in proposed:
        name, page = row["document"], row["page"]
        frozen = by_page.get((name, page))
        row["comparison"] = "unapproved_page" if frozen is None else "same_page_different_request"
        if frozen is None or row["state"] != "target":
            continue
        image, width, height = rasterize_pdf(frozen.source.read_bytes(), page)
        context = source_context(frozen.entry["source_sha256"], page, image, width, height)
        packet = EngineeringReview.model_validate(decisions[name]["packet"])
        fresh = graphical_body(recognition_body(image, context), row, packet)
        row["fresh_body_sha256"] = sha(fresh)
        row["frozen_body_sha256"] = sha(frozen.wire)
        if fresh == frozen.wire:
            row["comparison"] = "exact_frozen_reuse"
    return decisions, proposed


def describe_focus(item, admission):
    prior = EngineeringReview.model_validate(item.replay[item.entry["document"]]["admitted_packet"])
    added = admission.get("findings", [])
    packet = EngineeringReview.model_validate(
        admission.get("packet", prior.model_dump(mode="json"))
    )
    existing = {(edge.kind, edge.source, edge.target) for edge in prior.relationships}
    known = {node.id: node.kind for node in prior.nodes}
    edges = {edge.id: edge for edge in packet.relationships}
    evidence = {loc.id: loc for loc in packet.evidence}
    remarks = []
    for finding in added:
        if "edge" not in finding:
            remarks.append({"kind": "unresolved", **finding})
            continue
        edge = edges[finding["edge"]]
        triple = edge.kind, edge.source, edge.target
        remarks.append(
            finding
            | {
                "kind": "reproposed_edge" if triple in existing else "new_edge_proposal",
                "edge_detail": edge.model_dump(mode="json"),
                "endpoint_kinds": [known[edge.source], known[edge.target]],
                "support": [evidence[ref].model_dump(mode="json") for ref in edge.evidence],
                "counterevidence_detail": [
                    evidence[ref].model_dump(mode="json") for ref in finding["counterevidence"]
                ],
            }
        )
    return {
        "status": admission.get("status", "unavailable"),
        "remarks": remarks,
        "diagnostics": admission.get("diagnostics", []),
    }


def compare_fresh_focus(requests, fresh):
    frozen = {item.entry["document"]: item for item in requests if item.arm == "stage3_focus"}
    selected = []
    reviews = sorted(
        (item for item in requests if item.arm == "stage1"),
        key=lambda item: item.entry["document"],
    )
    for item in reviews:
        name = item.entry["document"]
        current = fresh[name]
        packet = EngineeringReview.model_validate(current["packet"])
        states = current["consolidation"]["relationships"]
        edge = next(
            (
                link
                for link in packet.relationships
                if link.kind in {"technical_reference", "physical_parent"}
                and states[link.id] == "review"
            ),
            None,
        )
        if edge is None:
            continue
        wire, pages = focus_body(item.wire, packet, edge)
        old = frozen.get(name)
        selected.append(
            {
                "document": name,
                "kind": edge.kind,
                "pages": pages,
                "body_sha256": sha(wire),
                "comparison": (
                    "exact_frozen_reuse"
                    if old and old.wire == wire
                    else "different_frozen_binding"
                    if old
                    else "unapproved_document"
                ),
            }
        )
    return selected[:FOCUS_MAX]


def operating(rows):
    by_arm = defaultdict(Counter)
    costs = defaultdict(Decimal)
    for row in rows:
        arm = row["arm"]
        rec = by_arm[arm]
        rec["exact_counts"] += 1
        rec["count_seconds"] += row["count_latency_seconds"]
        rec["max_exact_input"] = max(rec["max_exact_input"], row["input_tokens_exact"])
        rec["capacity_holds"] += row["status"] == "input_capacity"
        if "usage" in row:
            rec["generations"] += 1
            rec["generation_seconds"] += row["latency_seconds"]
            for key in ("input_tokens", "output_tokens"):
                rec[key] += row["usage"][key]
            rec["reasoning_tokens"] += (row["usage"].get("output_tokens_details") or {}).get(
                "reasoning_tokens", 0
            )
            costs[arm] += Decimal(row["cost_usd"])
    return {arm: dict(row) | {"usd": str(costs[arm])} for arm, row in by_arm.items()}


def run(source, frozen, reproduced, live, out):
    out = private_destination(out)
    requests = verify_preview(source, frozen, reproduced)
    rows, admitted = verify_live(requests, live)
    fresh, proposed = fresh_routing(requests, admitted, live)
    by_key = {item.key: item for item in requests}
    decisions = {
        key: describe_focus(by_key[key], result)
        for key, result in admitted.items()
        if by_key[key].arm == "stage3_focus"
    }
    payload = {
        "receipt_binding": identity_hash(rows),
        "fresh_stage1": fresh,
        "fresh_target_queue": proposed,
        "frozen_target_comparison": {
            "frozen": sorted(
                [
                    [item.entry["document"], item.entry["pages"][0]]
                    for item in requests
                    if item.arm == "stage2_graphical"
                ]
            ),
            "fresh_selected": sorted(
                [[row["document"], row["page"]] for row in proposed if row["state"] == "target"]
            ),
            "exact_reuse": [row for row in proposed if row["comparison"] == "exact_frozen_reuse"],
        },
        "focused_diagnostics": decisions,
        "fresh_focus_only_comparison": compare_fresh_focus(requests, fresh),
        "operations": operating(rows),
        "receipts": rows,
        "admissions": admitted,
    }
    with locked_run(out):
        publish(out / "replay.json", payload)
    return payload


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("source", "frozen", "reproduced", "live", "out"):
        cli.add_argument(field, type=Path)
    run(**vars(cli.parse_args()))
