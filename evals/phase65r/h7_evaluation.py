"""Independent H.7 scoring rules for source identity, relationships and assertions."""

from collections import Counter, defaultdict
from typing import Literal

from pydantic import Field

from .attribute_coverage import Locator, Record
from .multidocument_scoring import assertion_scores, normalize


class SourceIdentity(Record):
    tag: str | None
    basis: Literal["printed_tag", "schedule_position", "catalogue_identity", "untagged"]
    evidence: Locator

    def evaluate(self, proposed):
        if (self.tag is None) == (self.basis == "printed_tag"):
            raise ValueError("A source equipment tag requires a printed tag finding")
        if self.tag is None:
            return "correct_null" if proposed is None else "spurious_tag"
        if proposed is None:
            return "missing_tag"
        return "correct_tag" if proposed == self.tag else "incorrect_tag"


class ParentFinding(Record):
    physical_parent: str | None
    system: str | None
    physical_basis: Literal["located", "unverified"] = "located"
    evidence: Locator
    rationale: str = Field(min_length=1)

    def evaluate(self, proposed_parent, verified_system):
        physical = None
        if self.physical_basis == "unverified":
            physical = "unverified"
        elif self.physical_parent is not None:
            if proposed_parent == self.physical_parent:
                physical = "correct"
            elif proposed_parent is None:
                physical = "missing"
            else:
                physical = "incorrect"
        elif proposed_parent is not None:
            physical = "unexpected"
        membership = None
        if self.system is not None:
            if verified_system == self.system:
                membership = "correct"
            elif verified_system is None:
                membership = "missing"
            else:
                membership = "incorrect"
        return physical, membership


FIELD_OUTCOMES = (
    "supported",
    "evidence_failure",
    "incorrect_value",
    "local_rejection",
    "abstained",
    "omitted",
)


def evaluate_assertions(
    occurrence,
    accepted,
    judgments,
    pages,
    rejected_fields=(),
    shared=None,
    *,
    reviewed_path_support=(),
):
    """Account for assertion submissions and expected rows independently.

    The optional shared set contains indices independently cleared by the evidence
    verifier. Frozen field values and path requirements are applied only here.
    """
    shared = shared or {}
    counts = Counter()
    field_results = defaultdict(set)
    valid_claims = set()
    details = []
    for judgment in judgments:
        index = judgment.index
        assertion = accepted[index]
        key = assertion["attribute"]
        field = judgment.field_index
        row = assertion_scores(occurrence, {index: assertion}, [judgment], pages)
        role = ""
        if row["abstentions"]:
            status = "abstained"
            counts["abstained"] += 1
            counts["appropriate_abstention"] += row["appropriate_abstentions"]
        else:
            counts["accepted_non_null"] += 1
            supported = bool(row["supported"]) or (
                (index in shared or index in reviewed_path_support)
                and field is not None
                and row["normalized_correct"]
                and judgment.evidence == "valid"
                and judgment.conditions_correct
                and (
                    index in reviewed_path_support
                    or any(
                        path.pages <= shared[index] and path.pages <= pages
                        for path in occurrence.fields[field].paths
                    )
                )
            )
            role = (
                "additional_valid" if row["additional_valid"] else "supported" if supported else ""
            )
            if role:
                claim = (
                    ("field", field)
                    if field is not None
                    else (
                        "additional",
                        key,
                        normalize(
                            occurrence.equipment_type, key, assertion["value"], assertion["unit"]
                        ),
                        " ".join((assertion.get("conditions") or "").split()),
                    )
                )
                status = "duplicate_valid" if claim in valid_claims else role
                valid_claims.add(claim)
            elif field is None:
                status = "unsupported_additional"
            elif not row["normalized_correct"]:
                status = "incorrect_value"
            else:
                status = "evidence_failure"
            counts[status] += 1
            counts["raw_correct_assertions"] += row["raw_correct"]
            counts["normalized_correct_assertions"] += row["normalized_correct"]
            counts["condition_aligned_assertions"] += row["conditions_correct"]
            counts["origin_aligned_assertions"] += row["origin_correct"]
            counts[f"citation_{judgment.evidence}"] += 1
            if supported and not row["supported"]:
                counts["shared_recovered_assertions"] += 1
        if field is not None:
            field_results[field].add("supported" if role == "supported" else status)
        details.append({"index": index, "field_index": field, "outcome": status})
    for field in rejected_fields:
        field_results[field].add("local_rejection")
    counts["engineering_valid_unique"] = counts["supported"] + counts["additional_valid"]
    counts["engineering_unique_submissions"] = (
        counts["accepted_non_null"] - counts["duplicate_valid"]
    )
    fields = [
        next((status for status in FIELD_OUTCOMES if status in field_results[i]), "omitted")
        for i in range(len(occurrence.fields) if occurrence else 0)
    ]
    return counts, fields, details
