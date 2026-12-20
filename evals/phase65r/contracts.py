"""Provider wire contracts and validation for the isolated Phase 6.5R experiment."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from powerforge_document_classification.decision import WRITABLE_DOCUMENT_TYPES
from powerforge_engineering_model.enums import EquipmentType

DocumentType = Literal[tuple(sorted(WRITABLE_DOCUMENT_TYPES))]
PageType = Literal[
    tuple(sorted(WRITABLE_DOCUMENT_TYPES - {"MIXED_DOCUMENT"}))
    + (
        "COVER",
        "CONTENTS",
        "DIVIDER",
        "CONTINUATION",
        "SCHEMATIC",
        "WIRING_DIAGRAM",
    )
]
RegistryType = Literal[tuple(equipment.value for equipment in EquipmentType) + ("OTHER",)]
Page = Annotated[int, Field(ge=1)]
Reason = Annotated[str, Field(min_length=1, max_length=112, pattern=r"\S")]
Hint = Annotated[str, Field(min_length=1, max_length=48, pattern=r"\S")]
Role = Literal[
    "identification", "support", "topology", "study", "navigation", "irrelevant", "uncertain"
]
Use = Literal["recognition", "support", "topology", "study", "navigation", "exclusion", "review"]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class TypeHint(WireModel):
    type: RegistryType
    other_label: Hint | None
    subtype: Literal["SWITCHGEAR", "SWITCHBOARD", "PANELBOARD", "MCC", "JUNCTION_BOX"] | None
    context: Literal["supply_candidate", "reference", "catalogue_alternative"]

    @model_validator(mode="after")
    def check_type(self) -> Self:
        if (self.type == "OTHER") != (self.other_label is not None):
            raise ValueError("Only OTHER requires an equipment label")
        if self.subtype is not None and self.type != "BUS":
            raise ValueError("Only BUS permits an assembly subtype")
        return self


class Anchor(WireModel):
    kind: Literal["tag", "model", "feature", "drawing", "section", "continuation", "other"]
    text: Hint


class AnalysisPage(WireModel):
    page: Page
    page_type: PageType
    relevance: Literal["relevant", "irrelevant", "uncertain"]
    roles: Annotated[list[Role], Field(min_length=1, max_length=7)]
    equipment: Annotated[list[TypeHint], Field(max_length=6)]
    references: Annotated[list[Anchor], Field(max_length=8)]
    section_hint: Hint | None
    continuation_hint: Hint | None
    uncertainty_reasons: Annotated[list[Reason], Field(max_length=3)]
    relevance_reason: Reason

    @model_validator(mode="after")
    def check_roles(self) -> Self:
        roles = set(self.roles)
        if len(roles) != len(self.roles):
            raise ValueError("Roles must be unique")
        if self.relevance == "irrelevant" and not roles <= {"irrelevant", "navigation"}:
            raise ValueError("Irrelevance cannot coexist with engineering or uncertainty roles")
        if "irrelevant" in roles and self.relevance != "irrelevant":
            raise ValueError("Irrelevant role requires irrelevant relevance")
        if self.relevance == "relevant" and not roles.intersection(
            {"identification", "support", "topology", "study"}
        ):
            raise ValueError("Relevant pages require an engineering role")
        if self.relevance == "irrelevant" and (
            self.uncertainty_reasons
            or any(item.context == "supply_candidate" for item in self.equipment)
        ):
            raise ValueError("An uncertain or possible supply page cannot be irrelevant")
        if (self.relevance == "uncertain" or "uncertain" in roles) and not self.uncertainty_reasons:
            raise ValueError("Explain uncertainty")
        return self


class PageAnalysis(WireModel):
    pages: Annotated[list[AnalysisPage], Field(min_length=1, max_length=20)]


class AttributeEvidence(WireModel):
    basis: Literal["direct", "selection_dependent", "corroborating", "uncertain"]
    equipment_type: RegistryType | None
    field_family: Literal["identity", "configuration", "rating", "impedance", "protection", "other"]
    anchor: Hint


class AttributeAnalysisPage(AnalysisPage):
    attribute_evidence: Annotated[list[AttributeEvidence], Field(max_length=2)]

    @model_validator(mode="after")
    def check_attribute_evidence(self) -> Self:
        if self.attribute_evidence and self.relevance == "irrelevant":
            raise ValueError("Irrelevant pages cannot claim attribute evidence")
        return self


class AttributePageAnalysis(WireModel):
    pages: Annotated[list[AttributeAnalysisPage], Field(min_length=1, max_length=20)]


ExactText = Annotated[str, Field(min_length=1, max_length=96, pattern=r"\S")]


class EvidenceAnchor(Anchor):
    text: ExactText


class SelectionMark(WireModel):
    kind: Literal["arrow", "highlight", "box", "check", "other"]
    row: ExactText | None
    column: ExactText | None


class EngineeringEvidence(WireModel):
    kind: Literal["identity", "selection", "attribute", "support", "topology", "study"]
    basis: Literal["direct", "selection_dependent", "corroborating", "uncertain"]
    scope: Literal[
        "project", "catalogue_alternative", "default", "reference", "auxiliary", "unknown"
    ]
    equipment_type: RegistryType | None
    field_family: (
        Literal[
            "identity",
            "configuration",
            "rating",
            "impedance",
            "protection",
            "topology",
            "operating_condition",
            "other",
        ]
        | None
    )
    anchor: Reason
    identifier: ExactText | None
    mark: SelectionMark | None
    condition: ExactText | None
    dependency: ExactText | None


class EvidencePage(AnalysisPage):
    references: Annotated[list[EvidenceAnchor], Field(max_length=12)]
    engineering_evidence: Annotated[list[EngineeringEvidence], Field(max_length=5)]
    evidence_overflow: bool

    @model_validator(mode="after")
    def check_engineering_evidence(self) -> Self:
        if self.relevance == "irrelevant" and (self.evidence_overflow or self.engineering_evidence):
            raise ValueError("Pages with engineering evidence or overflow cannot be irrelevant")
        return self


class AdmittedEvidencePage(EvidencePage):
    # A quarantined slot remains addressable by its original cue ordinal.
    engineering_evidence: Annotated[list[EngineeringEvidence | None], Field(max_length=5)]


class EvidencePageAnalysis(WireModel):
    pages: Annotated[list[EvidencePage], Field(min_length=1, max_length=20)]


class Span(WireModel):
    first: Page
    last: Page


class Scoped(WireModel):
    pages: Annotated[list[Span], Field(min_length=1, max_length=24)]


class Section(Scoped):
    section_id: Hint
    label: Hint
    type: PageType


class Advisory(Scoped):
    equipment: TypeHint


class PageUses(Scoped):
    uses: Annotated[list[Use], Field(min_length=1, max_length=7)]
    reason: Reason


class Unresolved(Scoped):
    reason: Reason


class AttributeUnresolved(Unresolved):
    awaiting_selection_hint: Annotated[int, Field(ge=1, le=2)] | None

    @model_validator(mode="after")
    def check_hint_scope(self) -> Self:
        if self.awaiting_selection_hint is not None and (
            len(self.pages) != 1 or self.pages[0].first != self.pages[0].last
        ):
            raise ValueError("A pending selection must reference a single page and hint")
        return self


class Relationship(WireModel):
    source: Page
    target: Page
    kind: Literal[
        "continuation",
        "shared_identifier",
        "bom_to_diagram",
        "selection_to_reference",
        "possible_alternate_representation",
    ]
    reason: Reason


class AttributeCandidate(WireModel):
    page: Page
    hint: Annotated[int, Field(ge=1, le=2)]
    selection_page: Page | None
    reason: Reason


AttributeCandidates = Annotated[list[AttributeCandidate], Field(max_length=40)]


class ConsolidationComponents(WireModel):
    equipment: Annotated[list[Advisory], Field(max_length=32)]
    sections: Annotated[list[Section], Field(max_length=24)]
    relationships: Annotated[list[Relationship], Field(max_length=32)]
    uses: Annotated[list[PageUses], Field(max_length=40)]
    unresolved: Annotated[list[Unresolved], Field(max_length=24)]


class DocumentConsolidation(ConsolidationComponents):
    document_type: DocumentType

    def check_scope(self, allowed: tuple[int, ...]) -> None:
        if len({item.section_id for item in self.sections}) != len(self.sections):
            raise ValueError("Section IDs must be unique within a response")
        if len({(link.kind, link.source, link.target) for link in self.relationships}) != len(
            self.relationships
        ):
            raise ValueError("Duplicate relationship")
        for item in (
            *self.equipment,
            *self.sections,
            *self.uses,
            *self.unresolved,
            *self.relationships,
        ):
            check_component(item, allowed)


class AdmittedConsolidation(ConsolidationComponents):
    # Null denotes a quarantined or absent classification in the local projection only.
    document_type: DocumentType | None


class AttributeConsolidation(DocumentConsolidation):
    unresolved: Annotated[list[AttributeUnresolved], Field(max_length=24)]
    attribute_candidates: AttributeCandidates

    def check_scope(self, allowed: tuple[int, ...]) -> None:
        super().check_scope(allowed)
        if len({(item.page, item.hint) for item in self.attribute_candidates}) != len(
            self.attribute_candidates
        ):
            raise ValueError("Duplicate attribute candidate")
        for item in self.attribute_candidates:
            check_component(item, allowed)


class AdmittedAttributeConsolidation(AdmittedConsolidation):
    unresolved: Annotated[list[AttributeUnresolved], Field(max_length=24)]
    attribute_candidates: AttributeCandidates


def check_component(
    item: Scoped | Relationship | AttributeCandidate, allowed: tuple[int, ...]
) -> None:
    first, last = allowed[0], allowed[-1]
    if isinstance(item, AttributeCandidate):
        if item.page not in allowed or (
            item.selection_page is not None
            and (item.selection_page == item.page or item.selection_page not in allowed)
        ):
            raise ValueError("Attribute candidate and distinct selection page must be in scope")
        return
    if isinstance(item, Relationship):
        if (
            item.source == item.target
            or not first <= item.source <= last
            or not first <= item.target <= last
        ):
            raise ValueError("Relationship endpoints must be distinct and within the scope")
        return
    previous = first - 1
    for span in item.pages:
        if not previous < span.first <= span.last <= last:
            raise ValueError("Page spans must be ordered, disjoint and inside the scope")
        previous = span.last
    if isinstance(item, PageUses):
        if len(set(item.uses)) != len(item.uses):
            raise ValueError("Proposed uses must be unique")
        if "exclusion" in item.uses and item.uses != ["exclusion"]:
            raise ValueError("Exclusion cannot share a use record")


def provider_schema(model: type[WireModel]) -> dict:
    """Put supported, mutually exclusive alternatives below the closed root object."""
    schema = model.model_json_schema()
    definitions = schema["$defs"]
    equipment = definitions["TypeHint"]
    fields = equipment["properties"]

    def equipment_alternatives(context: dict) -> dict:
        return {
            "anyOf": [
                equipment
                | {
                    "properties": fields
                    | {
                        "type": {"type": "string", "enum": types},
                        "other_label": label,
                        "subtype": subtype,
                        "context": context,
                    }
                }
                for types, label, subtype in (
                    (["BUS"], {"type": "null"}, fields["subtype"]),
                    (["OTHER"], fields["other_label"]["anyOf"][0], {"type": "null"}),
                    (
                        [name for name in fields["type"]["enum"] if name not in {"BUS", "OTHER"}],
                        {"type": "null"},
                        {"type": "null"},
                    ),
                )
            ]
        }

    definitions["TypeHint"] = equipment_alternatives(fields["context"])
    if model in (PageAnalysis, AttributePageAnalysis, EvidencePageAnalysis):
        page_name = {
            PageAnalysis: "AnalysisPage",
            AttributePageAnalysis: "AttributeAnalysisPage",
            EvidencePageAnalysis: "EvidencePage",
        }[model]
        contexts = [name for name in fields["context"]["enum"] if name != "supply_candidate"]
        definitions["NonSupplyTypeHint"] = equipment_alternatives(
            {"type": "string", "enum": contexts}
        )
        page = definitions[page_name]
        props = page["properties"]
        roles = props["roles"]["items"]["enum"]
        definitions[page_name] = {
            "anyOf": [
                page
                | {
                    "properties": props
                    | {
                        "relevance": {"type": "string", "enum": [relevance]},
                        "roles": props["roles"] | {"items": {"type": "string", "enum": allowed}},
                        **constraints,
                    }
                }
                for relevance, allowed, constraints in (
                    ("relevant", [role for role in roles if role != "irrelevant"], {}),
                    (
                        "uncertain",
                        [role for role in roles if role != "irrelevant"],
                        {"uncertainty_reasons": props["uncertainty_reasons"] | {"minItems": 1}},
                    ),
                    (
                        "irrelevant",
                        ["irrelevant", "navigation"],
                        {
                            "uncertainty_reasons": props["uncertainty_reasons"] | {"maxItems": 0},
                            "equipment": props["equipment"]
                            | {
                                "items": {"$ref": "#/$defs/NonSupplyTypeHint"},
                            },
                            **(
                                {
                                    "attribute_evidence": props["attribute_evidence"]
                                    | {"maxItems": 0}
                                }
                                if model is AttributePageAnalysis
                                else {}
                            ),
                            **(
                                {
                                    "engineering_evidence": props["engineering_evidence"]
                                    | {"maxItems": 0},
                                    "evidence_overflow": {"type": "boolean", "enum": [False]},
                                }
                                if model is EvidencePageAnalysis
                                else {}
                            ),
                        },
                    ),
                )
            ]
        }

    def strip_titles(node):
        if isinstance(node, list):
            return [strip_titles(item) for item in node]
        if isinstance(node, dict):
            return {key: strip_titles(value) for key, value in node.items() if key != "title"}
        return node

    return strip_titles(schema)


def numbers(spans: list[Span]):
    for span in spans:
        yield from range(span.first, span.last + 1)
