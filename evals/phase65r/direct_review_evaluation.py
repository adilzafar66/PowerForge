"""Reference-isolated scoring for admitted direct engineering review proposals."""

import argparse
import json
import os
from collections import Counter
from pathlib import Path

from powerforge_extraction.identities import identity_hash

from .direct_review import admit_response, private_destination, verify_preflight
from .direct_review_contract import IN_SCOPE, PAGE_ROUTES
from .evidence_evaluation import attribute_selection, page_metrics, validate_reference
from .ledger import locked_run, publish, read_json, unique_keys
from .requests import sha
from .scoring import precision_recall


def review_matches(subjects, groups, review):
    """Require a separate human mapping for occurrence and association scores."""
    if review is None:
        return None
    entries = review["subject_matches"]
    if set(entries) != set(subjects):
        raise ValueError("Review every proposed in-scope subject")
    matches = [group for group in entries.values() if group is not None]
    if any(group not in groups for group in matches) or len(set(matches)) != len(matches):
        raise ValueError("Map occurrences one-to-one to frozen equipment groups")
    return entries


def redundancy_review(review, pairs):
    if review is None or "redundant_primary_assignments" not in review:
        return None
    entries = review["redundant_primary_assignments"]
    marked = {(item["subject_id"], item["page"]) for item in entries}
    if (
        len(marked) != len(entries)
        or marked - pairs
        or any(not item["reason"].strip() for item in entries)
    ):
        raise ValueError("Redundancy review must cite distinct proposed primary assignments")
    return entries


def score_review(proposal, gold, engineering_review=None):
    subjects = {s["subject_id"]: s for s in proposal["subjects"] if s["scope"] in IN_SCOPE}
    groups = {group["id"]: set(group["pages"]) for group in gold["extraction_groups"]}
    mapping = review_matches(subjects, groups, engineering_review)
    group_types = {group["id"]: group["type"] for group in gold["extraction_groups"]}
    pairs = {
        (subject_id, evidence["page"])
        for subject_id, subject in subjects.items()
        for evidence in subject["primary_pages"]
    }
    primary = {page for _, page in pairs}
    support = {
        item["page"] for subject in subjects.values() for item in subject["supporting_pages"]
    }
    selection_sources = {
        item["page"] for subject in subjects.values() for item in subject["selection_sources"]
    }
    declared_evidence = {
        item["page"]
        for subject in proposal["subjects"]
        for route in PAGE_ROUTES
        for item in subject[route]
    }
    critical = set(gold["critical_pages"])
    references_support = {
        item["page"] for item in gold["pages"] if "supporting_engineering" in item["roles"]
    }
    equivalent = (engineering_review or {}).get("equivalent_support_reviews", [])
    candidate_selection = {"pages": sorted(primary), "equivalent_support_reviews": equivalent}
    association = None
    subject_coverage = None
    if mapping is not None:
        type_mismatches = sorted(
            subject
            for subject, group in mapping.items()
            if group is not None and subjects[subject]["equipment_type"] != group_types[group]
        )
        matched = {
            group: subject
            for subject, group in mapping.items()
            if group is not None and subject not in type_mismatches
        }
        subject_coverage = precision_recall(set(groups), set(matched)) | {
            "missed_groups": sorted(groups.keys() - matched.keys()),
            "incorrect_subject_ids": sorted(subjects.keys() - set(matched.values())),
            "type_mismatch_subject_ids": type_mismatches,
        }
        subject_coverage["proposed"] = len(subjects)
        subject_coverage["precision"] = len(matched) / len(subjects) if subjects else None
        equipment_pages = {
            group: sorted(page for subject_id, page in pairs if subject_id == subject)
            for group, subject in matched.items()
        }
        candidate_selection["equipment_pages"] = equipment_pages
        correct = {
            (subject, page)
            for subject, page in pairs
            if mapping[subject] in matched and page in groups[mapping[subject]]
        }
        incorrect = sorted(pairs - correct)
        association = {
            "expected": sum(map(len, groups.values())),
            "proposed": len(pairs),
            "matched": len(correct),
            "recall": len(correct) / sum(map(len, groups.values())) if groups else None,
            "precision": len(correct) / len(pairs) if pairs else None,
            "incorrect_subject_page_assignments": [
                {"subject_id": subject, "group": mapping[subject], "page": page}
                for subject, page in incorrect
            ],
        }
        if any(
            item["candidate_page"] not in equipment_pages.get(item["group"], [])
            for item in equivalent
        ):
            raise ValueError("Equivalent-page reviews must identify an associated subject")
    elif equivalent:
        raise ValueError("Equivalent evidence needs a reviewed subject mapping")

    return {
        "document_type": proposal["document_type"],
        "subject_workload": {
            "in_scope_proposals": len(subjects),
            "groups": sum(subject["granularity"] == "group" for subject in subjects.values()),
            "other_subjects": len(proposal["subjects"]) - len(subjects),
        },
        "equipment_subjects": subject_coverage,
        "attribute_selection": attribute_selection(gold, candidate_selection),
        "equipment_to_page_association": association,
        "supporting_evidence": page_metrics(references_support, support),
        "critical_evidence_omissions": sorted(critical - declared_evidence),
        "critical_primary_page_omissions": sorted(
            (critical & set(gold["engineer_selected_pages"])) - primary
        ),
        "downstream_workload": {
            "distinct_primary_pages": len(primary),
            "primary_subject_page_assignments": len(pairs),
            "shared_primary_pages": sorted(
                page for page, count in Counter(page for _, page in pairs).items() if count > 1
            ),
            "distinct_supporting_pages": len(support),
            "distinct_selection_source_pages": len(selection_sources),
            "reviewed_redundant_primary_assignments": redundancy_review(engineering_review, pairs),
        },
    }


