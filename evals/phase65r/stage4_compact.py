"""Compact experimental Stage 4 evidence and offline receipt scoring."""

from functools import partial
from typing import Literal

from pydantic import Field, TypeAdapter, model_validator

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
from .stage4_hybrid_contract import EvidenceRole, ShortQuote, TableRef, _project_assertion
from .stage4_hybrid_evaluation import score_recorded
from .stage4_hybrid_evidence import resolve_recorded

SCHEMA_NAME = "stage4_compact_attribute_assertions_v1"


class CompactEvidence(Contract):
    page: int = Field(ge=1)
    roles: list[EvidenceRole] = Field(min_length=1, max_length=6)
    quotation: ShortQuote | None
    context: ShortQuote | None
    region: RecognitionRegion | None
    whole_page_basis: ShortQuote | None
    table_ref: TableRef | None
    heading_axis: Literal["ROW", "COLUMN"] | None

    @model_validator(mode="after")
    def bind_evidence_shape(self):
        if len(self.roles) != len(set(self.roles)):
            raise ValueError("Evidence roles must be distinct")
        if self.heading_axis and ("HEADING" not in self.roles or not self.table_ref):
            raise ValueError("A table axis requires the heading role and a table reference")
        if self.quotation is not None:
            if self.whole_page_basis is not None:
                raise ValueError("A literal quote cannot carry a visual page basis")
        elif (self.region is None) == (self.whole_page_basis is None):
            raise ValueError("Visual evidence requires exactly one spatial basis")
        return self


class CompactInput(ProviderCalculationInput):
    evidence: tuple[CompactEvidence, ...] = Field(max_length=MAX_CITATIONS)


class CompactAssertion(MultiPageAssertion):
    evidence: tuple[CompactEvidence, ...] = Field(max_length=MAX_CITATIONS)
    inputs: tuple[CompactInput, ...] = Field(max_length=8)


class CompactResponse(MultiPageResponse):
    assertions: tuple[CompactAssertion, ...] = Field(max_length=MAX_ATTRIBUTE_ASSERTIONS)


def provider_schema():
    return structured_schema(CompactResponse.model_json_schema(), attribute_constraints=True)


def admit_output(raw, occurrence, pages):
    projector = partial(_project_assertion, adapter=TypeAdapter(CompactEvidence))
    return _admit_output(raw, occurrence, pages, projector, {"bound", "text_pending"})


admit_response = partial(admit_provider_response, output_admission=admit_output)
_OPTIONS = {
    "policy": "D",
    "schema_name": SCHEMA_NAME,
    "admit": admit_response,
    "literal_type": CompactEvidence,
}
resolve_compact = partial(resolve_recorded, **_OPTIONS)
score_compact = partial(score_recorded, **_OPTIONS)
