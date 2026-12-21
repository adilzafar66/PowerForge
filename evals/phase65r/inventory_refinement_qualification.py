"""Replay H.9E receipts and score independently adjudicated, role-free equipment inventories."""

import argparse
from collections import Counter
from pathlib import Path

from powerforge_extraction.identities import identity_hash

from .direct_review import private_destination
from .h9_scoring import tag_outcome
from .inventory_refinement_live import replay, verify
from .inventory_refinement_score import page_material, summarize_pages
from .inventory_trial import DOCUMENTS
from .ledger import publish, read_json
from .requests import sha

REFERENCE = "a56089bdd7fd6701ef2d41a52bafb08d3a745b9a04f567ca534f26168dfa1062"
DISPOSITIONS = {
    "match",
    "wrong_type",
    "duplicate",
    "incorrect",
    "unresolved",
    "context",
    "group",
    "configuration",
}


def projection(source, archive, out):
    """Preserve the raw and automatically admitted inventories before source review."""
    root = archive / "r13h9e"
    requests = verify(source, root / "previews", root / "reproduced.lx45aZ" / "previews")
    receipts, admissions = replay(requests, root / "live")
    raw_cases = {}
    for item, receipt in zip(requests, receipts, strict=True):
        admission = admissions.get(item.key) or {
            "status": "held",
            "submitted": [],
            "admitted": [],
            "unresolved": [],
            "diagnostics": [],
        }
        raw_cases[item.key] = {
            "receipt": receipt,
            "material": page_material(item.wire),
            **admission,
        }
    publish(private_destination(out), {"binding": identity_hash(raw_cases), "documents": raw_cases})


def evaluate_document(case, ref, tags, review):
    submitted = {str(i): row for i, row in enumerate(case["submitted"] or [], 1)}
    admitted = {str(row["ordinal"]): row for row in case["admitted"]}
    if set(review) != set(submitted):
        raise ValueError("Source review must cover every model row")
    individuals, groups = ref["individuals"], ref["groups"]
    seen, proposed_groups, cases = set(), set(), {}
    counts = Counter(
        expected_individuals=len(individuals),
        expected_groups=len(groups),
        expected_configurations=len(ref["configurations"]),
        expected_printed_tags=sum(
            tags.get(identity, {}).get("source_tag") is not None for identity in individuals
        ),
        raw_rows=len(submitted),
        admitted_rows=len(admitted),
    )
    for number, raw in submitted.items():
        judgment = review[number]
        disposition, identity = judgment["disposition"], judgment["identity"]
        current = admitted.get(number)
        if (
            judgment["submitted_sha256"] != identity_hash(raw)
            or judgment["admitted_sha256"] != (identity_hash(current) if current else None)
            or disposition not in DISPOSITIONS
            or not judgment["reason"].strip()
        ):
            raise ValueError("Unbound equipment review")
        fields = raw if isinstance(raw, dict) else {}
        claims_individual = (
            fields.get("kind") == "individual"
            and fields.get("scope") == "supplied"
            and (fields.get("equipment_type") != "OTHER" or disposition == "wrong_type")
        )
        counts["raw_individual_claims"] += claims_individual
        sources = fields.get("sources")
        if isinstance(sources, list):
            counts["raw_page_pairs"] += len(
                {x["page"] for x in sources if isinstance(x, dict) and type(x.get("page")) is int}
            )
        if current is None:
            counts["rejected_rows"] += 1
            continue
        counts["admitted_individual_claims"] += claims_individual
        counts["admitted_page_pairs"] += len({x["page"] for x in current["sources"]})
        counts[disposition] += 1
        if disposition in {"match", "wrong_type", "duplicate"} and identity not in individuals:
            raise ValueError("Missing reference identity for physical claim")
        if disposition == "configuration":
            if identity not in ref["configurations"]:
                raise ValueError("Expected a reference configuration")
        if disposition == "group":
            if identity in groups:
                if (
                    identity in proposed_groups
                    or current["equipment_type"] != groups[identity]["equipment_type"]
                    or current["kind"] != "group"
                ):
                    raise ValueError("Repeated or incompatible reference group")
                proposed_groups.add(identity)
                counts["group_matches"] += 1
                counts["group_quantities_correct"] += (
                    current["quantity"] == groups[identity]["quantity"]
                )
            else:
                counts["unmatched_groups"] += 1
        if disposition != "match":
            if judgment.get("ready_pages"):
                raise ValueError("Only a matched individual can receive readiness credit")
            continue
        if (
            identity in seen
            or current["equipment_type"] != individuals[identity]["equipment_type"]
            or not claims_individual
        ):
            raise ValueError("Individual match lacks one-to-one type and scope")
        seen.add(identity)
        for field in ("position", "parent"):
            outcome = judgment[field]
            if outcome not in {"correct", "wrong", "missing", "not_applicable", "uncertain"}:
                raise ValueError("Invalid engineering identity outcome")
            if outcome != "not_applicable":
                counts[f"{field}_expected"] += outcome != "uncertain"
                counts[f"{field}_{outcome}"] += 1
        if "source_tag" in tags.get(identity, {}):
            counts["tag_comparable"] += 1
            counts[tag_outcome(tags[identity]["source_tag"], {current["tag"]})] += 1
        metrics, bundle = summarize_pages(
            individuals[identity], current, judgment, case["material"]
        )
        counts.update(metrics)
        cases[identity] = {"ordinal": number, "bundle": bundle, "judgment": judgment}
    counts["matched_individuals"] = len(seen)
    counts["missing_individuals"] = len(individuals) - len(seen)
    counts["missing_groups"] = len(groups) - len(proposed_groups)
    counts["all_expected_pages"] = sum(
        len(set(row["identification"]) | set(row["technical"]) | set(row["selection"]))
        for row in individuals.values()
    )
    for role in ("technical", "selection"):
        counts[f"missing_{role}_including_unrecognized"] = counts[f"missing_{role}"] + sum(
            len(row[role]) for identity, row in individuals.items() if identity not in seen
        )
    return {
        "metrics": dict(counts),
        "matched": cases,
        "equipment_review": review,
        "missing": sorted(individuals.keys() - seen),
    }


