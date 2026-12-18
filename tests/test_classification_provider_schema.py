"""Validate the actual strict request schema against the local decision contract."""

from itertools import product

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from powerforge_ai.providers import ClassificationImageInput
from powerforge_document_classification.decision import (
    WRITABLE_DOCUMENT_TYPES,
    ClassificationDecision,
)
from powerforge_document_classification.whole_document import WholeDocumentRequest
from powerforge_engineering_model.enums import EquipmentType

SCOPES = ("SINGLE", "MULTIPLE", "UNKNOWN", "NOT_APPLICABLE")
GENERAL = ("MIXED_EQUIPMENT", "OTHER_EQUIPMENT", "UNKNOWN", "NOT_APPLICABLE")
ASSEMBLIES = ("SWITCHGEAR", "SWITCHBOARD", "PANELBOARD", "MCC", "JUNCTION_BOX")
PANEL = {"registry_type": "BUS", "general": None, "subtype": "PANELBOARD"}


@pytest.fixture(scope="module")
def schema():
    request = WholeDocumentRequest(
        filename="fixture.pdf",
        images=(ClassificationImageInput(page_number=1, mime_type="image/webp", data=b"page"),),
    )
    return request.provider_body("fixture-model", "none")["text"]["format"]["schema"]


@pytest.fixture(scope="module")
def validator(schema):
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def decision(*, document_type="SHOP_DRAWING", equipment=PANEL, scope="SINGLE", tag=None):
    return {
        "document_type": document_type,
        "equipment": equipment,
        "equipment_scope": scope,
        "equipment_tag": tag,
    }


def locally_valid(payload):
    try:
        ClassificationDecision.model_validate(payload)
    except ValidationError:
        return False
    return True


def test_strict_schema_uses_supported_structure(schema):
    def check(node):
        assert set(node) <= {
            "$defs",
            "$ref",
            "additionalProperties",
            "anyOf",
            "description",
            "enum",
            "maxLength",
            "minLength",
            "pattern",
            "properties",
            "required",
            "title",
            "type",
        }
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert node["required"] == list(node["properties"])
        for child in [
            *node.get("properties", {}).values(),
            *node.get("$defs", {}).values(),
            *node.get("anyOf", []),
        ]:
            check(child)

    assert schema["type"] == "object"
    assert "anyOf" not in schema
    check(schema)


def test_every_taxonomy_selection_scope_and_tag_combination(validator):
    equipment = [
        *(
            {"registry_type": registry_type.value, "general": None, "subtype": None}
            for registry_type in EquipmentType
        ),
        *({**PANEL, "subtype": subtype} for subtype in ASSEMBLIES),
        *({"registry_type": None, "general": general, "subtype": None} for general in GENERAL),
    ]
    for document_type, selection, scope, tag in product(
        sorted(WRITABLE_DOCUMENT_TYPES), equipment, SCOPES, (None, "PNL-1/A")
    ):
        payload = decision(document_type=document_type, equipment=selection, scope=scope, tag=tag)
        assert validator.is_valid({"classification": payload}) == locally_valid(payload), payload


def test_equipment_roles_are_mutually_exclusive_and_only_bus_can_have_subtype(validator):
    for registry_type, general, subtype, scope in product(
        (None, "BUS", "LV_BREAKER", "UNSUPPORTED_KEY"),
        (None, *GENERAL, "UNSUPPORTED_GENERAL"),
        (None, *ASSEMBLIES, "UNSUPPORTED_SUBTYPE"),
        SCOPES,
    ):
        selection = {"registry_type": registry_type, "general": general, "subtype": subtype}
        payload = decision(equipment=selection, scope=scope)
        assert validator.is_valid({"classification": payload}) == locally_valid(payload), payload


def test_tag_validity_and_length_match_local_validator(validator):
    whitespace = [chr(code) for code in range(0x3100) if chr(code).isspace()]
    tags = [
        None,
        "",
        "A\x00B",
        " \x00",
        "a" * 200,
        "a" * 201,
        "🔌" * 200,
        "🔌" * 201,
        "\ufeff",
        "PNL A\n",
        123,
        False,
        *whitespace,
        *(f"{char}PNL{char}" for char in whitespace),
        "".join(whitespace),
    ]
    for tag in tags:
        payload = decision(tag=tag)
        assert validator.is_valid({"classification": payload}) == locally_valid(payload), repr(tag)


@pytest.mark.parametrize(
    "field", ["document_type", "equipment", "equipment_scope", "equipment_tag"]
)
def test_provider_requires_every_decision_field(validator, field):
    payload = decision()
    del payload[field]
    assert not validator.is_valid({"classification": payload})


@pytest.mark.parametrize("field", ["registry_type", "general", "subtype"])
def test_provider_requires_explicit_equipment_fields(validator, field):
    selection = {"registry_type": None, "general": "UNKNOWN", "subtype": None}
    del selection[field]
    assert not validator.is_valid({"classification": decision(equipment=selection)})


def test_reported_failure_and_strict_envelope(validator):
    valid = decision(scope="MULTIPLE", tag="PNL-1")
    assert validator.is_valid({"classification": valid})
    assert not validator.is_valid(
        {
            "classification": {
                **valid,
                "equipment": {"registry_type": None, "subtype": None, "general": "MIXED_EQUIPMENT"},
            }
        }
    )
    assert not validator.is_valid({"classification": {**valid, "document_type": "UNCLASSIFIED"}})
    assert not validator.is_valid({"classification": {**valid, "document_type": "STUDY_DOCUMENT"}})
    assert not validator.is_valid(valid)
    assert not validator.is_valid({"classification": valid, "extra": None})
    assert not validator.is_valid({"classification": {**valid, "extra": None}})
    assert not validator.is_valid({"classification": decision(equipment={**PANEL, "extra": None})})
