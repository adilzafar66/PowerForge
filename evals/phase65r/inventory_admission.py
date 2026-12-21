"""Separate the submitted inventory, local admission and engineering review."""

import re
from collections import Counter, defaultdict

from pydantic import ValidationError

from .h9_pipeline import admit_review
from .inventory_trial import Item, Source
from .review_recovery import completed_payload, recover_review

PAGE_ONLY = re.compile(r"(?:see\s+)?(?:p\.?|page)\s*\d+(?:\s+of\s+\d+)?[. ]*", re.I)


def rows(payload, field):
    value = payload.get(field)
    return value if isinstance(value, list) else []


def meaningful(text):
    return bool(text.strip()) and not PAGE_ONLY.fullmatch(text.strip())


def admit_inventory(payload, pages, *, item_contract=Item, source_contract=Source):
    keep, issues = [], []
    if not isinstance(payload.get("equipment"), list):
        issues.append({"ordinal": None, "code": "missing_equipment_array"})
    for ordinal, raw in enumerate(rows(payload, "equipment"), 1):
        try:
            item = item_contract.model_validate(raw | {"sources": []})
            quantity = item.quantity
            if (
                not isinstance(raw.get("sources"), list)
                or (quantity is not None and quantity < 1)
                or (item.kind == "individual" and quantity not in {1, None})
                or any(not text.strip() for text in item.uncertainties)
            ):
                raise ValueError("Invalid inventory row")
        except (TypeError, ValueError, ValidationError):
            issues.append({"ordinal": ordinal, "code": "invalid_item"})
            continue
        sources = []
        for offset, citation in enumerate(raw["sources"], 1):
            try:
                source = source_contract.model_validate(citation)
                if source.page > pages or not meaningful(source.description):
                    raise ValueError("Invalid source page or description")
                sources.append(source.model_dump(mode="json"))
            except (ValueError, ValidationError):
                issues.append({"ordinal": ordinal, "source": offset, "code": "invalid_source"})
        keep.append(item.model_dump(mode="json") | {"ordinal": ordinal, "sources": sources})
    if not isinstance(payload.get("unresolved"), list) or any(
        not isinstance(note, str) or not note.strip() for note in rows(payload, "unresolved")
    ):
        issues.append({"ordinal": None, "code": "invalid_unresolved_notes"})
    return keep, issues


def links(packet, pages):
    """Project only explicit, unambiguous wire references onto cited source locations."""
    locators = rows(packet, "evidence")
    nodes = rows(packet, "nodes")
    ids = Counter(
        row["id"] for row in locators if isinstance(row, dict) and isinstance(row.get("id"), str)
    )
    index = {
        row["id"]: row
        for row in locators
        if isinstance(row, dict)
        and isinstance(row.get("id"), str)
        and ids[row["id"]] == 1
        and type(row.get("page")) is int
        and 1 <= row["page"] <= pages
    }
    node_ids = Counter(
        row["id"] for row in nodes if isinstance(row, dict) and isinstance(row.get("id"), str)
    )
    sources, parents = defaultdict(list), defaultdict(list)
    for row in rows(packet, "associations"):
        if not isinstance(row, dict) or row.get("role") not in (
            "identification",
            "primary",
            "selection",
        ):
            continue
        node, ref = row.get("node"), row.get("evidence")
        if isinstance(node, str) and node_ids[node] == 1 and isinstance(ref, str) and ref in index:
            role = "technical" if row["role"] == "primary" else row["role"]
            sources[node].append(index[ref] | {"role": role})
    for row in rows(packet, "relationships"):
        if not isinstance(row, dict) or row.get("kind") != "physical_parent":
            continue
        child, parent = row.get("source"), row.get("target")
        if all(isinstance(key, str) and node_ids[key] == 1 for key in (child, parent)):
            parents[child].append(row)
    return sources, parents


def graph_rows(packet, pages):
    sources, parents = links(packet, pages)
    return [
        {
            "ordinal": ordinal,
            "item": row,
            "sources": sources.get(row.get("id"), []) if isinstance(row.get("id"), str) else [],
            "parent_claims": parents.get(row.get("id"), [])
            if isinstance(row.get("id"), str)
            else [],
        }
        for ordinal, row in enumerate(rows(packet, "nodes"), 1)
        if isinstance(row, dict)
    ]


def project(raw, pages, *, model, simplified):
    """Prepare comparable reviews. A bound claim still requires source adjudication."""
    payload = completed_payload(raw)
    if not isinstance(payload, dict) or raw.get("model") != model:
        return {"status": "unavailable", "submitted": None, "admitted": [], "diagnostics": []}
    if simplified:
        admitted, diagnostics = admit_inventory(payload, pages)
        admitted = [row | {"candidate": candidate(row)} for row in admitted]
        submitted = rows(payload, "equipment")
    else:
        packet, diagnostics = admit_review(raw, pages, model=model)
        submitted = graph_rows(payload, pages)
        admitted = graph_rows(packet.model_dump(mode="json"), pages)
    return {
        "status": "partial" if diagnostics else "admitted",
        "submitted": submitted,
        "admitted": admitted,
        "unresolved": rows(payload, "unresolved"),
        "diagnostics": diagnostics,
    }


def project_h4(raw, manifest, latency_ms):
    """Keep historical strict admission and reference-free partial recovery distinct."""
    recovered = recover_review(manifest, raw, latency_ms)
    submitted = completed_payload(raw)
    admitted = recovered.get("proposal") or {}
    return {
        "status": recovered["status"],
        "strict_status": recovered.get("strict_status", recovered["status"]),
        "submitted": rows(submitted, "subjects") if isinstance(submitted, dict) else [],
        "admitted": rows(admitted, "subjects"),
        "unresolved": rows(submitted, "unresolved") if isinstance(submitted, dict) else [],
        "diagnostics": recovered.get("recovery_diagnostics", []),
    }


def candidate(row):
    """Mechanical inventory readiness. Independent review still decides evidence sufficiency."""
    return (
        row["kind"] == "individual"
        and row["scope"] == "supplied"
        and row["equipment_type"] != "OTHER"
        and bool((row["tag"] or "").strip() or (row["position"] or "").strip())
        and {"identification", "technical"} <= {source["role"] for source in row["sources"]}
    )
