"""Offline evidence coverage for independently reviewed, occurrence-specific attributes."""

from pathlib import Path
from typing import Literal

import pymupdf
from pydantic import BaseModel, ConfigDict, Field

from powerforge_engineering_model.registry import (
    get_equipment_definition,
    normalize_attribute_value,
)
from powerforge_extraction.identities import identity_hash

from .direct_review import admit_response, private_destination, verify_preflight
from .direct_review_contract import IN_SCOPE
from .direct_review_evaluation import review_matches, score_review
from .ledger import locked_run, publish, read_json
from .requests import sha


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Locator(Record):
    page: int = Field(ge=1)
    anchor: str = Field(min_length=1)


class EvidencePath(Record):
    basis: Literal["explicit", "recoverable"]
    facts: list[Locator] = Field(min_length=1)
    prerequisites: list[Locator]
    rationale: str = Field(min_length=1)

    @property
    def pages(self):
        return {loc.page for loc in self.facts + self.prerequisites}


class Claim(Record):
    key: str
    value: str | int | float | bool
    unit: str | None
    condition: str
    paths: list[EvidencePath] = Field(min_length=1)
    incomplete_evidence: list[Locator]


class Occurrence(Record):
    id: str
    equipment_type: str
    identity: str
    attributes: list[Claim] = Field(min_length=1)
    project_anchors: list[Locator] = Field(min_length=1)
    unresolved: dict[str, str]


class Reference(Record):
    source_sha256: str
    benchmark_sha256: str
    page_count: int = Field(ge=1)
    review_input_sha256: str | None
    registry_sha256: str
    occurrences: list[Occurrence] = Field(min_length=1)


def registry_fingerprint(types):
    return identity_hash({key: repr(get_equipment_definition(key)) for key in sorted(set(types))})


def bound_benchmark(benchmark, source_sha256):
    documents = [
        item for item in read_json(benchmark)["documents"] if item["source_sha256"] == source_sha256
    ]
    if len(documents) != 1:
        raise ValueError("Expected one frozen benchmark document bound to the original PDF")
    return documents[0]


def verify_reference(reference, source, benchmark, review=None):
    if (
        reference.source_sha256 != sha(source.read_bytes())
        or reference.benchmark_sha256 != sha(benchmark.read_bytes())
        or reference.review_input_sha256 != (sha(review.read_bytes()) if review else None)
    ):
        raise ValueError("Source, benchmark or independent review binding mismatch")
    with pymupdf.open(source) as pdf:
        if reference.page_count != len(pdf):
            raise ValueError("Reference page count differs from the bound source")
    types = {item.equipment_type for item in reference.occurrences}
    if reference.registry_sha256 != registry_fingerprint(types):
        raise ValueError("Reference registry binding mismatch")
    gold = bound_benchmark(benchmark, reference.source_sha256)
    groups = {item["id"]: (item["type"], item["identity"]) for item in gold["extraction_groups"]}
    actual = {item.id: (item.equipment_type, item.identity) for item in reference.occurrences}
    if groups != actual or len(actual) != len(reference.occurrences):
        raise ValueError("Reference occurrences must match the frozen benchmark")
    for item in reference.occurrences:
        registry = get_equipment_definition(item.equipment_type)
        keys = {attribute.key for attribute in registry.attributes}
        reviewed = [attribute.key for attribute in item.attributes] + list(item.unresolved)
        if set(reviewed) != keys or len(reviewed) != len(keys):
            raise ValueError("Reference must adjudicate each registry attribute once")
        locators = list(item.project_anchors)
        for attribute in item.attributes:
            normalize_attribute_value(
                item.equipment_type, attribute.key, attribute.value, attribute.unit
            )
            locators.extend(attribute.incomplete_evidence)
            for path in attribute.paths:
                locators.extend(path.facts + path.prerequisites)
        if any(locator.page > reference.page_count for locator in locators):
            raise ValueError("Reference locator outside original document")


def freeze_reference(draft, directory, source, benchmark, review=None):
    reference = Reference.model_validate(read_json(draft))
    verify_reference(reference, source, benchmark, review)
    payload = reference.model_dump()
    directory = private_destination(directory)
    with locked_run(directory):
        target = directory / "reference.frozen.json"
        if target.exists():
            raise ValueError("Reference already frozen. Version subsequent reviews separately")
        publish(target, {"reference": payload, "identity": identity_hash(payload)})
    return target


def load_reference(path, source, benchmark, review=None):
    frozen = read_json(path)
    if identity_hash(frozen["reference"]) != frozen["identity"]:
        raise ValueError("Frozen attribute reference integrity mismatch")
    reference = Reference.model_validate(frozen["reference"])
    verify_reference(reference, source, benchmark, review)
    return reference


