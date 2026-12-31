"""Transaction-scoped storage for document extraction on the existing attempt ledger."""

from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from powerforge_extraction.persistence.relations import (
    APPLICABILITY,
    BATCH_OWNERS,
    CITATIONS,
    CLAIMS,
    CURRENT_REVIEWS,
    PAGES,
    PLANS,
    RESULTS,
    REVIEWS,
)


def read_result_history(session: Session, run_id: UUID) -> list[dict]:
    """Read successful and failed admissions without returning restricted audit locators."""
    query = (
        select(RESULTS)
        .where(RESULTS.c.run_id == run_id)
        .order_by(
            RESULTS.c.recorded_at,
            RESULTS.c.work_unit_id,
        )
    )
    history = [dict(row) for row in session.execute(query).mappings()]
    owner_rows = {}
    for row in session.execute(
        select(BATCH_OWNERS)
        .where(BATCH_OWNERS.c.run_id == run_id)
        .order_by(BATCH_OWNERS.c.response_ordinal, BATCH_OWNERS.c.unit_id)
    ).mappings():
        owner_rows.setdefault(row["work_unit_id"], []).append(dict(row))
    for row in history:
        if row["work_unit_id"] in owner_rows:
            row["equipment_results"] = owner_rows[row["work_unit_id"]]
    return history


def read_plan(session: Session, run_id: UUID) -> dict | None:
    row = (
        session.execute(select(PLANS.c.plan_hash, PLANS.c.manifest).where(PLANS.c.run_id == run_id))
        .mappings()
        .one_or_none()
    )
    return dict(row) if row is not None else None


def read_claims(session: Session, run_id: UUID, *, unit_id: str | None = None) -> list[dict]:
    """Read admitted proposals, distinct units, locators and per-member review status."""
    query = select(CLAIMS).where(CLAIMS.c.run_id == run_id)
    if unit_id is not None:
        query = query.where(CLAIMS.c.unit_id == unit_id)
    claims = {
        (row["work_unit_id"], row["ordinal"]): dict(row) | {"citations": [], "members": []}
        for row in session.execute(
            query.order_by(
                CLAIMS.c.unit_id,
                CLAIMS.c.ordinal,
            )
        ).mappings()
    }
    if not claims:
        return []
    for claim in claims.values():
        # Project the current contract while preserving the stored historical proposal.
        claim["proposal"] = {
            key: value for key, value in claim["proposal"].items() if key != "needed_evidence"
        }
    locators = (
        select(CITATIONS, PAGES.c.document_page_id)
        .join(
            PAGES,
            (CITATIONS.c.run_id == PAGES.c.run_id)
            & (CITATIONS.c.page_number == PAGES.c.page_number),
        )
        .where(CITATIONS.c.run_id == run_id)
    )
    members = (
        select(
            APPLICABILITY,
            CURRENT_REVIEWS.c.id.label("review_id"),
            CURRENT_REVIEWS.c.effective_disposition,
            CURRENT_REVIEWS.c.correction.label("reviewed_correction"),
            CURRENT_REVIEWS.c.actor.label("reviewed_by"),
            CURRENT_REVIEWS.c.rationale.label("review_rationale"),
            CURRENT_REVIEWS.c.evidence.label("review_evidence"),
            CURRENT_REVIEWS.c.recorded_at.label("reviewed_at"),
        )
        .outerjoin(
            CURRENT_REVIEWS,
            (APPLICABILITY.c.work_unit_id == CURRENT_REVIEWS.c.work_unit_id)
            & (APPLICABILITY.c.assertion_ordinal == CURRENT_REVIEWS.c.assertion_ordinal)
            & (APPLICABILITY.c.occurrence_id == CURRENT_REVIEWS.c.occurrence_id),
        )
        .where(APPLICABILITY.c.run_id == run_id)
    )
    if unit_id is not None:
        locators = locators.where(CITATIONS.c.unit_id == unit_id)
        members = members.where(APPLICABILITY.c.unit_id == unit_id)
    for row in session.execute(
        locators.order_by(
            CITATIONS.c.input_ordinal,
            CITATIONS.c.locator_ordinal,
        )
    ).mappings():
        claims[row["work_unit_id"], row["assertion_ordinal"]]["citations"].append(dict(row))
    for row in session.execute(members.order_by(APPLICABILITY.c.occurrence_id)).mappings():
        claims[row["work_unit_id"], row["assertion_ordinal"]]["members"].append(dict(row))
    return list(claims.values())


def record_review(
    session: Session,
    run_id: UUID,
    work_unit_id: UUID,
    assertion_ordinal: int,
    occurrence_id: str,
    *,
    previous_id: int | None,
    actor: str,
    disposition: str,
    rationale: str,
    evidence: tuple[dict, ...] = (),
    prerequisites: tuple[int, ...] = (),
    correction: dict | None = None,
) -> int:
    """Append a human decision without editing a proposal or engineering model."""
    owner = session.execute(
        select(APPLICABILITY.c.unit_id).where(
            APPLICABILITY.c.run_id == run_id,
            APPLICABILITY.c.work_unit_id == work_unit_id,
            APPLICABILITY.c.assertion_ordinal == assertion_ordinal,
            APPLICABILITY.c.occurrence_id == occurrence_id,
        )
    ).scalar_one_or_none()
    if owner is None:
        raise ValueError("Review does not own the assertion")
    return session.execute(
        insert(REVIEWS)
        .values(
            run_id=run_id,
            unit_id=owner,
            work_unit_id=work_unit_id,
            assertion_ordinal=assertion_ordinal,
            occurrence_id=occurrence_id,
            previous_id=previous_id,
            actor=actor,
            disposition=disposition,
            rationale=rationale,
            evidence=evidence,
            prerequisites=prerequisites,
            correction=correction,
        )
        .returning(REVIEWS.c.id)
    ).scalar_one()
