"""Frozen Milestone 3 dispatch order, with durable unpaid skips."""

import json
from decimal import Decimal

from live_driver import Campaign, digest
from sqlalchemy import select
from verify_campaign_readiness import HERE, verify_annotations

from powerforge_extraction.controls import UnitExecution
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_execution import StageResult, prerequisite_result

PINS = HERE / "milestone-1-pins.json"


def frozen_matrix(directory, annotations):
    contents = PINS.read_bytes()
    pins = json.loads(contents)
    slots = verify_annotations(pins, annotations)
    (directory / PINS.name).write_bytes(contents)
    budget = pins["budget"]
    path = directory / "matrix.json"
    path.write_text(
        json.dumps(
            {
                "manifest_sha256": {PINS.name: digest(contents)},
                "slots": slots,
                "model": pins["isolated_profile"]["profile"]["model"],
                "service_tier": pins["campaign_operating_settings"]["service_tier"],
                "max_paid_admissions": budget["max_calls"],
                "max_context_tokens_per_call": budget["input_tokens_reserved_per_slot"],
                "max_output_tokens_per_call": budget["output_tokens_max_per_slot"],
                "tariff": {
                    "reserved_per_call_usd": str(
                        Decimal(budget["reservation_usd"]) / budget["max_calls"]
                    ),
                    "proposed_hard_cap_usd": budget["hard_cap_usd"],
                },
            },
            sort_keys=True,
        )
        + "\n"
    )
    return path


class OrderedCampaign(Campaign):
    """Use the existing reservation ledger, accounting for clean skips in slot order."""

    def __init__(self, matrix_path, ledger_path, approved_digest, approved_slots):
        super().__init__(matrix_path, ledger_path, approved_digest, approved_slots)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS slot_order (
                position INTEGER PRIMARY KEY, slot TEXT UNIQUE NOT NULL
            );
            CREATE TABLE IF NOT EXISTS clean_skip (
                slot TEXT PRIMARY KEY, unit TEXT UNIQUE NOT NULL,
                prerequisite_hash TEXT NOT NULL, result_hash TEXT NOT NULL
            );
            CREATE VIEW IF NOT EXISTS next_slot AS
                SELECT slot_order.slot FROM slot_order
                LEFT JOIN dispatch USING (slot) LEFT JOIN clean_skip USING (slot)
                WHERE dispatch.slot IS NULL AND clean_skip.slot IS NULL
                ORDER BY position LIMIT 1;
            CREATE TRIGGER IF NOT EXISTS ordered_dispatch BEFORE INSERT ON dispatch
            WHEN NEW.slot IS NOT (SELECT slot FROM next_slot)
            BEGIN SELECT RAISE(ABORT, 'Dispatch outside frozen slot order'); END;
            CREATE TRIGGER IF NOT EXISTS ordered_skip BEFORE INSERT ON clean_skip
            WHEN NEW.slot IS NOT (SELECT slot FROM next_slot)
              OR EXISTS (SELECT 1 FROM dispatch WHERE state = 'reserved')
            BEGIN SELECT RAISE(ABORT, 'Skip outside frozen slot order or unsettled dispatch'); END;
        """)
        expected = list(enumerate(self.slots))
        self.db.execute("BEGIN IMMEDIATE")
        try:
            saved = self.db.execute(
                "SELECT position, slot FROM slot_order ORDER BY position"
            ).fetchall()
            if saved and saved != expected:
                raise ValueError("Persisted ordering differs from approved matrix")
            if not saved:
                self.db.executemany("INSERT INTO slot_order VALUES (?, ?)", expected)
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def record_empty_skip(self, slot, unit, factory):
        spec = self.slots[slot]
        if slot not in self.approved or spec["stage"] != "ATTRIBUTE_EXTRACTION":
            raise ValueError("Ineligible conditional skip")
        parent = self.db.execute(
            "SELECT unit, request_hash FROM dispatch WHERE slot=? AND state='settled'",
            (spec["prerequisite"],),
        ).fetchone()
        with factory() as session:
            attempt = session.get(ExtractionWorkUnit, unit)
            if (
                attempt is None
                or attempt.stage != spec["stage"]
                or attempt.page_numbers != [spec["page"]]
                or attempt.attempt_number != 1
                or attempt.status != "COMPLETED"
            ):
                raise ValueError("Skip has no completed bound Stage 2 work unit")
            recognition = prerequisite_result(session, attempt)
            result = session.get(StageResult, unit)
            dispatch = session.get(UnitExecution, unit)
            if (
                recognition is None
                or parent != (str(recognition.work_unit_id), recognition.request_hash)
                or recognition.payload["equipment"]
                or result is None
                or result.outcome != "NO_ELIGIBLE_ATTRIBUTES"
                or result.upstream_hash != recognition.result_hash
                or dispatch.provider_started_at is not None
                or session.scalar(
                    select(ResponseAudit.work_unit_id).where(ResponseAudit.work_unit_id == unit)
                )
                is not None
            ):
                raise ValueError("Skip is not backed by an empty settled recognition prerequisite")
            self.db.execute(
                "INSERT INTO clean_skip VALUES (?, ?, ?, ?)",
                (slot, str(unit), recognition.result_hash, result.result_hash),
            )
