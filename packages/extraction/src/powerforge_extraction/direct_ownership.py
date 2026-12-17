"""Revision decisions and immutable run-scoped Direct equipment owners."""

from uuid import UUID

from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from powerforge_engineering_model.enums import EquipmentType
from powerforge_extraction.identities import canonical_json
from powerforge_extraction.stage_contracts import ConfirmedEquipment, DirectEquipment, contract_hash
from powerforge_persistence.base import Base


class DirectRunOwner(Base):
    __tablename__ = "extraction_direct_run_owners"

    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID]
    snapshot: Mapped[dict] = mapped_column(JSONB)
    snapshot_hash: Mapped[str]

    def equipment(self) -> DirectEquipment:
        owner = DirectEquipment.model_validate_json(canonical_json(self.snapshot))
        if owner.id != self.id or contract_hash(owner) != self.snapshot_hash:
            raise ValueError("Confirmed owner differs from its immutable run binding")
        return owner


def extraction_route(association):
    if association.document_type == "SINGLE_LINE_DIAGRAM":
        return "TOPOLOGY_DEFERRED", None
    if (
        association.decision_revision > 0
        and association.equipment_scope == "SINGLE"
        and association.equipment_type in {item.value for item in EquipmentType}
    ):
        return "DIRECT", ConfirmedEquipment(
            revision_document_id=association.id,
            revision_id=association.revision_id,
            document_id=association.document_id,
            decision_revision=association.decision_revision,
            document_type=association.document_type,
            registry_type=EquipmentType(association.equipment_type),
            subtype=association.equipment_subtype,
            tag=association.equipment_tag,
            source_prediction_id=association.accepted_classification_prediction_id,
        )
    return "STANDARD", None


def committed_owner(session, unit):
    row = session.get(DirectRunOwner, unit.run_id)
    if row is None:
        raise ValueError("Direct extraction requires its immutable confirmed equipment")
    owner = row.equipment()
    if (
        owner.decision.document_id != unit.document_id
        or unit.execution_metadata.get("direct_owner_hash") != row.snapshot_hash
    ):
        raise ValueError("Direct work unit differs from its confirmed equipment")
    return owner
