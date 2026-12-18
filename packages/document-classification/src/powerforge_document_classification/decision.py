"""Writable Phase 6.5 taxonomy and revision-scoped classification decisions."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from powerforge_document_model import DocumentClassification
from powerforge_engineering_model.enums import EquipmentType

WRITABLE_DOCUMENT_TYPES = frozenset(
    {
        "SHOP_DRAWING",
        "TECHNICAL_DATASHEET",
        "PRODUCT_CATALOGUE",
        "NAMEPLATE",
        "EQUIPMENT_PHOTOGRAPH",
        "TEST_REPORT",
        "PROTECTION_SETTINGS",
        "EQUIPMENT_SCHEDULE",
        "PANEL_SCHEDULE",
        "CABLE_SCHEDULE",
        "LOAD_SCHEDULE",
        "BILL_OF_MATERIALS",
        "SINGLE_LINE_DIAGRAM",
        "ELECTRICAL_LAYOUT",
        "UTILITY_FAULT_DATA",
        "STUDY_REPORT",
        "MIXED_DOCUMENT",
        "OTHER",
        "UNKNOWN",
    }
)

HISTORICAL_DISPLAY_TYPES = {
    "TRANSFORMER_SHOP_DRAWING": "SHOP_DRAWING",
    "SWITCHGEAR_SHOP_DRAWING": "SHOP_DRAWING",
    "EQUIPMENT_PHOTO": "EQUIPMENT_PHOTOGRAPH",
    "NAMEPLATE_PHOTO": "NAMEPLATE",
    "STUDY_DOCUMENT": "STUDY_REPORT",
}


class EquipmentSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    registry_type: EquipmentType | None = None
    general: Literal["MIXED_EQUIPMENT", "OTHER_EQUIPMENT", "UNKNOWN", "NOT_APPLICABLE"] | None = (
        None
    )
    subtype: Literal["SWITCHGEAR", "SWITCHBOARD", "PANELBOARD", "MCC", "JUNCTION_BOX"] | None = None

    @model_validator(mode="after")
    def validate_selection(self) -> Self:
        if (self.registry_type is None) == (self.general is None):
            raise ValueError("Choose an exact registry type or a general equipment classification")
        if self.subtype is not None and self.registry_type != EquipmentType.BUS:
            raise ValueError("Only BUS supports an assembly subtype hint")
        return self


class ClassificationDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_type: DocumentClassification
    equipment: EquipmentSelection
    equipment_scope: Literal["SINGLE", "MULTIPLE", "UNKNOWN", "NOT_APPLICABLE"]
    equipment_tag: Annotated[str, Field(min_length=1, max_length=200)] | None

    @model_validator(mode="after")
    def validate_decision(self) -> Self:
        if self.document_type not in WRITABLE_DOCUMENT_TYPES:
            raise ValueError("Choose a current document type")
        if self.equipment_tag is not None:
            if not self.equipment_tag.strip() or "\x00" in self.equipment_tag:
                raise ValueError("Equipment tag must contain a valid identifier")
            if self.equipment.general in {"MIXED_EQUIPMENT", "NOT_APPLICABLE"}:
                raise ValueError("Mixed Equipment and Not Applicable require a null equipment tag")
        if (self.equipment_scope == "NOT_APPLICABLE") != (
            self.equipment.general == "NOT_APPLICABLE"
        ):
            raise ValueError("Not Applicable requires both equipment fields to agree")
        if self.equipment.general == "MIXED_EQUIPMENT" and self.equipment_scope not in {
            "MULTIPLE",
            "UNKNOWN",
        }:
            raise ValueError("Mixed equipment requires Multiple or Unknown scope")
        if self.document_type == "SINGLE_LINE_DIAGRAM" and self.equipment_scope != "NOT_APPLICABLE":
            raise ValueError("Standalone single-line diagrams require Not Applicable scope")
        return self


class ClassificationDecisionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_decision_revision: Annotated[int, Field(strict=True, ge=0)]
    decision: ClassificationDecision
    source_prediction_id: UUID | None = None
    clear_equipment_tag: bool = False

    @model_validator(mode="after")
    def clear_requires_null_tag(self):
        if self.clear_equipment_tag and self.decision.equipment_tag is not None:
            raise ValueError("Clearing an equipment tag requires a null tag")
        return self
