"""Build a private arm-blinded claim queue from immutable campaign evidence."""

import argparse
import json
import os
import secrets
from pathlib import Path

from matrix import ARMS, digest, pages, read, verify_annotations, write


def settlement(root, arm, slot):
    archive = root / arm / "audit"
    path = archive / f"{slot}.settlement.json"
    if not path.is_file():
        return None, None
    record = read(path)
    raw = (archive / f"{slot}.output").read_bytes()
    if digest(raw) != record["audit_sha256"]:
        raise ValueError(f"Audit for {slot} changed")
    return record, raw


def packet(root, annotations, destination, continuations=()):
    verify_annotations(annotations)
    gold = read(annotations[0])["pages"] | read(annotations[1])["pages"]
    arm_order = list(ARMS)
    secrets.SystemRandom().shuffle(arm_order)
    labels = dict(zip(arm_order, ("X", "Y"), strict=True))
    result = {}

    def find_settlement(arm, slot):
        for directory in (root, *continuations):
            record, raw = settlement(directory, arm, slot)
            if record is not None:
                return record, raw
        return None, None

    for row in pages():
        case = row["id"]
        recognition, _ = find_settlement("A", case + "R")
        result[case] = {
            "source_sha256": row["pdf_sha256"],
            "page": row["page"],
            "engineering_reference": gold[case],
            "shared_recognition": recognition["result"] if recognition else None,
            "claims": {},
        }
        for arm, label in sorted(labels.items(), key=lambda item: item[1]):
            record, raw = find_settlement(arm, case + arm)
            if record is None:
                result[case]["claims"][label] = {"state": "NO_SETTLEMENT"}
                continue
            try:
                payload = json.loads(raw)
            except (ValueError, UnicodeError):
                payload = None
            original = payload.get("assertions") if isinstance(payload, dict) else None
            final = record["result"] or {}
            admitted = {claim["ordinal"]: claim for claim in final.get("assertions", [])}
            if isinstance(original, list) and not admitted.keys() <= set(
                range(1, len(original) + 1)
            ):
                raise ValueError(f"{case} admitted ordinal is absent from the provider response")
            rejected = {issue["index"] + 1: issue for issue in record["rejections"]}
            result[case]["claims"][label] = {
                "state": record["status"],
                "audit_sha256": record["audit_sha256"],
                "fatal_diagnostics": record["diagnostics"],
                "claims": [
                    {
                        "ordinal": ordinal,
                        "original": claim,
                        "admitted": admitted.get(ordinal),
                        "quarantine": rejected.get(ordinal),
                        "engineering_verdict": None,
                    }
                    for ordinal, claim in enumerate(original or [], 1)
                ]
                if isinstance(original, list)
                else None,
            }
    os.umask(0o077)
    destination.mkdir(mode=0o700, exist_ok=False)
    write(destination / "review.json", result)
    write(destination / "unblinding-key.json", labels)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("campaign", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--annotations", nargs=2, type=Path, required=True)
    parser.add_argument("--continuation", type=Path, action="append", default=[])
    args = parser.parse_args()
    packet(args.campaign, args.annotations, args.output, args.continuation)
