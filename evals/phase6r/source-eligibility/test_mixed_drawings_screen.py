"""Approved matched source-eligibility screen through the production worker."""

import json
import os
from pathlib import Path

import httpx2
import pytest
from dotenv import dotenv_values
from live_driver import Campaign, digest
from screen_dispatch import ATTRIBUTES, RECOGNITION, Screen
from sqlalchemy import text
from test_live_screen import verify_audits
from test_offline import admit, output, prepare

from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.audit_reader import read_audit
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.stage_contracts import attribute_catalog
from powerforge_extraction.stage_execution import StageResult, recognition_result, validate_plan
from test_extraction_operations import canonical_attribute, new_source, wait_for_availability
from test_extraction_operations import operation_context as operation_context

HERE = Path(__file__).resolve().parent
PINS = "mixed-drawings-pins.json"
REVIEW = "mixed-drawings-review.json"
DATABASE = "pf_source_eligibility"
LIVE_APPROVAL = "AUTHORIZED_MIXED_16_PAGES_32_CALLS_17_20"


def freeze_matrix(archive, manifest, profile):
    files = (PINS, REVIEW)
    manifest_hashes = {}
    for name in files:
        data = (HERE / name).read_bytes()
        (archive / name).write_bytes(data)
        manifest_hashes[name] = digest(data)
    assert profile.manifest["stages"] == manifest["candidate_stage_manifest"]
    assert all(
        profile.model_dump(mode="json")[key] == expected
        for key, expected in manifest["settings"].items()
    )
    assert profile.max_attempts == 1
    slots = []
    for pin in manifest["pages"]:
        case = f"P{pin['page']:02}"
        shared = {
            "page": pin["page"],
            "pdf_sha256": manifest["document"]["sha256"],
            "image_sha256": pin["dispatched_image_sha256"],
        }
        slots.extend(
            (
                shared
                | {
                    "slot": case + "R",
                    "stage": RECOGNITION,
                    "recognition_body_sha256": pin["candidate_recognition_body_sha256"],
                },
                shared | {"slot": case + "A", "stage": ATTRIBUTES, "prerequisite": case + "R"},
            )
        )
    limits = manifest["limits"]
    assert len(slots) == limits["stage_1_slots"] + limits["conditional_stage_2_slots"] == 32
    matrix = {
        "manifest_sha256": manifest_hashes,
        "model": profile.model,
        "service_tier": "default",
        "profile_sha256": profile.identity_hash,
        "max_paid_admissions": len(slots),
        "max_context_tokens_per_call": limits["input_tokens_reserved_per_call"],
        "max_output_tokens_per_call": profile.max_output_tokens,
        "tariff": {
            "reserved_per_call_usd": limits["per_slot_reservation_usd"],
            "proposed_hard_cap_usd": limits["proposed_hard_cap_usd"],
        },
        "slots": slots,
    }
    path = archive / "matrix.json"
    path.write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n")
    return path, slots


def settle_skip(ctx, unit):
    wait_for_availability(ctx, unit)
    assert execute_unit(
        unit,
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: pytest.fail("Empty recognition unexpectedly requested a provider"),
    )
    with ctx["factory"]() as session:
        assert session.get(StageResult, unit).outcome == "NO_ELIGIBLE_ATTRIBUTES"


