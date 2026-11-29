"""Build and execute the frozen F1-B5-D experiment in an isolated worker process."""

import json
from pathlib import Path
from unittest.mock import patch

from live_driver import Campaign, digest
from sqlalchemy import select
from test_offline import STAGE1, STAGE2, admit, prepare

from powerforge_extraction.extraction_profile import PROMPTS, extraction_profile
from powerforge_extraction.models import ExtractionAICall, ExtractionRun, ExtractionWorkUnit
from powerforge_extraction.orchestration import ExtractionCoordinator
from powerforge_extraction.publication_records import Candidate, Fragment
from powerforge_extraction.stage_execution import StageResult, validate_plan
from powerforge_shared.config import Settings
from test_extraction_operations import advance, new_source, wait_for_availability

HERE = Path(__file__).resolve().parent
PREFLIGHT = HERE / "matched-preflight.json"
MATRIX = HERE / "matched-execution.json"


def load(path):
    return json.loads(path.read_bytes())


def configure(settings):
    settings.extraction_use_fake_provider = False
    settings.extraction_max_attempts = 1
    settings.extraction_backoff_seconds = 0
    settings.extraction_attribute_input_version = "compact-page-v1"
    settings.extraction_attribute_prompt_variant = "core-catalog-v1"
    settings.extraction_attribute_output_version = "server-owned-assertions-v1"
    settings.extraction_attribute_reasoning_effort = "medium"
    return settings


def arm_scope(arm):
    # The scoped resource is installed before admission and stays fixed through settlement.
    raw = (HERE / f"{arm}-full-instructions.txt").read_bytes()
    return patch.dict(PROMPTS, {STAGE1: raw.decode("utf-8")})


def execution_matrix():
    frozen = load(PREFLIGHT)
    parent = load(HERE.parent / "live-matrix.json")
    resources = [
        PREFLIGHT,
        *(HERE / f"{arm}-full-instructions.txt" for arm in ("control", "candidate")),
    ]
    pins = {resource.name: digest(resource.read_bytes()) for resource in resources}
    profiles = {}
    settings = configure(Settings(_env_file=None))
    assert digest(PROMPTS[STAGE1].encode()) == frozen["control_full_instructions_sha256"]
    for arm in ("control", "candidate"):
        assert pins[f"{arm}-full-instructions.txt"] == frozen[f"{arm}_full_instructions_sha256"]
        with arm_scope(arm):
            profile = extraction_profile(settings)
            profiles[arm] = profile.identity_hash
    assert profiles["control"] == parent["execution_profile_sha256"]
    assert profiles["control"] != profiles["candidate"]

    slots = []
    for spec in frozen["slots_in_order"]:
        source = frozen["source_pins"][spec["case"]]
        slots.append(
            {
                **spec,
                "slot": f"{spec['slot']:02}",
                "stage": STAGE1,
                "source_pin": source["pdf_sha256"],
                "image_pin": source["image_sha256"],
                "body_pin": spec["body_sha256"],
                "execution_profile_sha256": profiles[spec["arm"]],
            }
        )
    assert len(slots) == frozen["max_paid_calls"] == 24
    tariff = parent["tariff"] | {
        "basis": "f1b5d-luna-standard-nonregional-v1",
        "reserved_per_call_usd": frozen["reserved_usd_per_call"],
        "max_reservation_usd": frozen["reservation_usd"],
        "proposed_hard_cap_usd": frozen["proposed_hard_cap_usd"],
    }
    return parent | {
        "version": "f1b5d-matched-v1",
        "implementation_commit": frozen["baseline"],
        "selection_status": frozen["status"],
        "manifest_sha256": pins,
        "arm_profiles": profiles,
        "strict_order": True,
        "max_paid_admissions": len(slots),
        "token_reservation": {
            "input": frozen["input_token_reservation"],
            "output_including_reasoning": frozen["output_token_reservation"],
            "total": frozen["input_token_reservation"] + frozen["output_token_reservation"],
        },
        "tariff": tariff,
        "slots": slots,
    }


