"""Preserve page-local observations and normalize only supported registry assertions."""

from dataclasses import dataclass
from decimal import Decimal

from powerforge_extraction.recognition import (
    ImageRecognitionResult,
    PageEvidence,
    RegionEvidence,
)
from powerforge_extraction.stage_contracts import (
    ImageRecognitionRequest,
    NoEligibleAttributes,
    PageAttributeRequest,
    PageAttributeResult,
)


@dataclass
class Observation:
    fields: dict
    evidence: list[dict]
    owner_refs: tuple[str, ...] = ()


def _recognition_fragment(evidence):
    if isinstance(evidence, RegionEvidence):
        return {
            "role": evidence.role,
            "localization": "VISUAL_REPORTED",
            "region": evidence.region.model_dump(mode="json"),
        }
    if isinstance(evidence, PageEvidence):
        return {
            "role": evidence.role,
            "localization": "PAGE_REPORTED",
            "page_basis": evidence.basis,
        }
    return {
        "role": evidence.role,
        "localization": "UNRESOLVED",
        "reason_code": evidence.reason_code,
    }


def build_publication(wire, result):
    if isinstance(result, NoEligibleAttributes):
        return []
    if isinstance(wire, PageAttributeRequest):
        result = PageAttributeResult.model_validate(result.model_dump())
        if (result.page_context_hash, result.upstream_hash) != (
            wire.page_context_hash,
            wire.upstream_hash,
        ):
            raise ValueError("Attribute result differs from the exact request context")
        return [_attribute_observation(item) for item in result.assertions]
    result = ImageRecognitionResult.model_validate(result)
    if (
        not isinstance(wire, ImageRecognitionRequest)
        or result.page_context_hash != wire.page_context_hash
    ):
        raise ValueError("Recognition result differs from the pinned page")
    return [
        Observation(
            {
                "kind": "EQUIPMENT",
                "local_ref": item.local_ref,
                "search_terms": [item.tag.casefold()] if item.tag is not None else [],
                "registry_type": item.registry_type,
                "tag": item.tag,
            },
            [_recognition_fragment(fragment) for fragment in item.evidence],
        )
        for item in result.equipment
    ]


def _attribute_observation(item):
    proposal = item.proposal
    fields = dict(
        kind="ATTRIBUTE",
        local_ref=item.local_ref,
        attribute_key=item.attribute_key,
        attribute_origin=item.origin,
        owner_mode=item.owner_mode,
        disposition=item.disposition,
        normalization=item.normalization,
        source_support=item.source_support,
        reconciliation_eligibility=item.reconciliation_eligibility,
        proposed_value=proposal.value if proposal else None,
        proposed_unit=proposal.unit if proposal else None,
    )
    if canonical := item.canonical_value:
        slot = "text" if canonical.value_type == "ENUM" else canonical.value_type.lower()
        value = Decimal(canonical.value) if slot == "number" else canonical.value
        fields.update(normalized_type=canonical.value_type, normalized_unit=canonical.unit)
        fields[f"value_{slot}"] = value
    fields["search_terms"] = [
        str(value).casefold()
        for value in (
            item.attribute_key.replace("_", " "),
            item.attribute_key,
            item.source.expression if item.source else None,
            proposal.value if proposal else None,
            proposal.unit if proposal else None,
            item.condition,
            item.rationale,
        )
        if value is not None
    ]
    evidence = [_attribute_fragment(decision, None) for decision in item.evidence]
    evidence.extend(
        _attribute_fragment(decision, ordinal)
        for ordinal, entry in enumerate(item.inputs, 1)
        for decision in entry.evidence
    )
    return Observation(fields, evidence, item.owner_refs)


def _attribute_fragment(decision, input_ordinal):
    fields = dict(
        role="ATTRIBUTE" if input_ordinal is None else "CALCULATION_INPUT",
        input_ordinal=input_ordinal,
    )
    locator = decision.locator
    if locator is None:
        return dict(fields, localization="UNRESOLVED", reason_code=decision.issue.error_type)
    if locator.region is not None:
        return dict(
            fields, localization="VISUAL_REPORTED", region=locator.region.model_dump(mode="json")
        )
    return dict(fields, localization="PAGE_REPORTED", page_basis=locator.whole_page_basis)
