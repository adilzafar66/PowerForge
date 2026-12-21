"""Reference validation and failure-inclusive scoring, isolated from request construction."""

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from statistics import fmean
from typing import Literal

import pymupdf
from pydantic import Field

from powerforge_engineering_model.registry import (
    get_equipment_definition,
    normalize_attribute_value,
)
from powerforge_extraction.identities import identity_hash

from .attribute_coverage import Claim, Locator, Record, registry_fingerprint
from .direct_review_contract import IN_SCOPE
from .ledger import read_json
from .requests import sha


class ExpectedField(Claim):
    origin: Literal["EXTRACTED", "INFERRED", "CALCULATED"]
    canonical_tolerance: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class ExpectedOccurrence(Record):
    id: str = Field(min_length=1)
    individual: bool = True
    equipment_type: str
    tag: str | None
    model: str | None
    parent_id: str | None
    identification: list[Locator] = Field(min_length=1)
    primary: list[Locator]
    selection: list[Locator]
    fields: list[ExpectedField]
    unresolved: dict[str, str]


class DocumentReference(Record):
    source_sha256: str
    page_count: int = Field(ge=1)
    registry_sha256: str
    occurrences: list[ExpectedOccurrence] = Field(min_length=1)
    exclusions_and_conflicts: list[str]


class AssertionReview(Record):
    index: int = Field(ge=0)
    assertion_sha256: str
    field_index: int | None = Field(ge=0)
    evidence: Literal["valid", "misleading", "cross_equipment", "insufficient"]
    conditions_correct: bool
    additional_valid: bool = False
    rationale: str = Field(min_length=1)


class OccurrenceReview(Record):
    subject_id: str
    occurrence_id: str | None
    association_rationale: str = Field(min_length=1)
    failure_causes: list[str] = Field(default_factory=list)
    response_sha256: str | None
    request_sha256: str | None
    assertions: list[AssertionReview]


def normalize(kind, key, value, unit):
    return normalize_attribute_value(kind, key, value, unit)


def validate_reference(reference, source):
    with pymupdf.open(source) as pdf:
        pages = pdf.page_count
    if (reference.source_sha256, reference.page_count) != (sha(source.read_bytes()), pages):
        raise ValueError("Reference must bind the original PDF")
    occurrences = {item.id: item for item in reference.occurrences}
    if len(occurrences) != len(reference.occurrences) or reference.registry_sha256 != (
        registry_fingerprint(item.equipment_type for item in occurrences.values())
    ):
        raise ValueError("Duplicate occurrence or changed registry")
    for item in occurrences.values():
        ancestry = {item.id}
        parent = item.parent_id
        while parent:
            if parent in ancestry or parent not in occurrences:
                raise ValueError("Invalid reference assembly chain")
            ancestry.add(parent)
            parent = occurrences[parent].parent_id
        registry = {field.key for field in get_equipment_definition(item.equipment_type).attributes}
        keys = {field.key for field in item.fields}
        if keys & item.unresolved.keys() or keys | item.unresolved.keys() != registry:
            raise ValueError("Every registry field requires a supported or unresolved judgment")
        if any(not reason.strip() for reason in item.unresolved.values()):
            raise ValueError("Unresolved fields must explain the source gap")
        facts = {locator.page for locator in item.primary}
        context = facts | {locator.page for locator in item.selection}
        seen = set()
        for field in item.fields:
            key = (field.key, " ".join(field.condition.split()).casefold())
            if key in seen:
                raise ValueError("Duplicate field and condition")
            seen.add(key)
            normalize(item.equipment_type, field.key, field.value, field.unit)
            for path in field.paths:
                if (
                    not {locator.page for locator in path.facts} <= facts
                    or not path.pages <= context
                ):
                    raise ValueError(
                        "Reference evidence paths must bind declared association pages"
                    )
        locators = (
            item.identification
            + item.primary
            + item.selection
            + [
                locator
                for field in item.fields
                for locator in field.incomplete_evidence
                + [anchor for path in field.paths for anchor in path.facts + path.prerequisites]
            ]
        )
        if any(locator.page > pages or not locator.anchor.strip() for locator in locators):
            raise ValueError("Invalid reference locator")


