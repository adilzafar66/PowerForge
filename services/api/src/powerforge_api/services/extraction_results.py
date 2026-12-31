"""Scoped presentation and engineering review of document-owned results."""

from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError

from powerforge_api.exceptions import RevisionDocumentNotFound
from powerforge_api.services.extraction_register import revision_read_only
from powerforge_extraction.configuration.versions import READABLE_EXTRACTION_VERSIONS
from powerforge_extraction.errors import ExtractionConflict
from powerforge_extraction.persistence.relations import (
    CLAIMS,
    CURRENT_REVIEWS,
    REVIEWS,
    UNIT_PAGES,
    WORKFLOWS,
)
from powerforge_extraction.persistence.results import (
    read_claims,
    read_plan,
    read_result_history,
    record_review,
)
from powerforge_extraction.persistence.workflow import read_recognition
from powerforge_extraction.validation.admission import meaningful


class ReviewEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: StrictInt = Field(gt=0)
    anchor: str = Field(min_length=3, max_length=500)


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: StrictBool | StrictInt | Annotated[StrictStr, Field(max_length=1000)] | None
    unit: str | None = Field(max_length=80)
    conditions: str | None = Field(max_length=1000)


class ClaimReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    occurrence_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_review_id: Annotated[StrictInt, Field(gt=0)] | None
    disposition: Literal["supported", "withheld", "unresolved"]
    rationale: str = Field(min_length=3, max_length=2000)
    evidence: list[ReviewEvidence] = Field(default_factory=list, max_length=24)
    prerequisites: list[Annotated[StrictInt, Field(gt=0)]] = Field(
        default_factory=list, max_length=24
    )
    correction: Correction | None = None


def workflow(reader, run_id):
    run = reader._run(run_id)
    if run.profile_version not in READABLE_EXTRACTION_VERSIONS or (
        run.initiated_from_revision_document_id != reader.revision_document_id
    ):
        raise RevisionDocumentNotFound("Document extraction result not found")
    return run


def actor(request: Request, settings, run):
    # The project API currently has no authenticating middleware. Local fake runs are
    # attributable to a test operator only, never to a client-supplied name.
    user = request.scope.get("user")
    if user is not None and user.is_authenticated:
        return user.identity
    if settings.extraction_use_fake_provider and run.provider == "fake":
        return "local-test-operator"
    return None


def results(reader, run, *, can_review=False, occurrence_id=None):
    session = reader.session
    inventory = read_recognition(session, run.id)
    plan = read_plan(session, run.id)
    all_claims = read_claims(session, run.id)
    claims = [
        claim
        for claim in all_claims
        if occurrence_id is None
        or any(m["occurrence_id"] == occurrence_id for m in claim["members"])
    ]
    return {
        "inventory": [asdict(row) for row in inventory.occurrences] if inventory else [],
        "unresolved": inventory.unresolved if inventory else [],
        "plan": plan,
        "claims": claims,
        "admissions": read_result_history(session, run.id),
        "selected_pages": run.selected_pages,
        "can_review": can_review
        and not revision_read_only(session, reader.project_id, reader.revision_id),
    }


def submit_review(reader, run, attempt, ordinal, body, reviewer):
    if not reviewer:
        raise HTTPException(403, "Engineering review requires an authenticated reviewer.")
    session = reader.session
    unit = session.scalar(
        select(CLAIMS.c.unit_id).where(
            CLAIMS.c.run_id == run.id,
            CLAIMS.c.work_unit_id == attempt,
            CLAIMS.c.ordinal == ordinal,
        )
    )
    claims = read_claims(session, run.id, unit_id=unit) if unit else []
    claim = next(
        (c for c in claims if c["work_unit_id"] == attempt and c["ordinal"] == ordinal), None
    )
    member = (
        next((m for m in claim["members"] if m["occurrence_id"] == body.occurrence_id), None)
        if claim
        else None
    )
    if member is None:
        raise RevisionDocumentNotFound("Claim or member not found")
    if member["review_id"] != body.expected_review_id:
        raise ExtractionConflict("This claim review changed. Reload before reviewing it again.")
    if body.disposition == "supported" and (
        member["disposition"] != "proposed" or not body.evidence or body.correction is not None
    ):
        raise HTTPException(
            422, "Supporting a claim requires applicable evidence for a proposed value."
        )
    if body.disposition != "supported" and body.prerequisites:
        raise HTTPException(422, "Only supported claims can reuse reviewed prerequisites.")
    if len(set(body.prerequisites)) != len(body.prerequisites):
        raise HTTPException(422, "Select distinct reviewed prerequisites.")
    if body.prerequisites:
        candidates = set(
            session.scalars(
                select(CURRENT_REVIEWS.c.id).where(
                    CURRENT_REVIEWS.c.id.in_(body.prerequisites),
                    CURRENT_REVIEWS.c.run_id == run.id,
                    CURRENT_REVIEWS.c.unit_id == unit,
                    CURRENT_REVIEWS.c.occurrence_id == body.occurrence_id,
                    CURRENT_REVIEWS.c.effective_disposition == "supported",
                    (CURRENT_REVIEWS.c.work_unit_id != attempt)
                    | (CURRENT_REVIEWS.c.assertion_ordinal != ordinal),
                )
            )
        )
        if candidates != set(body.prerequisites):
            raise HTTPException(
                422, "Prerequisites must be current support for the same equipment."
            )
    pages = set(
        session.scalars(
            select(UNIT_PAGES.c.page_number).where(
                UNIT_PAGES.c.run_id == run.id,
                UNIT_PAGES.c.unit_id == unit,
            )
        )
    )
    manifest = session.scalar(select(WORKFLOWS.c.manifest).where(WORKFLOWS.c.run_id == run.id))
    digests = {row["page"]: row["block_sha256"] for row in manifest["blocks"]}
    evidence = []
    try:
        rationale = meaningful(body.rationale)
        for locator in body.evidence:
            if locator.page not in pages:
                raise ValueError("Review evidence is outside the unit’s source pages.")
            evidence.append(
                {
                    "page": locator.page,
                    "anchor": meaningful(locator.anchor),
                    "block_sha256": digests[locator.page],
                }
            )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        with session.begin_nested():
            return record_review(
                session,
                run.id,
                attempt,
                ordinal,
                body.occurrence_id,
                previous_id=body.expected_review_id,
                actor=reviewer,
                disposition=body.disposition,
                rationale=rationale,
                evidence=tuple(evidence),
                prerequisites=tuple(body.prerequisites),
                correction=body.correction.model_dump() if body.correction else None,
            )
    except DBAPIError as exc:
        if isinstance(exc, IntegrityError) or getattr(exc.orig, "sqlstate", None) == "P0001":
            raise ExtractionConflict(
                "The claim or prerequisite changed. Reload and review again."
            ) from None
        raise


def review_history(reader, run, attempt, ordinal, occurrence_id):
    return list(
        reader.session.execute(
            select(REVIEWS)
            .where(
                REVIEWS.c.run_id == run.id,
                REVIEWS.c.work_unit_id == attempt,
                REVIEWS.c.assertion_ordinal == ordinal,
                REVIEWS.c.occurrence_id == occurrence_id,
            )
            .order_by(REVIEWS.c.id)
        ).mappings()
    )
