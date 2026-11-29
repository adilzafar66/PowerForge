"""Replay frozen manual engineering judgments against exact historical audit artifacts."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
ELIGIBLE = {"DIRECT", "COMPOUND", "INFERABLE"}


def load(path):
    return json.loads(path.read_bytes())


def digest(raw):
    return sha256(raw).hexdigest()


def verified_stage(root, slot, audit_pin):
    raw = (root / f"{slot}.response").read_bytes()
    record = load(root / f"{slot}.json")
    if digest(raw) != record["audit_sha256"] or digest(raw) != audit_pin:
        raise ValueError(f"Audit pin differs for {slot}")
    response = json.loads(raw)
    if record["status"] != "COMPLETED":
        raise ValueError(f"Expected a completed archival fixture for {slot}")
    candidates = {row["local_ref"]: row for row in record["extraction_candidates"]}
    admitted = {
        row["local_ref"]: row
        for collection in ("attributes", "raw_unmapped")
        for row in record["result"][collection]
    }
    if candidates.keys() != admitted.keys():
        raise ValueError(f"Publication differs from admission for {slot}")
    assert len(candidates) == len(record["extraction_candidates"])
    by_candidate = {row["id"]: row for row in candidates.values()}
    evidence = {}
    for fragment in record["extraction_evidence"]:
        row = by_candidate[fragment["candidate_id"]]
        for identity in ("run_id", "document_page_id", "work_unit_id"):
            assert fragment[identity] == row[identity]
        evidence.setdefault(row["local_ref"], Counter())[fragment["localization"]] += 1
    for ref, item in admitted.items():
        prefix, index = ref.split("-")
        original = response["attributes" if prefix == "attr" else "raw_unmapped"][int(index)]
        published = candidates[ref]
        for key in ("raw_value", "raw_unit", "proposed_value", "proposed_unit"):
            if item.get(key) != original.get(key) or published.get(key) != item.get(key):
                raise ValueError(f"Original, admitted and persisted values differ at {slot}/{ref}")
        if item["equipment_ref"] != original["equipment_ref"]:
            raise ValueError(f"Reference changed at {slot}/{ref}")
        assert published["claimed_owner_ref"] == item["equipment_ref"]
    return response, record, candidates, evidence


def replay(private, source_dirs):
    from powerforge_engineering_model.registry import get_equipment_definition
    from powerforge_extraction.recognition import ImageRecognitionResult
    from powerforge_extraction.stage_contracts import contract_hash

    gold = load(HERE / "gold.json")
    review = load(HERE / "adjudication.json")
    reports = {}
    groups = {name: Counter() for name in ("historical_end_to_end", "conditional_recognition")}
    stages = {
        slot: verified_stage(private, slot, pin) for slot, pin in review["audit_sha256"].items()
    }
    parents = {}
    for slot, pin in review["recognition_sha256"].items():
        raw = (private / f"{slot}.response").read_bytes()
        record = load(private / f"{slot}.json")
        if digest(raw) != pin or record["audit_sha256"] != pin:
            raise ValueError(f"Recognition audit pin differs for {slot}")
        parents[slot] = ImageRecognitionResult.model_validate_json(json.dumps(record["result"]))
    for case in gold["cases"]:
        case_id = case["id"]
        expected = case["attributes"]
        definitions = get_equipment_definition(case["registry_type"]).attributes
        assert expected.keys() == {definition.key for definition in definitions}
        paths = [directory / case["pdf"] for directory in source_dirs]
        source = next((path for path in paths if path.exists()), None)
        if source is None or digest(source.read_bytes()) != case["pdf_sha256"]:
            raise ValueError(f"Source absent or different for {case_id}")
        recognition = review["recognized"][case_id]
        opportunities = {key for key, value in expected.items() if value["state"] in ELIGIBLE}
        row = {
            "stage2": case["stage2"],
            "recognition": recognition,
            "opportunities": sorted(opportunities),
            "assertions": [],
        }
        reports[case_id] = row
        if case["stage2"] is None:
            row["coverage"] = "STAGE2_NOT_RUN"
            continue
        response, record, candidates, evidence = stages[case["stage2"]]
        parent = parents[case["parent"]]
        assert record["result"]["upstream_hash"] == contract_hash(parent)
        assert record["result"]["page_context_hash"] == parent.page_context_hash
        claim_ids = set()
        emitted = set()
        correct = set()
        supported = set()
        located = set()
        faithful = set()
        inferred = set()
        normalized = set()
        registry = Counter()
        repeats = Counter()
        for values in review["rows"][case_id]:
            mark = dict(zip(review["columns"], values, strict=True))
            index = mark["original_index"]
            assert index not in claim_ids
            claim_ids.add(index)
            original = response["attributes"][index]
            ref = f"attr-{index}"
            candidate = candidates[ref]
            key = mark["registry_key"]
            assert (
                key in expected
                and candidate["proposed_attribute_key"] == original["attribute_key"] == key
            )
            key_verdict = (
                "WRONG"
                if index in review["registry_mismatch"].get(case_id, [])
                else "UNCERTAIN"
                if expected[key]["state"] in {"NOT_ESTABLISHED", "AMBIGUOUS"}
                else "CORRECT"
            )
            registry[key_verdict] += 1
            repeats[key] += 1
            row["assertions"].append(
                mark
                | {
                    "registry_verdict": key_verdict,
                    "ref": ref,
                    "association": candidate["association"],
                    "mapping_status": candidate["mapping_status"],
                    "reason": candidate["reason_code"],
                    "value_source_support": candidate["value_source_support"],
                    "published_evidence": dict(evidence.get(ref, {})),
                }
            )
            if key not in opportunities or mark["owner"] != "YES":
                continue
            emitted.add(key)
            if mark["literal"] == "MATCH" and expected[key]["state"] != "INFERABLE":
                faithful.add(key)
            if mark["engineering"] != "MATCH":
                continue
            correct.add(key)
            if mark["evidence_support"] == "YES":
                supported.add(key)
            if mark["evidence_localization"] == "YES":
                located.add(key)
            if expected[key]["state"] == "INFERABLE" and original["origin"] == "INFERRED":
                inferred.add(key)
            if mark["normalization"] == "CORRECT":
                assert candidate["mapping_status"] == "MAPPED"
                normalized.add(key)
        row["counts"] = dict(
            opportunities=len(opportunities),
            direct_or_compound=sum(expected[k]["state"] != "INFERABLE" for k in opportunities),
            inference_opportunities=sum(expected[k]["state"] == "INFERABLE" for k in opportunities),
            emitted=len(emitted),
            correct=len(correct),
            faithful=len(faithful),
            supported=len(supported),
            located=len(located),
            inferred=len(inferred),
            normalized=len(normalized),
        )
        row["claim_counts"] = {
            "registry": dict(registry),
            "reviewed": len(claim_ids),
            "wrong_owner": sum(mark["owner"] == "NO" for mark in row["assertions"]),
            "repeated_key_claims": sum(count - 1 for count in repeats.values()),
        }
        groups["historical_end_to_end"].update(row["counts"])
        if recognition != "MISSING":
            groups["conditional_recognition"].update(row["counts"])
    return {
        "version": "f1-c1-replay-v1",
        "fixture_sha256": {
            name: digest((HERE / name).read_bytes()) for name in ("gold.json", "adjudication.json")
        },
        "groups": {name: dict(counter) for name, counter in groups.items()},
        "cases": reports,
        "page_admission": {
            slot: {
                "original": len(raw["attributes"]) + len(raw["raw_unmapped"]),
                "published": len(candidates),
                "quarantined": record["performance"]["assertions_quarantined"],
                "reasons": dict(
                    Counter(row["reason_code"] or "MAPPED" for row in candidates.values())
                ),
            }
            for slot, (raw, record, candidates, _) in stages.items()
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("sources", nargs="+", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(replay(args.private, args.sources), indent=2) + "\n")