def verify_sources(preflight, reference_path, recorded_evaluation, routing_baseline):
    manifest = verify_preflight(preflight)
    raw_reference = reference_path.read_bytes()
    reference = json.loads(raw_reference, object_pairs_hook=unique_keys)
    recorded = read_json(recorded_evaluation)
    routing = read_json(routing_baseline)
    digest = sha(raw_reference)
    source = manifest["source_sha256"]
    if (
        source != recorded["source_sha256"]
        or source != routing["source_sha256"]
        or digest != recorded["supplementary_sha256"]
        or digest != routing["reference_sha256"]
    ):
        raise ValueError("Comparison archives do not match the frozen reference or source")
    (gold,) = [item for item in reference["documents"] if item["source_sha256"] == source]
    validate_reference(gold, set(range(1, manifest["page_count"] + 1)))
    return manifest, gold, recorded, routing, digest


def evaluate(
    preflight,
    reference_path,
    recorded_evaluation,
    routing_baseline,
    directory,
    admission_folder=None,
    review_path=None,
):
    manifest, gold, recorded, routing, digest = verify_sources(
        preflight,
        reference_path,
        recorded_evaluation,
        routing_baseline,
    )
    comparison = {
        "reference_sha256": digest,
        "source_sha256": manifest["source_sha256"],
        "reference": {
            "expected_equipment_subjects": len(gold["extraction_groups"]),
            "expected_primary_pages": len(gold["engineer_selected_pages"]),
        },
        "r13e_final": recorded["attribute_routing_trial"]["attribute_selection"],
        "r13g_preliminary_evidence": {
            "applicable_cue_pool": routing["recorded_results"]["attribute_trace_metrics"][
                "stage_zero_applicable_union"
            ],
            "identification_or_applicable_hint": routing["recorded_results"][
                "identification_or_applicable_hint"
            ],
        },
        "direct_review_preflight": {
            key: manifest[key]
            for key in (
                "request_identity",
                "exact_body_bytes",
                "estimated_input_tokens",
                "estimated_cost_at_output_cap_usd",
                "reservation_at_caps_usd",
                "fits_estimated_context",
            )
        },
        "direct_review_outcome": None,
        "direct_review_scores": None,
    }
    if admission_folder is not None:
        receipt = read_json(admission_folder / "receipt.json")
        admission = admit_response(manifest, receipt)
        if admission != read_json(admission_folder / "admission.json"):
            raise ValueError("Stored admission differs from the recorded response")
        comparison["direct_review_outcome"] = {
            key: value for key, value in admission.items() if key != "proposal"
        }
        if admission["proposal"] is not None:
            engineering_review = read_json(review_path) if review_path is not None else None
            if engineering_review is not None and (
                engineering_review["request_identity"] != manifest["request_identity"]
                or engineering_review["reference_sha256"] != digest
                or engineering_review["proposal_sha256"] != identity_hash(admission["proposal"])
            ):
                raise ValueError(
                    "Engineering review binding does not match the proposal and benchmark"
                )
            comparison["direct_review_scores"] = score_review(
                admission["proposal"], gold, engineering_review
            )
    if review_path is not None and comparison["direct_review_scores"] is None:
        raise ValueError("Engineering scoring requires a completed and admitted response")
    with locked_run(directory):
        if any(item.name != ".lock" for item in directory.iterdir()):
            raise ValueError("Evaluation directory already contains artifacts")
        publish(directory / "comparison.json", comparison)
    return comparison


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preflight", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("r13e_evaluation", type=Path)
    parser.add_argument("r13g_baseline", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--admission", type=Path)
    parser.add_argument("--engineering-review", type=Path)
    args = parser.parse_args()
    evaluate(
        args.preflight,
        args.reference,
        args.r13e_evaluation,
        args.r13g_baseline,
        private_destination(args.directory),
        args.admission,
        args.engineering_review,
    )
    print("Offline comparison written locally.")


if __name__ == "__main__":
    main()
