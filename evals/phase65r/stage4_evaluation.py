"""Reference-isolated engineering score for the production-shaped Stage 4 result."""

from pydantic import Field

from powerforge_engineering_model.registry import normalize_attribute_value
from powerforge_extraction.identities import identity_hash

from .attribute_coverage import Record
from .attribute_engineering_review import reviewed_reference


class AssertionReview(Record):
    index: int = Field(ge=0)
    evidence: list[str]
    applicable: bool
    conditions_supported: bool
    rationale: str = Field(min_length=1)
    equivalent_text_value: bool = False
    appropriate_abstention: bool = False
    additional_valid_information: bool = False


class EvidenceReview(Record):
    admission_identity: str
    reference_occurrence: str
    accurate_locators: list[str]
    assertions: list[AssertionReview]


def locator_key(index, path):
    return ".".join(str(part) for part in (index, *path))


def checked_review(admission, review):
    if identity_hash(admission) != review.admission_identity:
        raise ValueError("Engineering review does not bind the admitted Stage 4 result")
    accepted = {row["index"]: row for row in admission["accepted"]}
    judgments = {row.index: row for row in review.assertions}
    if set(accepted) != set(judgments) or len(judgments) != len(review.assertions):
        raise ValueError("Review must cover every admitted assertion exactly once")
    locators = {
        locator_key(row["index"], loc["path"]): loc["page"]
        for row in accepted.values()
        for loc in row["locators"]
        if loc["status"] == "bound"
    }
    accurate = set(review.accurate_locators)
    if len(accurate) != len(review.accurate_locators) or not accurate <= locators.keys():
        raise ValueError("Citation review includes an unbound or duplicate locator")
    for index, judgment in judgments.items():
        citations = set(judgment.evidence)
        if len(citations) != len(judgment.evidence) or not citations <= accurate:
            raise ValueError("Assertion review cites an unverified locator")
        if citations and not any(key.startswith(f"{index}.") for key in citations):
            raise ValueError("At least one reviewed citation must belong to the assertion")
    return accepted, judgments, locators


def match_value(occurrence, assertion, expected, reviewed):
    value = assertion["canonical_value"]
    if value is None or expected is None:
        return False
    key = expected.key
    actual = normalize_attribute_value(
        occurrence.equipment_type, key, value["value"], value["unit"]
    )
    gold = normalize_attribute_value(occurrence.equipment_type, key, expected.value, expected.unit)
    return actual == gold or (value["value_type"] == "TEXT" and reviewed.equivalent_text_value)


def score_interpretation(occurrence, provenance, admission, review, verified):
    accepted, judgments, locators = verified
    expectations = {claim.key: claim for claim in occurrence.attributes}
    correct, supported, origin_aligned = set(), set(), set()
    details = {}
    # Exact duplicate responses still count once when a readable proposed value exists.
    proposed = {row["index"]: row["identity"] for row in admission.get("value_proposals", [])}
    supported_proposals = set()
    details_info, unresolved = [], []
    for index, row in accepted.items():
        assertion = row["assertion"]
        judgment = judgments[index]
        key = assertion["attribute_key"]
        claim = expectations.get(key)
        cited_pages = {locators[citation] for citation in judgment.evidence}
        paths = [path for path in claim.paths if path.pages <= cited_pages] if claim else []
        qualifiers = provenance.get((occurrence.id, key), ())
        provenance_ok = all(qual.evidence.page in cited_pages for qual in qualifiers)
        applicable = (
            judgment.applicable
            and judgment.conditions_supported
            and assertion["owner_mode"] == "INDIVIDUAL"
            and assertion["disposition"] == "SPECIFIED"
            and bool(cited_pages)
        )
        if assertion["proposal"] is None:
            unresolved.append(index)
            status = (
                "appropriate_abstention"
                if judgment.appropriate_abstention and bool(cited_pages)
                else "unresolved_observation"
            )
        elif match_value(occurrence, assertion, claim, judgment):
            correct.add(key)
            if applicable and paths and provenance_ok:
                supported.add(key)
                supported_proposals.add(proposed[index])
                basis = "explicit" if assertion["origin"] == "EXTRACTED" else "recoverable"
                if any(path.basis == basis for path in paths):
                    origin_aligned.add(key)
                    status = "supported"
                else:
                    status = "supported_origin_mismatch"
            else:
                status = "value_only"
        else:
            status = "wrong_value" if claim else "unsupported_value"
        if (
            judgment.additional_valid_information
            and judgment.conditions_supported
            and cited_pages
            and (assertion["canonical_value"] is not None or assertion["proposal"] is None)
            and status not in {"supported", "supported_origin_mismatch"}
        ):
            details_info.append(index)
        details[str(index)] = {
            "attribute": key,
            "status": status,
            "cited_pages": sorted(cited_pages),
            "rationale": judgment.rationale,
        }
    proposal_count = len(set(proposed.values()))
    return {
        "expected_fields": len(expectations),
        "correct_value_keys": sorted(correct),
        "supported_keys": sorted(supported),
        "origin_aligned_keys": sorted(origin_aligned),
        "distinct_non_null_proposals": proposal_count,
        "supported_proposals": len(supported_proposals),
        "unsupported_or_incorrect_proposals": proposal_count - len(supported_proposals),
        "supported_recall": len(supported) / len(expectations),
        "supported_precision": len(supported_proposals) / proposal_count
        if proposal_count
        else None,
        "origin_accuracy": len(origin_aligned) / len(supported) if supported else None,
        "unresolved_assertions": unresolved,
        "appropriate_abstentions": [
            index
            for index in unresolved
            if details[str(index)]["status"] == "appropriate_abstention"
        ],
        "additional_valid_information": details_info,
        "fields": details,
    }


