"""Static engineering registry. No database, worker, or provider dependency."""

from dataclasses import asdict

from fastapi import APIRouter

from powerforge_api.schemas.engineering_model import (
    AttributeDefinitionResponse,
    EquipmentDefinitionResponse,
    RegistryResponse,
)
from powerforge_engineering_model import REGISTRY, supported_input_units
from powerforge_extraction.configuration.guidance import GUIDANCE

router = APIRouter(prefix="/api/engineering-model", tags=["engineering-model"])


@router.get("/registry", response_model=RegistryResponse)
def get_registry() -> RegistryResponse:
    return RegistryResponse(
        registry_version=REGISTRY.registry_version,
        equipment_types=tuple(
            EquipmentDefinitionResponse(
                key=equipment.key,
                display_name=equipment.display_name,
                attributes=tuple(
                    AttributeDefinitionResponse(
                        **asdict(attribute),
                        supported_input_units=supported_input_units(equipment.key, attribute.key),
                        notes=GUIDANCE[equipment.key]["notes"][attribute.key],
                    )
                    for attribute in equipment.attributes
                ),
                requirements=equipment.requirements,
            )
            for equipment in REGISTRY.equipment_types
        ),
        requirement_rules=REGISTRY.requirement_rules,
        unit_families=REGISTRY.unit_families,
    )
