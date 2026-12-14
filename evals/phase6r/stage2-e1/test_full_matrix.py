"""Production-path worker for an isolated, pinned E2 runtime."""

import json
import logging
import os
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import UUID

import httpx2
import PIL
import pymupdf
import pytest
from live_driver import Campaign
from matrix import digest, pages, read, write
from screen_dispatch import ATTRIBUTES, RECOGNITION, Screen
from sqlalchemy import text
from test_live_screen import verify_audits
from test_offline import admit, output, prepare

from extraction_worker.tesseract import TesseractProvider
from powerforge_document_model.profile import DEFAULT_PROFILE
from powerforge_document_processing.storage.s3 import S3ObjectStorage
from powerforge_extraction import extraction_profile as installed
from powerforge_extraction.controls import UnitExecution
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.provider_body import encode_request
from powerforge_extraction.stage_execution import StageResult, request_for, validate_plan
from powerforge_shared.config import Settings, get_settings
from test_extraction_operations import canonical_attribute, new_source, wait_for_availability
from test_extraction_operations import operation_context as operation_context

DATABASE = "pf_stage2_e2"
SCHEMA = "6r_0014t_parent_evidence"


def open_campaign(root, name):
    manifest = root / f"{name}.json"
    fields = read(manifest)
    return Campaign(
        manifest,
        Path(os.environ.get("PF_E2_RESUME", root)) / "dispatch.sqlite"
        if name == "matrix"
        else root / f"replay-{os.environ['PF_E2_ARM']}.sqlite",
        os.environ["PF_E2_MATRIX_HASH" if name == "matrix" else "PF_E2_REPLAY_HASH"],
        json.loads(os.environ["PF_E2_ALLOWED"])
        if name == "matrix" and "PF_E2_ALLOWED" in os.environ
        else [spec["slot"] for spec in fields["slots"]],
    )


def context_hash(body):
    body = json.loads(body)
    del body["instructions"]
    item = body["input"][0]["content"][0]
    content = json.loads(item["text"])
    content.pop("equipment_extraction_guidance", None)
    for entry in content["attribute_catalog"]:
        del entry["notes"]
    item["text"] = json.dumps(content, sort_keys=True)
    return digest(json.dumps(body, sort_keys=True).encode())


def mock(raw, delay=0):
    def respond(request):
        assert request.url.host == "offline.invalid"
        if delay:
            sleep(delay)
        token = request.headers["x-client-request-id"]
        return httpx2.Response(
            200,
            json=output(raw) | {"id": "resp_" + token, "service_tier": "default"},
            headers={"x-request-id": "req_" + token},
        )

    return httpx2.MockTransport(respond)


def recognition_fixture(case):
    if case == "D07":
        return '{"equipment":false}'
    if case in {"H04", "E08"}:
        return '{"equipment":[]}'
    return json.dumps(
        {
            "equipment": [
                {
                    "type": "INDUCTION_MOTOR" if case == "D06" else "TWO_WINDING_TRANSFORMER",
                    "tag": case + "-FIXTURE",
                    "type_locations": [
                        {
                            "kind": "REGION",
                            "region": {"x": "0.1", "y": "0.2", "width": "0.3", "height": "0.4"},
                        }
                    ],
                    "tag_locations": [{"kind": "PAGE", "basis": "Offline fixture"}],
                }
            ]
        }
    )


def wait_for_evaluation_unit(ctx, unit_id):
    deadline = monotonic() + 30
    with ctx["factory"]() as session:
        ready = session.get(UnitExecution, unit_id).available_at
        while session.scalar(text("SELECT clock_timestamp()")) < ready:
            if monotonic() >= deadline:
                raise TimeoutError(f"Work unit {unit_id} did not become locally eligible")
            sleep(0.05)


