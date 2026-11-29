"""Reconstruct prompt-only requests and compare pins without network transport."""

import argparse
import base64
import json
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from powerforge_extraction.extraction_profile import image_recognition_manifest, structured_schema
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.provider_body import encoded_body
from powerforge_extraction.recognition import (
    ImageRecognitionProviderResponse,
    instructions,
    recognition_catalog_text,
)

HERE = Path(__file__).resolve().parent
CASES = ("H05", "H06", "H08", "H07", "D04", "D05")


def digest(raw):
    return sha256(raw).hexdigest()


def preflight(private, archive):
    existing = instructions()
    candidate = (HERE / "candidate-guidance.txt").read_text().rstrip()
    candidate += "\n" + recognition_catalog_text()
    schema = structured_schema(ImageRecognitionProviderResponse.model_json_schema())
    canonical = image_recognition_manifest()
    assert identity_hash(schema) == canonical["transport_schema_hash"]
    dev = json.loads((HERE.parent / "development-results.json").read_bytes())
    holdout = json.loads((HERE.parent / "holdout-preflight.json").read_bytes())
    dev = [row for row in dev["rows"] if row["scenario"] == "success"]
    rows = {f"D{i:02}": row for i, row in enumerate(dev, 1)}
    rows.update({row["id"]: row for row in holdout["pages"]})
    pins = {}
    for case in CASES:
        row = rows[case]
        if case.startswith("H"):
            original = json.loads((private / f"{case}-stage1.json").read_bytes())
        else:
            name = f"{Path(row['pdf']).stem}-{row['page']}-C3.json"
            original = json.loads((archive / name).read_bytes())
        (message,) = original["input"]
        (item,) = message["content"]
        image = base64.b64decode(item["image_url"].split(",", 1)[1], validate=True)
        assert item["type"] == "input_image" and item["detail"] == "high"
        assert digest(image) == (row.get("image_sha256") or row["analysis_image_sha256"])
        body = original | {
            "instructions": existing,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "equipment_recognition",
                    "strict": True,
                    "schema": schema,
                }
            },
        }
        control = encoded_body(body, recognition=True)
        assert digest(control) == (row.get("body_sha256") or row["recognition_body_sha256"])
        proposed = encoded_body(body | {"instructions": candidate}, recognition=True)
        assert {key for key in body if body[key] != json.loads(proposed)[key]} == {"instructions"}
        pins[case] = dict(
            pdf=row["pdf"],
            page=row["page"],
            pdf_sha256=row["pdf_sha256"],
            image_sha256=digest(image),
            control=dict(body_sha256=digest(control), body_bytes=len(control)),
            candidate=dict(body_sha256=digest(proposed), body_bytes=len(proposed)),
        )
    slots = []
    for repeat, sequence in ((1, CASES), (2, CASES[::-1])):
        for case in sequence:
            parity = (CASES.index(case) + repeat) % 2
            for arm in ("control", "candidate") if parity else ("candidate", "control"):
                slots.append(
                    dict(
                        slot=len(slots) + 1,
                        case=case,
                        trial=repeat,
                        arm=arm,
                        body_sha256=pins[case][arm]["body_sha256"],
                    )
                )
    reserve = Decimal("0.537288")
    return (
        {
            "status": "PROPOSED_NO_LIVE_AUTHORIZATION",
            "baseline": "537bd34",
            "model": "gpt-6-luna",
            "service_tier": "default",
            "reasoning_field": "omitted",
            "detail": "high",
            "store": False,
            "provider_timeout_seconds": 100,
            "max_output_tokens_per_call": 16384,
            "automatic_retries": 0,
            "max_paid_calls": len(slots),
            "input_token_reservation": 1050000 * len(slots),
            "output_token_reservation": 16384 * len(slots),
            "reserved_usd_per_call": str(reserve),
            "reservation_usd": str(reserve * len(slots)),
            "proposed_hard_cap_usd": "13.00",
            "canonical_recognition_manifest": canonical,
            "control_full_instructions_sha256": digest(existing.encode()),
            "candidate_full_instructions_sha256": digest(candidate.encode()),
            "source_pins": pins,
            "slots_in_order": slots,
        },
        existing,
        candidate,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    output, control, proposal = preflight(args.private, args.archive)
    (HERE / "matched-preflight.json").write_text(json.dumps(output, indent=2) + "\n")
    for arm, text in (("control", control), ("candidate", proposal)):
        (HERE / f"{arm}-full-instructions.txt").write_bytes(text.encode())
