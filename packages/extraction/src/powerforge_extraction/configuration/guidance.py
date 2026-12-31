"""Load the qualified recognition descriptions and extraction guidance."""

import json
from importlib.resources import files

from powerforge_engineering_model.registry import list_equipment_definitions


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    entry = {}
    for key, value in pairs:
        if key in entry:
            raise ValueError(f"Duplicate guidance key: {key}")
        entry[key] = value
    return entry


def _load_guidance(raw: str) -> dict:
    guidance = json.loads(raw, object_pairs_hook=_unique_object)
    definitions = list_equipment_definitions()
    if not isinstance(guidance, dict) or guidance.keys() != {item.key for item in definitions}:
        raise ValueError("Guidance equipment keys differ from the engineering registry")
    for item in definitions:
        entry = guidance[item.key]
        if not isinstance(entry, dict) or entry.keys() != {"recognition", "extraction", "notes"}:
            raise ValueError(f"Invalid guidance sections for {item.key}")
        if any(
            not isinstance(entry[section], str) or not entry[section].strip()
            for section in ("recognition", "extraction")
        ):
            raise ValueError(f"Invalid equipment guidance for {item.key}")
        keys = [attribute.key for attribute in item.attributes]
        notes = entry["notes"]
        if (
            not isinstance(notes, dict)
            or len(keys) != len(set(keys))
            or notes.keys() != set(keys)
            or any(note is not None and not isinstance(note, str) for note in notes.values())
        ):
            raise ValueError(f"Guidance attribute notes differ from the registry for {item.key}")
    return guidance


GUIDANCE = _load_guidance(
    files(__package__).joinpath("resources/registry-guidance.json").read_text(encoding="utf-8")
)
