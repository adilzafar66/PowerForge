"""H.10A adapter regressions."""

import json

import pytest
from evals.phase65r.attribute_trial_admission import admit_provider_response
from evals.phase65r.h10_preflight import TERRA, admit_h10_response, handoff
from evals.phase65r.test_attribute_trial_admission import extracted

from powerforge_extraction.identities import identity_hash


def test_handoff_requires_reviewed_pages_and_preserves_identity_roles():
    submitted = {
        "kind": "individual",
        "scope": "supplied",
        "quantity": 1,
        "tag": None,
        "equipment_type": "SYNCHRONOUS_GENERATOR",
        "position": None,
        "parent_assembly": None,
        "sources": [
            {"page": 1, "description": "Set G selects alternator A."},
            {"page": 2, "description": "Other winding option."},
        ],
        "uncertainties": ["The principal manufacturer is unresolved."],
    }
    row = submitted | {"ordinal": 1}
    admission = {"submitted": [submitted], "admitted": [row]}
    judgment = {
        "disposition": "match",
        "submitted_sha256": identity_hash(submitted),
        "admitted_sha256": identity_hash(row),
        "pages": {
            "1": {"outcome": "verified", "adequate_description": True},
            "2": {"outcome": "uncertain_applicability", "adequate_description": True},
        },
    }
    subject, pages = handoff("document", 1, (1,), admission, judgment)
    assert pages == {1}
    assert subject["tag"] is subject["model"] is None
    assert subject["distinguishing_identity"] == (
        "Page 1: Set G selects alternator A. | The principal manufacturer is unresolved."
    )
    with pytest.raises(ValueError, match="independently applicable"):
        handoff("document", 1, (2,), admission, judgment)
    with pytest.raises(ValueError, match="source-reviewed"):
        handoff("document", 1, (1,), admission, judgment | {"admitted_sha256": "stale"})


def test_terra_opt_in_uses_original_assertion_admission():
    assertion = extracted()
    message = {
        "type": "message",
        "status": "completed",
        "role": "assistant",
        "content": [{"type": "output_text", "text": json.dumps({"assertions": [assertion]})}],
    }
    response = {"model": TERRA, "status": "completed", "output": [message]}
    subject = {"equipment_type": "LV_BREAKER"}
    assert admit_h10_response(response, "B", subject, {2})["accepted"][0]["assertion"] == assertion
    assert not admit_h10_response(response, "B", subject, {1})["accepted"]
    assert admit_h10_response(response, "A", subject, {2})["fatal"] == "unexpected_model"
    assert admit_provider_response(response, TERRA, subject, {2})["fatal"] == "unexpected_model"
    incomplete = response | {"output": [message | {"status": "incomplete"}]}
    assert (
        admit_h10_response(incomplete, "B", subject, {2})["fatal"]
        == "provider_message_not_completed"
    )
