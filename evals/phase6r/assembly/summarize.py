"""Export assembly evaluation telemetry without provider output or engineering values."""

import argparse
import json
import sqlite3
from hashlib import sha256
from pathlib import Path

from summarize_screen import export_campaign, read

from powerforge_extraction.identities import identity_hash

MEMBERSHIP_OPPORTUNITIES = {
    "M07": 1,
    "M13": 4,
    "M14": 5,
    "S01": 4,
    "E01": 2,
    "L33": 7,
    "L34": 7,
    "L35": 5,
}


def summarize(archive):
    matrix = archive / "matrix.json"
    plan = read(matrix)
    pins = {row["slot"]: row for row in plan["slots"]}
    sources = {slot[:-1]: pin for slot, pin in pins.items() if slot.endswith("R")}
    with sqlite3.connect(
        f"{(archive / 'dispatch.sqlite').resolve().as_uri()}?mode=ro", uri=True
    ) as db:
        if db.execute("SELECT digest FROM campaign").fetchone() != (
            sha256(matrix.read_bytes()).hexdigest(),
        ):
            raise ValueError("Ledger is bound to a different matrix")
        receipts = {
            slot: (receipt, wire, state)
            for slot, receipt, wire, state in db.execute(
                "SELECT slot, request_hash, wire_hash, state FROM dispatch"
            )
        }
    for slot, (receipt, wire, state) in receipts.items():
        if state != "settled":
            continue
        pin = read(archive / f"{slot}.request-pin.json")
        if pin["body_sha256"] != wire or wire != receipt:
            raise ValueError("Dispatch differs from its verified request pin")
        if slot.endswith("R"):
            if (
                wire != pins[slot]["recognition_body_sha256"]
                or pin["prerequisite_sha256"] is not None
            ):
                raise ValueError("Stage 1 dispatch differs from the frozen source manifest")
        else:
            prior = read(archive / f"{pins[slot]['prerequisite']}.settlement.json")["result"]
            result = read(archive / f"{slot}.settlement.json")["result"]
            if pin["prerequisite_sha256"] != identity_hash(prior) or (
                result
                and (result["upstream_hash"], result["page_context_hash"])
                != (pin["prerequisite_sha256"], prior["page_context_hash"])
            ):
                raise ValueError("Stage 2 differs from the exact recognition prerequisite")

    targets = {
        case: {"opportunities": range(MEMBERSHIP_OPPORTUNITIES.get(case, 0)), "owners": ()}
        for case in sources
    }
    result = export_campaign(
        archive,
        matrix,
        targets,
        sources,
        {},
        (
            ("mixed", tuple(c for c in sources if c.startswith("M"))),
            ("assembly_documents", tuple(c for c in sources if not c.startswith("M"))),
        ),
        version="assembly-relationships-live-v1",
    )
    result["profile_sha256"] = plan["profile_sha256"]
    for case, row in result["pages"].items():
        rec = read(archive / f"{case}R.settlement.json")
        raw = archive / f"{case}R.output"
        if not rec or not rec["result"]:
            continue
        page = rec["result"]
        evidence = rec["extraction_evidence"]
        equipment = {entry["local_ref"]: entry for entry in page["equipment"]}
        published = {entry["local_ref"]: entry for entry in rec["candidates"]}
        if equipment.keys() != published.keys():
            raise ValueError("Published equipment differs from the canonical result")
        for ref, entry in equipment.items():
            candidate = published[ref]
            persisted = sum(
                fragment["role"] == "PARENT"
                and fragment["candidate_id"] == candidate["id"]
                and fragment["document_page_id"] == candidate["document_page_id"]
                for fragment in evidence
            )
            if persisted != sum(loc["role"] == "PARENT" for loc in entry["evidence"]):
                raise ValueError("Published association evidence differs from the canonical result")
        original = read(raw)
        row["relationships"] = {
            "proposed": sum(
                e["parent_row"] is not None or e["parent_tag"] is not None
                for e in original["equipment"]
            ),
            "local": sum(entry["parent_ref"] is not None for entry in equipment.values()),
            "unresolved": sum(entry["parent_tag"] is not None for entry in equipment.values()),
            "rejected": (rec["performance"] or {}).get("recognition_rejected_relationships", 0),
        }
        row["request_image"] = {
            key: sources[case][key]
            for key in ("analysis_sha256", "image_width_px", "image_height_px")
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.archive), indent=2, sort_keys=True))
