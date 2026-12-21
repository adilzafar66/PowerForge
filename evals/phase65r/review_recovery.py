"""Opt-in, reference-free recovery of archived H.1 proposals."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from powerforge_extraction.identities import identity_hash

from .attribute_coverage import Record
from .attribute_trial_admission import Citation
from .direct_review import private_destination, verify_preflight
from .direct_review_contract import (
    IN_SCOPE,
    PAGE_ROUTES,
    DirectReview,
    ReviewConcern,
    ReviewDependency,
    ReviewEvidence,
    ReviewSubject,
    verify_review,
)
from .ledger import locked_run, publish, read_json, unique_keys
from .multidocument import (
    DOCUMENTS,
    Request,
    admit_review,
    extraction_requests,
    review_input_gate,
)
from .multidocument_scoring import verified_attempt, verify_admission

CARDINALITY = re.compile(r"(?i)\b(?:qty\.?\s*[:=]?\s*|quantity\s*[:=]?\s*)([2-9]|\d{2,})\b")


def completed_payload(raw):
    """Reject ambiguous messages and duplicate keys before interpreting any child."""
    if not isinstance(raw, dict) or raw.get("status") != "completed":
        return None
    output = raw.get("output")
    if not isinstance(output, list) or any(not isinstance(item, dict) for item in output):
        return None
    messages = [item for item in output if item.get("type") == "message"]
    if not messages or any(
        (item.get("role"), item.get("status")) != ("assistant", "completed")
        or not isinstance(item.get("content"), list)
        for item in messages
    ):
        return None
    parts = [part for message in messages for part in message["content"]]
    if any(not isinstance(part, dict) or part.get("type") == "refusal" for part in parts):
        return None
    texts = [part.get("text") for part in parts if part.get("type") == "output_text"]
    if len(texts) != 1 or not isinstance(texts[0], str):
        return None
    try:
        return json.loads(texts[0], object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        return None


def clean_entries(value, model, on_reject, page_count):
    if not isinstance(value, list):
        on_reject("malformed_list", value)
        return []
    cleaned = []
    for raw in value:
        try:
            item = model.model_validate(raw)
            if isinstance(item, ReviewEvidence):
                pages = [item.page]
                Citation.model_validate({"page": item.page, "anchor": item.anchor})
            elif isinstance(item, ReviewConcern):
                pages = list(dict.fromkeys(item.pages))
                item = item.model_copy(update={"pages": pages})
            else:
                pages = [item.source, item.target]
            if any(not 1 <= page <= page_count for page in pages):
                raise ValueError("Page outside the source")
        except (ValidationError, ValueError):
            on_reject("invalid_entry", raw)
        else:
            cleaned.append(item)
    return cleaned


def clean_subject(raw, index, page_count, diagnostics, holds):
    def log(path, reason, value):
        diagnostics.append(
            {
                "subject_index": index,
                "subject_id": raw.get("subject_id"),
                "path": path,
                "reason": reason,
                "entry": value,
            }
        )

    body = raw.copy()
    authority_risk = False
    all_anchors = {}
    for route in PAGE_ROUTES:

        def reject(reason, value, route=route):
            nonlocal authority_risk
            authority_risk |= route in {"primary_pages", "selection_sources"}
            log(route, reason, value)

        items = clean_entries(raw.get(route), ReviewEvidence, reject, page_count)
        by_page = {}
        for item in items:
            entries = by_page.setdefault(item.page, [])
            if item not in entries:
                entries.append(item)
        all_anchors[route] = [item.model_dump() for entries in by_page.values() for item in entries]
        body[route] = [items[0].model_dump() for items in by_page.values()]
        if len(items) != len(body[route]):
            log(route, "same_page_anchors_consolidated", [item.model_dump() for item in items])
    raw_parent = body.get("parent_subject_id")
    if raw_parent is not None and body.get("scope") != "assembly_member":
        log("parent_subject_id", "parent_requires_assembly_scope", raw_parent)
        body["parent_subject_id"] = None
    if body.get("scope") not in IN_SCOPE and body["primary_pages"]:
        log("primary_pages", "scope_conflict", all_anchors["primary_pages"])
        body["primary_pages"] = []
    concern = clean_entries(
        raw.get("unresolved"),
        ReviewConcern,
        lambda reason, value: log("unresolved", reason, value),
        page_count,
    )
    body["unresolved"] = [item.model_dump() for item in concern]
    cited = {item["page"] for key in PAGE_ROUTES for item in body[key]}
    cited.update(page for item in concern for page in item.pages)
    links = clean_entries(
        raw.get("dependencies"),
        ReviewDependency,
        lambda reason, value: log("dependencies", reason, value),
        page_count,
    )
    if any(row["subject_index"] == index and row["path"] == "dependencies" for row in diagnostics):
        authority_risk = True
    dispatch_pages = {
        item["page"] for key in ("primary_pages", "selection_sources") for item in body[key]
    }
    accepted_links = {}
    for item in links:
        key = (item.kind, item.source, item.target)
        if item.source == item.target:
            log("dependencies", "same_page_no_cross_page_dependency", item.model_dump())
            authority_risk |= item.kind in {"selection_to_reference", "conflict"}
        elif not {item.source, item.target} <= cited:
            log("dependencies", "dependency_unbound_to_route", item.model_dump())
            authority_risk = True
        elif key in accepted_links:
            log("dependencies", "duplicate_dependency", item.model_dump())
        else:
            accepted_links[key] = item
            if item.kind == "conflict":
                if {item.source, item.target} <= dispatch_pages:
                    authority_risk = True
                else:
                    log("dependencies", "conflict_outside_extraction_bundle", item.model_dump())
            if (
                item.kind == "selection_to_reference"
                and item.target in dispatch_pages
                and item.source not in dispatch_pages
            ):
                authority_risk = True
                log("dependencies", "selection_source_missing_from_bundle", item.model_dump())
    body["dependencies"] = [item.model_dump() for item in accepted_links.values()]
    try:
        subject = ReviewSubject.model_validate(body)
    except ValidationError:
        log("subject", "invalid_subject_contract", raw)
        return None, all_anchors
    if not cited:
        log("subject", "missing_source_evidence", raw)
        return None, all_anchors
    if subject.scope in IN_SCOPE and subject.granularity == "occurrence":
        sid = subject.subject_id
        issues = []
        if authority_risk:
            issues.append("unverified_route_or_dependency")
        if not (subject.tag or subject.model or subject.distinguishing_identity):
            issues.append("missing_occurrence_identity")
        elif not subject.tag and not subject.model and subject.unresolved:
            issues.append("unresolved_distinguishing_identity")
        source_evidence = [
            item["anchor"]
            for route in ("primary_pages", "selection_sources")
            for item in all_anchors[route]
        ]
        if any(CARDINALITY.search(anchor) for anchor in source_evidence) and not subject.tag:
            issues.append("unresolved_quantity")
        if subject.equipment_type == "LV_BREAKER":
            issues.append("three_pole_applicability_unverified")
        if issues:
            holds[sid] = issues
    return subject, all_anchors


def clean_parents(subjects, diagnostics, holds):
    by_id = {subject.subject_id: subject for subject in subjects}
    for subject in subjects:
        parent_id = subject.parent_subject_id
        if parent_id is None:
            continue
        visited = {subject.subject_id}
        cursor = parent_id
        while cursor in by_id and cursor not in visited:
            visited.add(cursor)
            cursor = by_id[cursor].parent_subject_id
        if cursor is not None or by_id[parent_id].scope not in IN_SCOPE:
            diagnostics.append(
                {
                    "subject_id": subject.subject_id,
                    "path": "parent_subject_id",
                    "reason": "invalid_or_cyclic_parent",
                    "entry": parent_id,
                }
            )
            holds.setdefault(subject.subject_id, []).append("parent_applicability_unverified")
    invalid_parents = {
        item["subject_id"] for item in diagnostics if item["reason"] == "invalid_or_cyclic_parent"
    }
    return [
        subject.model_copy(update={"parent_subject_id": None})
        if subject.subject_id in invalid_parents
        else subject
        for subject in subjects
    ]


def recover_review(manifest, raw, latency_ms):
    strict = admit_review(manifest, raw, latency_ms)
    if (
        strict["status"] != "invalid"
        or not isinstance(raw, dict)
        or raw.get("model") != manifest["profile"]["model"]
    ):
        return strict
    payload = completed_payload(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get("subjects"), list):
        return strict
    count = manifest["page_count"]
    diagnostics = []
    concerns = clean_entries(
        payload.get("unresolved"),
        ReviewConcern,
        lambda reason, entry: diagnostics.append(
            {"path": "unresolved", "reason": reason, "entry": entry}
        ),
        count,
    )
    try:
        header = DirectReview.model_validate(
            payload | {"subjects": [], "unresolved": [item.model_dump() for item in concerns]}
        )
    except ValidationError:
        return strict
    ids = Counter(
        raw_subject["subject_id"]
        for raw_subject in payload["subjects"]
        if isinstance(raw_subject, dict) and isinstance(raw_subject.get("subject_id"), str)
    )
    subjects = []
    holds = {}
    anchors = {}
    for index, row in enumerate(payload["subjects"]):
        if not isinstance(row, dict) or (
            isinstance(row.get("subject_id"), str) and ids[row["subject_id"]] > 1
        ):
            diagnostics.append(
                {
                    "subject_index": index,
                    "path": "subject",
                    "reason": "malformed_or_nonunique_subject",
                    "entry": row,
                }
            )
            continue
        subject, source = clean_subject(row, index, count, diagnostics, holds)
        if subject is not None:
            subjects.append(subject)
            anchors[subject.subject_id] = source
    if not subjects:
        return strict | {"recovery_diagnostics": diagnostics}
    subjects = clean_parents(subjects, diagnostics, holds)
    identities = Counter(
        (item.equipment_type, item.parent_subject_id, item.tag.strip().casefold())
        for item in subjects
        if item.tag and item.scope in IN_SCOPE
    )
    parents = {item.subject_id: item for item in subjects}
    for item in subjects:
        parent = parents.get(item.parent_subject_id)
        if (
            item.tag
            and parent
            and parent.tag
            and item.tag.strip().casefold() == parent.tag.strip().casefold()
        ):
            holds.setdefault(item.subject_id, []).append("child_tag_matches_parent")
        if (
            item.tag
            and identities[item.equipment_type, item.parent_subject_id, item.tag.strip().casefold()]
            > 1
        ):
            holds.setdefault(item.subject_id, []).append("nonunique_tag_in_assembly")
    proposal = header.model_copy(update={"subjects": subjects})
    verify_review(proposal, count)
    return strict | {
        "status": "partial",
        "strict_status": strict["status"],
        "proposal": proposal.model_dump(),
        "recovery_diagnostics": diagnostics,
        "evidence_anchors": anchors,
        "extraction_holds": holds,
    }


class BreakerApplicability(Record):
    subject_id: str
    subject_sha256: str
    disposition: Literal["supplied", "alternative", "spare", "ambiguous", "conflicting"]
    pole_count: int | None
    evidence: list[Citation] = Field(min_length=1)
    rationale: str = Field(min_length=1)


def apply_breaker_review(admission, verified, manifest, response_sha256):
    """Grant authority only from independent, source-bound, positive scope evidence."""
    if verified is None:
        return admission
    if (
        admission["status"] != "partial"
        or verified["source_sha256"] != manifest["source_sha256"]
        or verified["response_sha256"] != response_sha256
    ):
        raise ValueError("Breaker applicability must bind the original PDF and response")
    subjects = {item["subject_id"]: item for item in admission["proposal"]["subjects"]}
    reviews = [BreakerApplicability.model_validate(item) for item in verified["judgments"]]
    if len({review.subject_id for review in reviews}) != len(reviews):
        raise ValueError("Duplicate breaker applicability review")
    holds = {key: list(value) for key, value in admission["extraction_holds"].items()}
    for review in reviews:
        subject = subjects.get(review.subject_id)
        if (
            subject is None
            or subject["equipment_type"] != "LV_BREAKER"
            or subject["scope"] not in IN_SCOPE
            or subject["granularity"] != "occurrence"
            or review.subject_sha256 != identity_hash(subject)
        ):
            raise ValueError("Breaker review is not bound to the admitted occurrence")
        pages = {
            item["page"]
            for role in ("primary_pages", "selection_sources")
            for item in subject[role]
        }
        primary = {item["page"] for item in subject["primary_pages"]}
        cited = {item.page for item in review.evidence}
        if not cited <= pages or not primary & cited or not review.rationale.strip():
            raise ValueError("Breaker review lacks applicable primary or selection evidence")
        if review.disposition == "supplied" and review.pole_count == 3:
            remaining = [
                issue
                for issue in holds.get(review.subject_id, [])
                if issue != "three_pole_applicability_unverified"
            ]
            if remaining:
                holds[review.subject_id] = remaining
            else:
                holds.pop(review.subject_id, None)
    return admission | {
        "extraction_holds": holds,
        "breaker_applicability_review": [review.model_dump(mode="json") for review in reviews],
    }


def replay_reviews(previews, archive, output, *, breaker_reviews=None):
    output = private_destination(output)
    with locked_run(output):
        if (output / "replay.json").exists():
            raise ValueError("Use a new replay directory")
        archived = read_json(archive / "results.json")
        if [item["document"] for item in archived] != list(DOCUMENTS):
            raise ValueError("Expected the complete eight-document archive")
        rows = []
        reviews = breaker_reviews or {}
        if not reviews.keys() <= set(DOCUMENTS):
            raise ValueError("Breaker applicability refers to an unknown document")
        for row in archived:
            name = row["document"]
            review_record = row["review"]
            parent = verify_preflight(previews / name)
            original = Request(
                (previews / name / "request.json").read_bytes(), review_input_gate(name)
            )
            history = archive / name / "review"
            raw = verified_attempt(history, original, review_record)
            strict = admit_review(parent, raw, review_record["latency_ms"])
            verify_admission(history, strict, review_record)
            recovered = recover_review(parent, raw, review_record["latency_ms"])
            recovered = apply_breaker_review(
                recovered, reviews.get(name), parent, review_record["response_sha256"]
            )
            routes = extraction_requests(original, parent, recovered)
            target = output / name
            target.mkdir(mode=0o700)
            publish(target / "admission.json", recovered)
            planned = []
            for index, (subject, pages, status, request) in enumerate(routes, 1):
                trial = {"subject": subject, "pages": pages, "status": status}
                if not request:
                    planned.append(trial)
                    continue
                if strict["status"] == "completed":
                    previous = row["extractions"][index - 1]
                    original_trial = archive / name / f"attribute-{index:03}" / "request.json"
                    if previous["body_sha256"] != request.digest or (
                        original_trial.read_bytes() != request.wire
                    ):
                        raise ValueError("Existing extraction request fingerprint changed")
                else:
                    (target / f"request-{index:03}.json").write_bytes(request.wire)
                planned.append(
                    trial
                    | {
                        "status": "historically_executed"
                        if strict["status"] == "completed"
                        else "preview_only",
                        "body_sha256": request.digest,
                        "bytes": len(request.wire),
                    }
                )
            if strict["status"] == "completed" and len(routes) != len(row["extractions"]):
                raise ValueError("Historical subject disposition count changed")
            rows.append(
                {
                    "document": name,
                    "strict_status": strict["status"],
                    "status": recovered["status"],
                    "response_sha256": review_record["response_sha256"],
                    "source_sha256": parent["source_sha256"],
                    "requests": planned,
                    "admission_sha256": identity_hash(recovered),
                }
            )
        publish(output / "replay.json", {"documents": rows, "binding": identity_hash(rows)})
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("previews", "archive", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--breaker-reviews", type=Path)
    args = parser.parse_args()
    replay_reviews(
        args.previews,
        args.archive,
        args.output,
        breaker_reviews=(read_json(args.breaker_reviews) if args.breaker_reviews else None),
    )
