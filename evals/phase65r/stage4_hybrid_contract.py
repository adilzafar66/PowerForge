"""Opt-in Stage 4 provider contract with independently reviewable evidence roles."""

from functools import partial
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, TypeAdapter, ValidationError, model_validator

from powerforge_extraction.extraction_profile import structured_schema
from powerforge_extraction.recognition import RecognitionRegion
from powerforge_extraction.stage_contracts import MAX_ATTRIBUTE_ASSERTIONS, MAX_CITATIONS, Contract

from .stage4_contract import (
    MultiPageAssertion,
    MultiPageResponse,
    ProviderCalculationInput,
    _admit_output,
    admit_provider_response,
)

ShortQuote = Annotated[str, StringConstraints(min_length=1, max_length=240, pattern=r"\S")]
TableRef = Annotated[
    str, StringConstraints(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
]
EvidenceRole = Literal[
    "VALUE", "HEADING", "SELECTION", "CONDITION", "OWNERSHIP", "CALCULATION_INPUT"
]


class EvidenceContext(Contract):
    page: int = Field(ge=1)
    role: EvidenceRole
    context: ShortQuote | None
    table_ref: TableRef | None
    heading_axis: Literal["ROW", "COLUMN"] | None

    @model_validator(mode="after")
    def heading_binds_axis(self):
        if self.heading_axis and (self.role != "HEADING" or not self.table_ref):
            raise ValueError("A table axis must identify a heading and its table")
        return self


class LiteralEvidence(EvidenceContext):
    representation: Literal["LITERAL"]
    quotation: ShortQuote
    region: RecognitionRegion | None
    whole_page_basis: None


class VisualRegionEvidence(EvidenceContext):
    representation: Literal["VISUAL"]
    quotation: None
    region: RecognitionRegion
    whole_page_basis: None


class VisualPageEvidence(EvidenceContext):
    representation: Literal["VISUAL"]
    quotation: None
    region: None
    whole_page_basis: ShortQuote


HybridEvidence = LiteralEvidence | VisualRegionEvidence | VisualPageEvidence
EVIDENCE = TypeAdapter(HybridEvidence)


class HybridInput(ProviderCalculationInput):
    evidence: tuple[HybridEvidence, ...] = Field(max_length=MAX_CITATIONS)


class HybridAssertion(MultiPageAssertion):
    evidence: tuple[HybridEvidence, ...] = Field(max_length=MAX_CITATIONS)
    inputs: tuple[HybridInput, ...] = Field(max_length=8)


class HybridResponse(MultiPageResponse):
    assertions: tuple[HybridAssertion, ...] = Field(max_length=MAX_ATTRIBUTE_ASSERTIONS)


def provider_schema():
    return structured_schema(HybridResponse.model_json_schema(), attribute_constraints=True)


def evidence_roles(item):
    return item["roles"] if "roles" in item else (item["role"],)


def _project_evidence(entries, pages, path, adapter):
    projected, bindings = [], []
    calculation = path[0] == "inputs"
    for i, item in enumerate(entries):
        page = item.get("page") if isinstance(item, dict) else None
        binding = {
            "path": [*path, i],
            "page": page if type(page) is int else None,
            "reported": None,
        }
        try:
            evidence = adapter.validate_python(item)
        except ValidationError:
            binding["status"] = "invalid_hybrid_evidence"
        else:
            binding["reported"] = evidence.model_dump(mode="json")
            binding["reported"].setdefault(
                "representation", "LITERAL" if evidence.quotation is not None else "VISUAL"
            )
            roles = evidence_roles(binding["reported"])
            if evidence.page not in pages:
                binding["status"] = "page_out_of_scope"
            elif (calculation and "VALUE" in roles) or (
                not calculation and "CALCULATION_INPUT" in roles
            ):
                binding["status"] = "role_path_mismatch"
            elif evidence.region is None and evidence.whole_page_basis is None:
                binding["status"] = "text_pending"
            else:
                binding["status"] = "bound"
        projected.append(
            evidence.model_dump(include={"region", "whole_page_basis"}, mode="json")
            if binding["status"] == "bound"
            else None
        )
        bindings.append(binding)
    return projected, bindings


def _project_assertion(raw, pages, *, adapter=EVIDENCE):
    if not isinstance(raw, dict):
        return raw, []
    item, bindings = dict(raw), []
    if isinstance(item.get("evidence"), list):
        item["evidence"], bindings = _project_evidence(
            item["evidence"], pages, ("evidence",), adapter
        )
    if isinstance(item.get("inputs"), list):
        inputs = []
        for i, term in enumerate(item["inputs"]):
            if isinstance(term, dict) and isinstance(term.get("evidence"), list):
                locators, decisions = _project_evidence(
                    term["evidence"], pages, ("inputs", i, "evidence"), adapter
                )
                term = term | {"evidence": locators}
                bindings.extend(decisions)
            inputs.append(term)
        item["inputs"] = inputs
    return item, bindings


def admit_output(raw, occurrence, pages):
    return _admit_output(raw, occurrence, pages, _project_assertion, {"bound", "text_pending"})


admit_response = partial(admit_provider_response, output_admission=admit_output)
