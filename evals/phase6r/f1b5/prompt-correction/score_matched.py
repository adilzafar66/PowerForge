"""Replay source-reviewed verdicts against frozen scope and restricted response artifacts."""

import argparse
import json
import sqlite3
from collections import Counter
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from evidence_c import evaluate_evidence
from investigation_a import revised_gold
from live_driver import digest
from matched_campaign import MATRIX, load
from summarize_a import page_scope

from powerforge_engineering_model.enums import EquipmentType
from powerforge_extraction.recognition import ImageRecognitionResult
from powerforge_extraction.recognition_admission import admit_recognition

ROLE_FIELDS = ("type_locations", "tag_locations")
KINDS = {"REGION": "VISUAL_REPORTED", "PAGE": "PAGE_REPORTED", "UNRESOLVED": "UNRESOLVED"}
HOLDOUT_SHA = "20cfaea4884ae6d5535fa374ee7d9b3bbdf17fa1c426b7c9ecd4489d33458e5b"


def scopes(matrix, holdout_fixture):
    original, revised, _ = revised_gold()
    docs = {document.pdf: document for document in original.development}
    raw = holdout_fixture.read_bytes()
    if digest(raw) != HOLDOUT_SHA:
        raise ValueError("Frozen holdout gold changed")
    holdout = {row["id"]: row for row in json.loads(raw)["pages"]}
    frozen = load(MATRIX.with_name("matched-preflight.json"))
    scope = {}
    for case, row in frozen["source_pins"].items():
        if case.startswith("D"):
            pdf = row["pdf"]
            supplied, exclusions = page_scope(docs[pdf], revised["documents"][pdf], row["page"])
        else:
            gold = holdout[case]
            supplied = {o["id"]: (o["registry_type"], o["tag"]) for o in gold["equipment"]}
            exclusions = {o["id"]: "OTHER_EXCLUDED" for o in gold["exclusions"]}
        locatable = supplied.keys() - ({"driver-1", "driver-2"} if case == "H07" else set())
        scope[case] = supplied, exclusions, locatable
    assert sum(len(scope[slot["case"]][0]) for slot in matrix["slots"]) == 104
    assert sum(len(scope[slot["case"]][2]) for slot in matrix["slots"]) == 96
    assert (
        sum(
            sum(tag is not None for _, tag in scope[slot["case"]][0].values())
            for slot in matrix["slots"]
        )
        == 44
    )
    return scope


def publication_check(record):
    result = ImageRecognitionResult.model_validate_json(json.dumps(record["result"]))
    rows = sorted(record["extraction_candidates"], key=lambda c: c["ordinal"])
    evidence = record["extraction_evidence"]
    fragment_counts = Counter()
    for occurrence, row in zip(result.equipment, rows, strict=True):
        assert (occurrence.local_ref, occurrence.registry_type, occurrence.tag) == (
            row["local_ref"],
            row["registry_type"],
            row["tag"],
        )
        assert row["work_unit_id"] == record["work_unit_id"]
        owned = sorted(
            (item for item in evidence if item["candidate_id"] == row["id"]),
            key=lambda item: item["ordinal"],
        )
        for expected, fragment in zip(occurrence.evidence, owned, strict=True):
            locator = expected.model_dump(mode="json")
            assert fragment["role"] == locator["role"]
            assert fragment["localization"] == KINDS[locator["kind"]]
            assert fragment["region"] == locator.get("region")
            assert fragment["page_basis"] == locator.get("basis")
            assert fragment["reason_code"] == locator.get("reason_code")
            assert fragment["work_unit_id"] == row["work_unit_id"]
            assert fragment["document_page_id"] == row["document_page_id"]
            fragment_counts[fragment["localization"]] += 1
    assert len(evidence) == fragment_counts.total()
    return result, dict(fragment_counts)


