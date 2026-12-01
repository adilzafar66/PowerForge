"""Recheck retained in-scope responses with production admission and no provider."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from powerforge_engineering_model.registry import supported_input_units
from powerforge_extraction.attribute_admission import admit_page_attributes
from powerforge_extraction.recognition import ImageRecognitionResult
from powerforge_extraction.recognition_admission import admit_recognition
from powerforge_extraction.stage_contracts import contract_hash
from powerforge_extraction.unit_notation import matches_proposal

CASES = ("D01", "D02", "D03", "D04", "D05", "D06", "D07", "H02", "H03", "H04")


def load(archive, slot):
    result = json.loads((archive / f"{slot}.settlement.json").read_bytes())
    raw = (archive / f"{slot}.output").read_bytes()
    if sha256(raw).hexdigest() != result["audit_sha256"]:
        raise ValueError(f"{slot} audit changed")
    return result, raw


def replay(archive):
    pages = {}
    for case in CASES:
        prior, recognition_raw = load(archive, f"{case}R")
        later, raw = load(archive, f"{case}A")
        upstream = ImageRecognitionResult.model_validate(prior["result"], strict=False)
        page_hash = upstream.page_context_hash
        prior_replay = admit_recognition(
            SimpleNamespace(page_context_hash=page_hash),
            recognition_raw,
        )
        if prior_replay.fatal or prior_replay.result != upstream:
            raise ValueError(f"{case} recognition changed")
        parent_hash = contract_hash(upstream)
        args = dict(upstream=upstream, page_context_hash=page_hash, upstream_hash=parent_hash)
        pinned = json.loads((archive / f"{case}A.request-pin.json").read_bytes())
        if (
            parent_hash != pinned["prerequisite_sha256"]
            or later["result"]["page_context_hash"] != page_hash
            or later["result"]["upstream_hash"] != parent_hash
        ):
            raise ValueError(f"{case} lost its exact prerequisite")
        result = admit_page_attributes(raw, **args)
        saved_assertions = later["result"]["assertions"]
        if (
            result.fatal
            or result.received != later["received"]
            or result.accepted != later["accepted"]
            or [item.ordinal for item in result.result.assertions]
            != [item["ordinal"] for item in saved_assertions]
            or len(result.rejected) != later["quarantined"]
        ):
            raise ValueError(f"{case} attribute admission changed")
        if len(later["candidates"]) != len(saved_assertions):
            raise ValueError(f"{case} accepted/published counts differ")
        pages[case] = {
            "received": result.received,
            "accepted": result.accepted,
            "quarantined": [
                {"ordinal": item.index + 1, "issues": [issue.error_type for issue in item.issues]}
                for item in result.rejected
            ],
            "bounded_recognition_locator_diagnostics": len(prior_replay.diagnostics),
            "source_support": dict(Counter(item["source_support"] for item in saved_assertions)),
            "witness_traces": sum(item["support_trace"] is not None for item in saved_assertions),
            "budget_exhausted": sum(
                "SUPPORT_BUDGET_EXHAUSTED" in item["review_reasons"] for item in saved_assertions
            ),
        }

        # One counterfactual on a copy. Use the existing lexical check and leave the
        # admitted wire, authoritative provider bytes and production policy intact.
        if case == "D06":
            copy = json.loads(raw)
            claim = copy["assertions"][8]
            original = claim["proposal"]["unit"]
            supported = supported_input_units("INDUCTION_MOTOR", claim["attribute_key"])
            aliases = [unit for unit in supported if matches_proposal(original, unit, supported)]
            if aliases != ["hp"] or claim["proposal"]["value"] != "3":
                raise ValueError("Unexpected jockey motor fixture")
            claim["proposal"]["unit"] = aliases[0]
            probe = admit_page_attributes(json.dumps(copy).encode(), **args)
            recovered = next(item for item in probe.result.assertions if item.ordinal == 9)
            pages[case]["isolated_unit_counterfactual"] = {
                "proposal_alias": original,
                "resolved_unit": aliases[0],
                "accepted": probe.accepted,
                "normalized_unit": recovered.canonical_value.unit,
                "normalized_value": recovered.canonical_value.value,
                "original_audit_unchanged": (archive / f"{case}A.output").read_bytes() == raw,
            }
        if case == "H02":
            claim = json.loads(raw)["assertions"][11]
            current, basis = (Decimal(item["value"]) for item in claim["inputs"])
            expected = (current / basis).quantize(Decimal("0.000001"))
            pages[case]["isolated_arithmetic_check"] = {
                "reported_ratio": claim["proposal"]["value"],
                "stated_inputs_ratio_at_reported_precision": str(expected),
                "agreement": Decimal(claim["proposal"]["value"]) == expected,
            }
    return {"version": "f1c6-admission-replay-v1", "pages": pages}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("private_archive", type=Path)
    print(json.dumps(replay(parser.parse_args().private_archive), indent=2))
