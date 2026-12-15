"""Aggregate the frozen Stage 2 engineering screen from restricted E3 judgments.

This module scores reviewed decisions, including unresolved decisions. It does
not infer semantic correctness from registry keys, normalized values or boxes.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def grade(values, positive="correct", unresolved="unresolved"):
    values = Counter(values)
    return {
        "numerator": values[positive],
        "denominator": sum(values.values()),
        "unresolved": values[unresolved],
    }


def gate(score, limit, *, maximum=False):
    n, d, u = (score[key] for key in ("numerator", "denominator", "unresolved"))
    if not d:
        return "unevaluable"
    if maximum:
        return "pass" if (n + u) / d <= limit else "fail" if n / d > limit else "unevaluable"
    return "pass" if n / d >= limit else "fail" if (n + u) / d < limit else "unevaluable"


def engineering_verdict(claim):
    dimensions = set(claim["dimensions"].values())
    if "incorrect" in dimensions:
        return "incorrect"
    return "unresolved" if "unresolved" in dimensions else "correct"


def claim_metrics(claims):
    extracted = [claim for claim in claims if claim["origin"] == "EXTRACTED"]
    return {
        "claims": len(claims),
        "correctness": grade(map(engineering_verdict, claims)),
        "unsupported": grade((c["unsupported"] for c in claims), positive="yes"),
        "ownership": grade(v for c in claims for v in c["owner_links"].values()),
        "ownerless_assertions": sum(not c["owner_links"] for c in claims),
        "evidence": grade(c["evidence"]["sufficiency"] for c in extracted),
        "all_origins_evidence": grade(c["evidence"]["sufficiency"] for c in claims),
        "localization": grade(
            c["evidence"]["locator_verdict"] for c in claims if c["evidence"]["eligible"]
        ),
        "unlocalized": sum(not c["evidence"]["localized"] for c in claims),
        "normalized": Counter(c["normalization"] for c in claims),
        "proof_status": Counter(c["source_support"] for c in claims),
        "failed_dimensions": Counter(
            name for c in claims for name, value in c["dimensions"].items() if value == "incorrect"
        ),
    }


def opportunity_metrics(opportunities, claims_by_case):
    recognized = [row for _, row in opportunities if row["recognized"]]
    sufficiency = []
    for case, row in opportunities:
        claims = claims_by_case[case]
        verdicts = [
            {row["claim_verdicts"][str(ordinal)], claims[ordinal]["evidence"]["sufficiency"]}
            for ordinal in row["claims"]
        ]
        if row["covered"] and {"correct"} in verdicts:
            sufficiency.append("correct")
        elif row["covered"] and any("incorrect" not in verdict for verdict in verdicts):
            sufficiency.append("unresolved")
        else:
            sufficiency.append("incorrect")
    return {
        "completeness": grade("correct" if row["covered"] else "incorrect" for row in recognized),
        "recall": grade(row["recall"] for _, row in opportunities),
        "recall_given_recognition": grade(row["recall"] for row in recognized),
        "engineering_recall_with_sufficient_evidence": grade(sufficiency),
        "failure_categories": Counter(row["failure"] for _, row in opportunities if row["failure"]),
    }


def score(cases, *, breakdowns=True):
    claims_by_case = {
        case: {claim["ordinal"]: claim for claim in arm["claims"]} for case, arm in cases.items()
    }
    claims = [claim for arm in cases.values() for claim in arm["claims"]]
    opportunities = [(case, row) for case, arm in cases.items() for row in arm["opportunities"]]
    return {
        **claim_metrics(claims),
        **opportunity_metrics(opportunities, claims_by_case),
        **(
            {
                "by_origin": {
                    origin: claim_metrics([c for c in claims if c["origin"] == origin])
                    for origin in sorted({c["origin"] for c in claims})
                },
                "by_equipment_type": {
                    kind: opportunity_metrics(
                        [(case, row) for case, row in opportunities if row["type"] == kind],
                        claims_by_case,
                    )
                    for kind in sorted({row["type"] for _, row in opportunities})
                },
                "by_opportunity_origin": {
                    origin: opportunity_metrics(
                        [(case, row) for case, row in opportunities if row["origin"] == origin],
                        claims_by_case,
                    )
                    for origin in sorted({row["origin"] for _, row in opportunities})
                },
                "by_opportunity_policy": {
                    policy: opportunity_metrics(
                        [(case, row) for case, row in opportunities if row["policy"] == policy],
                        claims_by_case,
                    )
                    for policy in sorted({row["policy"] for _, row in opportunities})
                },
            }
            if breakdowns
            else {}
        ),
    }


def validate_case(case, basis, page, key, operational):
    if page["source_sha256"] != basis["source_sha256"]:
        raise ValueError(f"{case} review source differs from frozen review packet")
    opportunities = basis["engineering_reference"]["opportunities"]
    expected_ids = [item.get("id", f"{case}-{i:02d}") for i, item in enumerate(opportunities, 1)]
    if len(expected_ids) != operational["opportunities"]:
        raise ValueError(f"{case} frozen opportunities disagree with E2")
    if len(page["recognition"]) != operational["stages"]["R"]["recognized"]:
        raise ValueError(f"{case} recognition observations are incomplete")
    for arm, label in {**key, **({"diagnostic": "Z"} if case == "E02" else {})}.items():
        review = page["arms"][label]
        raw = basis["claims"][label]
        claims = review["claims"]
        expected_ordinals = [row["ordinal"] for row in raw.get("claims", []) if row["admitted"]]
        if [claim["ordinal"] for claim in claims] != expected_ordinals:
            raise ValueError(f"{case}/{arm} missing, duplicate or reordered claim judgments")
        if [row["id"] for row in review["opportunities"]] != expected_ids:
            raise ValueError(f"{case}/{arm} frozen opportunity judgments are incomplete")
        if arm != "diagnostic":
            expected = operational["stages"][arm]
            if expected.get("counts", {}).get("accepted", 0) != len(claims) or expected.get(
                "audit_sha256"
            ) != raw.get("audit_sha256"):
                raise ValueError(f"{case}/{arm} review does not match E2 publication")
        for claim, row in zip(
            claims, (r for r in raw.get("claims", []) if r["admitted"]), strict=True
        ):
            source = row["admitted"]
            if (
                claim["attribute"] != source["attribute_key"]
                or claim["origin"] != source["origin"]
                or set(claim["owner_links"]) != set(source["owner_refs"])
                or claim["publication"]
                != ("offline_diagnostic" if arm == "diagnostic" else "published")
            ):
                raise ValueError(f"{case}/{arm} assertion identity mismatch")
        for row in review["opportunities"]:
            if not set(row["claims"]).issubset(expected_ordinals):
                raise ValueError(f"{case}/{arm} opportunity cites a missing reviewed assertion")
            if set(row["claim_verdicts"]) != {str(ordinal) for ordinal in row["claims"]}:
                raise ValueError(f"{case}/{arm} per-claim opportunity verdicts are incomplete")
            if row["recall"] != "incorrect" and (not row["recognized"] or not row["covered"]):
                raise ValueError(f"{case}/{arm} recall without recognized and covered opportunity")


def evaluate(packet, review, key, e2, thresholds):
    if set(key) != {"A", "B"} or set(key.values()) != {"X", "Y"}:
        raise ValueError("Invalid blind assignment")
    if packet.keys() != review.keys() or packet.keys() != e2["pages"].keys():
        raise ValueError("Review must cover the exact frozen case set")
    result = {"pages": {}, "recognition": {}, "cohorts": {}}
    for case, page in review.items():
        validate_case(case, packet[case], page, key, e2["pages"][case])
        expected_owners = len(packet[case]["engineering_reference"]["owners"])
        recognized = [row for row in page["recognition"] if row["anchor"]]
        if len({u["anchor"] for u in recognized}) != len(recognized):
            raise ValueError(f"{case} duplicate recognition anchor")
        result["recognition"][case] = {
            "observations": len(page["recognition"]),
            "expected_anchors": expected_owners,
            "matched_anchors": len(recognized),
            "scope": grade(row["scope"] for row in page["recognition"]),
            "tag": grade(row["tag"] for row in recognized),
            "type": grade(row["type"] for row in recognized),
            "assembly": grade(
                row["assembly"] for row in recognized if row["assembly"] != "not_scored"
            ),
        }
        result["pages"][case] = {
            arm: score({case: page["arms"][label]}, breakdowns=False) for arm, label in key.items()
        }
    groups = {
        "historical": [c for c in review if not c.startswith("E")],
        "historical_in_scope": [c for c in review if not c.startswith("E") and c != "H01"],
        "holdout": [c for c in review if c.startswith("E")],
        "holdout_matched": [c for c in review if c.startswith("E") and c != "E02"],
    }
    for cohort, cases in groups.items():
        result["cohorts"][cohort] = {
            arm: score({c: review[c]["arms"][label] for c in cases}) for arm, label in key.items()
        }
    for cohort, count in {"historical": 102, "historical_in_scope": 88, "holdout": 66}.items():
        if any(r["recall"]["denominator"] != count for r in result["cohorts"][cohort].values()):
            raise ValueError(f"{cohort} recall denominator changed")
    result["offline_e02a"] = score({"E02": review["E02"]["arms"]["Z"]})
    if (
        sum(r["claims"] for page in result["pages"].values() for r in page.values()) != 574
        or result["offline_e02a"]["claims"] != 33
    ):
        raise ValueError("Live and offline claim inventories changed")
    holdout = result["cohorts"]["holdout"]["B"]
    criteria = {
        "completeness": "completeness_on_correctly_recognized_owners_min",
        "recall": "end_to_end_recall_min",
        "correctness": "strict_engineering_correctness_min",
        "unsupported": "unsupported_published_assertions_max",
        "ownership": "correct_assigned_owner_links_min",
        "evidence": "evidence_sufficiency_min",
        "localization": "eligible_occurrence_specific_localization_min",
    }
    result["refined_holdout_gates"] = {
        metric: gate(holdout[metric], thresholds[name], maximum=name.endswith("_max"))
        for metric, name in criteria.items()
    }
    return result


def verify_projection(record, recognition):
    """Check the published projections against the canonical and audit records."""
    result = record["result"] or {}
    assertions = result.get("assertions", [])
    candidates = {row["local_ref"]: row for row in record["candidates"]}
    by_id = {row["id"]: row for row in record["candidates"]}
    if len(assertions) != len(candidates) or len(candidates) != len(by_id):
        raise ValueError("Publication candidate inventory differs")
    value_fields = {
        "NUMBER": "value_number",
        "INTEGER": "value_integer",
        "TEXT": "value_text",
        "ENUM": "value_text",
        "BOOLEAN": "value_boolean",
    }
    for assertion in assertions:
        candidate = candidates[assertion["local_ref"]]
        canonical = assertion["canonical_value"] or {}
        proposal = assertion["proposal"] or {}
        for column, expected in (
            ("attribute_key", assertion["attribute_key"]),
            ("attribute_origin", assertion["origin"]),
            ("normalization", assertion["normalization"]),
            ("normalized_type", canonical.get("value_type")),
            ("normalized_unit", canonical.get("unit")),
            ("proposed_unit", proposal.get("unit")),
            ("proposed_value", proposal.get("value")),
        ):
            if candidate[column] != expected:
                raise ValueError(f"Publication changed {column}")
        if canonical and candidate[value_fields[canonical["value_type"]]] != canonical["value"]:
            raise ValueError("Publication changed the canonical value")
    page_images = {row["page_image_id"] for row in recognition["extraction_evidence"]}
    for fragment in record["extraction_evidence"]:
        candidate = by_id[fragment["candidate_id"]]
        if fragment["page_image_id"] not in page_images or any(
            fragment[column] != candidate[column]
            for column in ("run_id", "document_page_id", "work_unit_id")
        ):
            raise ValueError("Foreign published evidence")


def verify_archives(e2, archives, packet, key):
    records = {}
    for case, row in e2["pages"].items():
        for stage in ("R", "A", "B"):
            expected = row["stages"][stage]
            if expected["state"] != "settled":
                continue
            folder, slot = ("A" if stage == "R" else stage), case + stage
            matches = [
                d / folder / "audit"
                for d in archives
                if (d / folder / "audit" / f"{slot}.settlement.json").is_file()
            ]
            if not matches or (stage != "R" and len(matches) != 1):
                raise ValueError(f"{slot} must have exactly one settled audit")
            if any(digest(d / f"{slot}.output") != expected["audit_sha256"] for d in matches):
                raise ValueError(f"{slot} archived response copies disagree")
            directory = matches[0]
            record = read(directory / f"{slot}.settlement.json")
            raw = directory / f"{slot}.output"
            pin = read(directory / f"{slot}.request-pin.json")
            if (
                digest(raw) != expected["audit_sha256"]
                or record["audit_sha256"] != expected["audit_sha256"]
                or pin["body_sha256"] != expected["request_sha256"]
                or pin["prerequisite_sha256"] != expected["prerequisite_sha256"]
            ):
                raise ValueError(f"{slot} audit or request pin changed")
            records[slot] = record
            if stage == "R":
                continue
            if (
                not record["result"]
                or record["result"]["upstream_hash"] != pin["prerequisite_sha256"]
            ):
                raise ValueError(f"{slot} canonical prerequisite differs from dispatch pin")
            original = read(raw)["assertions"]
            canonical = record["result"]["assertions"]
            reviewed = packet[case]["claims"][key[stage]]["claims"]
            if (
                [x["original"] for x in reviewed] != original
                or [x["admitted"] for x in reviewed] != canonical
                or len(original) != record["received"]
                or record["rejections"]
            ):
                raise ValueError(f"{slot} provider, admission and review inventories differ")
            retained_fields = (
                "owner_refs",
                "proposal",
                "source",
                "origin",
                "condition",
                "disposition",
            )
            if any(
                original_row.get(field) != canonical_row.get(field)
                for original_row, canonical_row in zip(original, canonical, strict=True)
                for field in retained_fields
            ):
                raise ValueError(f"{slot} admission rewrote original engineering content")
            recognition = read(directory / f"{case}R.settlement.json")
            if (
                recognition["result"]["equipment"]
                != packet[case]["shared_recognition"]["equipment"]
                or digest(directory / f"{case}R.output") != records[case + "R"]["audit_sha256"]
            ):
                raise ValueError(f"{slot} recognition replay differs from the shared response")
            if record["result"]["page_context_hash"] != recognition["result"]["page_context_hash"]:
                raise ValueError(f"{slot} assessment and recognition bind different page contexts")
            verify_projection(record, recognition)
    return {
        "verified_settlements": len(records),
        "stage2_publications": sum(not slot.endswith("R") for slot in records),
        "observed_violations": 0,
        "same_condition_conflict_positive_control": "not_exercised",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("adjudications", type=Path)
    parser.add_argument("unblinding_key", type=Path)
    parser.add_argument("--archive", action="append", type=Path, required=True)
    args = parser.parse_args()
    operational = HERE / "live-continuation-results.json"
    protocol = HERE / "review-protocol.json"
    packet, key, e2 = read(args.packet), read(args.unblinding_key), read(operational)
    result = evaluate(
        packet, read(args.adjudications), key, e2, read(protocol)["holdout_thresholds"]
    )
    result["mechanical_integrity"] = verify_archives(e2, args.archive, packet, key)
    result["refined_holdout_gates"]["mechanical_integrity"] = "pass"
    result["input_sha256"] = {
        "blinded_packet": digest(args.packet),
        "adjudications": digest(args.adjudications),
        "operational_summary": digest(operational),
        "frozen_protocol": digest(protocol),
    }
    result["review_state"] = "first_pass_pending_independent_engineering_review"
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