def score_success(raw, record, review, supplied, exclusions, locatable):
    canonical, fragments = publication_check(record)
    # Offline replay uses the already verified server-owned page hash for comparison.
    replay = admit_recognition(SimpleNamespace(page_context_hash=canonical.page_context_hash), raw)
    assert replay.result == canonical
    original = json.loads(raw)["equipment"]
    projected = []
    for claim, occurrence in zip(original, canonical.equipment, strict=True):
        assert (claim["type"], claim["tag"]) == (occurrence.registry_type, occurrence.tag)
        locators = {field: [] for field in ROLE_FIELDS}
        for locator in occurrence.evidence:
            if locator.kind != "UNRESOLVED":
                normalized = locator.model_dump(mode="json", exclude={"role"})
                locators[ROLE_FIELDS[locator.role == "TAG"]].append(normalized)
        projected.append({"type": claim["type"], "tag": claim["tag"], **locators})
    # Replay drawing-based judgments against exactly the eligible, published locators.
    # The review itself is pinned to the original audit digest even when locators were dropped.
    projected_raw = json.dumps({"equipment": projected}).encode()
    projected_digest = digest(projected_raw)
    result = evaluate_evidence(
        projected_raw,
        review | {"output_sha256": projected_digest},
        supplied,
        exclusions,
        {item.value for item in EquipmentType},
        {},
        projected_digest,
        arm="C3",
    )
    combined = type_specific = 0
    for row in result["observation_verdicts"]:
        if not row["primary_supplied_match"] or row["anchor"] not in locatable:
            continue
        type_role, tag_role = (row["evidence"][field] for field in ROLE_FIELDS)
        type_sufficient = type_role["collective"] == "SUFFICIENT"
        type_is_specific = type_sufficient and type_role["occurrence_specific_citation"]
        type_specific += type_is_specific
        tag_is_specific = (
            tag_role["collective"] == "SUFFICIENT"
            and tag_role["occurrence_specific_citation"]
            and row["tag_verdict"] == "EXACT"
        )
        combined += type_is_specific or (type_sufficient and tag_is_specific)
    return result | {
        "type_specific": type_specific,
        "combined_localization": combined,
        "published_evidence": fragments,
    }


def score(private, holdout_fixture, adjudication):
    matrix = load(MATRIX)
    scope = scopes(matrix, holdout_fixture)
    reviews = load(adjudication)
    with sqlite3.connect(f"file:{private / 'ledger.sqlite'}?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        assert connection.execute("SELECT digest FROM campaign").fetchone()[0] == digest(
            MATRIX.read_bytes()
        )
        ledger = {
            row["slot"]: dict(row)
            for row in connection.execute(
                """SELECT d.*, p.response_id, p.provider_request_id, p.model, p.service_tier,
                          p.correlation, p.diagnostics, p.usage
                   FROM dispatch d LEFT JOIN provider_response p USING (slot)"""
            )
        }
    rows = []
    for slot in matrix["slots"]:
        key = slot["slot"]
        supplied, exclusions, locatable = scope[slot["case"]]
        row = {
            "slot": key,
            "case": slot["case"],
            "trial": slot["trial"],
            "arm": slot["arm"],
            "supplied_expected": len(supplied),
            "locatable_expected": len(locatable),
            "tags_expected": sum(tag is not None for _, tag in supplied.values()),
        }
        rows.append(row)
        receipt = ledger.get(key)
        if receipt is None:
            row["status"] = "NOT_DISPATCHED"
            continue
        assert receipt["wire_hash"] == slot["body_pin"]
        assert receipt["reservation"] == 537288
        row["dispatch"] = {
            "state": receipt["state"],
            "request_sha256": receipt["request_hash"],
            "wire_sha256": receipt["wire_hash"],
            "reservation_microusd": receipt["reservation"],
            "actual_model": receipt["model"],
            "actual_service_tier": receipt["service_tier"],
            "response_id_sha256": digest(receipt["response_id"].encode())
            if receipt["response_id"]
            else None,
            "provider_request_id_exposed": bool(receipt["provider_request_id"]),
            "echo_correlation_exposed": receipt["correlation"] is not None,
            "diagnostics": json.loads(receipt["diagnostics"] or "[]"),
            "usage": json.loads(receipt["usage"] or "{}"),
        }
        if receipt["state"] != "settled":
            row["status"] = "OPERATIONAL_STOP"
            continue
        record = load(private / f"{key}.json")
        assert record["work_unit_id"] == receipt["unit"]
        raw = (private / f"{key}.response").read_bytes()
        assert digest(raw) == record["audit_sha256"]
        row.update(
            status=record["status"],
            error=record["error"],
            audit_sha256=digest(raw),
            provider_duration_ms=record["provider_duration_ms"],
        )
        if row["status"] != "COMPLETED":
            assert key not in reviews
            continue
        review = reviews.pop(key)
        assert review["output_sha256"] == digest(raw)
        row["review"] = score_success(raw, record, review, supplied, exclusions, locatable)
    assert not reviews
    spent = sum(row.get("dispatch", {}).get("reservation_microusd", 0) for row in rows)
    assert Decimal(spent) / 1_000_000 <= Decimal(matrix["tariff"]["proposed_hard_cap_usd"])
    return {"version": "f1-b5-d-v1", "slots": rows, "reserved_microusd": spent}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_live_dir", type=Path)
    parser.add_argument("private_gold", type=Path)
    parser.add_argument("adjudication", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = score(args.private_live_dir, args.private_gold, args.adjudication)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
