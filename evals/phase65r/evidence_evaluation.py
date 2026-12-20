"""Score evidence retention and targeted extraction as separate offline outcomes."""

import argparse
import json
import os
from collections import Counter
from pathlib import Path

import pymupdf

from powerforge_document_classification.decision import WRITABLE_DOCUMENT_TYPES
from powerforge_engineering_model.registry import (
    get_attribute_definition,
    get_equipment_definition,
    normalize_attribute_value,
)

from .contracts import Relationship, TypeHint, check_component
from .ledger import locked_run, publish, read_json, unique_keys
from .offline import verify_trial_plan
from .planning import reconcile
from .requests import sha
from .scoring import GOLD_USES, precision_recall, score

PROPOSAL_ROLES = set(GOLD_USES) | {"navigation", "irrelevant", "uncertain"}


def page_set(values, allowed, label):
    if (
        not isinstance(values, list)
        or any(type(value) is not int or value not in allowed for value in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError(f"{label} must contain distinct original PDF page numbers")
    return set(values)


def page_metrics(expected, proposed):
    return precision_recall(expected, proposed) | {
        "matched_pages": sorted(expected & proposed),
        "missed_pages": sorted(expected - proposed),
        "additional_pages": sorted(proposed - expected),
    }


def validate_reference(gold, allowed):
    if gold["page_count"] != len(allowed):
        raise ValueError("Supplementary reference page count disagrees with source")
    if page_set([row["page"] for row in gold["pages"]], allowed, "Page index") != allowed:
        raise ValueError("Supplementary reference must account for every source page")
    if [row["page"] for row in gold["pages"]] != sorted(allowed):
        raise ValueError("Supplementary pages must be in original PDF order")
    if {gold["document_type"], *gold["engineering_review_alternatives"]} - WRITABLE_DOCUMENT_TYPES:
        raise ValueError("Invalid document classification")

    selected = page_set(gold["engineer_selected_pages"], allowed, "Confirmed shortlist")
    groups = {}
    for group in gold["extraction_groups"]:
        key = group["id"]
        if key in groups or key not in gold["subject_labels"]:
            raise ValueError("Unknown or duplicate extraction group")
        get_equipment_definition(group["type"])
        groups[key] = page_set(group["pages"], allowed, "Group pages")
        if not groups[key]:
            raise ValueError("Extraction groups require source pages")
    if set().union(*groups.values()) != selected:
        raise ValueError("Extraction groups disagree with the confirmed shortlist")
    if {row["page"] for row in gold["pages"] if row["engineer_selected"]} != selected:
        raise ValueError("Page flags disagree with the confirmed shortlist")
    if {row["page"] for row in gold["pages"] if row["route"] == "extract"} != selected:
        raise ValueError("Page routes disagree with the confirmed shortlist")
    if page_set(gold["critical_pages"], allowed, "Critical pages") != {
        row["page"] for row in gold["pages"] if row["critical"]
    }:
        raise ValueError("Critical flags disagree with critical page list")
    for row in gold["pages"]:
        if (
            set(row["subjects"]) - gold["subject_labels"].keys()
            or set(row["roles"]) - PROPOSAL_ROLES
        ):
            raise ValueError("Unknown page subject or role")
        if row["relevance"] not in {"relevant", "irrelevant", "unresolved"}:
            raise ValueError("Unknown page relevance")
        if row["route"] not in {"extract", "context", "review", "navigate", "exclude"}:
            raise ValueError("Unknown reference route")
    counts = {
        "route": Counter(row["route"] for row in gold["pages"]),
        "relevance": Counter(row["relevance"] for row in gold["pages"]),
        "role": Counter(role for row in gold["pages"] for role in row["roles"]),
    }
    if counts != gold["counts"]:
        raise ValueError("Supplementary aggregate counts disagree with page annotations")
    for group, pages in groups.items():
        if any(group not in gold["pages"][page - 1]["subjects"] for page in pages):
            raise ValueError("Selected page subject disagrees with its group")
    links = set()
    for evidence in gold["relationship_evidence"]:
        link = Relationship.model_validate(evidence)
        check_component(link, tuple(sorted(allowed)))
        links.add((link.kind, link.source, link.target))
    keyed = [tuple(link) for link in gold["scorable_relationships"]]
    if len(set(keyed)) != len(keyed) or set(keyed) != links:
        raise ValueError("Scorable links disagree with relationship evidence")
    for kind, subtype, label, context in gold["scorable_equipment"]:
        TypeHint(type=kind, subtype=subtype, other_label=label, context=context)
    for item in gold["review_items"]:
        page_set(item["pages"], allowed, "Review item")

    attribute_issues = []
    types = {group["id"]: group["type"] for group in gold["extraction_groups"]}
    for item in gold["attribute_checks"]:
        page_set(item["pages"], allowed, "Attribute evidence")
        subject, key = item["subject"], item["key"]
        if subject not in types:
            raise ValueError("Attribute check has no typed equipment group")
        try:
            definition = get_attribute_definition(types[subject], key)
            if item["value"] is not None:
                normalize_attribute_value(types[subject], key, item["value"], item["unit"])
        except ValueError as exc:
            attribute_issues.append({"subject": subject, "key": key, "issue": type(exc).__name__})
        else:
            if definition.critical != item["registry_critical"]:
                attribute_issues.append({"subject": subject, "key": key, "issue": "critical_flag"})
            if definition.display_name != item["display_name"]:
                attribute_issues.append({"subject": subject, "key": key, "issue": "display_name"})
    return {
        "confirmed_pages": sorted(selected),
        "registry_checks": len(gold["attribute_checks"]),
        "registry_issues": attribute_issues,
        "typed_relationships": len(keyed),
    }


def attribute_selection(gold, selection):
    """Score exact selection without deriving candidates from recognition or support roles."""
    allowed = set(range(1, gold["page_count"] + 1))
    groups = {group["id"]: set(group["pages"]) for group in gold["extraction_groups"]}
    exact = page_set(selection["pages"], allowed, "Candidate shortlist")
    attributed = selection.get("equipment_pages")
    if attributed is not None:
        if set(attributed) - groups.keys():
            raise ValueError("Map equipment identities to reference groups before scoring")
        attributed = {
            group: page_set(pages, allowed, "Attributed shortlist")
            for group, pages in attributed.items()
        }
        if set().union(*attributed.values()) - exact:
            raise ValueError("Attributed pages must be shortlisted")
    scores = {}
    for group, pages in groups.items():
        scores[group] = {
            "exact_page_coverage": page_metrics(pages, exact)["recall"],
            "covered_pages": sorted(pages & exact),
            "attributed": page_metrics(pages, attributed.get(group, set()))
            if attributed is not None
            else None,
        }
    equivalent = selection.get("equivalent_support_reviews", [])
    for item in equivalent:
        if (
            item["group"] not in groups
            or item["reference_page"] not in groups[item["group"]]
            or item["candidate_page"] not in exact
            or item["candidate_page"] in groups[item["group"]]
            or item["decision"] not in {"equivalent", "not_equivalent", "unresolved"}
            or not isinstance(item["reason"], str)
            or not item["reason"].strip()
        ):
            raise ValueError("Invalid separate review of equivalent support")
    return {
        **page_metrics(set(gold["engineer_selected_pages"]), exact),
        "equipment_specific": scores,
        "equivalent_support_reviews": equivalent,
    }


def equipment_association(gold, association):
    """Score page associations after review maps occurrences to reference groups."""
    allowed = set(range(1, gold["page_count"] + 1))
    confirmed = {group["id"]: set(group["pages"]) for group in gold["extraction_groups"]}
    if set(association) - confirmed.keys():
        raise ValueError("Review and map occurrence identities before scoring association")
    proposed = {
        group: page_set(association.get(group, []), allowed, "Associated pages")
        for group in confirmed
    }
    contextual = {
        group: {row["page"] for row in gold["pages"] if group in row["subjects"]}
        for group in confirmed
    }
    return {
        group: {
            "proposed_reference_context": page_metrics(contextual[group], proposed[group]),
            "confirmed_attribute_page_recall": precision_recall(confirmed[group], proposed[group])[
                "recall"
            ],
        }
        for group in confirmed
    }


def compare_references(old, new):
    old_by_page = {row["page"]: row for row in old["pages"]}
    before = {page for page, row in old_by_page.items() if row["critical"]}
    after = set(new["critical_pages"])
    transitions = Counter()
    differences = []
    for row in new["pages"]:
        prev = old_by_page[row["page"]]
        pair = (prev["relevance"], row["relevance"])
        transitions[pair] += 1
        if pair[0] != pair[1] or set(prev["roles"]) != set(row["roles"]):
            differences.append(
                {
                    "page": row["page"],
                    "original_relevance": pair[0],
                    "supplementary_relevance": pair[1],
                    "original_roles": prev["roles"],
                    "supplementary_roles": row["roles"],
                    "supplementary_route": row["route"],
                }
            )
    return {
        "relevance_transitions": [
            {"original": a, "supplementary": b, "pages": count}
            for (a, b), count in sorted(transitions.items())
        ],
        "page_differences": differences,
        "critical_added": sorted(after - before),
        "critical_removed": sorted(before - after),
    }


def role_pages(gold, role):
    return {row["page"] for row in gold["pages"] if role in row["roles"]}


def stage_zero_plan(binding, rows):
    return binding | {
        "document_type": "UNKNOWN",
        "whole_document_result": None,
        "pages": reconcile(rows, [], [], allow_exclusions=False),
    }


def evaluate(plan, reference, gold):
    if "attribute_selection" in plan:
        raise ValueError("Score a trial plan through archived settlement verification")
    result = score(plan, reference)
    rows = plan["pages"]
    retained = {row["page"] for row in rows if row["retained"]}
    relevant = {row["page"] for row in gold["pages"] if row["relevance"] == "relevant"}
    coverage = {
        use: page_metrics(
            role_pages(gold, role), {row["page"] for row in rows if use in row["uses"]}
        )
        for role, use in GOLD_USES.items()
    }
    shortlist_proxies = {
        use: attribute_selection(
            gold, {"pages": [row["page"] for row in rows if use in row["uses"]]}
        )
        for use in ("recognition", "support")
    }
    declared_supply = {
        (hint["type"], hint["subtype"], hint["other_label"], hint["context"])
        for row in rows
        for hint in row["advisory_equipment"]
        if hint["context"] == "supply_candidate"
    }
    reference_supply = {
        tuple(hint) for hint in gold["scorable_equipment"] if hint[-1] == "supply_candidate"
    }
    return {
        "accounting": result["accounting"],
        "successful_analysis": result["analysis_coverage"],
        "evidence_retention": page_metrics(relevant, retained),
        "critical_evidence_retention": page_metrics(set(gold["critical_pages"]), retained),
        "unresolved_pages_lost": sorted(
            {row["page"] for row in gold["pages"] if row["relevance"] == "unresolved"} - retained
        ),
        "equipment_identification": coverage["recognition"],
        "supporting_evidence": coverage["support"],
        "topology": coverage["topology"],
        "other_study_information": coverage["study"],
        "verified_role_recall": result["verified_role_recall"],
        "supply_type_proposals": precision_recall(reference_supply, declared_supply),
        "attribute_selection": None,
        "routing_proxies_not_attribute_selection": shortlist_proxies,
        "proposed_typed_page_relationships": (
            result["relationships"] if result["final_consolidation_available"] else None
        ),
        "equipment_to_page_association": None,
    }


def evaluate_trial(source_pdf, trial_plan, reference, gold):
    verified = verify_trial_plan(source_pdf, trial_plan)
    selection = verified.pop("attribute_selection")
    result = evaluate(verified, reference, gold)
    if selection is not None:
        result["attribute_selection"] = attribute_selection(gold, {"pages": selection["pages"]})
    return result


def evaluate_files(
    source_pdf,
    supplementary,
    original_run,
    replay_run,
    destination,
    selection=None,
    associations=None,
    trial_plan=None,
):
    destination = destination.resolve()
    for source in (original_run, replay_run):
        if (resolved := source.resolve()) == destination or resolved in destination.parents:
            raise ValueError("Evaluation output must be separate from historical artifacts")
    if trial_plan is not None and (
        (archive := trial_plan.resolve().parent) == destination or archive in destination.parents
    ):
        raise ValueError("Evaluation output must be separate from the trial archive")
    attached = supplementary.read_bytes()
    reference = json.loads(attached, object_pairs_hook=unique_keys)
    original_reference = read_json(original_run / "reference.frozen.json")
    source_bytes = source_pdf.read_bytes()
    source = sha(source_bytes)
    with pymupdf.open(stream=source_bytes, filetype="pdf") as pdf:
        pages = set(range(1, len(pdf) + 1))
    (gold,) = [doc for doc in reference["documents"] if doc["source_sha256"] == source]
    (old,) = [doc for doc in original_reference["documents"] if doc["source_sha256"] == source]
    validation = validate_reference(gold, pages)

    original = read_json(original_run / "plan.json")
    replayed = read_json(replay_run / "stage-one-original-inputs.json")["plan"]
    recovered = read_json(replay_run / "stage-zero.json")["pages"]
    replay_summary = read_json(replay_run / "summary.json")
    if any(view["source_sha256"] != source for view in (original, replayed, replay_summary)):
        raise ValueError("Historical plan or replay source mismatch")
    if replay_summary["frozen_reference_sha256"] != sha(
        (original_run / "reference.frozen.json").read_bytes()
    ):
        raise ValueError("Replay did not use the original frozen reference")
    binding = {"source_sha256": source, "page_count": len(pages)}
    if [row["page"] for row in recovered] != sorted(pages):
        raise ValueError("Recovered Stage 0 page index is incomplete or unordered")

    views = {
        "original_pilot": original,
        "archived_stage_one_replay_on_original_inputs": replayed,
        "recovered_stage_zero_without_stage_one": stage_zero_plan(binding, recovered),
    }
    results = {name: evaluate(plan, reference, gold) for name, plan in views.items()}
    trial_result = (
        evaluate_trial(source_pdf, trial_plan, reference, gold) if trial_plan is not None else None
    )
    preselected = len(gold["engineer_selected_pages"])
    comparison = compare_references(old, gold)
    submitted_selection = read_json(selection) if selection is not None else None
    submitted_associations = read_json(associations) if associations is not None else None
    if any(
        data["source_sha256"] != source
        for data in (submitted_selection, submitted_associations)
        if data is not None
    ):
        raise ValueError("Submitted candidate source does not match the reference")
    with locked_run(destination):
        if any(item.name != ".lock" for item in destination.iterdir()):
            raise ValueError("Evaluation directory already has results")
        (destination / "supplementary-reference.json").write_bytes(attached)
        publish(
            destination / "evaluation.json",
            {
                **binding,
                "supplementary_sha256": sha(attached),
                "original_reference_sha256": replay_summary["frozen_reference_sha256"],
                "validation": validation,
                "comparison": comparison,
                "historical_views": results,
                **({"attribute_routing_trial": trial_result} if trial_result is not None else {}),
                "processing_reduction": {
                    "all_page_baseline": len(pages),
                    "confirmed_reference_selected_pages": preselected,
                    "hypothetical_fewer_detailed_pages": len(pages) - preselected,
                    "hypothetical_fraction_fewer_detailed_pages": 1 - preselected / len(pages),
                    "measured_downstream_reduction": None,
                },
                "submitted_attribute_selection": attribute_selection(gold, submitted_selection)
                if submitted_selection is not None
                else None,
                "submitted_equipment_association": equipment_association(
                    gold, submitted_associations["equipment_pages"]
                )
                if submitted_associations is not None
                else None,
            },
        )


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_pdf", type=Path)
    parser.add_argument("supplementary", type=Path)
    parser.add_argument("original_run", type=Path)
    parser.add_argument("replay_run", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--associations", type=Path)
    parser.add_argument("--trial-plan", type=Path)
    args = parser.parse_args()
    evaluate_files(
        args.source_pdf,
        args.supplementary,
        args.original_run,
        args.replay_run,
        args.destination,
        args.selection,
        args.associations,
        args.trial_plan,
    )
    print("Supplementary reference and offline scores written locally.")


if __name__ == "__main__":
    main()