def freeze_reference(draft, destination, source):
    reference = DocumentReference.model_validate(read_json(draft))
    validate_reference(reference, source)
    body = reference.model_dump(mode="json")
    with destination.open("x", encoding="utf-8") as stream:
        import json

        json.dump({"reference": body, "sha256": identity_hash(body)}, stream, indent=2)
    return reference


def reopen_reference(path, source):
    frozen = read_json(path)
    if set(frozen) != {"reference", "sha256"} or (
        identity_hash(frozen["reference"]) != frozen["sha256"]
    ):
        raise ValueError("Frozen reference fingerprint mismatch")
    reference = DocumentReference.model_validate(frozen["reference"])
    validate_reference(reference, source)
    return reference


def checked_reviews(reference, trials, admitted, reviews):
    """Require a judgment for each subject and accepted assertion before granting support."""
    by_id = {review.subject_id: review for review in reviews}
    trial_ids = {trial["subject"]["subject_id"] for trial in trials}
    if len(by_id) != len(reviews) or set(by_id) != trial_ids:
        raise ValueError("Adjudication must cover the exact admitted subjects")
    expected = {item.id: item for item in reference.occurrences}
    matched = set()
    for trial in trials:
        subject = trial["subject"]
        subject_id = subject["subject_id"]
        review = by_id[subject_id]
        occurrence = expected.get(review.occurrence_id)
        if (review.request_sha256, review.response_sha256) != (
            trial.get("body_sha256"),
            trial.get("response_sha256"),
        ):
            raise ValueError("Assertion review is bound to another request or response")
        if review.occurrence_id is not None:
            if (
                occurrence is None
                or review.occurrence_id in matched
                or (occurrence.individual and subject["granularity"] != "occurrence")
                or subject["scope"] not in IN_SCOPE
                or subject["equipment_type"] != occurrence.equipment_type
            ):
                raise ValueError("Invalid individual occurrence match")
            matched.add(occurrence.id)
        accepted = {
            row["index"]: row["assertion"]
            for row in admitted.get(subject_id, {}).get("accepted", [])
        }
        judgments = {row.index: row for row in review.assertions}
        if len(judgments) != len(review.assertions) or accepted.keys() != judgments.keys():
            raise ValueError("Adjudication must cover the exact accepted assertions")
        for index, assertion in accepted.items():
            row = judgments[index]
            if row.assertion_sha256 != identity_hash(assertion):
                raise ValueError("Adjudication is bound to another assertion")
            if row.field_index is not None and (
                occurrence is None
                or row.field_index >= len(occurrence.fields)
                or occurrence.fields[row.field_index].key != assertion["attribute"]
            ):
                raise ValueError("Adjudication must preserve occurrence and attribute")
            if row.additional_valid and (
                occurrence is None
                or row.evidence != "valid"
                or not row.conditions_correct
                or assertion["value"] is None
                or row.field_index is not None
            ):
                raise ValueError("Additional evidence requires independently verified support")
    return by_id


def assertion_scores(occurrence, accepted, judgments, pages):
    counts = Counter()
    hits = defaultdict(set)
    for judgment in judgments:
        assertion = accepted[judgment.index]
        counts["accepted_assertions"] += 1
        if assertion["value"] is None:
            counts["abstentions"] += 1
            counts["appropriate_abstentions"] += int(
                occurrence is not None
                and (
                    assertion["attribute"] in occurrence.unresolved
                    or (
                        judgment.field_index is not None
                        and not any(
                            path.pages <= pages
                            for path in occurrence.fields[judgment.field_index].paths
                        )
                    )
                )
                and judgment.evidence == "valid"
            )
            continue
        counts["non_null_assertions"] += 1
        counts[f"citation_{judgment.evidence}"] += 1
        if judgment.field_index is None:
            counts["additional_valid"] += judgment.additional_valid
            continue
        field = occurrence.fields[judgment.field_index]
        idx = judgment.field_index
        kind = occurrence.equipment_type
        actual = normalize(kind, field.key, assertion["value"], assertion["unit"])
        expected = normalize(kind, field.key, field.value, field.unit)
        correct = actual == expected
        if field.canonical_tolerance is not None and isinstance(expected, (int, Decimal)):
            correct = abs(actual - expected) <= Decimal(str(field.canonical_tolerance))
        if assertion["unit"] == field.unit:
            equivalent = assertion["value"] == field.value
            if isinstance(expected, (int, Decimal)) and type(expected) is not bool:
                try:
                    equivalent = Decimal(str(assertion["value"])) == Decimal(str(field.value))
                except InvalidOperation:
                    equivalent = False
            if equivalent:
                hits["raw_correct"].add(idx)
        if not correct:
            continue
        hits["normalized_correct"].add(idx)
        if assertion["origin"] == field.origin:
            hits["origin_correct"].add(idx)
        if judgment.conditions_correct:
            hits["conditions_correct"].add(idx)
        cited_pages = {citation["page"] for citation in assertion["evidence"]}
        cited_pages.update(
            citation["page"]
            for item in assertion.get("inputs", [])
            for citation in item["evidence"]
        )
        if (
            judgment.evidence == "valid"
            and judgment.conditions_correct
            and any(path.pages <= cited_pages and path.pages <= pages for path in field.paths)
        ):
            hits["supported"].add(idx)
    counts.update({metric: len(indices) for metric, indices in hits.items()})
    counts["unsupported_assertions"] = (
        counts["non_null_assertions"] - counts["supported"] - counts["additional_valid"]
    )
    return counts


