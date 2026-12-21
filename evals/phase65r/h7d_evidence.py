"""Check source-reviewed evidence chains and score only explicitly mapped paths."""

import re
from decimal import Decimal
from typing import Literal

from pydantic import Field

from powerforge_extraction.identities import identity_hash

from .attribute_coverage import Locator, Record
from .multidocument_scoring import normalize
from .shared_applicability import SourceExpression, _model_in, native_contains, shared_chain


class Prerequisite(Record):
    role: Literal["project_voltage", "project_phase_count", "operating_condition"]
    expression: SourceExpression
    literal: str = Field(min_length=1)
    basis: Literal["selected_project_row", "independently_reviewed_alternative"]


def verify_chain(link, fact, assertion, prerequisites, *, page_text, **binding):
    """Verify source assertions without any expected values or frozen path identifiers."""
    chain = shared_chain(link, fact, assertion, page_text=page_text, **binding)
    if chain is None:
        return None
    needed = {"rated_voltage": "project_voltage", "phase_count": "project_phase_count"}.get(
        fact.attribute
    )
    roles = {review.role for review in prerequisites}
    if len(roles) != len(prerequisites) or (needed is not None and needed not in roles):
        return None
    for review in prerequisites:
        loc = review.expression
        if review.role == needed:
            pattern = (
                r"([0-9]+)\s*V" if needed == "project_voltage" else r"([0-9]+)\s*(?:PH|ph|phase)"
            )
            quantity = re.fullmatch(pattern, review.literal)
            actual = normalize(
                binding["subject"]["equipment_type"],
                fact.attribute,
                assertion["value"],
                assertion["unit"],
            )
            if (
                quantity is None
                or normalize(
                    binding["subject"]["equipment_type"],
                    fact.attribute,
                    Decimal(quantity[1]),
                    "V" if needed == "project_voltage" else None,
                )
                != actual
            ):
                return None
        if (
            loc.page not in binding["pages"]
            or not native_contains(page_text.get(loc.page, ""), loc.text)
            or not native_contains(loc.text, review.literal)
            or (
                review.basis == "independently_reviewed_alternative"
                and not _model_in(loc.text, link.principal_model)
            )
            or (
                review.basis == "selected_project_row"
                and (
                    loc.page != link.project_selection.page
                    or not native_contains(link.project_selection.text, loc.text)
                )
            )
        ):
            return None
    witnesses = {
        "selection": [link.project_selection, link.component_selection],
        "component": [link.component_heading],
        "operating": link.operating_evidence,
        "local": fact.expressions,
    }
    witnesses.update({review.role: [review.expression] for review in prerequisites})
    return chain | {
        "source_pages": sorted({loc.page for locs in witnesses.values() for loc in locs}),
        "review_authority": "independent_source_review",
        "witnesses": {
            role: [item.model_dump(mode="json") for item in locs]
            for role, locs in witnesses.items()
        },
    }


class PathWitness(Record):
    locator: Locator
    source_role: str
    witness_sha256: str
    rationale: str = Field(min_length=1)


class ReviewedPath(Record):
    assertion_sha256: str
    chain_sha256: str
    path_sha256: str
    facts: list[PathWitness]
    prerequisites: list[PathWitness]


def supported_shared_path(field, chain, review):
    """Compare specific reviewed fact/prerequisite locators after source verification."""
    if (
        review.chain_sha256 != identity_hash(chain)
        or review.assertion_sha256 != chain["attribute_evidence"]["assertion_sha256"]
    ):
        return False
    matched = [
        p for p in field.paths if identity_hash(p.model_dump(mode="json")) == review.path_sha256
    ]
    if len(matched) != 1:
        return False
    path = matched[0]
    required_role = {"rated_voltage": "project_voltage", "phase_count": "project_phase_count"}.get(
        field.key
    )
    if required_role is not None and not any(
        item.source_role == required_role for item in review.facts + review.prerequisites
    ):
        return False
    for role, required, provided in (
        ("fact", path.facts, review.facts),
        ("prerequisite", path.prerequisites, review.prerequisites),
    ):
        if [item.locator for item in provided] != required:
            return False
        for item in provided:
            if role == "fact" and item.source_role not in {
                "local",
                "project_voltage",
                "project_phase_count",
            }:
                return False
            if role == "prerequisite" and item.source_role == "local":
                return False
            if not any(
                evidence["page"] == item.locator.page
                and identity_hash(evidence) == item.witness_sha256
                for evidence in chain["witnesses"].get(item.source_role, [])
            ):
                return False
    return True


def proposed_ancestors(subjects, child_id):
    """Follow only links present in the AI review and fail closed on cycles."""
    path = []
    seen = {child_id}
    while (parent := subjects.get(child_id, {}).get("parent_subject_id")) is not None:
        if parent in seen or parent not in subjects:
            return ()
        path.append(parent)
        seen.add(parent)
        child_id = parent
    return tuple(path)