@pytest.mark.integration
def test_frozen_matrix_worker(operation_context, use_storage):
    if not (directory := os.environ.get("PF_E2_DIR")):
        pytest.skip("Launch the isolated E2 matrix explicitly")
    root = Path(directory)
    resume = Path(parent) if (parent := os.environ.get("PF_E2_RESUME")) else None
    eaton = Path(parent) if (parent := os.environ.get("PF_E2_EATON_SEGMENT")) else None
    wait_for_unit = wait_for_evaluation_unit if eaton else wait_for_availability
    arm = os.environ["PF_E2_ARM"]
    database = DATABASE + "_" + arm.lower()
    live = os.environ["PF_E2_MODE"] == "live"
    export = root / f"runtime-{arm}"
    assert Path(installed.__file__).resolve().is_relative_to(export)
    ctx = operation_context
    settings = ctx["settings"]
    factory = ctx["factory"]
    runtime = get_settings()
    with factory() as session:
        assert session.execute(
            text("""
            SELECT current_database(), (SELECT version_num FROM alembic_version)
        """)
        ).one() == (database, SCHEMA)
    settings.extraction_use_fake_provider = False
    settings.extraction_max_attempts = 1
    settings.extraction_backoff_seconds = Settings(_env_file=None).extraction_backoff_seconds
    profile = installed.extraction_profile(settings)
    if eaton:
        logging.getLogger("powerforge_extraction.execution").setLevel(logging.DEBUG)
    assert profile.identity_hash == read(root / "arm-pins.json")[arm]["profile_sha256"]
    source_bucket = "e2-sources-" + arm.lower()
    ctx["storage"] = use_storage(
        S3ObjectStorage(
            endpoint_url=os.environ["PF_E2_AUDIT_ENDPOINT"],
            public_endpoint_url=None,
            bucket=source_bucket,
            region=settings.s3_region,
            access_key=os.environ["PF_E2_SOURCE_USER"],
            secret_key=os.environ["PF_E2_SOURCE_SECRET"],
        )
    )
    settings.s3_bucket = source_bucket
    settings.s3_access_key = os.environ["PF_E2_SOURCE_USER"]
    for cohort in ("historical", "holdout"):
        renderer = read(root / f"{cohort}-pages.json")["renderer"]
        assert renderer == {
            "pymupdf": pymupdf.VersionBind,
            "pillow": PIL.__version__,
            "processing_profile_sha256": DEFAULT_PROFILE.profile_hash,
        }
    engine = TesseractProvider(
        runtime.enrichment_tesseract_binary, runtime.enrichment_tessdata_directory
    )
    settings.enrichment_ocr_configuration = json.dumps(
        {
            "identity": engine.identity.model_dump(mode="json"),
            "settings": engine.settings.model_dump(mode="json"),
        }
    )
    audit_reader = verify_audits(
        ctx,
        prefix="PF_E2_AUDIT_",
        database=database,
        role="e2_audit_operator",
        database_url=os.environ[f"PF_E2_AUDIT_DATABASE_URL_{arm}"],
    )

    def arm_a_reader(url):
        return verify_audits(
            ctx,
            prefix="PF_E2_AUDIT_",
            database=DATABASE + "_a",
            role="e2_audit_operator",
            database_url=url,
        )

    current_a_url = os.environ["PF_E2_AUDIT_DATABASE_URL_A"]
    original_reader = arm_a_reader(current_a_url) if arm == "B" else None
    eaton_reader = original_reader
    if eaton and arm == "B":
        original_a_url = os.environ.get("PF_E2_ORIGINAL_AUDIT_DATABASE_URL_A", current_a_url)
        if original_a_url != current_a_url:
            eaton_reader = arm_a_reader(original_a_url)
    commands = root / arm
    commands.mkdir()
    archive = commands / "audit"
    archive.mkdir()
    paid = open_campaign(root, "matrix")
    peer = open_campaign(root, "replay")
    paid_screen = Screen(paid, ctx, archive, expected_profile=profile.identity_hash)
    peer_screen = Screen(peer, ctx, archive, expected_profile=profile.identity_hash)

    def req(unit_id):
        with factory() as session:
            unit_key = session.get(ExtractionWorkUnit, unit_id).unit_key
        return request_for(
            factory,
            ctx["storage"],
            SimpleNamespace(profile=profile, unit_id=unit_id, unit_key=unit_key, attempt_number=1),
        )[1]

    roots = [Path(path) for path in json.loads(os.environ["PF_E2_SOURCES"])]
    units, uploaded = {}, {}
    for pin in pages():
        case = pin["id"]
        if case not in json.loads(os.environ["PF_E2_CASES"]):
            continue
        if pin["pdf_sha256"] not in uploaded:
            original = next(
                path.read_bytes()
                for base in roots
                if (path := base / pin["pdf"]).is_file()
                and digest(path.read_bytes()) == pin["pdf_sha256"]
            )
            uploaded[pin["pdf_sha256"]] = new_source(ctx, pin["pdf"], original)
        selection = {**uploaded[pin["pdf_sha256"]], "pages": [pin["page"]]}
        prepare(ctx, selection, engine, wait_for_unit=wait_for_unit)
        units[case] = admit(ctx, selection)[2]
        recognition = units[case][RECOGNITION]
        with factory() as session:
            unit = session.get(ExtractionWorkUnit, recognition)
            assert validate_plan(session, unit, profile).image.sha256 == pin["analysis_png_sha256"]
        rendered = req(recognition)
        assert digest(rendered.image) == pin["provider_png_sha256"]
        assert encode_request(rendered).sha256 == pin["recognition_body_sha256"]
        print("prepared", arm, case, flush=True)

    def run(screen, slot, unit, fixture=None, *, delay=0, **kwargs):
        wait_for_unit(ctx, unit)
        if fixture is None:
            assert live and screen is paid_screen
            opts = {"api_key": os.environ["PF_E2_PROVIDER_KEY"]}
        else:
            opts = {"transport": mock(fixture, delay)}
        return screen.execute(slot, unit, audit_reader=audit_reader, **opts, **kwargs)

    def proof(record):
        result = record["result"]
        equipment = result["equipment"] if result is not None else None
        return {
            "outcome": "FAILED" if equipment is None else "READY" if equipment else "EMPTY",
            "audit_hash": record["audit_sha256"],
            "equipment_hash": digest(json.dumps(equipment, sort_keys=True).encode()),
        }

    authorized = {}

    def handle(action, case=None, **params):
        if action == "stop":
            return {"status": "STOPPED"}
        recognition, attribute = (units[case][s] for s in (RECOGNITION, ATTRIBUTES))
        slot = case + "R"
        if action == "recognize":
            assert arm == "A"
            result = proof(
                run(paid_screen, slot, recognition, None if live else recognition_fixture(case))
            )
            authorized[case] = result
            return result
        if action in {"replay", "recover", "replay_eaton"}:
            if action == "replay_eaton":
                assert eaton and arm == "B" and case == "E02"
                previous = eaton
            elif action == "recover":
                assert resume and arm == "A" and case == "D06"
                previous = resume
            else:
                assert arm == "B"
                previous = resume if resume and case == "D06" else root
            settled = paid.db.execute(
                "SELECT unit, request_hash FROM dispatch WHERE slot=? AND state='settled'", (slot,)
            ).fetchone()
            assert settled and settled[1] == paid.slots[slot]["recognition_body_sha256"]
            original = read(previous / "A" / "audit" / f"{slot}.settlement.json")
            if action != "replay":
                params = proof(original)
            assert proof(original) == params and params["outcome"] in {"READY", "EMPTY"}
            raw = (previous / "A" / "audit" / f"{slot}.output").read_bytes()
            assert digest(raw) == params["audit_hash"]
            if action == "replay_eaton":
                reader = eaton_reader
            else:
                reader = original_reader if arm == "B" else audit_reader
            assert reader(UUID(settled[0])) == raw
            result = proof(run(peer_screen, slot, recognition, raw.decode()))
            assert result == params
            authorized[case] = result
            return result
        if action == "empty":
            assert authorized[case]["outcome"] == "EMPTY"
            wait_for_unit(ctx, attribute)
            assert execute_unit(
                attribute,
                factory,
                ctx["storage"],
                settings,
                lambda _: pytest.fail("Empty recognition entered provider execution"),
            )
            with factory() as session:
                assert session.get(StageResult, attribute).outcome == "NO_ELIGIBLE_ATTRIBUTES"
            return {"outcome": "EMPTY"}
        assert authorized[case]["outcome"] == "READY"
        encoded = encode_request(req(attribute))
        frame = {"body_hash": encoded.sha256, "masked_hash": context_hash(encoded.content)}
        if action == "prepare_attributes":
            return frame
        assert action == "attributes" and frame == params

        valid = canonical_attribute()
        if case == "D06" or (eaton and case == "E02"):
            valid = canonical_attribute(
                attribute_key="manufacturer",
                proposal={"value": "Offline fixture", "unit": None},
                source={"kind": "LITERAL", "expression": "Offline fixture"},
            )
        fixture = (
            None
            if live
            else json.dumps(
                {
                    "assertions": [
                        valid,
                        canonical_attribute(owner_refs=["equipment-99"]),
                    ]
                }
            )
        )
        result = run(
            paid_screen,
            case + arm,
            attribute,
            fixture,
            delay=65 if eaton and case == "E02" and not live else 0,
            expected_body_sha256=frame["body_hash"],
            prerequisite_campaign=peer if arm == "B" or (resume and case == "D06") else None,
        )
        if not live:
            assert result["status"] == "COMPLETED"
            assert result["accepted"] == result["quarantined"] == 1
            assert len(result["candidates"]) == len(result["extraction_attribute_owners"]) == 1
            if eaton and case == "E02":
                with factory() as session:
                    attempt = session.get(ExtractionWorkUnit, attribute)
                    assert (attempt.heartbeat_at - attempt.started_at).total_seconds() >= 50
        return {"status": result["status"]}

    write(commands / "ready.tmp", {"pages": len(units), "audit_verified": True})
    (commands / "ready.tmp").rename(commands / "ready.json")
    while True:
        tasks = list(commands.glob("*.command"))
        if not tasks:
            sleep(0.05)
            continue
        assert len(tasks) == 1
        task = tasks[0]
        instruction = read(task)
        result = handle(**instruction)
        task.unlink()
        write(task.with_suffix(".tmp"), result)
        task.with_suffix(".tmp").rename(task.with_suffix(".result"))
        if instruction["action"] == "stop":
            break
