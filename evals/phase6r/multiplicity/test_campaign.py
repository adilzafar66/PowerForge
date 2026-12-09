"""Run the three-arm C-R Stage 1 comparison in an isolated production-path fixture."""

import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import httpx2
import pytest
from dotenv import dotenv_values
from live_driver import Campaign, digest
from screen_dispatch import ATTRIBUTES, RECOGNITION, Screen
from sqlalchemy import text
from test_live_assembly import fixture_rows, prepare_cases
from test_live_screen import verify_audits
from test_offline import admit, output

from extraction_worker.tesseract import TesseractProvider
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.audit_reader import read_audit
from powerforge_extraction.extraction_profile import PROMPTS, extraction_profile
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.orchestration import ExtractionCoordinator
from test_extraction_operations import advance, wait_for_availability
from test_extraction_operations import operation_context as operation_context

HERE = Path(__file__).resolve().parent
PINS = HERE / "cr-request-pins.json"
APPROVAL = "AUTHORIZED_MULTIPLICITY_CR_5_IMAGES_30_CALLS_16_15"


def profiles(settings, frozen):
    name = "docs/specs/phase-6r-equipment-recognition-prompt.txt"
    arm_profiles = {}
    for arm, variant in frozen["variants"].items():
        commit = variant["commit"]
        prompt = (
            subprocess.check_output(["git", "show", f"{commit}:{name}"]).decode().removesuffix("\n")
            if commit
            else PROMPTS[RECOGNITION]
        )
        assert digest(prompt.encode()) == variant["prompt_sha256"]
        with patch.dict(PROMPTS, {RECOGNITION: prompt}):
            profile = extraction_profile(settings)
        assert profile.identity_hash == variant["profile_sha256"]
        arm_profiles[arm] = (prompt, profile)
    return arm_profiles


def freeze(archive, frozen, arm_profiles):
    slots = []
    for page in frozen["pages"]:
        order = page["trial_1_order"]
        assert len(order) == len(arm_profiles) and set(order) == arm_profiles.keys()
        for trial, arms in enumerate((order, reversed(order)), start=1):
            for arm in arms:
                slots.append(
                    {
                        **page,
                        "slot": f"{page['case']}-{arm}-{trial}",
                        "arm": arm,
                        "trial": trial,
                        "stage": RECOGNITION,
                        "recognition_body_sha256": page["body_sha256"][arm],
                    }
                )
    assert len(slots) == 30
    pins = PINS.read_bytes()
    (archive / PINS.name).write_bytes(pins)
    matrix = {
        "manifest_sha256": {PINS.name: digest(pins)},
        "strict_order": True,
        "arm_profiles": {arm: profile.identity_hash for arm, (_, profile) in arm_profiles.items()},
        "model": "gpt-6-luna",
        "service_tier": "default",
        "max_paid_admissions": 30,
        "max_context_tokens_per_call": 1_050_000,
        "max_output_tokens_per_call": 16_384,
        "tariff": {"reserved_per_call_usd": "0.537288", "proposed_hard_cap_usd": "16.15"},
        "slots": slots,
    }
    path = archive / "matrix.json"
    path.write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n")
    return path, slots


