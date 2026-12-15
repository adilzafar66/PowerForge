"""No-network production-path rehearsal of the exact frozen Phase 6R live matrix."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx2
import pytest
from live_driver import digest
from release_campaign import PINS, OrderedCampaign, frozen_matrix
from screen_dispatch import ATTRIBUTES, RECOGNITION, Screen
from sqlalchemy import text
from test_live_screen import verify_audits
from test_offline import admit, output, prepare

from extraction_worker.tesseract import TesseractProvider
from powerforge_document_processing.storage.s3 import S3ObjectStorage
from powerforge_extraction.controls import UnitExecution
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.orchestration import ExtractionCoordinator
from powerforge_extraction.provider_body import encode_request
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_execution import StageResult, request_for
from powerforge_shared.config import get_settings
from test_extraction_operations import (
    advance,
    canonical_attribute,
    new_source,
    wait_for_availability,
)
from test_extraction_operations import operation_context as operation_context

DATABASE = "pf_6r_m3_live_rehearsal"
RUNTIME = "6b94be903753fdcdfa6f5efd53fe97972eacdad7"


def mock_stage(raw, calls):
    def respond(request):
        assert str(request.url) == "https://offline.invalid/v1/responses"
        unit = request.headers["x-client-request-id"]
        calls.append((unit, digest(request.content)))
        return httpx2.Response(
            200,
            json=output(raw) | {"id": "resp_" + unit, "service_tier": "default"},
            headers={"x-request-id": "req_" + unit},
        )

    return httpx2.MockTransport(respond)


def owner_fixture(owners):
    rows = {key: i for i, key in enumerate(owners, 1)}
    return [
        {
            "type": owner["registry_type"],
            "tag": owner.get("exact_tag", owner.get("tag")),
            "type_locations": [],
            "tag_locations": [],
        }
        | ({"parent_row": rows[owner["parent"]]} if owner.get("parent") in rows else {})
        for owner in owners.values()
    ]


def local_completion(ctx, operation, run, unit_id, *, isolate):
    if isolate:
        with ctx["factory"].begin() as session:
            unit = session.get(ExtractionWorkUnit, unit_id)
            assert (unit.status, unit.attempt_number) == ("PENDING", 1)
            ExtractionCoordinator(session, ctx["settings"]).cancel(run)
    else:
        wait_for_availability(ctx, unit_id)

        def forbidden(_claim):
            pytest.fail("Recognition-only or empty attribute work called the provider factory")

        assert execute_unit(unit_id, ctx["factory"], ctx["storage"], ctx["settings"], forbidden)
    advance(ctx, operation)
    with ctx["factory"]() as session:
        assert session.get(UnitExecution, unit_id).provider_started_at is None
        assert session.get(ResponseAudit, unit_id) is None
        unit = session.get(ExtractionWorkUnit, unit_id)
        result = session.get(StageResult, unit_id)
        if isolate:
            assert unit.status == "CANCELLED" and result is None
        else:
            assert unit.status == "COMPLETED" and result.outcome == "NO_ELIGIBLE_ATTRIBUTES"


def body_for(ctx, profile, unit_id):
    with ctx["factory"]() as session:
        key = session.get(ExtractionWorkUnit, unit_id).unit_key
    claim = SimpleNamespace(profile=profile, unit_id=unit_id, unit_key=key, attempt_number=1)
    _, request, _ = request_for(ctx["factory"], ctx["storage"], claim)
    return encode_request(request)


def new_campaign(directory, annotations):
    directory.mkdir(mode=0o700)
    path = frozen_matrix(directory, annotations)
    matrix = json.loads(path.read_bytes())
    return OrderedCampaign(
        path,
        directory / "dispatch.sqlite",
        digest(path.read_bytes()),
        [row["slot"] for row in matrix["slots"]],
    )


def exercise(ctx, profile, directory, annotations, expectations, sources, audit_reader, *, skip):
    campaign = new_campaign(directory, annotations)
    calls, expected_calls, trials, summary = [], [], {}, {}
    screen = Screen(campaign, ctx, directory, expected_profile=profile.identity_hash)
    with closing(campaign.db) as db:
        reservation = "0" * 64
        with pytest.raises(sqlite3.IntegrityError, match="frozen slot order"):
            campaign.reserve("02R", uuid4(), reservation, reservation)
        for slot, spec in campaign.slots.items():
            stage, case = spec["stage"], spec["case"]
            if stage == RECOGNITION:
                trial = admit(ctx, sources[case])
                trials[slot] = trial
            else:
                trial = trials[spec["prerequisite"]]
            operation, run, units = trial
            unit = units[stage]
            if stage == ATTRIBUTES and skip and slot == "03A":
                local_completion(ctx, operation, run, unit, isolate=False)
                campaign.record_empty_skip(slot, unit, ctx["factory"])
                with pytest.raises(sqlite3.IntegrityError, match="frozen slot order"):
                    campaign.reserve(slot, unit, reservation, reservation)
                summary[slot] = {"outcome": "NO_ELIGIBLE_ATTRIBUTES", "provider_calls": 0}
                continue

            if stage == RECOGNITION:
                equipment = (
                    [] if skip and slot == "03R" else owner_fixture(expectations[case]["owners"])
                )
                raw = json.dumps({"equipment": equipment})
            else:
                equipment = owner_fixture(expectations[case]["owners"])
                index = next(i for i, row in enumerate(equipment, 1) if row["type"] != "BUS")
                switch = equipment[index - 1]["type"] == "SINGLE_THROW_SWITCH"
                assertion = canonical_attribute(
                    owner_refs=[f"equipment-{index}"],
                    attribute_key="continuous_current_rating" if switch else "manufacturer",
                    proposal={"value": "60", "unit": "A"}
                    if switch
                    else {"value": "Offline fixture", "unit": None},
                    source={
                        "kind": "LITERAL",
                        "expression": "60 A" if switch else "Offline fixture",
                    },
                )
                raw = json.dumps({"assertions": [assertion]})

            wait_for_availability(ctx, unit)
            body = body_for(ctx, profile, unit)
            if stage == RECOGNITION:
                assert body.sha256 == spec["recognition_body_sha256"]
            transport = mock_stage(raw, calls)
            record = screen.execute(
                slot,
                unit,
                transport=transport,
                audit_reader=audit_reader,
                expected_body_sha256=body.sha256,
            )
            expected_calls.append((str(unit), body.sha256))
            assert calls == expected_calls and record["status"] == "COMPLETED"
            assert audit_reader(unit) == raw.encode()
            assert record["audit_sha256"] == digest(raw.encode())
            with ctx["factory"]() as session:
                result = session.get(StageResult, unit)
                assert result.request_hash == body.sha256
                if stage == ATTRIBUTES:
                    recognition = session.get(StageResult, trial[2][RECOGNITION])
                    assert record["accepted"] == 1 and record["quarantined"] == 0
                    assert result.upstream_hash == recognition.result_hash
                    assert result.upstream_work_unit_id == recognition.work_unit_id
                    assert result.document_page_id == recognition.document_page_id
                    assert result.page_context_hash == recognition.page_context_hash
                item = {
                    "outcome": result.outcome,
                    "provider_calls": 1,
                    "body_sha256": body.sha256,
                    "prerequisite_sha256": result.upstream_hash,
                    "audit_sha256": record["audit_sha256"],
                    "accepted_assertions": record["accepted"],
                }
            summary[slot] = item
            with pytest.raises(ValueError, match="consumed"):
                screen.execute(slot, unit, transport=transport, audit_reader=audit_reader)

            if slot in {"01R", "08R", "07R"}:
                assert bool(equipment) == (slot != "07R")
                local_completion(ctx, operation, run, units[ATTRIBUTES], isolate=bool(equipment))
                item["downstream"] = "CANCELLED" if equipment else "NO_ELIGIBLE_ATTRIBUTES"
            elif stage == ATTRIBUTES:
                advance(ctx, operation)

        settled = db.execute(
            "SELECT slot, state, reservation FROM dispatch ORDER BY rowid"
        ).fetchall()
        skips = db.execute("SELECT slot FROM clean_skip").fetchall()
        assert skips == ([("03A",)] if skip else [])
        assert settled == [
            (slot, "settled", 537288) for slot in campaign.slots if (slot,) not in skips
        ]
        assert db.execute("SELECT count(*) FROM provider_response").fetchone() == (len(settled),)
        assert len(calls) == len(settled) == (12 if skip else 13)
        assert trials["01R"][2][RECOGNITION] != trials["08R"][2][RECOGNITION]
        return {
            "mock_dispatches": len(calls),
            "reserved_microusd": sum(row[2] for row in settled),
            "slots": summary,
        }


def check_audit_stop(ctx, profile, directory, annotations, source, audit_reader):
    campaign = new_campaign(directory, annotations)
    screen = Screen(campaign, ctx, directory, expected_profile=profile.identity_hash)
    operation, run, units = admit(ctx, source)
    unit = units[RECOGNITION]
    wait_for_availability(ctx, unit)
    calls = []
    mock = mock_stage(
        json.dumps(
            {"equipment": [{"type": "BUS", "tag": None, "type_locations": [], "tag_locations": []}]}
        ),
        calls,
    )
    with closing(campaign.db) as db:
        with pytest.raises(RuntimeError, match="Audit integrity mismatch"):
            screen.execute(
                "01R", unit, transport=mock, audit_reader=lambda u: audit_reader(u) + b"x"
            )
        assert len(calls) == 1
        assert db.execute("SELECT slot,state FROM dispatch").fetchall() == [("01R", "reserved")]
        with pytest.raises(ValueError, match="consumed or stopped"):
            screen.execute("02R", unit, transport=mock, audit_reader=audit_reader)
        assert len(calls) == 1 and db.execute(
            "SELECT count(*) FROM provider_response"
        ).fetchone() == (0,)
    local_completion(ctx, operation, run, units[ATTRIBUTES], isolate=True)


def test_budget_boundary(tmp_path):
    path = tmp_path / "matrix.json"
    path.write_text(
        json.dumps(
            {
                "manifest_sha256": {},
                "slots": [{"slot": "01R"}, {"slot": "02R"}],
                "tariff": {
                    "reserved_per_call_usd": "0.537288",
                    "proposed_hard_cap_usd": "0.537288",
                },
                "max_paid_admissions": 13,
            }
        )
    )
    campaign = OrderedCampaign(
        path, tmp_path / "dispatch.sqlite", digest(path.read_bytes()), ["01R", "02R"]
    )
    with closing(campaign.db) as db:
        campaign.reserve("01R", UUID(int=1), "mock", "mock")
        campaign.finish("01R")
        with pytest.raises(ValueError, match="budget exhausted"):
            campaign.reserve("02R", UUID(int=2), "mock", "mock")
        assert db.execute("SELECT slot,state FROM dispatch").fetchall() == [("01R", "settled")]


@pytest.mark.integration
def test_frozen_production_path(operation_context, use_storage):
    if not (directory := os.getenv("PF_M3_REHEARSAL")):
        pytest.skip("Requires private source bundle and dedicated disposable services")
    root = Path(directory)
    assert root.is_dir() and not root.is_symlink() and not root.stat().st_mode & 0o077
    ctx = operation_context
    factory = ctx["factory"]
    with factory() as session:
        assert session.scalar(text("SELECT current_database()")) == DATABASE
        assert (
            session.scalar(text("SELECT version_num FROM alembic_version"))
            == "6r_0014t_parent_evidence"
        )
    runtime = get_settings()
    assert not runtime.openai_api_key and not runtime.extraction_external_enabled
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_max_attempts = 1
    settings.extraction_backoff_seconds = 5
    settings.extraction_operation_max_concurrent_documents = 2
    settings.extraction_recovery_interval_seconds = 15
    settings.extraction_redispatch_seconds = 30
    assert (
        settings.extraction_max_concurrent_per_run,
        settings.extraction_max_concurrent_global,
    ) == (2, 4)
    engine = TesseractProvider(
        runtime.enrichment_tesseract_binary, runtime.enrichment_tessdata_directory
    )
    settings.enrichment_ocr_configuration = json.dumps(
        {
            "identity": engine.identity.model_dump(mode="json"),
            "settings": engine.settings.model_dump(mode="json"),
        }
    )
    ctx["storage"] = use_storage(
        S3ObjectStorage(
            endpoint_url=runtime.s3_endpoint_url,
            public_endpoint_url=None,
            access_key=runtime.s3_access_key,
            secret_key=runtime.s3_secret_key,
            bucket=runtime.s3_bucket,
            region=runtime.s3_region,
        )
    )
    audit_reader = verify_audits(
        ctx, prefix="PF_M3_AUDIT_", database=DATABASE, role="m3_campaign_reader"
    )
    profile = extraction_profile(settings)
    pins = json.loads(PINS.read_bytes())
    assert profile.identity_hash == pins["isolated_profile"]["profile_sha256"]
    annotations = root / "reviewed-expectations-v1.json"
    expectations = json.loads(annotations.read_bytes())
    assert digest(annotations.read_bytes()) == pins["private_expectations_sha256"]
    source_dir = Path(os.environ["PF_M3_SOURCES"])
    sources = {}
    for case, pin in pins["pages"].items():
        pdf = (source_dir / pin["source"]).read_bytes()
        assert digest(pdf) == pin["pdf_sha256"]
        source = new_source(ctx, pin["source"], pdf) | {"pages": [pin["page"]]}
        prepare(ctx, source, engine)
        sources[case] = source
        print("Prepared", case, flush=True)

    report = {
        "runtime": RUNTIME,
        "profile_sha256": profile.identity_hash,
        "frozen_pins_sha256": digest(PINS.read_bytes()),
    }
    for skip in (False, True):
        label = "conditional" if skip else "full"
        report[label] = exercise(
            ctx, profile, root / label, annotations, expectations, sources, audit_reader, skip=skip
        )
    check_audit_stop(ctx, profile, root / "audit-fault", annotations, sources["R01"], audit_reader)
    report["negative_check"] = {"audit_mismatch_stops_dispatch": True, "mock_dispatches": 1}
    (root / "rehearsal-results.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n"
    )
