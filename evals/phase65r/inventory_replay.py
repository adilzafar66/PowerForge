"""Produce a hash-bound engineering worksheet across the four H.9D formats."""

import argparse
from collections import Counter
from pathlib import Path

from pydantic import ValidationError

from powerforge_extraction.identities import identity_hash

from .direct_review import private_destination
from .h9_contract import EngineeringReview
from .inventory_admission import project, project_h4
from .inventory_live import replay, verify
from .inventory_trial import Inventory
from .ledger import publish, read_json
from .requests import sha
from .review_recovery import completed_payload


def values(items):
    return list(dict.fromkeys(value for value in items if isinstance(value, str) and value.strip()))


def standardized(arm, row, parent_index):
    if arm == "A":
        item, claims = row["item"], row["item"].get("identity", [])
        roles = {
            key: values(x.get("value") for x in claims if x.get("role") == key)
            for key in ("model", "catalogue", "tag", "manufacturer")
        }
        return {
            "equipment_type": item.get("registry_type"),
            "kind": "individual"
            if item.get("kind") in {"principal", "component", "assembly"}
            else item.get("kind"),
            "scope": item.get("scope"),
            "tags": roles["tag"],
            "models": values(roles["model"] + roles["catalogue"]),
            "manufacturers": roles["manufacturer"],
            "positions": values([item.get("position")]),
            "parents": values(edge.get("target") for edge in row["parent_claims"]),
            "pages": {
                role: sorted({x["page"] for x in row["sources"] if x["role"] == role})
                for role in ("technical", "selection")
            },
            "original": row,
        }
    if arm == "B":
        parent = row.get("parent_subject_id")
        return {
            "equipment_type": row.get("equipment_type"),
            "kind": "individual"
            if row.get("granularity") == "occurrence"
            else row.get("granularity"),
            "scope": row.get("scope"),
            "tags": values([row.get("tag")]),
            "models": values([row.get("model")]),
            "manufacturers": [],
            "positions": [],
            "parents": values([parent_index.get(parent, parent)]),
            "pages": {
                role: sorted(
                    {x["page"] for x in (row.get(field) or []) if type(x.get("page")) is int}
                )
                for role, field in (
                    ("technical", "primary_pages"),
                    ("selection", "selection_sources"),
                )
            },
            "original": row,
        }
    return {
        "equipment_type": row.get("equipment_type"),
        "kind": row.get("kind"),
        "scope": row.get("scope"),
        "tags": values([row.get("tag")]),
        "models": values([row.get("model_or_code")]),
        "manufacturers": values([row.get("manufacturer")]),
        "positions": values([row.get("position"), row.get("phase")]),
        "parents": values([row.get("parent_assembly")]),
        "pages": {
            role: sorted({x["page"] for x in row.get("sources", []) if x["role"] == role})
            for role in ("technical", "selection")
        },
        "original": row,
    }


def contextualize(arm, view):
    def label(row):
        return (
            row["item"]["id"] if arm == "A" else row["subject_id"] if arm == "B" else row["ordinal"]
        )

    def normalized(rows):
        parents = (
            {row["subject_id"]: row.get("tag") or row["subject_id"] for row in rows}
            if arm == "B"
            else {}
        )
        return [(label(row), standardized(arm, row, parents)) for row in rows]

    submitted = normalized(
        [
            row | {"ordinal": i} if arm in {"C", "D"} else row
            for i, row in enumerate(view["submitted"] or [], 1)
        ]
    )
    admitted = dict(normalized(view["admitted"]))
    frequencies = Counter(key for key, _ in submitted)
    return (
        [row | {"ordinal": i} for i, (_, row) in enumerate(submitted, 1)],
        {
            str(i): admitted[key]
            for i, (key, _) in enumerate(submitted, 1)
            if key in admitted and frequencies[key] == 1
        },
    )


def worksheet(source, archive, output):
    base = archive / "recognition-comparison"
    preview = base / "h9d-previews"
    live = base / "h9d-live"
    trials = verify(source, preview, base / "h9d-reproduced.qyOXGw")
    live_receipts, live_views = replay(trials, live)
    by_key = {row["key"]: row for row in live_receipts}
    cases = {}
    for entry in read_json(preview / "manifest.json")["entries"]:
        arm, name = entry["arm"], entry["document"]
        key = f"{arm}-{name}"
        receipt = entry["archived_receipt"]
        if arm == "A":
            path = archive / "r13h9c" / "live" / f"review-{name}"
        elif arm == "B":
            path = archive / "r13h4" / "live" / name / "review"
        else:
            path = live / key
            receipt = by_key[key]
        raw = path / "provider-response.bin"
        wire = path / "request.json"
        if (
            sha(raw.read_bytes()) != receipt["response_sha256"]
            or sha(wire.read_bytes()) != entry["request_sha256"]
        ):
            raise ValueError("Scoring fixture differs from the original attempt")
        response = read_json(raw)
        if arm == "A":
            view = project(response, entry["pages"], model=entry["model"], simplified=False)
        elif arm == "B":
            manifest = read_json(archive / "r13h4" / "previews" / name / "manifest.json")
            view = project_h4(response, manifest, receipt["latency_ms"])
        else:
            view = live_views[key]
        if arm != "B":
            contract = EngineeringReview if arm == "A" else Inventory
            try:
                contract.model_validate(completed_payload(response))
                strict = "valid_schema"
            except ValidationError:
                strict = "invalid_schema"
            view = view | {"strict_status": strict}
        submitted, admitted = contextualize(arm, view)
        cases[key] = {
            "source_sha256": entry["source_sha256"],
            "request_sha256": entry["request_sha256"],
            "response_sha256": receipt["response_sha256"],
            "status": view["status"],
            "strict_status": view.get("strict_status", view["status"]),
            "diagnostics": view["diagnostics"],
            "unresolved": view.get("unresolved", []),
            "submitted": submitted,
            "admitted": admitted,
            "usage": receipt["usage"],
            "cost": receipt.get("cost_usd", receipt.get("settled_usd")),
            "latency_seconds": receipt["latency_seconds"]
            if "latency_seconds" in receipt
            else receipt["latency_ms"] / 1000,
        }
    publish(private_destination(output), {"binding": identity_hash(cases), "cases": cases})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("source", "archive", "output"):
        parser.add_argument(field, type=Path)
    worksheet(**vars(parser.parse_args()))