def score_document(reference, trials, admitted, reviews):
    judged = checked_reviews(reference, trials, admitted, reviews)
    expected = {item.id: item for item in reference.occurrences}
    per_type = defaultdict(Counter)
    for item in expected.values():
        counts = per_type[item.equipment_type]
        counts["expected_occurrences"] += int(item.individual)
        counts["expected_fields"] += len(item.fields)
        counts["configuration_references"] += int(not item.individual)
    for trial in trials:
        subject = trial["subject"]
        kind = subject["equipment_type"]
        counts = per_type[kind]
        review = judged[subject["subject_id"]]
        occurrence = expected.get(review.occurrence_id)
        if subject["scope"] in IN_SCOPE | {"unresolved"}:
            counts["reported_subjects"] += 1
            counts["unresolved_groups"] += int(subject["granularity"] == "group")
        if occurrence is not None:
            counts["matched_occurrences"] += int(occurrence.individual)
            counts["matched_configurations"] += int(not occurrence.individual)
            counts["matched_fields"] += len(occurrence.fields)
            counts["tag_denominator"] += int(occurrence.tag is not None)
            counts["tag_correct"] += int(
                occurrence.tag is not None and subject["tag"] == occurrence.tag
            )
            counts["identity_denominator"] += int(occurrence.model is not None)
            counts["identity_correct"] += int(
                occurrence.model is not None and subject["model"] == occurrence.model
            )
            counts["assembly_denominator"] += int(occurrence.parent_id is not None)
            counts["assembly_correct"] += int(
                occurrence.parent_id is not None
                and subject["parent_subject_id"] in judged
                and judged[subject["parent_subject_id"]].occurrence_id == occurrence.parent_id
            )
        pages = set(trial["pages"])
        relevant = (
            {locator.page for locator in occurrence.primary + occurrence.selection}
            if (occurrence is not None)
            else set()
        )
        selection = {locator.page for locator in occurrence.selection} if occurrence else set()
        selected = {locator["page"] for locator in subject["selection_sources"]}
        counts.update(
            page_assignments=len(pages),
            relevant_assignments=len(pages & relevant),
            unnecessary_assignments=len(pages - relevant),
            correctly_routed_selection=len(selected & selection),
            extraction_capacity_failures=int(
                trial["status"] in {"request_capacity", "input_capacity"}
            ),
        )
        admission = admitted.get(subject["subject_id"], {})
        counts["locally_rejected_assertions"] += len(admission.get("rejected", []))
        counts.update(
            assertion_scores(
                occurrence,
                {row["index"]: row["assertion"] for row in admission.get("accepted", [])},
                review.assertions,
                pages,
            )
        )
        counts.update({f"failure_{cause}": 1 for cause in review.failure_causes})
    for item in expected.values():
        counts = per_type[item.equipment_type]
        counts["reference_assignments"] += len({loc.page for loc in item.primary + item.selection})
        counts["reference_selection_sources"] += len({loc.page for loc in item.selection})
    return {key: dict(value) for key, value in per_type.items()}