def compare_stage4(reference, interpretation, matched, request, admission, review):
    """Score both interpretations; reviews refer to the bound locations, not page presence."""
    alternative, provenance = reviewed_reference(reference, interpretation)
    occurrence_id = review.reference_occurrence
    gold = {occurrence.id: occurrence for occurrence in reference.occurrences}
    if (
        admission["request_identity"] != request["body_sha256"]
        or admission["occurrence_identity"] != identity_hash(request["occurrence"])
        or admission["pages"] != request["original_pages"]
        or occurrence_id not in gold
        or matched.get(occurrence_id, {}).get("subject_id") != request["occurrence"]["subject_id"]
        or gold[occurrence_id].equipment_type != request["equipment_type"]
    ):
        raise ValueError("Score must bind the request admission and reviewed reference occurrence")
    verified = checked_review(admission, review)
    amended = next(row for row in alternative.occurrences if row.id == occurrence_id)
    _, _, locators = verified
    all_locators = sum(len(row["locators"]) for row in admission["accepted"])
    return {
        "frozen_identity": interpretation.frozen_identity,
        "alternative_identity": identity_hash(interpretation.model_dump()),
        "request_identity": request["body_sha256"],
        "admission_identity": review.admission_identity,
        "evidence_quality": {
            "reported_locators": all_locators,
            "bound_locators": len(locators),
            "verified_accurate_locators": len(review.accurate_locators),
        },
        "rejected_assertions": len(admission["rejected"]),
        "frozen": score_interpretation(gold[occurrence_id], {}, admission, review, verified),
        "alternative": score_interpretation(amended, provenance, admission, review, verified),
    }


def compare_with_baseline(request, baseline, candidate):
    """Compare the adjudicated production-style result to its exact archived trial."""
    ledger = baseline["ledger"]
    if (
        request["body_sha256"] != candidate["request_identity"]
        or request["baseline_body_sha256"] != ledger["request_body_sha256"]
        or request["baseline_response_sha256"] != ledger["response_sha256"]
        or request["original_pages"] != baseline["scope"]
    ):
        raise ValueError("Comparison requires the paired settled Stage 4 and H.3B results")
    result = {}
    for interpretation in ("frozen", "alternative"):
        before, after = baseline["scores"][interpretation], candidate[interpretation]
        if before["denominator"] != after["expected_fields"]:
            raise ValueError("Comparison must retain the frozen reference denominator")
        original, current = set(before["supported_keys"]), set(after["supported_keys"])
        original_origins = set(before["origin_aligned_keys"])
        current_origins = set(after["origin_aligned_keys"])
        result[interpretation] = {
            "baseline": before,
            "stage4": after,
            "newly_supported_keys": sorted(current - original),
            "support_regressions": sorted(original - current),
            "new_origin_alignment": sorted(current_origins - original_origins),
            "origin_alignment_regressions": sorted(original_origins - current_origins),
        }
    return result
