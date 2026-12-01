"""Full production-path, no-network rehearsal against the frozen evaluation sources."""

import json
import os
from collections import Counter
from pathlib import Path

import httpx2
import pytest
from live_driver import Campaign, digest
from screen_dispatch import ATTRIBUTES, PROFILE, RECOGNITION, Screen
from sqlalchemy import text
from test_offline import admit, output, prepare

from documents_support import upload as upload_document
from extraction_worker.tesseract import TesseractProvider
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.audit_reader import read_audit
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.stage_execution import StageResult, validate_plan
from powerforge_shared.config import get_settings
from test_extraction_operations import (
    canonical_attribute,
    new_source,
    wait_for_availability,
)
from test_extraction_operations import (
    operation_context as operation_context,
)

KEPT = ["D01", "D02", "D03", "D04", "D05", "D06", "D07", "H01", "H02", "H03", "H04"]
HEAD = "6r_0014o_attribute_publication"


@pytest.mark.integration
def test_frozen_dispatch_rehearsal(operation_context, tmp_path):
    base = os.environ.get("F1C5_REHEARSAL_DIR")
    if not base:
        pytest.skip("Frozen real-source fixtures are local and opt-in")
    root = Path(base)
    ctx = operation_context
    runtime = get_settings()
    assert runtime.database_url.endswith("/pf_f1c5_screen")
    with ctx["factory"]() as session:
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_max_attempts = 1
    settings.extraction_operation_max_concurrent_documents = 2
    settings.extraction_recovery_interval_seconds = 15
    settings.extraction_redispatch_seconds = 30
    assert extraction_profile(settings).identity_hash == PROFILE
    engine = TesseractProvider(
        runtime.enrichment_tesseract_binary,
        runtime.enrichment_tessdata_directory,
    )
    settings.enrichment_ocr_configuration = json.dumps(
        {
            "identity": engine.identity.model_dump(mode="json"),
            "settings": engine.settings.model_dump(mode="json"),
        }
    )
    pins = json.loads((root / "source-pins.json").read_bytes())
    assert pins["profile_sha256"] == PROFILE
    gold = json.loads((root / "engineering-opportunities.json").read_bytes())
    assert [pin["id"] for pin in pins["source_pins"]] == KEPT
    assert list(gold["pages"]) == KEPT
    slots = []
    for pin in pins["source_pins"]:
        page = pin["id"]
        for stage, suffix in ((RECOGNITION, "R"), (ATTRIBUTES, "A")):
            slots.append({"slot": page + suffix, "stage": stage, "prerequisite": page + "R", **pin})
    matrix = {
        "model": "gpt-6-luna",
        "service_tier": "default",
        "max_context_tokens_per_call": 1_050_000,
        "max_output_tokens_per_call": 16_384,
        "max_paid_admissions": 22,
        "tariff": {"reserved_per_call_usd": "0.537288", "proposed_hard_cap_usd": "12.00"},
        "manifest_sha256": {
            name: digest((root / name).read_bytes())
            for name in ("source-pins.json", "engineering-opportunities.json")
        },
        "slots": slots,
    }
    matrix_file = root / "offline-matrix.json"
    matrix_file.write_text(json.dumps(matrix, sort_keys=True))
    campaign = Campaign(
        matrix_file,
        tmp_path / "offline.sqlite",
        digest(matrix_file.read_bytes()),
        [slot["slot"] for slot in slots],
    )
    screen = Screen(campaign, ctx, tmp_path)
    store = InMemoryObjectStorage()
    calls = Counter()
    prepared = {}
    upload = {}
    completed = []
    source_dir = root / "sources"
    for pin in pins["source_pins"]:
        case = pin["id"]
        path = next(
            path / pin["pdf"]
            for path in (Path("/dev1"), Path("/dev2"), source_dir)
            if (path / pin["pdf"]).is_file()
        )
        if path not in upload:
            original = path.read_bytes()
            assert digest(original) == pin["pdf_sha256"]
            if case == "H04":
                assert original.lstrip().startswith(b"<!DOCTYPE html>")
                rejection = upload_document(
                    ctx["project_id"], ctx["revision_id"], original, path.name
                )
                assert rejection.status_code == 422, rejection.text
                print(
                    "H04 frozen object rejected before processing",
                    rejection.json()["detail"]["code"],
                    flush=True,
                )
                continue
            upload[path] = new_source(ctx, path.name, original)
        selection = {**upload[path], "pages": [pin["page"]]}
        prepare(ctx, selection, engine)
        _, _, units = admit(ctx, selection)
        with ctx["factory"]() as session:
            unit = session.get(ExtractionWorkUnit, units[RECOGNITION])
            assert (
                validate_plan(session, unit, extraction_profile(settings)).image.sha256
                == pin["image_sha256"]
            )
        prepared[case] = units
        print("prepared", case, flush=True)

    assert list(prepared) == KEPT[:-1]
    for case, units in prepared.items():
        page = gold["pages"][case]
        owner = next(iter(page["owners"].values()), None) if case != "H03" else None
        equipment = (
            []
            if owner is None
            else [
                {
                    "type": owner["registry_type"],
                    "tag": owner["exact_tag"],
                    "type_locations": [{"kind": "PAGE", "basis": "Offline fixture"}],
                    "tag_locations": (
                        [{"kind": "PAGE", "basis": "Offline tag fixture"}]
                        if owner["exact_tag"]
                        else []
                    ),
                }
            ]
        )
        stage1_raw = json.dumps({"equipment": equipment})
        if case == "D07":
            stage1_raw = '{"equipment":false}'
        if case == "D01":
            assertions = [canonical_attribute(), canonical_attribute(owner_refs=["equipment-99"])]
        else:
            assertions = []
        stage2_raw = json.dumps({"assertions": assertions})

        def transport(raw, stage, case=case):
            def handle(request):
                calls[case + stage] += 1
                token = request.headers["x-client-request-id"]
                body = output(raw) | {"id": "resp_" + token, "service_tier": "default"}
                return httpx2.Response(
                    200,
                    json=body,
                    headers={"x-request-id": "req_" + token, "x-client-request-id": token},
                )

            return httpx2.MockTransport(handle)

        def run(stage, suffix, raw, case=case, units=units):
            unit = units[stage]
            wait_for_availability(ctx, unit)
            result = screen.execute(
                case + suffix, unit, transport=transport(raw, suffix), offline_store=store
            )
            audit = read_audit(ctx["factory"].kw["bind"], store, unit)
            assert digest(audit) == result["audit_sha256"] and audit == raw.encode()
            return result

        if case == "D01":
            with pytest.raises(ValueError, match="prerequisite"):
                screen.execute(
                    case + "A",
                    units[ATTRIBUTES],
                    transport=transport(stage2_raw, "A"),
                    offline_store=store,
                )
        r = run(RECOGNITION, "R", stage1_raw)
        if case == "D07":
            assert r["status"] == "FAILED" and r["result"] is None
            continue
        assert r["status"] == "COMPLETED"
        if not equipment:
            with pytest.raises(ValueError, match="Empty recognition"):
                screen.execute(
                    case + "A",
                    units[ATTRIBUTES],
                    transport=transport(stage2_raw, "A"),
                    offline_store=store,
                )
            unit = units[ATTRIBUTES]
            wait_for_availability(ctx, unit)
            assert execute_unit(
                unit,
                ctx["factory"],
                ctx["storage"],
                settings,
                lambda _: pytest.fail("Empty recognition must skip provider"),
                audit_storage=store,
            )
            with ctx["factory"]() as session:
                assert session.get(StageResult, unit) is not None
            continue
        r = run(ATTRIBUTES, "A", stage2_raw)
        assert r["status"] == "COMPLETED"
        if case == "D01":
            assert len(r["result"]["assertions"]) == 1
            with pytest.raises(ValueError, match="consumed"):
                screen.execute(
                    case + "A",
                    units[ATTRIBUTES],
                    transport=transport(stage2_raw, "A"),
                    offline_store=store,
                )
        completed.append(case)
        print("settled", case, flush=True)

    assert len(completed) == 8
    assert sum(calls.values()) == 18 and set(calls.values()) == {1}
    assert campaign.db.execute(
        "SELECT count(*) FROM dispatch WHERE state='settled'"
    ).fetchone() == (18,)
    assert campaign.db.execute("SELECT sum(reservation) FROM dispatch").fetchone() == (9_671_184,)
    assert not campaign.db.execute("SELECT 1 FROM dispatch WHERE slot LIKE 'H04%'").fetchone()
    print("18 mock calls settled with exact audits; H04 consumed no slots", flush=True)
