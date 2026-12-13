"""Verify the final offline matrix and the shared 57-slot reservation envelope."""

import json
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from live_driver import Campaign, digest

HERE = Path(__file__).resolve().parent


def test_frozen_paired_slots_and_campaign_cap(tmp_path):
    files = ("arm-pins.json", "historical-pages.json", "holdout-pages.json", "review-protocol.json")
    for name in files:
        (tmp_path / name).write_bytes((HERE / name).read_bytes())
    historical, holdout = (
        json.loads((HERE / f"{name}-pages.json").read_bytes()) for name in ("historical", "holdout")
    )
    budget = json.loads((HERE / "review-protocol.json").read_bytes())["proposed_budget"]
    arms = json.loads((HERE / "arm-pins.json").read_bytes())
    assert (len(historical["pages"]), len(holdout["pages"])) == (11, 8)
    assert sum(page["attribute_opportunities"] for page in historical["pages"]) == 102
    assert sum(page["attribute_opportunities"] for page in holdout["pages"]) == 66

    slots = []
    for document in (historical, holdout):
        for row in document["pages"]:
            assert row["sharing"].startswith("REQUIRES_")
            assert row["provider_png_sha256"] and row["recognition_body_sha256"]
            case = row["id"]
            slots.append({"slot": case + "R", "stage": "EQUIPMENT_RECOGNITION"})
            slots.extend(
                {"slot": case + arm, "stage": "ATTRIBUTE_EXTRACTION", "prerequisite": case + "R"}
                for arm in row["arm_order"]
            )
    assert len(slots) == budget["max_provider_calls"] == 57
    assert len({row["slot"] for row in slots}) == 57
    assert (
        arms["A"]["profile"]["manifest"]["stages"][0]
        == arms["B"]["profile"]["manifest"]["stages"][0]
    )

    tariff = {key: budget[key] for key in ("reserved_per_call_usd", "proposed_hard_cap_usd")}
    assert Decimal(tariff["reserved_per_call_usd"]) * 57 == Decimal(budget["maximum_reserved_usd"])
    path = tmp_path / "matrix.json"
    path.write_text(
        json.dumps(
            {
                "manifest_sha256": {name: digest((tmp_path / name).read_bytes()) for name in files},
                "slots": slots,
                "strict_order": True,
                "max_paid_admissions": 57,
                "tariff": tariff,
            }
        )
    )
    campaign = Campaign(
        path, tmp_path / "ledger.sqlite", digest(path.read_bytes()), [row["slot"] for row in slots]
    )
    with pytest.raises(ValueError, match="frozen dispatch order"):
        campaign.reserve(slots[1]["slot"], uuid4(), "receipt", "wire")
    for row in slots:
        campaign.reserve(row["slot"], uuid4(), "receipt", "wire")
        campaign.finish(row["slot"])
    assert campaign.db.execute("SELECT count(*), sum(reservation) FROM dispatch").fetchone() == (
        57,
        30_625_416,
    )
    with pytest.raises(ValueError, match="exhausted"):
        campaign.reserve(slots[0]["slot"], uuid4(), "receipt", "wire")