def run(ctx, engine, directories, destination, approved_digest, approved_slots, **provider):
    assert execution_matrix() == load(MATRIX)
    campaign = Campaign(MATRIX, destination / "ledger.sqlite", approved_digest, approved_slots)
    assert campaign.approved == set(campaign.slots)
    if campaign.db.execute("SELECT 1 FROM dispatch LIMIT 1").fetchone():
        raise ValueError("Matched comparison requires a fresh ledger")
    settings = configure(ctx["settings"])
    sources = load(PREFLIGHT)["source_pins"]
    prepared = {}
    uploaded = {}
    for case, row in sources.items():
        directory = directories["holdout" if case.startswith("H") else "development"]
        path = directory / row["pdf"]
        if path not in uploaded:
            original = path.read_bytes()
            assert digest(original) == row["pdf_sha256"], case
            uploaded[path] = new_source(ctx, path.name, original)
        prepared[case] = uploaded[path] | {"pages": [row["page"]]}
        prepare(ctx, prepared[case], engine)

    # Establish image bindings before the first dispatch, under each profile.
    def admit_checked(source, image_pin, profile):
        operation, run_id, units = admit(ctx, source)
        with ctx["factory"]() as session:
            unit = session.get(ExtractionWorkUnit, units[STAGE1])
            assert validate_plan(session, unit, profile).image.sha256 == image_pin
        return operation, run_id, units

    def cancel_and_reconcile(operation, run_id):
        with ctx["factory"].begin() as session:
            if session.get(ExtractionRun, run_id).status in {"PENDING", "RUNNING"}:
                ExtractionCoordinator(session, settings).cancel(run_id)
        advance(ctx, operation)

    for arm, expected in campaign.matrix["arm_profiles"].items():
        with arm_scope(arm):
            profile = extraction_profile(settings)
            assert profile.identity_hash == expected
            for case, source in prepared.items():
                image_pin = sources[case]["image_sha256"]
                operation, run_id, _ = admit_checked(source, image_pin, profile)
                cancel_and_reconcile(operation, run_id)

    for spec in campaign.slots.values():
        slot, arm, case = spec["slot"], spec["arm"], spec["case"]
        with arm_scope(arm):
            profile = extraction_profile(settings)
            operation, run_id, units = admit_checked(prepared[case], spec["image_pin"], profile)
            try:
                unit_id = units[STAGE1]
                wait_for_availability(ctx, unit_id)
                raw = campaign.execute(
                    slot, unit_id, ctx["factory"], ctx["storage"], settings, **provider
                )
                with ctx["factory"]() as session:
                    unit = session.get(ExtractionWorkUnit, unit_id)
                    assert session.get(ExtractionWorkUnit, units[STAGE2]).attempt_number == 1
                    assert session.get(ExtractionWorkUnit, units[STAGE2]).status == "PENDING"
                    result = session.get(StageResult, unit_id)
                    call = session.scalar(
                        select(ExtractionAICall).where(ExtractionAICall.work_unit_id == unit_id)
                    )
                    record = {
                        **spec,
                        "run_id": str(run_id),
                        "work_unit_id": str(unit_id),
                        "status": str(unit.status),
                        "error": unit.error_code,
                        "performance": unit.performance,
                        "provider_duration_ms": call.duration_ms,
                        "result": result.payload if result else None,
                        "audit_sha256": digest(raw),
                    }
                    for relation in (Candidate, Fragment):
                        rows = session.execute(
                            select(relation.__table__).where(relation.work_unit_id == unit_id)
                        ).mappings()
                        record[relation.__tablename__] = [dict(row) for row in rows]
                with (destination / f"{slot}.response").open("xb") as stream:
                    stream.write(raw)
                with (destination / f"{slot}.json").open("x") as stream:
                    json.dump(record, stream, default=str)
                print(slot, case, arm, record["status"], flush=True)
            finally:
                cancel_and_reconcile(operation, run_id)
    return campaign
