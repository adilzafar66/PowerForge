"""Source and proposal records for the offline H.9B experiment."""

from typing import Literal

from .contracts import Hint, Page, RegistryType, WireModel

NodeKind = Literal["principal", "component", "assembly", "system", "configuration", "group"]
FieldRole = Literal[
    "manufacturer", "supplier", "assembler", "model", "catalogue", "tag", "position"
]
EdgeKind = Literal[
    "same",
    "distinct",
    "physical_parent",
    "system_member",
    "selected_component",
    "technical_reference",
]
PageRole = Literal["identification", "primary", "selection", "supporting", "topology", "study"]


class Evidence(WireModel):
    id: Hint
    page: Page
    modality: Literal["literal", "visual"]
    text: str
    context: str
    region: list[float] | None


class Identity(WireModel):
    role: FieldRole
    value: str
    evidence: Hint


class Node(WireModel):
    id: Hint
    kind: NodeKind
    registry_type: RegistryType
    scope: Literal["supplied", "reference", "auxiliary", "unresolved"]
    identity: list[Identity]
    evidence: list[Hint]
    quantity: int | None
    position: Hint | None


class Relationship(WireModel):
    id: Hint
    kind: EdgeKind
    source: Hint
    target: Hint
    evidence: list[Hint]
    rationale: str


class Association(WireModel):
    node: Hint
    role: PageRole
    evidence: Hint
    rationale: str


class Coverage(WireModel):
    page: Page
    role: Literal["inventory", "selection", "technical", "other", "uncertain"]
    completeness: Literal["enumerated", "grouped", "not_applicable", "uncertain"]
    depicted_count: int | None
    evidence: list[Hint]


class EngineeringReview(WireModel):
    document_kind: str
    evidence: list[Evidence]
    nodes: list[Node]
    relationships: list[Relationship]
    associations: list[Association]
    coverage: list[Coverage]
    unresolved: list[Hint]


class FocusedRelationship(Relationship):
    counterevidence: list[Hint]


class FocusedUnresolved(WireModel):
    endpoints: list[Hint]
    evidence: list[Hint]
    reason: str


class FocusedReview(WireModel):
    evidence: list[Evidence]
    relationships: list[FocusedRelationship]
    unresolved: list[FocusedUnresolved]
