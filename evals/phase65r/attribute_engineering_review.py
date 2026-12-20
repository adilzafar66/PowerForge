"""Score an independently adjudicated interpretation alongside a frozen reference."""

from pydantic import Field

from powerforge_extraction.identities import identity_hash

from .attribute_coverage import EvidencePath, Locator, Record, classify, score
from .ledger import read_json


class CatalogueLookup(Record):
    occurrence_id: str
    attribute_keys: list[str] = Field(min_length=1)
    supplied_code: str = Field(min_length=1)
    row_code: str = Field(min_length=1)
    matching_rows: int = Field(ge=1)
    supplied_selection: Locator
    row: Locator
    heading: Locator
    rationale: str = Field(min_length=1)


class CatalogueDecoding(Record):
    occurrence_id: str
    field: str
    supplied_code: str = Field(min_length=1)
    decoded_value: str = Field(min_length=1)
    supplied_selection: Locator
    numbering_table: Locator
    rationale: str = Field(min_length=1)


class ProvenanceRequirement(Record):
    occurrence_id: str
    field: str
    evidence: Locator
    rationale: str = Field(min_length=1)


class EngineeringReview(Record):
    frozen_identity: str
    lookups: list[CatalogueLookup]
    decodings: list[CatalogueDecoding]
    provenance: list[ProvenanceRequirement]


def load_engineering_review(path):
    stored = read_json(path)
    if identity_hash(stored["review"]) != stored["identity"]:
        raise ValueError("Engineering interpretation fingerprint mismatch")
    return EngineeringReview.model_validate(stored["review"])


def reviewed_reference(reference, review):
    """Apply reviewed paths while retaining values, unresolved fields and project marks."""
    if identity_hash(reference.model_dump()) != review.frozen_identity:
        raise ValueError("Engineering interpretation must bind the frozen reference")

    occurrences = {occurrence.id: occurrence for occurrence in reference.occurrences}
    fields = {
        (occurrence.id, claim.key): claim
        for occurrence in reference.occurrences
        for claim in occurrence.attributes
    }
    paths = {}
    provenance = {}

    def require_selected_code(occurrence_id, supplied_code, selection):
        selected = fields.get((occurrence_id, "catalog_number"))
        if (
            selected is None
            or selected.value != supplied_code
            or selection not in occurrences[occurrence_id].project_anchors
            or not any(
                path.basis == "explicit" and selection in path.facts for path in selected.paths
            )
        ):
            raise ValueError("Catalogue evidence must bind the exact frozen project selection")

    def add_path(key, path):
        if key not in fields:
            raise ValueError("Engineering interpretation cannot change the frozen denominator")
        if any(loc.page > reference.page_count for loc in path.facts + path.prerequisites):
            raise ValueError("Engineering evidence lies outside the frozen source")
        paths.setdefault(key, []).append(path)

    for item in review.lookups:
        require_selected_code(item.occurrence_id, item.supplied_code, item.supplied_selection)
        if (
            item.row_code != item.supplied_code
            or item.matching_rows != 1
            or item.heading.page != item.row.page
        ):
            raise ValueError("Require one exact row and its applicable catalogue heading")
        if len(set(item.attribute_keys)) != len(item.attribute_keys):
            raise ValueError("Duplicate field in catalogue lookup")
        for field in item.attribute_keys:
            add_path(
                (item.occurrence_id, field),
                EvidencePath(
                    basis="recoverable",
                    facts=[item.row],
                    prerequisites=[item.supplied_selection, item.heading],
                    rationale=item.rationale,
                ),
            )
    for item in review.decodings:
        require_selected_code(item.occurrence_id, item.supplied_code, item.supplied_selection)
        key = item.occurrence_id, item.field
        if (
            item.field not in {"manufacturer", "model"}
            or key not in fields
            or fields[key].value != item.decoded_value
        ):
            raise ValueError("Numbering table must explicitly decode the frozen brand or model")
        add_path(
            key,
            EvidencePath(
                basis="explicit",
                facts=[item.numbering_table],
                prerequisites=[item.supplied_selection],
                rationale=item.rationale,
            ),
        )
    for item in review.provenance:
        key = item.occurrence_id, item.field
        if key not in fields or item.evidence.page > reference.page_count:
            raise ValueError("Provenance must bind a supported field and original source page")
        requirements = provenance.setdefault(key, [])
        if any(previous.evidence == item.evidence for previous in requirements):
            raise ValueError("Duplicate provenance requirement")
        requirements.append(item)

    amended = [
        occurrence.model_copy(
            update={
                "attributes": [
                    claim.model_copy(
                        update={"paths": claim.paths + paths.get((occurrence.id, claim.key), [])}
                    )
                    for claim in occurrence.attributes
                ]
            }
        )
        for occurrence in reference.occurrences
    ]
    return reference.model_copy(update={"occurrences": amended}), provenance


def score_field(claim, available_pages, requirements):
    result = classify(claim, available_pages)
    unavailable = [
        item.evidence.model_dump()
        for item in requirements
        if item.evidence.page not in available_pages
    ]
    return result | {
        "complete_provenance": result["status"] in {"explicit", "recoverable"} and not unavailable,
        "extracted_origin_supported": result["status"] == "explicit",
        "required_provenance": [item.model_dump() for item in requirements],
        "unavailable_required_provenance": unavailable,
    }


def compare_engineering(reference, matched, review):
    alternative, provenance = reviewed_reference(reference, review)
    reviewed = score(alternative, matched)
    for occurrence in alternative.occurrences:
        for bundle in reviewed[occurrence.id].values():
            pages = set(bundle["pages"])
            bundle["attributes"] = {
                claim.key: score_field(claim, pages, provenance.get((occurrence.id, claim.key), []))
                for claim in occurrence.attributes
            }
    return {
        "frozen_identity": review.frozen_identity,
        "engineering_identity": identity_hash(review.model_dump()),
        "frozen": score(reference, matched),
        "alternative": reviewed,
    }
