"""Public views of review candidates and their pinned evidence."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from powerforge_api.schemas.extraction import AssertionCounts
from powerforge_extraction.recognition import RecognitionRegion
from powerforge_extraction.stage_contracts import (
    AdmittedDirectDiscrepancy,
    AttributeLocatorDecision,
    AttributeSupportTrace,
    CalculationInput,
    CanonicalAttributeValue,
    CanonicalOrigin,
    ClaimProposal,
    ClaimSource,
    Disposition,
    OwnerMode,
    ReviewReason,
    SourceSupport,
)

Normalization = Literal["NORMALIZED", "UNRESOLVED"]
CandidateKind = Literal["EQUIPMENT", "ATTRIBUTE"]
GroupId = UUID | Literal["unassigned"]


class CandidateFilters(BaseModel):
    search: str | None = Field(default=None, max_length=200)
    page_id: UUID | None = None
    equipment_type: str | None = Field(default=None, max_length=96)
    normalization: Normalization | None = None
    kind: CandidateKind | None = None
    origin: CanonicalOrigin | None = None
    owner_mode: OwnerMode | None = None
    review_only: bool | None = None
    limit: int | None = Field(default=None, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=512)


class CandidateQuery(CandidateFilters):
    view: Literal["flat", "groups", "members"] = "flat"
    group_id: GroupId | None = None
    candidate_id: UUID | None = None
    equipment_id: UUID | None = None


class CandidateBase(BaseModel):
    id: UUID
    page_id: UUID
    attempt_id: UUID
    evidence_ids: list[UUID]


class ParentEquipment(BaseModel):
    id: UUID
    registry_display_name: str
    tag: str | None


class EquipmentCandidate(CandidateBase):
    kind: Literal["EQUIPMENT"] = "EQUIPMENT"
    display_name: str
    registry_display_name: str
    registry_type: str
    tag: str | None
    parent_equipment: ParentEquipment | None = None
    parent_tag: str | None = None
    parent_evidence_ids: list[UUID] = Field(
        default_factory=list,
        description="Association fragments. Empty when no usable locations were supplied.",
    )


class ProposedOwner(BaseModel):
    equipment_id: UUID
    local_ref: str


class AttributeCandidate(CandidateBase):
    kind: Literal["ATTRIBUTE"] = "ATTRIBUTE"
    attribute_key: str
    attribute_display_name: str
    owner_mode: OwnerMode
    proposed_owners: list[ProposedOwner]
    origin: CanonicalOrigin
    source: ClaimSource | None
    proposal: ClaimProposal | None
    condition: str | None
    disposition: Disposition
    rationale: str | None
    inputs: list[CalculationInput]
    normalization: Normalization
    canonical_value: CanonicalAttributeValue | None
    definition_compatibility: Literal["APPLICABLE", "UNRESOLVED"]
    source_support: SourceSupport
    reconciliation_eligibility: Literal["RECONCILIATION_ELIGIBLE", "REVIEW_ONLY"]
    review_reasons: list[ReviewReason]
    support_trace: AttributeSupportTrace | None
    locator_count: int
    locator_overflow: bool


CandidateItem = Annotated[EquipmentCandidate | AttributeCandidate, Field(discriminator="kind")]


class Group(BaseModel):
    kind: Literal["EQUIPMENT", "UNASSIGNED"]
    group_id: GroupId
    label: str
    tag: str | None
    registry_type: str | None
    page_numbers: list[int]
    matching_candidate_count: int
    matching_attribute_count: int
    matching_identification_count: int
    confirmed: bool = False


class BrowserPage[T](BaseModel):
    items: list[T]
    total: int
    next_cursor: str | None
    previous_cursor: str | None


class GroupsPage(BrowserPage[Group]):
    equipment_total: int
    matching_equipment_total: int
    matching_attribute_total: int
    matching_equipment_by_type: dict[str, int]


class MembersPage(BrowserPage[CandidateItem]):
    group: Group
    identification: EquipmentCandidate | None


class AttributeObservation(AttributeCandidate):
    page_number: int
    locators: tuple[AttributeLocatorDecision, ...]
    calculation_input_locators: tuple[tuple[AttributeLocatorDecision, ...], ...]


class AssertionGroup(BaseModel):
    id: str
    owner_id: UUID | None
    attribute_key: str
    canonical_value: CanonicalAttributeValue | None
    condition: str | None
    origin: CanonicalOrigin
    disposition: Disposition
    assertion_count: int
    page_numbers: list[int]


class AssertionGroupsPage(BrowserPage[AssertionGroup]):
    assertion_count: int


class ReviewQuery(BaseModel):
    limit: int = Field(default=25, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=512)


class ReportedReviewIssue(BaseModel):
    id: str
    owner_id: UUID
    category: Literal["SECONDARY_EQUIPMENT", "INCOMPATIBLE_EQUIPMENT_TYPE", "AMBIGUOUS_OWNERSHIP"]
    detail: str
    page_id: UUID
    page_number: int
    evidence: tuple[AttributeLocatorDecision, ...]


class AttributeConflictIssue(BaseModel):
    id: str
    category: Literal["ATTRIBUTE_CONFLICT"] = "ATTRIBUTE_CONFLICT"
    owner_id: UUID
    attribute_key: str
    disposition: Disposition
    condition: str | None
    context: Literal["MATCHING_CONDITION", "INCOMPLETE_CONTEXT"]
    assertion_count: int
    page_numbers: list[int]


ReviewIssue = Annotated[
    ReportedReviewIssue | AttributeConflictIssue, Field(discriminator="category")
]


class PinnedRunPage(BaseModel):
    document_id: UUID
    page_id: UUID
    page_number: int
    page_image_id: UUID
    processing_run_id: UUID
    prepared_result_id: UUID
    spatial_result_id: UUID
    prepared_manifest_hash: str
    spatial_manifest_hash: str
    force_ocr: bool
    preparation_producer_run_id: UUID
    layout_producer_run_id: UUID
    text_coverage: Literal["UNKNOWN"]
    printed_text_independently_verified: Literal[False] = False
    page_context_hash: str | None
    assertion_counts: AssertionCounts | None = None
    extraction_state: Literal["EXTRACTED", "NO_EQUIPMENT", "FAILED", "CANCELLED", "NOT_COMPLETED"]


class PageDiscrepancy(AdmittedDirectDiscrepancy):
    page_id: UUID
    page_number: int


class DirectTagObservation(BaseModel):
    page_id: UUID
    page_number: int
    evidence: tuple[AttributeLocatorDecision, ...]


class DirectTagGroup(BaseModel):
    tag: str
    observations: list[DirectTagObservation]


class DirectDisplayIdentity(BaseModel):
    owner_id: UUID
    registry_type: str
    status: Literal["CONFIRMED", "EXTRACTED", "MULTIPLE_TAGS", "UNTAGGED"]
    tag: str | None
    tag_groups: list[DirectTagGroup]


class RunSources(BaseModel):
    items: list[PinnedRunPage]
    route: Literal["STANDARD", "DIRECT"] = "STANDARD"
    discrepancies: list[PageDiscrepancy] = Field(default_factory=list)
    direct_identity: DirectDisplayIdentity | None = None


class SignedArtifact(BaseModel):
    id: UUID
    sha256: str
    url: str
    expires_seconds: int


class PinnedPageImage(BaseModel):
    page_image: SignedArtifact
    page_image_width: int
    page_image_height: int


class EvidenceBase(BaseModel):
    id: UUID
    candidate_id: UUID
    role: Literal["EQUIPMENT", "TAG", "PARENT", "ATTRIBUTE", "CALCULATION_INPUT"]
    input_ordinal: int | None
    page_id: UUID
    page_image_id: UUID
    page_image: SignedArtifact
    page_image_width: int
    page_image_height: int
    candidate_source_support: SourceSupport | None


class VisualEvidence(EvidenceBase):
    localization: Literal["VISUAL_REPORTED"] = "VISUAL_REPORTED"
    region: RecognitionRegion


class ReportedPageEvidence(EvidenceBase):
    localization: Literal["PAGE_REPORTED"] = "PAGE_REPORTED"
    page_basis: str


class UnresolvedEvidence(EvidenceBase):
    localization: Literal["UNRESOLVED"] = "UNRESOLVED"
    reason_code: str


EvidenceItem = Annotated[
    VisualEvidence | ReportedPageEvidence | UnresolvedEvidence,
    Field(discriminator="localization"),
]
