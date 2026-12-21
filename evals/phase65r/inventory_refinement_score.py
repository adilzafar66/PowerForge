"""Role-independent H.9E review over source-bound historical associations."""

import argparse
import base64
import json
from collections import Counter, defaultdict
from io import BytesIO
from math import ceil
from pathlib import Path

from PIL import Image

from powerforge_extraction.identities import identity_hash

from .direct_review import private_destination
from .inventory_replay import worksheet
from .ledger import publish, read_json


def graph_sources(packet):
    """Read historic explicit node and association references without resolving new relations."""
    evidence = {row["id"]: row for row in packet["evidence"]}
    associated = defaultdict(list)
    for row in packet["associations"]:
        associated[row["node"]].append(row["evidence"])
    sources = {}
    for node in packet["nodes"]:
        key = node["id"]
        refs = dict.fromkeys(
            node["evidence"] + [x["evidence"] for x in node["identity"]] + associated[key]
        )
        sources[key] = [
            {"page": evidence[ref]["page"], "description": evidence[ref]["text"]} for ref in refs
        ]
    return sources


def page_material(body):
    material = {}
    content = json.loads(body)["input"][0]["content"]
    for page, (text, image) in enumerate(zip(content[1::2], content[2::2], strict=True), 1):
        url = image["image_url"]
        with Image.open(BytesIO(base64.b64decode(url.split(",", 1)[1], validate=True))) as raster:
            tiles = ceil(raster.width / 32) * ceil(raster.height / 32)
        native = len(text["text"].encode())
        material[str(page)] = {
            "reference_patches": tiles,
            "text_bytes": native,
            "inline_bytes": len(url) + native,
        }
    return material


def historical_projection(source, archive, out):
    out = private_destination(out)
    baseline = archive / "recognition-comparison"
    original = out.parent / "h9d-verified-worksheet.json"
    worksheet(source, archive, original)
    old = read_json(original)
    if old != read_json(baseline / "h9d-worksheet.json"):
        raise ValueError("Historical H.9D worksheet differs from independent receipt replay")
    cases, documents = {}, {}
    for key, view in old["cases"].items():
        arm, name = key.split("-", 1)
        if name not in documents:
            request = (baseline / "h9d-previews" / f"D-{name}.json").read_bytes()
            documents[name] = page_material(request)
        if arm == "A":
            path = archive / "r13h9c" / "live" / f"review-{name}" / "admission.json"
            packet = read_json(path)
            associated = graph_sources(packet["packet"])
        items = {}
        for ordinal, record in view["admitted"].items():
            row = record["original"]
            if arm == "A":
                citations = associated[row["item"]["id"]]
            elif arm == "B":
                citations = [
                    {"page": entry["page"], "description": f"{entry['anchor']} {entry['reason']}"}
                    for field in ("primary_pages", "supporting_pages", "selection_sources")
                    for entry in row[field]
                ]
            else:
                citations = [
                    {"page": entry["page"], "description": entry["description"]}
                    for entry in row["sources"]
                ]
            items[ordinal] = {
                "equipment_type": record["equipment_type"],
                "scope": record["scope"],
                "sources": citations,
            }
        cases[key] = {
            "row_source_sha256": view["source_sha256"],
            "request_sha256": view["request_sha256"],
            "response_sha256": view["response_sha256"],
            "items": items,
        }
    payload = {"worksheet_binding": old["binding"], "cases": cases, "documents": documents}
    publish(out, payload | {"binding": identity_hash(payload)})


def footprint(pages, material):
    inputs = [material[str(page)] for page in sorted(pages)]
    return {
        "pages": sorted(pages),
        "inline_bytes": sum(page["inline_bytes"] for page in inputs),
        "input_token_sensitivity": [
            sum(
                ceil(page["text_bytes"] / 2) + factor * page["reference_patches"] for page in inputs
            )
            for factor in (1, 2)
        ],
    }