def reopen_admission(preflight: Path, archive: Path):
    manifest = verify_preflight(preflight)
    receipt = archive / "receipt.json"
    attempt = read_json(archive / "attempt.json")
    if (
        attempt["state"] != "recorded"
        or attempt["request_identity"] != manifest["request_identity"]
        or attempt["body_sha256"] != manifest["body_sha256"]
        or attempt["receipt_sha256"] != sha(receipt.read_bytes())
    ):
        raise ValueError("Recorded receipt or request digest mismatch")
    admission = admit_response(manifest, read_json(receipt))
    if admission["status"] != "completed" or admission != read_json(archive / "admission.json"):
        raise ValueError("Archived admission does not match independently admitted response")
    return manifest, admission


def classify(claim, available):
    complete = [path for path in claim.paths if path.pages <= available]
    if any(path.basis == "explicit" for path in complete):
        status = "explicit"
    elif complete:
        status = "recoverable"
    elif any(
        location.page in available
        for location in claim.incomplete_evidence
        + [loc for path in claim.paths for loc in path.facts]
    ):
        status = "ambiguous"
    else:
        status = "missing"
    return {
        "status": status,
        "satisfied_paths": [path.model_dump() for path in complete],
        "unavailable_locators": [
            [
                loc.model_dump()
                for loc in path.facts + path.prerequisites
                if loc.page not in available
            ]
            for path in claim.paths
        ],
    }


def minimum_recovery(attributes, available):
    feasible = {frozenset()}
    for claim in attributes:
        additions = {frozenset(path.pages - available) for path in claim.paths}
        if frozenset() in additions:
            continue
        candidates = {option | extra for option in feasible for extra in additions}
        feasible = set()
        for candidate in sorted(candidates, key=len):
            if not any(option <= candidate for option in feasible):
                feasible.add(candidate)
    minimum = min(map(len, feasible))
    return sorted(sorted(option) for option in feasible if len(option) == minimum)


def subject_configurations(subject):
    primary = {entry["page"] for entry in subject["primary_pages"]}
    selection = primary | {entry["page"] for entry in subject["selection_sources"]}
    return {
        "A": primary,
        "B": selection,
        "C": selection | {entry["page"] for entry in subject["supporting_pages"]},
    }


def match_subjects(reference, admission, review):
    if (
        review["request_identity"] != admission["request_identity"]
        or review["proposal_sha256"] != identity_hash(admission["proposal"])
        or review["source_sha256"] != reference.source_sha256
        or review["reference_sha256"] != reference.benchmark_sha256
    ):
        raise ValueError("Crosswalk does not bind the admitted review and source")
    subjects = {
        row["subject_id"]: row
        for row in admission["proposal"]["subjects"]
        if row["scope"] in IN_SCOPE
    }
    groups = {item.id for item in reference.occurrences}
    mapping = review_matches(subjects, groups, review)
    matched = {group: subjects[key] for key, group in mapping.items() if group is not None}
    if set(matched) != groups:
        raise ValueError("Crosswalk must cover every frozen occurrence")
    for item in reference.occurrences:
        subject = matched[item.id]
        if (
            subject["equipment_type"] != item.equipment_type
            or subject["granularity"] != "occurrence"
        ):
            raise ValueError("Crosswalk subject is not an in-scope occurrence of the reviewed type")
    return matched


def score(reference, matched):
    result = {}
    for item in reference.occurrences:
        configs = {}
        for name, pages in subject_configurations(matched[item.id]).items():
            claims = {claim.key: classify(claim, pages) for claim in item.attributes}
            configs[name] = {
                "pages": sorted(pages),
                "attributes": claims,
                "counts": {
                    status: sum(claim["status"] == status for claim in claims.values())
                    for status in ("explicit", "recoverable", "ambiguous", "missing")
                },
                "unavailable_project_anchors": [
                    loc.model_dump() for loc in item.project_anchors if loc.page not in pages
                ],
                "minimum_additional_pages": minimum_recovery(item.attributes, pages),
            }
        result[item.id] = configs
    return result


def evaluate_archive(source, benchmark, frozen, review_path, preflight, archive, directory):
    reference = load_reference(frozen, source, benchmark, review_path)
    manifest, admission = reopen_admission(preflight, archive)
    if (reference.source_sha256, reference.page_count) != (
        manifest["source_sha256"],
        manifest["page_count"],
    ):
        raise ValueError("Archive and original source differ")
    review = read_json(review_path)
    matched = match_subjects(reference, admission, review)
    exact = score_review(
        admission["proposal"], bound_benchmark(benchmark, reference.source_sha256), review
    )
    result = {
        "reference_identity": read_json(frozen)["identity"],
        "request_identity": manifest["request_identity"],
        "proposal_identity": identity_hash(admission["proposal"]),
        "scores": score(reference, matched),
        "exact_scores": exact,
    }
    directory = private_destination(directory)
    with locked_run(directory):
        if (directory / "coverage.json").exists():
            raise ValueError("Coverage report already exists")
        publish(directory / "coverage.json", result)
    return result