def score(archive, projection_path, review_path, out):
    root = archive / "r13h9e"
    data, reference, review = map(
        read_json, (projection_path, root / "reference.json", review_path)
    )
    if (
        data["binding"] != identity_hash(data["documents"])
        or reference["binding"] != REFERENCE
        or identity_hash(reference["documents"]) != REFERENCE
        or review["projection_binding"] != data["binding"]
        or review["reference_binding"] != REFERENCE
        or not (
            data["documents"].keys() == review["documents"].keys() == reference["documents"].keys()
        )
    ):
        raise ValueError("H.9E reference or review binding differs")
    by_doc, totals, cohort = {}, Counter(), Counter()
    for name, case in data["documents"].items():
        ref = reference["documents"][name]
        if case["receipt"]["entry"]["source_sha256"] != ref["pdf_sha256"]:
            raise ValueError("Reference is for a different PDF")
        tag_path = archive / "r13h7d" / "corrected" / f"{name}.json"
        if sha(tag_path.read_bytes()) != review["tag_reference_sha256"][name]:
            raise ValueError("Historical printed-tag reference differs")
        tag_source = read_json(tag_path)
        result = evaluate_document(case, ref, tag_source["occurrences"], review["documents"][name])
        by_doc[name] = result
        totals.update(result["metrics"])
        if name in DOCUMENTS:
            cohort.update(result["metrics"])
    publish(
        private_destination(out),
        {
            "totals": totals,
            "three_document_cohort": cohort,
            "documents": by_doc,
            "projection_binding": data["binding"],
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="subcommand", required=True)
    for cmd, func, fields in (
        ("project", projection, ("source", "archive", "out")),
        ("score", score, ("archive", "projection_path", "review_path", "out")),
    ):
        sub = subs.add_parser(cmd)
        sub.set_defaults(function=func)
        for field in fields:
            sub.add_argument(field, type=Path)
    args = vars(parser.parse_args())
    args.pop("subcommand")
    args.pop("function")(**args)