def summarize_pages(reference, item, judgment, material):
    """Measure page matches, then independently reviewed adequacy and applicability."""
    offered = {row["page"] for row in item["sources"]}
    judgments = judgment["pages"]
    if offered != {int(page) for page in judgments}:
        raise ValueError("Page adjudication must account for every proposed page")
    relevant = (
        set(reference["identification"]) | set(reference["technical"]) | set(reference["selection"])
    )
    applicable, adequate = set(), set()
    counts = Counter(
        expected_pages=len(relevant),
        exact_pages=len(offered & relevant),
        offered_pages=len(offered),
        missing_technical=len(set(reference["technical"]) - offered),
        missing_selection=len(set(reference["selection"]) - offered),
    )
    for page, finding in judgments.items():
        outcome = finding["outcome"]
        if type(finding["adequate_description"]) is not bool or outcome not in (
            "verified",
            "insufficient_description",
            "uncertain_applicability",
            "irrelevant",
        ):
            raise ValueError("Unknown page judgment")
        counts[outcome] += 1
        if outcome == "verified":
            applicable.add(int(page))
        if finding["adequate_description"]:
            adequate.add(int(page))
    counts["adequate_descriptions"] = len(adequate)
    counts["verified_exact_pages"] = len(applicable & relevant)
    counts["verified_additional_pages"] = len(applicable - relevant)
    counts["unverified_technical"] = len(set(reference["technical"]) - applicable)
    counts["unverified_selection"] = len(set(reference["selection"]) - applicable)
    ready = set(judgment["ready_pages"])
    if ready and (not ready <= (applicable & adequate) or not judgment["reason"].strip()):
        raise ValueError("Extraction readiness requires explicit applicability and rationale")
    counts["ready"] = bool(ready)
    bundle = footprint(offered, material) | {"reviewed_minimum": footprint(ready, material)}
    return dict(counts), bundle


def score(projection, reference, review, out):
    data, reference, review = map(read_json, (projection, reference, review))
    if (
        data["binding"] != identity_hash({k: v for k, v in data.items() if k != "binding"})
        or reference["binding"] != identity_hash(reference["documents"])
        or review["projection_binding"] != data["binding"]
        or review["reference_binding"] != reference["binding"]
        or data["cases"].keys() != review["cases"].keys()
    ):
        raise ValueError("H.9E projection, reference or review binding mismatch")
    totals, cases = defaultdict(Counter), {}
    for key, case in data["cases"].items():
        arm, doc = key.split("-", 1)
        original = reference["documents"][doc]
        if original["pdf_sha256"] != case["row_source_sha256"]:
            raise ValueError("Revised reference does not bind the original PDF")
        individuals, groups = original["individuals"], original["groups"]
        findings = review["cases"][key]
        counts = Counter(expected_individuals=len(individuals), expected_groups=len(groups))
        seen, bundles = set(), {}
        for ordinal, finding in findings["individuals"].items():
            item = case["items"][ordinal]
            occurrence = finding["occurrence"]
            if (
                occurrence in seen
                or item["equipment_type"] != individuals[occurrence]["equipment_type"]
                or finding["item_sha256"] != identity_hash(item)
            ):
                raise ValueError("Duplicate, mismatched or unbound individual review")
            seen.add(occurrence)
            metric, bundle = summarize_pages(
                individuals[occurrence], item, finding, data["documents"][doc]
            )
            counts.update(metric)
            bundles[occurrence] = bundle | {"judgment": finding}
        for identity, finding in findings["groups"].items():
            group = groups[identity]
            if (
                not finding["reason"].strip()
                or not finding["row_bindings"]
                or any(
                    digest != identity_hash(case["items"][ordinal])
                    or case["items"][ordinal]["equipment_type"] != group["equipment_type"]
                    for ordinal, digest in finding["row_bindings"].items()
                )
            ):
                raise ValueError("Unbound quantity group review")
            counts["reported_groups"] += 1
            counts["group_matches"] += finding["quantity"] == group["quantity"]
        counts["matched_individuals"] = len(seen)
        counts["missing_individuals"] = len(individuals) - len(seen)
        counts["all_expected_pages"] = sum(
            len(set(row["identification"]) | set(row["technical"]) | set(row["selection"]))
            for row in individuals.values()
        )
        for role in ("technical", "selection"):
            absent = sum(
                len(row[role]) for identity, row in individuals.items() if identity not in seen
            )
            counts[f"missing_{role}_including_unrecognized"] = counts[f"missing_{role}"] + absent
        cases[key] = {
            "metrics": dict(counts),
            "bundles": bundles,
            "group_review": findings["groups"],
        }
        totals[arm].update(counts)
    publish(private_destination(out), {"totals": totals, "cases": cases})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    for command, function, fields in (
        ("project", historical_projection, ("source", "archive", "out")),
        ("score", score, ("projection", "reference", "review", "out")),
    ):
        sub = commands.add_parser(command)
        sub.set_defaults(function=function)
        for field in fields:
            sub.add_argument(field, type=Path)
    args = vars(cli.parse_args())
    function = args.pop("function")
    args.pop("command")
    function(**args)
