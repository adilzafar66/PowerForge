"""Verify the final offline matrix and the shared 57-slot reservation envelope."""

import json
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import eaton_continuation as eaton
import pytest
from live_driver import Campaign, digest
from matrix import matrix, pages, resume_prefix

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

    spec = matrix(pages())
    slots = spec["slots"]
    for document in (historical, holdout):
        for row in document["pages"]:
            assert row["sharing"].startswith("REQUIRES_")
            assert row["provider_png_sha256"] and row["recognition_body_sha256"]
            case = row["id"]
            page_slots = [slot for slot in slots if slot["slot"][:-1] == case]
            assert [slot["slot"][-1] for slot in page_slots] == ["R", *row["arm_order"]]
            assert {slot["image_sha256"] for slot in page_slots} == {row["provider_png_sha256"]}
            assert {slot["pdf_sha256"] for slot in page_slots} == {row["pdf_sha256"]}
            assert {slot["prerequisite"] for slot in page_slots[1:]} == {case + "R"}
    assert len(slots) == budget["max_provider_calls"] == 57
    assert len({row["slot"] for row in slots}) == 57
    assert (
        arms["A"]["profile"]["manifest"]["stages"][0]
        == arms["B"]["profile"]["manifest"]["stages"][0]
    )

    tariff = {key: budget[key] for key in ("reserved_per_call_usd", "proposed_hard_cap_usd")}
    assert Decimal(tariff["reserved_per_call_usd"]) * 57 == Decimal(budget["maximum_reserved_usd"])
    path = tmp_path / "matrix.json"
    assert spec["tariff"] == tariff
    path.write_text(json.dumps(spec | {"strict_order": True}))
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


def test_resume_keeps_consumed_prefix_and_rejects_unknown_or_changed_audits(tmp_path):
    spec = matrix(pages())
    for name in (
        "arm-pins.json",
        "historical-pages.json",
        "holdout-pages.json",
        "review-protocol.json",
    ):
        (tmp_path / name).write_bytes((HERE / name).read_bytes())
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(spec))
    slots = [item["slot"] for item in spec["slots"]]
    campaign = Campaign(path, tmp_path / "dispatch.sqlite", digest(path.read_bytes()), slots)
    raw = b'{"fixture":true}'
    for slot in slots[:16]:
        parent = tmp_path / ("A" if slot[-1] == "R" else slot[-1]) / "audit"
        parent.mkdir(parents=True, exist_ok=True)
        (parent / f"{slot}.request-pin.json").write_text(json.dumps({"body_sha256": "wire"}))
        (parent / f"{slot}.settlement.json").write_text(
            json.dumps({"status": "COMPLETED", "audit_sha256": digest(raw)})
        )
        (parent / f"{slot}.output").write_bytes(raw)
        unit = uuid4()
        campaign.reserve(slot, unit, "wire", "wire")
        campaign.verify_response(
            slot,
            unit,
            {
                "model": "gpt-6-luna",
                "service_tier": "default",
                "correlation": str(unit),
                "output_hash": digest(raw),
                "response_id": "resp_" + str(unit),
                "provider_request_id": "req_" + str(unit),
                "usage": {},
            },
            digest(raw),
        )
        campaign.finish(slot)
    assert resume_prefix(tmp_path, spec, live=False) == 5
    with pytest.raises(ValueError, match="different provider mode"):
        resume_prefix(tmp_path, spec, live=True)
    audit = tmp_path / "A" / "audit" / "D06R.output"
    audit.write_bytes(b"changed")
    with pytest.raises(ValueError, match="intact"):
        resume_prefix(tmp_path, spec)
    audit.write_bytes(raw)
    campaign.reserve(slots[16], uuid4(), "wire", "wire")
    with pytest.raises(ValueError, match="exact settled"):
        resume_prefix(tmp_path, spec)


def test_eaton_continuation_copies_the_ledger_and_fences_consumed_slots(tmp_path, monkeypatch):
    spec = matrix(pages())
    root = tmp_path / "original"
    root.mkdir()
    continuation = tmp_path / "interrupted-segment"
    recovery = tmp_path / "eaton-offline-recovery"
    recovery.mkdir()
    for name in spec["manifest_sha256"]:
        (root / name).write_bytes((HERE / name).read_bytes())
    pin = root / "matrix.json"
    pin.write_text(json.dumps(spec))
    ledger = root / "dispatch.sqlite"
    order = [row["slot"] for row in spec["slots"] if row["slot"] not in eaton.SKIPPED]
    campaign = Campaign(pin, ledger, digest(pin.read_bytes()), order)
    raw = b'{"fixture":true}'
    monkeypatch.setattr(eaton, "EATON_BASELINE_BODY", "request")
    monkeypatch.setattr(eaton, "EATON_BASELINE_OUTPUT", digest(raw))
    monkeypatch.setattr(eaton, "EATON_RECOGNITION_OUTPUT", digest(raw))
    for slot in order[:36]:
        arm = "A" if slot.endswith("R") else slot[-1]
        archive = (root if slot.startswith("D") else continuation) / arm / "audit"
        archive.mkdir(parents=True, exist_ok=True)
        (archive / f"{slot}.request-pin.json").write_text(
            json.dumps(
                {
                    "body_sha256": "request",
                    "prerequisite_sha256": "prerequisite",
                }
            )
        )
        campaign.reserve(slot, uuid4(), "request", "request")
        if slot == "E02A":
            break
        campaign.db.execute(
            "INSERT INTO provider_response(slot,response_id) VALUES (?, ?)", (slot, f"test-{slot}")
        )
        campaign.finish(slot)
        (archive / f"{slot}.settlement.json").write_text(
            json.dumps({"status": "COMPLETED", "audit_sha256": digest(raw)})
        )
        (archive / f"{slot}.output").write_bytes(raw)
    campaign.db.close()
    before = digest(ledger.read_bytes())
    monkeypatch.setattr(eaton, "ORIGINAL_LEDGER_SHA256", before)
    (recovery / "E02A.retained-output.json").write_bytes(raw)
    (recovery / "E02A.offline-summary.json").write_text(
        json.dumps(
            {
                "request_sha256": "request",
                "prerequisite_sha256": "prerequisite",
                "response_sha256": digest(raw),
                "ledger_sha256_before_and_after": before,
            }
        )
    )
    copy = tmp_path / "copy.sqlite"
    allowed = eaton.prepare_eaton_ledger(root, continuation, copy, spec)
    assert allowed == order[36:]
    assert allowed[0] == "E02B" and len(allowed) == 19
    fork = Campaign(pin, copy, digest(pin.read_bytes()), allowed)
    for blocked in ("E02A", "E02R", "H04A", "D01A"):
        with pytest.raises(ValueError, match="approval"):
            fork.reserve(blocked, uuid4(), "request", "request")
    fork.reserve("E02B", uuid4(), "request", "request")
    with pytest.raises(ValueError, match="stopped"):
        fork.reserve("E03R", uuid4(), "request", "request")
    fork.finish("E02B")
    for slot in allowed[1:]:
        fork.reserve(slot, uuid4(), "request", "request")
        fork.finish(slot)
    assert fork.db.execute("SELECT count(*),sum(reservation) FROM dispatch").fetchone() == (
        55,
        29_550_840,
    )
    assert fork.db.execute("SELECT state FROM dispatch WHERE slot='E02A'").fetchone() == (
        eaton.DISPOSITION,
    )
    fork.db.close()
    assert digest(ledger.read_bytes()) == before
    (recovery / "E02A.retained-output.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="reviewed record"):
        eaton.prepare_eaton_ledger(root, continuation, tmp_path / "refused.sqlite", spec)
