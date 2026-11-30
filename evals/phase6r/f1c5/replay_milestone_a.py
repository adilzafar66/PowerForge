"""Replay frozen F1-C3-E examples through canonical admission, with no source verifier."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from powerforge_extraction.attribute_admission import admit_page_attributes
from powerforge_extraction.recognition import (
    ImageRecognitionProviderResponse,
    ImageRecognitionResult,
    RecognitionOccurrence,
    UnresolvedEvidence,
)
from powerforge_extraction.stage_contracts import (
    ATTRIBUTE_ASSERTIONS_VERSION,
    ATTRIBUTE_PUBLICATION_VERSION,
    contract_hash,
)

CORPUS = Path(__file__).resolve().parents[1] / "f1c3" / "examples-v2.json"


def fixture_occurrences(case, page_hash):
    identities = ImageRecognitionProviderResponse.model_validate_json(
        json.dumps(
            {
                "equipment": [
                    {"type": kind, "tag": None, "type_locations": [], "tag_locations": []}
                    for kind in case["subjects"].values()
                ],
            }
        )
    )
    return ImageRecognitionResult(
        page_context_hash=page_hash,
        equipment=tuple(
            RecognitionOccurrence.from_identity(
                index,
                identity,
                (
                    UnresolvedEvidence(
                        kind="UNRESOLVED", role="EQUIPMENT", reason_code="MISSING_TYPE_LOCATION"
                    ),
                ),
            )
            for index, identity in enumerate(identities.equipment)
        ),
    )


def wire_assertion(claim, remap):
    """Transcribe the frozen engineering examples into the successor's wire shape."""
    context = claim["context"] or {}
    basis = claim["basis"] or {}
    evidence = [
        {
            "region": dict(zip(("x", "y", "width", "height"), box, strict=True)),
            "whole_page_basis": None,
        }
        for box in claim["regions"]
    ]
    if claim["page_basis"] is not None:
        evidence.append({"region": None, "whole_page_basis": claim["page_basis"]})
    return {
        "attribute_key": claim["attribute"],
        "owner_mode": claim["ownership"]["mode"],
        "owner_refs": [remap.get(ref, ref) for ref in claim["ownership"]["refs"]],
        "origin": claim["origin"],
        "proposal": claim["proposal"],
        "source": (
            {"kind": claim["source_kind"], "expression": claim["source_expression"]}
            if claim["source_expression"] is not None
            else None
        ),
        "condition": context.get("condition"),
        "disposition": context.get("disposition", "SPECIFIED"),
        "rationale": basis.get("explanation"),
        "inputs": [
            {key: item[key] for key in ("name", "value", "unit", "origin", "uncertain")}
            | {"evidence": []}
            for item in basis.get("inputs", [])
        ],
        "evidence": evidence,
    }


def replay():
    corpus_bytes = CORPUS.read_bytes()
    corpus = json.loads(corpus_bytes)
    cases = {}
    for case in corpus["examples"]:
        # Synthetic identity for fixture isolation. This does not claim that
        # historical raster bytes were resolved or verified by the replay.
        page_hash = sha256(case["id"].encode()).hexdigest()
        upstream = fixture_occurrences(case, page_hash)
        refs = {
            ref: row.local_ref
            for ref, row in zip(case["subjects"], upstream.equipment, strict=True)
        }
        raw = json.dumps(
            {
                "assertions": [wire_assertion(row, refs) for row in case["response"]["assertions"]],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        admission = admit_page_attributes(
            raw,
            upstream=upstream,
            page_context_hash=page_hash,
            upstream_hash=contract_hash(upstream),
        )
        assert admission.result is not None and not admission.fatal
        assert admission.received == admission.accepted + len(admission.rejected)
        rows = {
            item.ordinal: {
                "normalization": item.normalization,
                "canonical_value": item.canonical_value.model_dump(mode="json")
                if item.canonical_value
                else None,
                "locator_count": item.locator_count,
                "invalid_locators": sum(decision.issue is not None for decision in item.evidence),
                "eligibility": item.reconciliation_eligibility,
                "review_reasons": list(item.review_reasons),
            }
            for item in admission.result.assertions
        }
        rows.update(
            {
                item.index + 1: {
                    "quarantine": [issue.model_dump(mode="json") for issue in item.issues]
                }
                for item in admission.rejected
            }
        )
        cases[case["id"]] = {
            "output_sha256": admission.output_sha256,
            "historical_expected": case["expected"],
            "results": [rows[index] for index in sorted(rows)],
        }
    return {
        "contract": ATTRIBUTE_ASSERTIONS_VERSION,
        "publication_policy": ATTRIBUTE_PUBLICATION_VERSION,
        "source_fixture_sha256": sha256(corpus_bytes).hexdigest(),
        "evidence_assessment": "UNAVAILABLE",
        "cases": cases,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(replay(), indent=2) + "\n")
