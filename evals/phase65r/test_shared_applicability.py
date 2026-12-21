import pytest
from evals.phase65r.shared_applicability import (
    ApplicableComponent,
    AttributeEvidence,
    context_packet,
    shared_chain,
    unique_applicability,
)

from powerforge_extraction.identities import identity_hash


def example():
    subject = {
        "subject_id": "gen",
        "equipment_type": "SYNCHRONOUS_GENERATOR",
        "granularity": "occurrence",
        "scope": "supplied",
        "tag": None,
        "model": "Gen X, alternator ALT 8",
        "distinguishing_identity": "Gen X",
        "description": "Selected set",
        "parent_subject_id": None,
        "selection_sources": [{"page": 1, "anchor": "Gen X", "reason": "Project order"}],
        "primary_pages": [{"page": 2, "anchor": "ALT 8", "reason": "Matching table"}],
        "supporting_pages": [{"page": 3, "anchor": "Operating notes", "reason": "Context"}],
        "dependencies": [
            {"source": 1, "target": 2, "kind": "selection_to_reference", "reason": "Exact match"}
        ],
        "unresolved": [],
    }
    point = {
        "voltage_v": 600,
        "frequency_hz": 60,
        "base_kva": 1000,
        "configuration": "star",
        "duty": "base",
    }
    link = ApplicableComponent(
        source_sha256="source",
        review_response_sha256="review",
        review_subject_sha256=identity_hash(subject),
        subject_id="gen",
        principal_model="Gen X",
        component_kind="alternator",
        component_model="ALT 8",
        point=point,
        project_selection={"page": 1, "anchor": "Gen X", "text": "Gen X order"},
        component_selection={"page": 1, "anchor": "ALT 8", "text": "ALT 8 selected"},
        component_heading={"page": 2, "anchor": "ALT 8", "text": "ALT 8 data"},
        operating_evidence=[{"page": 2, "anchor": "Base rating", "text": "600 V 60 Hz"}],
        disposition="verified_selected",
        rationale="Exact selected order",
    )
    assertion = {
        "attribute": "rated_speed",
        "value": 1800,
        "origin": "EXTRACTED",
        "evidence": [{"page": 2, "anchor": "Base speed"}],
    }
    fact = AttributeEvidence(
        link_sha256=identity_hash(link.model_dump(mode="json")),
        source_sha256="source",
        request_sha256="request",
        response_sha256="response",
        assertion_sha256=identity_hash(assertion),
        attribute="rated_speed",
        subject_id="gen",
        value_owner="selected_component",
        component_model="ALT 8",
        point=point,
        expressions=[{"page": 2, "anchor": "Base speed", "text": "1800 rpm"}],
        conditions_verified=True,
        rationale="Selected base-speed row",
    )
    kwargs = dict(
        source_sha256="source",
        review_response_sha256="review",
        request_sha256="request",
        response_sha256="response",
        subject=subject,
        pages={1, 2},
        page_text={1: "Gen X order: ALT 8 selected", 2: "ALT 8 data, 600 V 60 Hz, 1800 rpm"},
    )
    return link, fact, assertion, kwargs


@pytest.mark.parametrize(
    ("part", "field", "value"),
    [
        ("fact", "component_model", "ALT 8B"),
        ("fact", "value_owner", "sibling"),
        ("fact", "conditions_verified", False),
        ("fact", "subject_id", "neighbor"),
        ("fact", "response_sha256", "different"),
        ("link", "disposition", "alternative"),
        ("link", "disposition", "conflict"),
        ("input", "pages", {2}),
        ("input", "page_text", {1: "Gen X order", 2: "ALT 8 data 600 V 60 Hz 1800 rpm"}),
    ],
)
def test_shared_chain_requires_verified_occurrence_and_exact_conditions(part, field, value):
    link, fact, assertion, kwargs = example()
    assert shared_chain(link, fact, assertion, **kwargs)["source_pages"] == [1, 2]
    if part == "link":
        link = link.model_copy(update={field: value})
        fact = fact.model_copy(update={"link_sha256": identity_hash(link.model_dump(mode="json"))})
    elif part == "fact":
        fact = fact.model_copy(update={field: value})
    else:
        kwargs[field] = value
    assert shared_chain(link, fact, assertion, **kwargs) is None


def test_competing_rating_and_uncited_calculation_input_are_held():
    link, fact, assertion, kwargs = example()
    other_point = link.point.model_copy(update={"voltage_v": 480})
    competitor = link.model_copy(update={"point": other_point})
    assert unique_applicability([link, competitor], "gen", "alternator") is None
    assert (
        shared_chain(link, fact.model_copy(update={"point": other_point}), assertion, **kwargs)
        is None
    )
    assertion["inputs"] = [{"evidence": [{"page": 2, "anchor": "Unreviewed input"}]}]
    bound = fact.model_copy(update={"assertion_sha256": identity_hash(assertion)})
    assert shared_chain(link, bound, assertion, **kwargs) is None


def test_context_is_guidance_and_marks_unavailable_pages():
    _, _, _, kwargs = example()
    context = context_packet(kwargs["subject"], {1, 2})
    assert context["authority"] == "review_proposal"
    assert context["dependencies"][0]["both_supplied"]
    assert not context["page_roles"]["supporting_pages"][0]["supplied"]