RATIOS = {
    "recognition_recall": ("matched_occurrences", "expected_occurrences"),
    "recognition_precision": ("matched_occurrences", "reported_subjects"),
    "configuration_coverage": ("matched_configurations", "configuration_references"),
    "page_coverage": ("relevant_assignments", "reference_assignments"),
    "page_precision": ("relevant_assignments", "page_assignments"),
    "selection_source_coverage": ("correctly_routed_selection", "reference_selection_sources"),
    "raw_value_recall": ("raw_correct", "expected_fields"),
    "normalized_value_recall": ("normalized_correct", "expected_fields"),
    "end_to_end_supported_recall": ("supported", "expected_fields"),
    "conditional_supported_recall": ("supported", "matched_fields"),
    "supported_precision": ("supported", "non_null_assertions"),
    "origin_accuracy": ("origin_correct", "normalized_correct"),
    "condition_accuracy": ("conditions_correct", "normalized_correct"),
    "tag_accuracy": ("tag_correct", "tag_denominator"),
    "identity_accuracy": ("identity_correct", "identity_denominator"),
    "assembly_accuracy": ("assembly_correct", "assembly_denominator"),
}


def summarize(documents):
    by_type = defaultdict(list)
    overall = []
    for counts_by_type in documents.values():
        document = Counter()
        for kind, counts in counts_by_type.items():
            by_type[kind].append(counts)
            document.update(counts)
        overall.append(document)

    def summarize_scope(rows):
        totals = Counter()
        for counts in rows:
            totals.update(counts)
        return {
            "counts": dict(totals),
            "metrics": {
                metric: {
                    "pooled": totals[n] / totals[d] if totals[d] else None,
                    "document_mean": fmean(available)
                    if (available := [row.get(n, 0) / row[d] for row in rows if row.get(d)])
                    else None,
                    "documents_with_denominator": len(available),
                }
                for metric, (n, d) in RATIOS.items()
            },
        }

    return {
        "overall": summarize_scope(overall),
        "equipment_types": {kind: summarize_scope(rows) for kind, rows in by_type.items()},
        "documents": {
            key: summarize_scope([row]) for key, row in zip(documents, overall, strict=True)
        },
    }


