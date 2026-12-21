"""Replay H.4/H.6 with independent H.7 scoring and optional shared source findings."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf

from .direct_review import private_destination
from .h6_batch import verify_bundle
from .h6_scoring import score_archive
from .h7_evaluation import ParentFinding, SourceIdentity, evaluate_assertions
from .h7d_evidence import (
    Prerequisite,
    ReviewedPath,
    proposed_ancestors,
    supported_shared_path,
    verify_chain,
)
from .ledger import locked_run, publish, read_json
from .multidocument_scoring import reopen_reference, replay_corpus
from .reference_eligibility import rescore_judgments
from .review_recovery import completed_payload
from .shared_applicability import (
    ApplicableComponent,
    AttributeEvidence,
    context_packet,
    shared_chain,
    unique_applicability,
)


def rejected_indices(occurrence, admission, raw):
    if occurrence is None or not admission.get("rejected"):
        return []
    proposal = completed_payload(raw)
    assertions = proposal["assertions"]
    by_key = defaultdict(list)
    for i, item in enumerate(occurrence.fields):
        by_key[item.key].append(i)
    return [
        by_key[item["attribute"]][0]
        for rejection in admission["rejected"]
        if isinstance(item := assertions[rejection["index"]], dict)
        and item.get("value") is not None
        and len(by_key.get(item.get("attribute"), [])) == 1
    ]


def reviewed_chains(packet, binding, assertions, page_text, *, corrected=False):
    if not packet["links"] or {item["subject_id"] for item in packet["links"]} != {
        binding["subject"]["subject_id"]
    }:
        raise ValueError("Shared findings must cover the bound subject")
    links = [ApplicableComponent.model_validate(item) for item in packet["links"]]
    facts = {int(k): AttributeEvidence.model_validate(v) for k, v in packet["facts"].items()}
    if len(facts) != len(packet["facts"]) or not facts.keys() <= assertions.keys():
        raise ValueError("Shared findings reference non-admitted assertions")
    chains = {}
    for index, fact in facts.items():
        selected = unique_applicability(links, fact.subject_id, packet["component_kind"])
        if selected is None:
            continue
        if corrected:
            prerequisites = [
                Prerequisite.model_validate(item)
                for item in packet.get("prerequisites", {}).get(str(index), [])
            ]
            chain = verify_chain(
                selected, fact, assertions[index], prerequisites, page_text=page_text, **binding
            )
        else:
            chain = shared_chain(selected, fact, assertions[index], page_text=page_text, **binding)
        if chain is not None:
            chains[index] = chain
    return chains


def observe_document(
    name, reference, trials, admissions, reviews, raw, targets, source, notes, *, paths=None
):
    expected = {row.id: row for row in reference.occurrences}
    by_id = {row.subject_id: row for row in reviews}
    subjects = {row["subject"]["subject_id"]: row["subject"] for row in trials}
    matches = {
        row.occurrence_id: (subjects[row.subject_id]["tag"], row.subject_id, None)
        for row in reviews
        if row.occurrence_id is not None
    }
    target_parent_proposals = {}
    for _, _, admission, review in targets:
        raw_rows = {
            row["local_ref"]: row for row in (admission.get("result") or {}).get("equipment", [])
        }
        for local_ref, judgment in review["rows"].items():
            if judgment["disposition"] == "match":
                row = raw_rows[local_ref]
                parent = review["rows"].get(row["parent_ref"], {}).get("occurrence_id")
                matches[judgment["occurrence_id"]] = (row["tag"], None, parent)
                target_parent_proposals[judgment["occurrence_id"]] = (
                    row["parent_ref"] or row["parent_tag"]
                )
    if set(notes["identity"]) != expected.keys():
        raise ValueError(f"Identity review must cover the complete reference for {name}")
    if not notes["parents"].keys() <= expected.keys():
        raise ValueError(f"Unrecognized relationship review for {name}")
    parent_endpoints = notes.get("parent_endpoints", {})
    if not parent_endpoints.keys() <= subjects.keys():
        raise ValueError("Identity judgments refer to a missing upstream assembly")
    resolved_ids = {
        row.subject_id: row.occurrence_id for row in reviews if row.occurrence_id is not None
    } | parent_endpoints
    counts = defaultdict(Counter)
    occurrence_rows = {}
    for key, item in expected.items():
        counter = counts[item.equipment_type]
        identity = SourceIdentity.model_validate(notes["identity"][key])
        if identity.evidence.page > reference.page_count:
            raise ValueError("Identity review is outside the source")
        record = occurrence_rows[key] = {
            "identity_basis": identity.basis,
            "identity_anchor": identity.evidence.model_dump(),
            "source_tag": identity.tag,
            "matched": key in matches,
            "kind": item.equipment_type,
            "executed": False,
            "fields": ["awaiting_extraction" if key in matches else "unrecognized"]
            * len(item.fields),
        }
        if paths is not None and key in notes["parents"]:
            finding = ParentFinding.model_validate(notes["parents"][key])
            if finding.physical_parent is not None:
                counter["source_review_physical_established"] += 1
            if finding.system is not None:
                counter["source_review_system_established"] += 1
        if key not in matches:
            continue
        tag, sid, targeted_parent = matches[key]
        counter["identified_occurrence" if item.individual else "identified_configuration"] += 1
        record["submitted_tag"] = tag
        record["tag_outcome"] = identity.evaluate(tag)
        counter[record["tag_outcome"]] += int(item.individual)
        if key in notes["parents"]:
            finding = ParentFinding.model_validate(notes["parents"][key])
            if finding.evidence.page > reference.page_count:
                raise ValueError("Relationship review is outside the source")
            parent_sid = subjects[sid]["parent_subject_id"] if sid else None
            bound_parent = by_id.get(parent_sid)
            parent = (
                targeted_parent
                if sid is None
                else (
                    parent_endpoints.get(parent_sid)
                    or (bound_parent.occurrence_id if bound_parent else None)
                    or parent_sid
                )
            )
            system = (
                parent
                if parent == finding.system
                else notes.get("system_by_parent", {}).get(parent)
            )
            physical, membership = finding.evaluate(parent, system)
            if physical is not None:
                counter[f"physical_{physical}"] += 1
            if membership is not None:
                counter[f"system_{membership}"] += 1
            record["relationship"] = finding.model_dump() | {
                "claimed_parent": parent,
                "physical_result": physical,
                "system_result": membership,
            }
            if paths is not None:
                explicit = parent_sid if sid else target_parent_proposals.get(key)
                ancestors = proposed_ancestors(subjects, sid) if sid else ()
                recovered_system = finding.system is not None and finding.system in {
                    resolved_ids.get(ancestor) for ancestor in ancestors
                }
                corrected_relationship = {
                    "explicit_parent_proposal": explicit,
                    "explicit_physical_correct": physical == "correct" and explicit is not None,
                    "explicit_system_proposal": None,
                    "proposal_ancestor_chain": list(ancestors),
                    "deterministic_system_correct": recovered_system,
                    "source_only_system": membership == "correct" and not recovered_system,
                }
                record["relationship"].update(corrected_relationship)
                for metric, outcome in corrected_relationship.items():
                    if outcome and metric != "proposal_ancestor_chain":
                        counter[metric] += 1
    contexts = {}
    evidence_recoveries = {}
    for trial in trials:
        subject = trial["subject"]
        sid = subject["subject_id"]
        if sid not in raw:
            continue
        reviewed = by_id[sid]
        item = expected.get(reviewed.occurrence_id)
        admission = admissions[sid]
        assertions = {row["index"]: row["assertion"] for row in admission.get("accepted", [])}
        pages = set(trial["pages"])
        chains = {}
        if sid in notes.get("shared", {}):
            packet = notes["shared"][sid]
            if notes.get("review_response_sha256") is None:
                raise ValueError("Shared findings require an archived review response")
            with pymupdf.open(source / f"{name}.pdf") as pdf:
                texts = {page: pdf[page - 1].get_text() for page in pages}
            chains = reviewed_chains(
                packet,
                dict(
                    source_sha256=reference.source_sha256,
                    review_response_sha256=notes["review_response_sha256"],
                    request_sha256=trial["body_sha256"],
                    response_sha256=trial["response_sha256"],
                    subject=subject,
                    pages=pages,
                ),
                assertions,
                texts,
                corrected=paths is not None,
            )
        verified_paths = set()
        if paths is not None:
            mapped = paths.get(sid, {})
            for judgment in reviewed.assertions:
                index = judgment.index
                if item is None or judgment.field_index is None or index not in chains:
                    continue
                if str(index) in mapped and supported_shared_path(
                    item.fields[judgment.field_index],
                    chains[index],
                    ReviewedPath.model_validate(mapped[str(index)]),
                ):
                    verified_paths.add(index)
        local_rejections = rejected_indices(item, admission, raw[sid])
        before, old_fields, _ = evaluate_assertions(
            item, assertions, reviewed.assertions, pages, local_rejections
        )
        after, fields, details = evaluate_assertions(
            item,
            assertions,
            reviewed.assertions,
            pages,
            local_rejections,
            {idx: set(chain["source_pages"]) for idx, chain in chains.items()}
            if paths is None
            else {},
            reviewed_path_support=verified_paths,
        )
        counter = counts[subject["equipment_type"]]
        counter.update(after)
        counter["engineering_valid_before_shared"] += before["engineering_valid_unique"]
        counter["engineering_submissions_before_shared"] += before["engineering_unique_submissions"]
        counter["locally_rejected_assertions"] += len(admission.get("rejected", []))
        if item is not None:
            occurrence_rows[item.id].update(
                executed=True, fields=fields, fields_before_shared=old_fields, assertions=details
            )
        if chains:
            evidence_recoveries[sid] = chains
        if (
            subject["scope"] in {"supplied", "assembly_member"}
            and subject["granularity"] == "occurrence"
        ):
            contexts[sid] = context_packet(
                subject, pages, subjects.get(subject["parent_subject_id"])
            )
    for row in occurrence_rows.values():
        counts[row["kind"]].update(f"field_{status}" for status in row["fields"])
        counts[row["kind"]].update(
            f"before_shared_field_{status}"
            for status in row.get("fields_before_shared", row["fields"])
        )
    return dict(counts), occurrence_rows, contexts, evidence_recoveries


def audit_context(requests, documents):
    counts = Counter()
    for request in requests:
        if request.arm != "extraction":
            continue
        body = json.loads(request.wire)
        label, identity = body["input"][0]["content"][0]["text"].split("\n", 1)
        identity = json.loads(identity)
        expected_keys = {"subject_id", "equipment_type", "tag", "model", "distinguishing_identity"}
        if label != "Recognized occurrence" or identity != {
            key: request.subject[key] for key in expected_keys
        }:
            raise ValueError("Historical extraction context differs from the pinned projection")
        _, _, contexts, _ = documents[request.entry["document"]]
        packet = contexts.get(identity["subject_id"])
        counts["historical_requests"] += 1
        if packet is None:
            continue
        counts["context_packets"] += 1
        counts["omitted_descriptions"] += 1
        counts["omitted_parent_records"] += int(packet["parent_proposal"] is not None)
        counts["omitted_unresolved_parent_refs"] += int(packet["unresolved_parent_ref"] is not None)
        for role, locators in packet["page_roles"].items():
            counts[f"omitted_{role}_anchors_and_reasons"] += len(locators)
            counts[f"unavailable_{role}_pages"] += sum(not loc["supplied"] for loc in locators)
        counts["omitted_dependencies"] += len(packet["dependencies"])
        counts["dependencies_with_missing_pages"] += sum(
            not edge["both_supplied"] for edge in packet["dependencies"]
        )
    return counts


def run(source, private, findings, output, *, reviewed_paths=None, historical_page_credit=False):
    h4, h6 = private / "r13h4", private / "r13h6"
    live = h6 / "live"
    auth = read_json(live / "authorization.json")
    notes = read_json(findings)
    if notes["reference_binding"] != auth["reference_binding"]:
        raise ValueError("H.7 review must use the original H.6 reference binding")
    if historical_page_credit and reviewed_paths is not None:
        raise ValueError("Historical reproduction and reviewed path scoring are separate")
    paths = (
        read_json(reviewed_paths)
        if reviewed_paths is not None
        else {"reference_binding": auth["reference_binding"], "documents": {}}
    )
    if historical_page_credit:
        paths = None
    if paths is not None and paths["reference_binding"] != auth["reference_binding"]:
        raise ValueError("Reviewed paths require the corrected frozen reference binding")
    requests, omitted, additional = verify_bundle(
        source,
        h4 / "previews",
        private / "r13h5c-final",
        private / "r13h5b-reviewed",
        h6 / "recovery",
        auth["authorized_original_binding"],
    )
    if (
        auth["requests"]
        != [{"key": item.key, "body_sha256": item.entry["body_sha256"]} for item in requests]
        or auth["omitted"] != omitted
        or auth["additional_undispatched"] != additional
    ):
        raise ValueError("H.6 archive differs from the approved request set")
    documents = {}
    strict = {
        row["document"]
        for row in read_json(h6 / "recovery" / "replay.json")["documents"]
        if row["strict_status"] == "completed"
    }

    def historical_observer(name, reference, trials, admitted, reviews, raw):
        if name in strict:
            documents[name] = observe_document(
                name,
                reference,
                trials,
                admitted,
                reviews,
                raw,
                [],
                source,
                notes["documents"][name],
                paths=None if paths is None else paths["documents"].get(name, {}),
            )

    def recovered_observer(name, reference, trials, admitted, reviews, raw, targets, response_sha):
        review = notes["documents"][name]
        if review.get("review_response_sha256") != response_sha:
            raise ValueError("H.7 review notes bind a different upstream review")
        documents[name] = observe_document(
            name,
            reference,
            trials,
            admitted,
            reviews,
            raw,
            targets,
            source,
            review,
            paths=None if paths is None else paths["documents"].get(name, {}),
        )

    def project(name, _reference, reviewed):
        corrected = reopen_reference(h6 / "corrected" / f"{name}.json", source / f"{name}.pdf")
        return corrected, rescore_judgments(corrected, reviewed)

    prior = replay_corpus(
        source,
        h4 / "previews",
        h4 / "live",
        h4 / "frozen",
        h4 / "judgments",
        detailed=True,
        scoring_projection=project,
        observe=historical_observer,
    )
    if prior != read_json(h6 / "corrected" / "original-admission-scores.json"):
        raise ValueError("Historical corrected admission scores do not reproduce")
    historical = score_archive(
        source,
        h6 / "corrected",
        h6 / "recovery",
        h6 / "recovery-judgments.json",
        requests,
        live,
        read_json(h6 / "live-judgments.json"),
        observe=recovered_observer,
    )
    if historical != read_json(h6 / "final-scores-v2" / "scores.json"):
        raise ValueError("Historical H.6 archive scores do not reproduce")
    if documents.keys() != historical["with_targeted"]["documents"].keys():
        raise ValueError("Incomplete corpus replay")
    total = Counter()
    by_type = defaultdict(Counter)
    by_doc = {}
    for name, (counts, _, _, _) in documents.items():
        totals = Counter()
        for kind, row in counts.items():
            by_type[kind].update(row)
            totals.update(row)
        by_doc[name] = totals
        total.update(totals)
    if sum(v for k, v in total.items() if k.startswith("field_")) != 453:
        raise ValueError("Expected H.6 freeze to account for exactly 453 fields")
    target = private_destination(output)
    with locked_run(target):
        if (target / "scores.json").exists():
            raise ValueError("Use a new replay directory")
        publish(
            target / "scores.json",
            {
                "overall": total,
                "documents": by_doc,
                "types": by_type,
                "context_audit": audit_context(requests, documents),
            },
        )
        for name, (_, rows, contexts, chains) in documents.items():
            publish(
                target / f"{name}.json",
                {"occurrences": rows, "context": contexts, "chains": chains},
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("source", "private", "findings", "output"):
        parser.add_argument(argument, type=Path)
    parser.add_argument("--reviewed-paths", type=Path)
    parser.add_argument("--historical-page-credit", action="store_true")
    args = parser.parse_args()
    run(
        args.source,
        args.private,
        args.findings,
        args.output,
        reviewed_paths=args.reviewed_paths,
        historical_page_credit=args.historical_page_credit,
    )
