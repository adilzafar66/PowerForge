import json
import tomllib

import pytest
from evals.phase65r.h10d_preflight import FIELDS, OVERRIDES
from evals.phase65r.h11d_corrections import (
    CONTEXT_HEADER,
    LEGACY_HEADER,
    reframe_handoff,
    revise_breaker_catalogue_note,
)

from powerforge_extraction.identities import canonical_json


def test_reframe_keeps_parent_out_of_subject_and_preserves_context():
    subject = {
        "subject_id": "recognized-1",
        "equipment_type": "BUS",
        "tag": "P-1",
        "model": None,
        "distinguishing_identity": (
            "Section 2 | Separate enclosure | Page 2: Named panel | Tag uncertain"
        ),
    }
    row = {
        "equipment_type": "BUS",
        "tag": "P-1",
        "position": "Section 2",
        "parent_assembly": "Separate enclosure",
        "uncertainties": ["Tag uncertain"],
        "sources": [{"page": 2, "description": "Named panel"}],
    }
    pages = [
        {"type": "input_text", "text": "Original PDF page 2"},
        {"type": "input_image", "image_url": "archived"},
    ]
    original = {
        "model": "model",
        "input": [
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": LEGACY_HEADER + canonical_json(subject)},
                    *pages,
                ],
            }
        ],
        "instructions": "Original instructions",
    }

    revised = reframe_handoff(original, subject, row, [2])
    intro, *retained = revised["input"][0]["content"]
    heading, context = intro["text"].removeprefix(LEGACY_HEADER).split(CONTEXT_HEADER)
    assert json.loads(heading) == {
        key: value for key, value in subject.items() if key != "distinguishing_identity"
    }
    assert json.loads(context) == {
        "reported_position": "Section 2",
        "reported_parent_assembly": {"description": "Separate enclosure", "status": "unverified"},
        "reviewed_identity_source_descriptions": [{"page": 2, "description": "Named panel"}],
        "reported_uncertainties": ["Tag uncertain"],
    }
    assert retained == pages
    assert revised | {"input": original["input"]} == original
    with pytest.raises(ValueError, match="Legacy subject context"):
        reframe_handoff(original, subject, row | {"parent_assembly": "Another unit"}, [2])

    empty = subject | {"distinguishing_identity": None, "tag": None}
    empty_body = original | {
        "input": [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": LEGACY_HEADER + canonical_json(empty)}],
            }
        ]
    }
    context = json.loads(
        reframe_handoff(
            empty_body,
            empty,
            row | {"tag": None, "position": None, "parent_assembly": None, "uncertainties": []},
            [],
        )["input"][0]["content"][0]["text"].split(CONTEXT_HEADER)[1]
    )
    assert context["reported_parent_assembly"] is None
    assert context["reported_position"] is None


def test_only_lv_breaker_catalogue_notes_change():
    notes = tomllib.loads(OVERRIDES.read_text())["LV_BREAKER"]["notes"]
    fields = [
        {"key": "catalog_number", "notes": notes["catalog_number"], "type": "string"},
        {"key": "manufacturer", "notes": notes["manufacturer"], "type": "string"},
    ]
    base = {
        "instructions": "Frozen general and equipment guidance" + FIELDS + canonical_json(fields)
    }
    revised = revise_breaker_catalogue_note(base, "LV_BREAKER")
    header, updated = revised["instructions"].split(FIELDS)
    assert header == base["instructions"].split(FIELDS)[0]
    catalogue, manufacturer = json.loads(updated)
    assert catalogue | {"notes": fields[0]["notes"]} == fields[0]
    assert catalogue["notes"].startswith(
        "Extract the catalogue number or product identifier exactly as printed for the "
        "selected device, even if it is incomplete relative to the manufacturer's full "
        "ordering format. Do not invent missing suffixes or options. Preserve any "
        "uncertainty about completeness in the accompanying explanation."
    )
    assert manufacturer == fields[1]
    with pytest.raises(ValueError, match="only to the LV breaker"):
        revise_breaker_catalogue_note(base, "BUS")
    with pytest.raises(ValueError, match="unchanged H.10D"):
        revise_breaker_catalogue_note(revised, "LV_BREAKER")
