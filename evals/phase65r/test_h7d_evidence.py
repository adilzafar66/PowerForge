import pytest
from evals.phase65r.h7d_evidence import (
    Prerequisite,
    proposed_ancestors,
    verify_chain,
)
from evals.phase65r.shared_applicability import SourceExpression, native_contains
from evals.phase65r.test_shared_applicability import example
from pydantic import ValidationError

from powerforge_extraction.identities import identity_hash


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        ("1800 rpm", "800 rpm"),
        ("1 800 rpm", "800 rpm"),
        ("11800 rpm", "1800 rpm"),
        ("1600 V", "600 V"),
        ("−1800 rpm", "1800 rpm"),
        ("0,80", "80"),
        ("10 mW", "10 MW"),
        ("0.80 %", "0.80"),
        ("A-LSA49.3L9", "LSA49.3L9"),
        ("LSA49.3L9-4", "LSA49.3L9"),
        ("3×10³", "10"),
        ("any", "  "),
    ],
)
def test_native_expression_rejects_partial_engineering_tokens(source, quote):
    assert not native_contains(source, quote)


def test_source_expression_keeps_notation_and_whitespace_safe():
    with pytest.raises(ValidationError, match="nonblank"):
        SourceExpression(page=1, anchor="Rating", text="   ")
    assert native_contains("Speed: \n 1800 rpm.", "1800 rpm")
    assert native_contains("Temperature (−20 °C).", "-20 °C")


@pytest.mark.parametrize(
    ("attribute", "value", "unit", "role", "literal"),
    [
        ("rated_voltage", 600, "V", "project_voltage", "600V"),
        ("phase_count", 3, None, "project_phase_count", "3PH"),
    ],
)
def test_project_fact_cannot_be_replaced_by_component_page_membership(
    attribute, value, unit, role, literal
):
    link, fact, assertion, kwargs = example()
    kwargs["page_text"][1] = "Gen X order 600V 3PH: ALT 8 selected"
    assertion.update(attribute=attribute, value=value, unit=unit)
    fact = fact.model_copy(
        update={"attribute": attribute, "assertion_sha256": identity_hash(assertion)}
    )
    project = SourceExpression(page=1, anchor="Order", text="Gen X order 600V 3PH")
    complete = link.model_copy(update={"project_selection": project})
    fact = fact.model_copy(update={"link_sha256": identity_hash(complete.model_dump(mode="json"))})
    prerequisite = Prerequisite(
        role=role, expression=project, literal=literal, basis="selected_project_row"
    )
    assert verify_chain(complete, fact, assertion, [prerequisite], **kwargs)
    assert verify_chain(complete, fact, assertion, [], **kwargs) is None
    shortened = complete.model_copy(
        update={"project_selection": project.model_copy(update={"text": "Gen X order"})}
    )
    rebound = fact.model_copy(
        update={"link_sha256": identity_hash(shortened.model_dump(mode="json"))}
    )
    assert verify_chain(shortened, rebound, assertion, [prerequisite], **kwargs) is None
    alternative = prerequisite.model_copy(
        update={
            "basis": "independently_reviewed_alternative",
            "expression": project.model_copy(update={"text": f"Sibling order {literal}"}),
        }
    )
    kwargs["page_text"][1] += f" Sibling order {literal}"
    assert verify_chain(shortened, rebound, assertion, [alternative], **kwargs) is None
    kwargs["page_text"][1] += f" Gen X supplementary selection {literal}"
    verified = alternative.model_copy(
        update={
            "expression": project.model_copy(
                update={"text": f"Gen X supplementary selection {literal}"}
            )
        }
    )
    assert verify_chain(shortened, rebound, assertion, [verified], **kwargs)


def test_relationship_recovery_requires_real_ai_ancestors():
    subjects = {
        "child": {"parent_subject_id": "cabinet"},
        "cabinet": {"parent_subject_id": None},
        "system": {"parent_subject_id": None},
    }
    assert proposed_ancestors(subjects, "child") == ("cabinet",)
    subjects["cabinet"]["parent_subject_id"] = "system"
    assert proposed_ancestors(subjects, "child") == ("cabinet", "system")
    subjects["system"]["parent_subject_id"] = "child"
    assert proposed_ancestors(subjects, "child") == ()
