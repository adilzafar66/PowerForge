"""Verify the frozen 13-slot envelope and rehearse its ledger with synthetic receipts."""

import argparse
import json
import sys
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "f1b5"))
from live_driver import Campaign  # noqa: E402


def digest(raw):
    return sha256(raw).hexdigest()


def verify_annotations(pins, path):
    assert digest(path.read_bytes()) == pins["private_expectations_sha256"]
    annotations = json.loads(path.read_bytes())
    assert annotations.keys() == pins["pages"].keys()
    slots = {}
    opportunities = set()
    for case, page in pins["pages"].items():
        review = annotations[case]
        assert all(review[k] == page[k] for k in ("page", "pdf_sha256")), case
        assert len(review["opportunities"]) == page["attribute_opportunities"], case
        assert len(review["owners"]) == page["owners"], case
        for opportunity in review["opportunities"]:
            assert opportunity["owner"] in review["owners"], (case, opportunity["id"])
            assert opportunity["id"] not in opportunities
            opportunities.add(opportunity["id"])
        recognition = page["recognition_slots"]
        for slot in recognition:
            assert slot not in slots
            slots[slot] = {
                "slot": slot,
                "stage": "EQUIPMENT_RECOGNITION",
                "case": case,
                "page": page["page"],
                "pdf_sha256": page["pdf_sha256"],
                "image_sha256": page["provider_png_sha256"],
                "recognition_body_sha256": page["recognition_body_sha256"],
            }
        if slot := page["attribute_slot"]:
            (parent,) = recognition
            assert slot not in slots
            slots[slot] = {
                key: slots[parent][key] for key in ("case", "page", "pdf_sha256", "image_sha256")
            } | {"slot": slot, "stage": "ATTRIBUTE_EXTRACTION", "prerequisite": parent}
    assert len(slots) == pins["budget"]["max_calls"] == len(pins["slot_order"])
    assert len(opportunities) == pins["denominators"]["attribute_total"]
    assert set(pins["identifier_opportunities"]) <= opportunities
    order = pins["slot_order"]
    for index, slot in enumerate(order):
        if prerequisite := slots[slot].get("prerequisite"):
            assert order[index - 1] == prerequisite
    return [slots[slot] for slot in order]


def rejected(operation, expected):
    try:
        operation()
    except (RuntimeError, ValueError) as error:
        assert expected in str(error), str(error)
    else:
        raise AssertionError("Unsafe ledger operation succeeded")


def exercise(directory, pins, slots, clean_skip):
    budget = pins["budget"]
    rates = budget["reserve_rates_usd_per_million"]
    per_slot = (
        budget["input_tokens_reserved_per_slot"] * Decimal(rates["input"])
        + budget["output_tokens_max_per_slot"] * Decimal(rates["output"])
    ) / Decimal(1_000_000)
    assert per_slot * budget["max_calls"] == Decimal(budget["reservation_usd"])
    manifest = directory / "matrix.json"
    pin_file = directory / "milestone-1-pins.json"
    pin_file.write_bytes((HERE / pin_file.name).read_bytes())
    matrix = {
        "manifest_sha256": {pin_file.name: digest(pin_file.read_bytes())},
        "slots": slots,
        "max_paid_admissions": budget["max_calls"],
        "max_context_tokens_per_call": budget["input_tokens_reserved_per_slot"],
        "max_output_tokens_per_call": budget["output_tokens_max_per_slot"],
        "model": pins["isolated_profile"]["profile"]["model"],
        "service_tier": pins["campaign_operating_settings"]["service_tier"],
        "tariff": {
            "reserved_per_call_usd": str(per_slot),
            "proposed_hard_cap_usd": budget["hard_cap_usd"],
        },
        # Full-path test also exercises Campaign's fixed contiguous order guard.
        # Conditional scheduling uses the manifest's outer iteration, including unpaid skips.
        "strict_order": not clean_skip,
    }
    manifest.write_text(json.dumps(matrix, sort_keys=True))
    approved = [row["slot"] for row in slots]
    identity = digest(manifest.read_bytes())
    campaign = Campaign(manifest, directory / "ledger.sqlite", identity, approved)
    with closing(campaign.db) as db:
        rejected(lambda: campaign.reserve("99R", UUID(int=99), "mock", "mock"), "explicit approval")
        if not clean_skip:
            rejected(
                lambda: campaign.reserve("02R", UUID(int=99), "mock", "mock"),
                "frozen dispatch order",
            )
        skip = "03A" if clean_skip else None
        expected_order = []
        for index, spec in enumerate(slots, 1):
            slot = spec["slot"]
            if slot == skip:
                # Synthetic empty recognition outcome. Never reserve or reassign the skipped slot.
                assert spec["prerequisite"] == "03R" and expected_order[-1] == "03R"
                continue
            prerequisite = spec.get("prerequisite")
            if prerequisite:
                assert db.execute(
                    "SELECT state FROM dispatch WHERE slot=?", (prerequisite,)
                ).fetchone() == ("settled",)
            unit = UUID(int=index)
            wire = spec.get(
                "recognition_body_sha256", digest(f"mock:{slot}:{prerequisite}".encode())
            )
            raw = digest(f"synthetic response for {slot}".encode())
            campaign.reserve(slot, unit, wire, wire)
            if index == 1:
                rejected(lambda: campaign.reserve("02R", UUID(int=99), "mock", "mock"), "stopped")
            campaign.verify_response(
                slot,
                unit,
                {
                    "model": matrix["model"],
                    "service_tier": matrix["service_tier"],
                    "output_hash": raw,
                    "correlation": str(unit),
                    "response_id": f"mock-{slot}",
                    "provider_request_id": f"request-{slot}",
                    "usage": {"input_tokens": 100, "output_tokens": 20},
                },
                raw,
            )
            campaign.finish(slot)
            expected_order.append(slot)
        assert db.execute("SELECT slot, state FROM dispatch ORDER BY rowid").fetchall() == [
            (slot, "settled") for slot in expected_order
        ]
        assert db.execute("SELECT sum(reservation) FROM dispatch").fetchone()[0] == int(
            per_slot * len(expected_order) * 1_000_000
        )
        assert all(
            not db.execute("SELECT 1 FROM dispatch WHERE slot=?", (f"{i:02}A",)).fetchone()
            for i in (1, 7, 8)
        )
    return len(expected_order)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_annotations", type=Path)
    args = parser.parse_args()
    pins = json.loads((HERE / "milestone-1-pins.json").read_bytes())
    for path, expected in pins["archival_references_sha256"].items():
        assert digest((HERE.parents[2] / path).read_bytes()) == expected, path
    slots = verify_annotations(pins, args.private_annotations)
    with TemporaryDirectory() as full, TemporaryDirectory() as partial:
        print(f"Full ledger settled {exercise(Path(full), pins, slots, False)} mock receipts")
        print(
            f"Conditional ledger settled {exercise(Path(partial), pins, slots, True)} mock receipts"
        )


if __name__ == "__main__":
    main()