def replay_corpus(source, previews, archive, references, judgments):
    """Recompute route and admissions from original requests and provider response bytes."""

    from .attribute_trial_admission import admit_provider_response
    from .direct_review import private_destination, verify_preflight
    from .multidocument import (
        DOCUMENTS,
        Request,
        admit_review,
        extraction_requests,
        review_input_gate,
    )

    scored = {}
    operations = {}
    archive = private_destination(archive)
    corpus = read_json(previews / "corpus.json")
    if (
        corpus["binding"] != identity_hash(corpus["documents"])
        or read_json(archive / "started.json")["preflight_binding"] != corpus["binding"]
    ):
        raise ValueError("Archive must bind the exact preflight corpus")
    rows = read_json(archive / "results.json")
    if [row["document"] for row in rows] != list(DOCUMENTS):
        raise ValueError("Archive does not account for the complete corpus")
    for row, preview in zip(rows, corpus["documents"], strict=True):
        name = row["document"]
        original = source / f"{name}.pdf"
        frozen = references / f"{name}.json"
        reference = reopen_reference(frozen, original)
        if preview["document"] != name or preview["source_sha256"] != reference.source_sha256:
            raise ValueError("Reference and request use different originals")
        review_attempt = row["review"]
        location = archive / name
        candidate_routes = []
        review_seconds = 0
        admitted = {}
        if "body_sha256" in review_attempt:
            manifest = verify_preflight(previews / name)
            request = Request(
                (previews / name / "request.json").read_bytes(), review_input_gate(name)
            )
            raw = verified_attempt(location / "review", request, review_attempt)
            if raw is not None:
                admission = admit_review(manifest, raw, review_attempt["latency_ms"])
                verify_admission(location / "review", admission, review_attempt)
                candidate_routes = extraction_requests(request, manifest, admission)
                review_seconds = review_attempt["latency_ms"] / 1000
        if len(row["extractions"]) != len(candidate_routes):
            raise ValueError("Archive must preserve every admitted routing result")
        for i, (trial, candidate) in enumerate(
            zip(row["extractions"], candidate_routes, strict=True), 1
        ):
            subject, pages, status, request = candidate
            if (trial["subject"], trial["pages"]) != (subject, pages):
                raise ValueError("Stored extraction routes do not reproduce")
            if request is None:
                if trial["status"] != status:
                    raise ValueError("Stored nonrequest disposition differs")
                continue
            if trial["status"] == "batch_stopped":
                continue
            target = location / f"attribute-{i:03}"
            raw = verified_attempt(target, request, trial)
            if raw is not None:
                admission = admit_provider_response(raw, "gpt-6-luna", subject, set(pages))
                verify_admission(target, admission, trial)
                admitted[subject["subject_id"]] = admission
        adjudication = read_json(judgments / f"{name}.json")
        if adjudication["reference_sha256"] != read_json(frozen)["sha256"] or adjudication[
            "archive_row_sha256"
        ] != identity_hash(row):
            raise ValueError("Independent review must bind the exact frozen reference and run")
        if not isinstance(adjudication["verification_minutes"], (float, int)) or not (
            adjudication["verification_minutes"] >= 0
        ):
            raise ValueError("Human verification time must be nonnegative")
        reviewed = [OccurrenceReview.model_validate(item) for item in adjudication["occurrences"]]
        scored[name] = score_document(reference, row["extractions"], admitted, reviewed)
        attempts = [review_attempt, *row["extractions"]]
        page_union = {page for trial in row["extractions"] for page in trial["pages"]}
        usage = Counter()
        for attempt in attempts:
            usage.update(
                {
                    key: value
                    for key, value in (attempt.get("usage") or {}).items()
                    if type(value) is int
                }
            )
        cost = sum(float(attempt.get("settled_usd") or 0) for attempt in attempts)
        operations[name] = {
            "review_status": review_attempt["status"],
            "outcomes": dict(Counter(attempt["status"] for attempt in attempts)),
            "generation_attempts": sum("reservation_usd" in attempt for attempt in attempts),
            "count_attempts": sum(
                "count_response_sha256" in attempt or attempt["status"] == "count_failed"
                for attempt in attempts
            ),
            "usage": dict(usage),
            "provider_and_count_latency_ms": sum(
                attempt.get("latency_ms", 0) + attempt.get("count_latency_ms", 0)
                for attempt in attempts
            ),
            "review_generation_seconds": review_seconds,
            "known_cost_usd": cost,
            "unsettled_reservations_usd": sum(
                float(attempt["reservation_usd"])
                for attempt in attempts
                if "reservation_usd" in attempt and attempt.get("settled_usd") is None
            ),
            "known_cost_per_source_page_usd": cost / reference.page_count,
            "known_cost_per_expected_occurrence_usd": cost / len(reference.occurrences),
            "distinct_routed_pages": len(page_union),
            "routed_page_reduction": 1 - len(page_union) / reference.page_count
            if (review_attempt["status"] == "completed")
            else None,
            "human_verification_minutes": adjudication["verification_minutes"],
            "document_failure_attribution": adjudication["document_failure_attribution"],
        }
    return summarize(scored) | {"operations": operations}


def verified_attempt(directory, request, record):
    stored = read_json(directory / "attempt.json")
    if (
        any(record.get(key) != value for key, value in stored.items())
        or stored["body_sha256"] != request.digest
        or (directory / "request.json").read_bytes() != request.wire
        or (directory / "count-request.json").read_bytes() != request.count_body
        or stored["count_body_sha256"] != sha(request.count_body)
    ):
        raise ValueError("Attempt does not bind the independently reconstructed request")
    if "count_response_sha256" in stored:
        raw_count = (directory / "count-response.bin").read_bytes()
        if sha(raw_count) != stored["count_response_sha256"]:
            raise ValueError("Archived count response digest mismatch")
        if (
            read_json(directory / "count-response.bin")["input_tokens"]
            != stored["input_tokens_exact"]
        ):
            raise ValueError("Archived input token count mismatch")
    if "response_sha256" not in stored:
        return None
    path = directory / "provider-response.bin"
    if sha(path.read_bytes()) != stored["response_sha256"]:
        raise ValueError("Archived provider response digest mismatch")
    return read_json(path)


def verify_admission(directory, admission, record):
    if (
        admission != read_json(directory / "admission.json")
        or identity_hash(admission) != record["admission_sha256"]
        or admission["status"] != record["status"]
    ):
        raise ValueError("Stored admission differs from independently validated provider response")
