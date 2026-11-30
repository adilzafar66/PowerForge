"""Preserve page-local observations and normalize only supported registry assertions."""

from dataclasses import dataclass
from typing import Literal

from powerforge_extraction.recognition import (
    ImageRecognitionResult,
    PageEvidence,
    RegionEvidence,
)
from powerforge_extraction.stage_contracts import (
    ImageRecognitionRequest,
    NoEligibleAttributes,
)

VERSION = "phase-6r-publication-v11"
ValueSourceSupport = Literal["TEXT_MATCH", "TEXT_MISMATCH", "UNVERIFIED"]


@dataclass
class Observation:
    fields: dict
    evidence: list[dict]
    issues: tuple[str, ...] = ()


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
                "mapping_status": "MAPPED",
                "reason_code": None,
                "registry_type": item.registry_type,
                "tag": item.tag,
            },
            [_recognition_fragment(fragment) for fragment in item.evidence],
        )
        for item in result.equipment
    ]
