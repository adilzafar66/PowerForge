"""Immutable candidate, owner and evidence projections of an admitted page result."""

from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, BigInteger, Numeric, Text, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from powerforge_persistence.base import Base


class Candidate(Base):
    __tablename__ = "extraction_candidates"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID]
    document_page_id: Mapped[UUID]
    work_unit_id: Mapped[UUID]
    ordinal: Mapped[int]
    kind: Mapped[str]
    local_ref: Mapped[str]
    search_terms: Mapped[list[str]] = mapped_column(ARRAY(Text))
    registry_type: Mapped[str | None]
    tag: Mapped[str | None]
    owner_mode: Mapped[str | None]
    disposition: Mapped[str | None]
    reconciliation_eligibility: Mapped[str | None]
    normalization: Mapped[str | None]
    attribute_origin: Mapped[str | None]
    proposed_value: Mapped[str | int | bool | None] = mapped_column(JSONB(none_as_null=True))
    proposed_unit: Mapped[str | None]
    source_support: Mapped[str | None]
    attribute_key: Mapped[str | None]
    normalized_type: Mapped[str | None]
    normalized_unit: Mapped[str | None]
    value_number: Mapped[Decimal | None] = mapped_column(Numeric)
    value_integer: Mapped[int | None] = mapped_column(BigInteger)
    value_text: Mapped[str | None]
    value_boolean: Mapped[bool | None]


class AttributeOwner(Base):
    __tablename__ = "extraction_attribute_owners"

    candidate_id: Mapped[UUID] = mapped_column(primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[UUID]
    run_id: Mapped[UUID]
    document_page_id: Mapped[UUID]
    work_unit_id: Mapped[UUID]
    equipment_work_unit_id: Mapped[UUID]


class DirectAttributeOwner(Base):
    __tablename__ = "extraction_direct_attribute_owners"

    candidate_id: Mapped[UUID] = mapped_column(primary_key=True)
    equipment_id: Mapped[UUID]
    run_id: Mapped[UUID]
    document_page_id: Mapped[UUID]
    work_unit_id: Mapped[UUID]


class Fragment(Base):
    __tablename__ = "extraction_evidence"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    candidate_id: Mapped[UUID]
    run_id: Mapped[UUID]
    document_page_id: Mapped[UUID]
    work_unit_id: Mapped[UUID]
    ordinal: Mapped[int]
    page_image_id: Mapped[UUID]
    role: Mapped[str]
    input_ordinal: Mapped[int | None]
    localization: Mapped[str]
    region: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    page_basis: Mapped[str | None]
    reason_code: Mapped[str | None]


def publish(session, stage, page_image_id, observations):
    owners = {}
    if stage.upstream_work_unit_id is not None and observations:
        owners = dict(
            session.execute(
                select(Candidate.local_ref, Candidate.id).where(
                    Candidate.run_id == stage.run_id,
                    Candidate.document_page_id == stage.document_page_id,
                    Candidate.work_unit_id == stage.upstream_work_unit_id,
                    Candidate.kind == "EQUIPMENT",
                )
            ).all()
        )
    scope = dict(
        run_id=stage.run_id,
        document_page_id=stage.document_page_id,
        work_unit_id=stage.work_unit_id,
    )
    members = []
    fragments = []
    for ordinal, observation in enumerate(observations):
        candidate = Candidate(id=uuid4(), **scope, ordinal=ordinal, **observation.fields)
        session.add(candidate)
        if stage.direct_owner_id is not None:
            if observation.owner_refs:
                if observation.owner_refs != (str(stage.direct_owner_id),):
                    raise ValueError("Attribute owner differs from the confirmed run owner")
                members.append(
                    DirectAttributeOwner(
                        **scope,
                        candidate_id=candidate.id,
                        equipment_id=stage.direct_owner_id,
                    )
                )
        else:
            members.extend(
                AttributeOwner(
                    **scope,
                    candidate_id=candidate.id,
                    equipment_id=owners[ref],
                    equipment_work_unit_id=stage.upstream_work_unit_id,
                    ordinal=index,
                )
                for index, ref in enumerate(observation.owner_refs)
            )
        fragments.extend(
            Fragment(
                id=uuid4(),
                **scope,
                candidate_id=candidate.id,
                page_image_id=page_image_id,
                ordinal=index,
                **fragment,
            )
            for index, fragment in enumerate(observation.evidence)
        )
    session.flush()
    session.add_all([*members, *fragments])
    session.flush()
