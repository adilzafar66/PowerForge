"""Structured engineering review proposals for the isolated R1.3H experiment."""

from typing import Literal

from pydantic import field_validator

from powerforge_document_classification.decision import WRITABLE_DOCUMENT_TYPES
from powerforge_engineering_model.registry import list_equipment_definitions

from .contracts import WireModel

ReviewDocumentType = Literal[tuple(sorted(WRITABLE_DOCUMENT_TYPES | {"UNKNOWN"}))]
ReviewEquipmentType = Literal[
    tuple(sorted(item.key.value for item in list_equipment_definitions())) + ("OTHER",)
]
PAGE_ROUTES = ("primary_pages", "supporting_pages", "selection_sources")
IN_SCOPE = {"supplied", "assembly_member"}


def nonblank(value):
    if value is not None and not value.strip():
        raise ValueError("Evidence text must be nonblank")
    return value


class ReviewEvidence(WireModel):
    page: int
    anchor: str
    reason: str

    _text = field_validator("anchor", "reason")(nonblank)


class ReviewConcern(WireModel):
    pages: list[int]
    reason: str

    _text = field_validator("reason")(nonblank)


class ReviewDependency(WireModel):
    source: int
    target: int
    kind: Literal["selection_to_reference", "same_identifier", "continuation", "conflict", "other"]
    reason: str

    _text = field_validator("reason")(nonblank)


class ReviewSubject(WireModel):
    subject_id: str
    granularity: Literal["occurrence", "group"]
    equipment_type: ReviewEquipmentType
    scope: Literal["supplied", "assembly_member", "reference", "auxiliary", "unresolved"]
    description: str
    tag: str | None
    model: str | None
    distinguishing_identity: str | None
    parent_subject_id: str | None
    primary_pages: list[ReviewEvidence]
    supporting_pages: list[ReviewEvidence]
    selection_sources: list[ReviewEvidence]
    dependencies: list[ReviewDependency]
    unresolved: list[ReviewConcern]

    _text = field_validator(
        "subject_id",
        "description",
        "tag",
        "model",
        "distinguishing_identity",
        "parent_subject_id",
    )(nonblank)


class DirectReview(WireModel):
    document_type: ReviewDocumentType
    overview: str
    subjects: list[ReviewSubject]
    unresolved: list[ReviewConcern]

    _text = field_validator("overview")(nonblank)


def verify_pages(numbers, page_count):
    if any(not 1 <= number <= page_count for number in numbers):
        raise ValueError("Evidence page is outside the bound PDF")
    if len(set(numbers)) != len(numbers):
        raise ValueError("Duplicate page within an evidence route")


def verify_review(review: DirectReview, page_count: int):
    """Check structural integrity without deciding engineering applicability."""
    subjects = {subject.subject_id: subject for subject in review.subjects}
    if len(review.subjects) != len(subjects):
        raise ValueError("Duplicate subject identifier")
    for subject in review.subjects:
        if subject.parent_subject_id is not None and (
            subject.parent_subject_id not in subjects or subject.scope != "assembly_member"
        ):
            raise ValueError("Invalid assembly parent reference")
        visited = {subject.subject_id}
        cursor = subject.parent_subject_id
        while cursor is not None:
            if cursor in visited or cursor not in subjects:
                raise ValueError("Invalid or cyclic assembly parent reference")
            visited.add(cursor)
            cursor = subjects[cursor].parent_subject_id

        cited = set()
        for route in PAGE_ROUTES:
            numbers = [record.page for record in getattr(subject, route)]
            verify_pages(numbers, page_count)
            cited.update(numbers)
        for concern in subject.unresolved:
            verify_pages(concern.pages, page_count)
            cited.update(concern.pages)
        if not cited:
            raise ValueError("Equipment subject has no source evidence")
        if subject.primary_pages and subject.scope not in IN_SCOPE:
            raise ValueError("Only subjects in the study scope may propose primary pages")

        seen = set()
        for link in subject.dependencies:
            endpoints = (link.source, link.target)
            verify_pages(endpoints, page_count)
            if not set(endpoints) <= cited:
                raise ValueError("Dependency endpoint is not bound to subject evidence")
            key = (link.kind, *endpoints)
            if key in seen:
                raise ValueError("Duplicate dependency")
            seen.add(key)
    for concern in review.unresolved:
        verify_pages(concern.pages, page_count)