@pytest.mark.integration
def test_multiplicity_campaign(operation_context, monkeypatch):
    if not (directory := os.environ.get("PF_MULTIPLICITY_ARCHIVE")):
        pytest.skip("Requires dedicated evaluation services and a private archive")
    live = os.environ.get("PF_MULTIPLICITY_EXECUTE") == APPROVAL
    root = Path(directory)
    assert root.is_dir() and not root.is_symlink() and not root.stat().st_mode & 0o077
    archive = root / ("live" if live else "offline")
    archive.mkdir(mode=0o700)
    ctx = operation_context
    with ctx["factory"]() as session:
        assert session.scalar(text("SELECT current_database()")) == "pf_multiplicity_cr"
        assert (
            session.scalar(text("SELECT version_num FROM alembic_version"))
            == "6r_0014t_parent_evidence"
        )

    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_max_attempts = 1
    settings.extraction_backoff_seconds = 5
    engine = TesseractProvider(os.environ["PF_ASSEMBLY_OCR"], os.environ["PF_ASSEMBLY_TESSDATA"])
    settings.enrichment_ocr_configuration = json.dumps(
        {
            "identity": engine.identity.model_dump(mode="json"),
            "settings": engine.settings.model_dump(mode="json"),
        }
    )
    frozen = json.loads(PINS.read_bytes())
    arm_profiles = profiles(settings, frozen)
    matrix, slots = freeze(archive, frozen, arm_profiles)
    if live:
        assert (root / "offline" / "verified.json").is_file()
        assert matrix.read_bytes() == (root / "offline" / "matrix.json").read_bytes()
    audit_reader = verify_audits(
        ctx, prefix="F1C8_AUDIT_", database="pf_multiplicity_cr", role="multiplicity_reader"
    )

    by_pdf = {}
    for pin in frozen["pages"]:
        by_pdf.setdefault((pin["case"][0], pin["source"], pin["pdf_sha256"]), []).append(
            pin["page"]
        )
    import test_live_assembly

    monkeypatch.setattr(
        test_live_assembly,
        "SOURCE_CASES",
        tuple((*key, tuple(numbers)) for key, numbers in by_pdf.items()),
    )
    prepared = prepare_cases(
        ctx, arm_profiles["partial"][1], Path(os.environ["PF_ASSEMBLY_SOURCE_DIR"]), engine
    )
    sources = {}
    for pin in frozen["pages"]:
        source, actual = prepared[f"{pin['case'][0]}{pin['page']:02}"]
        assert all(actual[key] == pin[key] for key in ("analysis_sha256", "image_sha256"))
        assert actual["recognition_body_sha256"] == pin["body_sha256"]["partial"]
        sources[pin["case"]] = source

    campaign = Campaign(
        matrix,
        archive / "dispatch.sqlite",
        digest(matrix.read_bytes()),
        [spec["slot"] for spec in slots],
    )
    store = None if live else InMemoryObjectStorage()
    key = dotenv_values(".env")["OPENAI_API_KEY"] if live else None
    admitted_units = set()
    for spec in slots:
        slot, arm, case = (spec[name] for name in ("slot", "arm", "case"))
        prompt, profile = arm_profiles[arm]
        with patch.dict(PROMPTS, {RECOGNITION: prompt}):
            operation, run, units = admit(ctx, sources[case])
            screen = Screen(campaign, ctx, archive, expected_profile=profile.identity_hash)
            unit = units[RECOGNITION]
            assert unit not in admitted_units
            admitted_units.add(unit)
            wait_for_availability(ctx, unit)
            if live:
                settled = screen.execute(slot, unit, api_key=key, audit_reader=audit_reader)
            else:
                raw = json.dumps({"equipment": fixture_rows(case)})

                def respond(request, raw=raw):
                    assert request.url.host == "offline.invalid"
                    token = request.headers["x-client-request-id"]
                    return httpx2.Response(
                        200,
                        json=output(raw)
                        | {
                            "id": "resp_" + token,
                            "service_tier": "default",
                        },
                        headers={"x-request-id": "req_" + token},
                    )

                transport = httpx2.MockTransport(respond)
                settled = screen.execute(slot, unit, transport=transport, offline_store=store)
                assert read_audit(ctx["factory"].kw["bind"], store, unit) == raw.encode()
                with pytest.raises(ValueError, match="consumed"):
                    screen.execute(slot, unit, transport=transport, offline_store=store)

            with ctx["factory"].begin() as session:
                attribute = session.get(ExtractionWorkUnit, units[ATTRIBUTES])
                assert attribute.status == "PENDING" and attribute.attempt_number == 1
                ExtractionCoordinator(session, settings).cancel(run)
            advance(ctx, operation)
        print(slot, settled["status"], flush=True)
    assert campaign.db.execute(
        "SELECT count(*) FROM dispatch WHERE state='settled'"
    ).fetchone() == (30,)
    (archive / "verified.json").write_text('{"verified_stage1_slots":30}\n')