@pytest.mark.integration
def test_mixed_drawings_campaign(operation_context):
    if not (directory := os.environ.get("PF_ELIGIBILITY_ARCHIVE")):
        pytest.skip("Requires isolated evaluation services and a private destination")
    live = os.environ.get("PF_ELIGIBILITY_EXECUTE") == LIVE_APPROVAL
    parent = Path(directory)
    assert parent.is_dir() and not parent.is_symlink() and not parent.stat().st_mode & 0o077
    archive = parent / ("live" if live else "offline")
    archive.mkdir(mode=0o700)
    ctx = operation_context
    with ctx["factory"]() as session:
        assert session.scalar(text("SELECT current_database()")) == DATABASE
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == (
            "6r_0014r_document_cancel"
        )
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_max_attempts = 1
    manifest = json.loads((HERE / PINS).read_bytes())
    profile = extraction_profile(settings)
    path, slots = freeze_matrix(archive, manifest, profile)
    if live:
        offline = parent / "offline"
        assert (offline / "verified.json").is_file()
        assert (offline / "matrix.json").read_bytes() == path.read_bytes()
    audit_reader = verify_audits(
        ctx, prefix="F1C8_AUDIT_", database=DATABASE, role="eligibility_operator"
    )
    pdf = Path(os.environ["PF_ELIGIBILITY_PDF"]).read_bytes()
    assert digest(pdf) == manifest["document"]["sha256"]
    source = new_source(ctx, "mixed_drawings.pdf", pdf)
    prepare(ctx, source | {"pages": list(range(1, 17))}, None)
    campaign = Campaign(
        path,
        archive / "dispatch.sqlite",
        digest(path.read_bytes()),
        [spec["slot"] for spec in slots],
    )
    screen = Screen(campaign, ctx, archive, expected_profile=profile.identity_hash)
    store = InMemoryObjectStorage() if not live else None
    key = dotenv_values(".env")["OPENAI_API_KEY"] if live else None

    def settle(slot, unit, raw):
        wait_for_availability(ctx, unit)
        if live:
            return screen.execute(slot, unit, api_key=key, audit_reader=audit_reader)

        def respond(request):
            token = request.headers["x-client-request-id"]
            return httpx2.Response(
                200,
                json=output(raw) | {"id": "resp_" + token, "service_tier": "default"},
                headers={"x-request-id": "req_" + token, "x-client-request-id": token},
            )

        result = screen.execute(
            slot, unit, transport=httpx2.MockTransport(respond), offline_store=store
        )
        assert result["status"] == "COMPLETED"
        assert read_audit(ctx["factory"].kw["bind"], store, unit) == raw.encode()
        return result

    for pin in manifest["pages"]:
        number = pin["page"]
        case = f"P{number:02}"
        _, _, units = admit(ctx, source | {"pages": [number]})
        r, a = units[RECOGNITION], units[ATTRIBUTES]
        with ctx["factory"]() as session:
            unit = session.get(ExtractionWorkUnit, r)
            assert validate_plan(session, unit, profile).image.sha256 == pin["analysis_sha256"]
        fixture = {
            "equipment": [
                {
                    "type": "TWO_WINDING_TRANSFORMER",
                    "tag": None,
                    "type_locations": [],
                    "tag_locations": [],
                }
            ]
            if number == 2
            else []
        }
        if not live and number == 2:
            with pytest.raises(ValueError, match="prerequisite"):
                settle(case + "A", a, '{"assertions":[]}')
        rec = settle(case + "R", r, json.dumps(fixture))
        with ctx["factory"]() as session:
            result = session.get(StageResult, r)
            eligible = bool(result and attribute_catalog(recognition_result(result)))
        if eligible:
            att = settle(case + "A", a, json.dumps({"assertions": [canonical_attribute()]}))
            if not live:
                assert att["accepted"] == len(att["candidates"]) == 1
                with pytest.raises(ValueError, match="consumed"):
                    settle(case + "A", a, '{"assertions":[]}')
            outcome = "published" if att["result"] else "attributes_failed"
        elif rec["result"] is not None:
            settle_skip(ctx, a)
            outcome = "no_equipment"
        else:
            outcome = "recognition_failed"
        (archive / f"{case}.page.json").write_text(json.dumps({"outcome": outcome}) + "\n")
        print(case, rec["status"], outcome, flush=True)
    count, settled = campaign.db.execute(
        "SELECT count(*), count(*) FILTER (WHERE state='settled') FROM dispatch"
    ).fetchone()
    assert 16 <= count <= 32 and settled == count
    if not live:
        assert count == 17
    (archive / "verified.json").write_text(json.dumps({"verified_slots": count}) + "\n")
