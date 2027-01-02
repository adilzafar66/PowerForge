from powerforge_document_model import DocumentType
from powerforge_engineering_model import EquipmentType, InformationState, VerificationState
from powerforge_topology import ConnectionDirection, ConnectionKind, ModelNodeKind
from powerforge_validation import RuleRegistry


def test_equipment_types_cover_initial_model() -> None:
    assert EquipmentType.TWO_WINDING_TRANSFORMER == "TWO_WINDING_TRANSFORMER"
    assert EquipmentType.LV_BREAKER == "LV_BREAKER"
    assert len(EquipmentType) == 20


def test_verification_states_are_explicit() -> None:
    assert VerificationState.AI_EXTRACTED != VerificationState.ENGINEER_VERIFIED
    assert {state.value for state in VerificationState} == {
        "UNVERIFIED",
        "AI_EXTRACTED",
        "SYSTEM_VALIDATED",
        "ENGINEER_REVIEWED",
        "ENGINEER_VERIFIED",
    }


def test_information_states_are_not_only_null() -> None:
    assert set(InformationState.__members__) == {
        "PRESENT",
        "MISSING",
        "NOT_APPLICABLE",
        "NOT_POPULATED",
        "CONFLICTING",
    }
    assert InformationState.NOT_POPULATED in InformationState


def test_document_types_include_unknown() -> None:
    assert DocumentType.SINGLE_LINE_DIAGRAM in DocumentType
    assert DocumentType.UNKNOWN in DocumentType


def test_topology_vocabularies() -> None:
    assert set(ModelNodeKind) == {"EQUIPMENT_TERMINAL", "ELECTRICAL_NODE"}
    assert set(ConnectionKind) == {"ELECTRICAL", "GROUNDING", "OTHER"}
    assert set(ConnectionDirection) == {"UNDIRECTED", "NOMINAL_FROM_TO"}


def test_validation_registry_starts_empty() -> None:
    assert RuleRegistry().names() == ()
