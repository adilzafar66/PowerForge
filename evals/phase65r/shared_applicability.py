"""Experimental carry-forward context and source-bound shared applicability."""

import re
from typing import Literal

from pydantic import Field, field_validator

from powerforge_extraction.identities import identity_hash

from .attribute_coverage import Locator, Record
from .direct_review_contract import IN_SCOPE, PAGE_ROUTES, ReviewSubject


def context_packet(subject, supplied_pages, parent=None):
    """Carry forward admitted review proposals with their request-availability status."""
    subject = ReviewSubject.model_validate(subject)
    if subject.granularity != "occurrence" or subject.scope not in IN_SCOPE:
        raise ValueError("Context requires an admitted individual occurrence")
    if not supplied_pages or not set(supplied_pages) <= {
        loc.page for route in PAGE_ROUTES for loc in getattr(subject, route)
    }:
        raise ValueError("Unbound extraction page bundle")
    if parent is not None:
        parent = ReviewSubject.model_validate(parent)
        if parent.subject_id != subject.parent_subject_id:
            raise ValueError("Different parent from the admitted parent proposal")
    roles = {
        role: [
            loc.model_dump() | {"supplied": loc.page in supplied_pages}
            for loc in getattr(subject, role)
        ]
        for role in PAGE_ROUTES
    }
    return {
        "authority": "review_proposal",
        "subject_id": subject.subject_id,
        "equipment_type": subject.equipment_type,
        "description": subject.description,
        "identity_proposal": {
            "tag": subject.tag,
            "model": subject.model,
            "distinguishing_identity": subject.distinguishing_identity,
        },
        "parent_proposal": None
        if parent is None
        else {
            "subject_id": parent.subject_id,
            "equipment_type": parent.equipment_type,
            "tag": parent.tag,
            "model": parent.model,
            "description": parent.description,
        },
        "unresolved_parent_ref": subject.parent_subject_id if parent is None else None,
        "page_roles": roles,
        "dependencies": [
            dep.model_dump() | {"both_supplied": {dep.source, dep.target} <= set(supplied_pages)}
            for dep in subject.dependencies
        ],
        "unresolved": [item.model_dump() for item in subject.unresolved],
    }


class SourceExpression(Locator):
    text: str = Field(min_length=1)

    @field_validator("text")
    @classmethod
    def nonblank_expression(cls, value):
        if not value.strip():
            raise ValueError("Source expression must be nonblank")
        return value


class OperatingPoint(Record):
    voltage_v: int = Field(gt=0)
    frequency_hz: int = Field(gt=0)
    base_kva: int = Field(gt=0)
    configuration: str = Field(min_length=1)
    duty: str = Field(min_length=1)


class ApplicableComponent(Record):
    source_sha256: str
    review_response_sha256: str
    review_subject_sha256: str
    subject_id: str
    principal_model: str = Field(min_length=1)
    component_kind: str = Field(min_length=1)
    component_model: str = Field(min_length=1)
    point: OperatingPoint
    project_selection: SourceExpression
    component_selection: SourceExpression
    component_heading: SourceExpression
    operating_evidence: list[SourceExpression] = Field(min_length=1)
    disposition: Literal["verified_selected", "alternative", "ambiguous", "conflict"]
    rationale: str = Field(min_length=1)


class AttributeEvidence(Record):
    """Independent local fact review. Conditions include table axes and all inputs."""

    link_sha256: str
    source_sha256: str
    request_sha256: str
    response_sha256: str
    assertion_sha256: str
    attribute: str
    subject_id: str
    value_owner: Literal["principal", "selected_component", "sibling", "unknown"]
    component_model: str
    point: OperatingPoint
    expressions: list[SourceExpression] = Field(min_length=1)
    conditions_verified: bool
    # Exact identities of the as-admitted calculation inputs after source review.
    verified_input_sha256: list[str] = Field(default_factory=list)
    rationale: str = Field(min_length=1)


def _text(value):
    return " ".join(value.split())


