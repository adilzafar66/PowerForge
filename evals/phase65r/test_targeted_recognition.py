import json

import pymupdf
import pytest
from evals.phase65r.requests import sha
from evals.phase65r.targeted_recognition import (
    admit_pinned_preview,
    recognition_body,
    recognition_observations,
    reconcile_candidates,
    select_targets,
    source_context,
)

REGION = {"x": "0.1", "y": "0.1", "width": "0.3", "height": "0.1"}


def test_production_payload_and_admission_are_bound_to_the_original_page():
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=140, height=100)
        pix = page.get_pixmap()
        image = pix.tobytes("png")
    source = "a" * 64
    context = source_context(source, 1, image, 140, 100)
    wire = recognition_body(image, context)
    body = json.loads(wire)
    assert body["input"][0]["content"][0]["detail"] == "high"
    assert len(body["input"][0]["content"]) == 1
    assert "reasoning" not in body
    assert body["text"]["format"]["strict"]
    source_region = {"kind": "REGION", "region": REGION}
    payload = {
        "equipment": [
            {
                "type": "LV_BREAKER",
                "tag": "Q-1",
                "type_locations": [source_region],
                "tag_locations": [source_region],
                "parent_row": None,
                "parent_tag": None,
                "parent_locations": [],
            }
        ]
    }
    raw = {
        "model": "gpt-6-luna",
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": json.dumps(payload)}],
            }
        ],
    }
    entry = {
        "page": 1,
        "source_sha256": source,
        "context_sha256": context.page_context_hash,
        "body_sha256": sha(wire),
    }
    receipt = {
        "request_sha256": sha(wire),
        "context_sha256": context.page_context_hash,
        "response": raw,
    }
    admission = admit_pinned_preview(entry, wire, context, receipt)
    assert recognition_observations(admission, context, [])[0]["tag"] == "Q-1"
    with pytest.raises(ValueError, match="bind"):
        admit_pinned_preview(entry | {"page": 2}, wire, context, receipt)


def observation(page, tag, *, x="0.1", parent=None):
    evidence = [
        {"kind": "REGION", "role": role, "region": REGION | {"x": x}}
        for role in ("EQUIPMENT", "TAG", "PARENT")
    ]
    return {
        "source_sha256": "a" * 64,
        "equipment_type": "LV_BREAKER",
        "tag": tag,
        "page": page,
        "parent_id": parent,
        "evidence": evidence,
    }


def test_no_duplicate_credit_across_pages_or_for_colliding_locations():
    original = {
        "source_sha256": "a" * 64,
        "equipment_type": "LV_BREAKER",
        "tag": "Q-1",
        "subject_id": "known",
        "parent_id": "panel",
    }
    settled = reconcile_candidates(
        [original], [observation(1, "Q-1", parent="panel"), observation(2, "Q-1", parent="panel")]
    )
    assert settled["identity_bundles"][0]["existing_subject_id"] == "known"
    assert len(settled["identity_bundles"][0]["observations"]) == 2
    ambiguous = reconcile_candidates(
        [original],
        [
            observation(1, "Q-1"),
            observation(1, None),
            observation(2, "Q-2"),
            observation(2, "Q-2", x="0.3"),
        ],
    )
    assert not ambiguous["identity_bundles"]
    assert len(ambiguous["pending"]) == 4


def test_trigger_is_limited_to_remaining_groups_and_marked_scope_conflict():
    group = {
        "subject_id": "schedule",
        "equipment_type": "LV_BREAKER",
        "scope": "assembly_member",
        "granularity": "group",
        "primary_pages": [{"page": 1, "anchor": "Branch schedule"}],
        "selection_sources": [],
        "parent_subject_id": None,
    }
    scope = group | {
        "subject_id": "ATS",
        "equipment_type": "DOUBLE_THROW_SWITCH",
        "scope": "reference",
        "granularity": "occurrence",
        "primary_pages": [],
        "selection_sources": [{"page": 2, "anchor": "Highlighted ordering option"}],
    }
    admission = {
        "proposal": {"subjects": [group, scope]},
        "recovery_diagnostics": [
            {
                "reason": "scope_conflict",
                "subject_id": "ATS",
                "entry": [{"page": 2}],
            }
        ],
    }
    assert select_targets({"status": "completed"}, admission) == {
        1: ["unresolved_enumeration"],
    }
    assert select_targets({"status": "partial"}, admission) == {
        1: ["unresolved_enumeration"],
        2: ["scope_selection_conflict"],
    }
