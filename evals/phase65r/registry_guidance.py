"""Small, document-independent Stage 0 vocabulary from the approved registry."""

from functools import cache

from powerforge_engineering_model.registry import list_equipment_definitions

# Prioritize identifiers and representative study families when the registry offers them.
PRIORITY = (
    "catalog_number",
    "model",
    "xd_subtransient",
    "negative_sequence_reactance",
    "reactance_base_voltage",
    "interrupting_rating",
    "trip_unit_model",
    "sensor_rating",
    "frame_rating",
    "withstand_closing_current_rating",
    "withstand_closing_duration",
    "short_time_withstand_current",
    "transition_type",
)


@cache
def registry_guidance() -> str:
    order = {key: index for index, key in enumerate(PRIORITY)}
    lines = ["Registry evidence examples by equipment type (field names, no values):"]
    for equipment in list_equipment_definitions():
        fields = sorted(
            equipment.attributes,
            key=lambda item: (
                order.get(item.key, len(order)),
                not item.critical,
                not item.required,
                item.display_order,
            ),
        )[:5]
        lines.append(f"{equipment.key}: " + ", ".join(field.key for field in fields))
    return "\n".join(lines)