def native_contains(source, quote):
    """Match literal engineering expressions without accepting embedded token fragments."""
    source, quote = (_text(value).replace("−", "-").replace("µ", "μ") for value in (source, quote))
    if not quote:
        return False
    for match in re.finditer(re.escape(quote), source):
        start, end = match.span()
        before, after = source[:start], source[end:]
        if re.search(r"[\w]$|[\w][.,/+:\-]$|[<>≤≥±+\-]\s*$", before):
            continue
        if re.match(r"[\w%‰°×^⁰¹²³⁴⁵⁶⁷⁸⁹]|[.,/+:\-][\w]|\s*[%‰^]", after):
            continue
        if re.match(r"\d{3}(?!\d)", quote) and re.search(r"(?<![\w.,])\d{1,3} $", before):
            continue
        return True
    return False


def _native_expression(expression, page_text):
    return native_contains(page_text.get(expression.page, ""), expression.text)


def _model_in(expression, model):
    if not model.strip():
        return False
    token = r"\s*".join(re.escape(piece) for piece in model.split())
    return bool(re.search(r"(?<![\w.-])" + token + r"(?![\w.-])", expression))


def unique_applicability(links, subject_id, component_kind):
    choices = [
        link
        for link in links
        if (link.subject_id, link.component_kind) == (subject_id, component_kind)
        and link.disposition != "alternative"
    ]
    if len(choices) != 1 or choices[0].disposition != "verified_selected":
        return None
    return choices[0]


def shared_chain(
    link,
    fact,
    assertion,
    *,
    source_sha256,
    review_response_sha256,
    request_sha256,
    response_sha256,
    subject,
    pages,
    page_text,
):
    """Compose preverified source findings without taking any reference or expected value."""
    citations = {(item["page"], item["anchor"]) for item in assertion["evidence"]}
    inputs = assertion.get("inputs", [])
    all_citations = citations | {
        (loc["page"], loc["anchor"]) for item in inputs for loc in item["evidence"]
    }
    source_locators = {(loc.page, loc.anchor) for loc in fact.expressions}
    link_expressions = [
        link.project_selection,
        link.component_selection,
        link.component_heading,
        *link.operating_evidence,
    ]
    if (
        link.disposition != "verified_selected"
        or link.source_sha256 != source_sha256
        or link.review_response_sha256 != review_response_sha256
        or link.review_subject_sha256 != identity_hash(subject)
        or link.subject_id != subject["subject_id"]
        or (fact.source_sha256, fact.request_sha256, fact.response_sha256)
        != (source_sha256, request_sha256, response_sha256)
        or fact.link_sha256 != identity_hash(link.model_dump(mode="json"))
        or fact.assertion_sha256 != identity_hash(assertion)
        or fact.subject_id != link.subject_id
        or fact.attribute != assertion["attribute"]
        or fact.attribute in {"manufacturer", "model", "catalog_number"}
        or not _model_in(link.project_selection.text, link.principal_model)
        or not _model_in(link.component_selection.text, link.component_model)
        or not _model_in(link.component_heading.text, link.component_model)
        or assertion["value"] is None
        or fact.value_owner != "selected_component"
        or fact.component_model != link.component_model
        or fact.point != link.point
        or not fact.conditions_verified
        or link.project_selection.page != link.component_selection.page
        or link.component_heading.page == link.project_selection.page
        or not {loc.page for loc in link_expressions + fact.expressions} <= pages
        or not all(
            _native_expression(loc, page_text) for loc in link_expressions + fact.expressions
        )
        or not source_locators <= all_citations
        or not source_locators & citations
        or not {loc.page for loc in fact.expressions} == {link.component_heading.page}
        or set(fact.verified_input_sha256) != {identity_hash(item) for item in inputs}
        or len(fact.verified_input_sha256) != len(inputs)
        or any(
            not any((loc["page"], loc["anchor"]) in source_locators for loc in item["evidence"])
            for item in inputs
        )
    ):
        return None
    return {
        "link_sha256": fact.link_sha256,
        "source_pages": sorted(
            {loc.page for loc in link_expressions} | {loc.page for loc in fact.expressions}
        ),
        "attribute_evidence": fact.model_dump(mode="json"),
        "basis": "verified_selection_plus_local_fact",
    }
