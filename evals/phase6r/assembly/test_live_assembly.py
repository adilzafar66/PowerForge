"""No-network rehearsal and single-use live assembly screen via the production worker."""

import json
import os
from contextlib import closing
from pathlib import Path
from time import monotonic
from uuid import UUID

import httpx2
import pytest
from dotenv import dotenv_values
from live_driver import Campaign, digest
from screen_dispatch import ATTRIBUTES, RECOGNITION, Screen
from sqlalchemy import select, text
from test_live_screen import verify_audits
from test_offline import admit, output, prepare

from extraction_worker.tesseract import TesseractProvider
from powerforge_ai.extraction import ExtractionRequest
from powerforge_document_processing.models import DocumentPage, PageArtifact
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.audit_reader import read_audit
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.pinned_sources import rendition_bytes
from powerforge_extraction.provider_body import encode_request
from powerforge_extraction.stage_contracts import attribute_catalog, stage_schema_version
from powerforge_extraction.stage_execution import StageResult, recognition_result, validate_plan
from test_extraction_operations import canonical_attribute, new_source, wait_for_availability
from test_extraction_operations import operation_context as operation_context

PREFLIGHT = Path(__file__).resolve().parents[1] / "ASSEMBLY-RELATIONSHIPS-PREFLIGHT.md"
DATABASE = "pf_assembly_live"
APPROVAL = "AUTHORIZED_ASSEMBLY_12_PAGES_24_CALLS_13_00"
SOURCE_CASES = (
    (
        "M",
        "mixed_drawings.pdf",
        "6c362e3ae2aec481c1a67cd95a661bc36f13c0eb5c4f86ef4638b77942de2811",
        (2, 7, 10, 12, 13, 14, 15),
    ),
    (
        "S",
        "siemens-panel-drawing.pdf",
        "ef70737c70a64667e65214888c39f4981c09e6b99c160021b9004e17f6cc8499",
        (1,),
    ),
    (
        "E",
        "eaton-panel-drawing.pdf",
        "c75de25c8b64e06eac1a28396c807a2b0aadc5bfde33b9e9d83e223be15f38d0",
        (1,),
    ),
    (
        "L",
        "eaton-panel-drawings.pdf",
        "4b508db2d79ab46cb8da7384ce272fcc290efa6165e921359a25c4731791fb1c",
        (33, 34, 35),
    ),
)


def prepare_cases(ctx, profile, source_dir, engine):
    pages = {}
    for prefix, filename, pdf_digest, numbers in SOURCE_CASES:
        pdf = (source_dir / filename).read_bytes()
        assert digest(pdf) == pdf_digest
        source = new_source(ctx, filename, pdf)
        print(f"{prefix}: processing plan ready for {len(numbers)} pages", flush=True)
        for number in numbers:
            prepare(ctx, source | {"pages": [number]}, engine)
        with ctx["factory"]() as session:
            rows = tuple(
                session.execute(
                    select(PageArtifact, DocumentPage.page_number)
                    .join(DocumentPage, DocumentPage.id == PageArtifact.document_page_id)
                    .where(
                        PageArtifact.processing_run_id == UUID(source["processing_run_id"]),
                        PageArtifact.artifact_type == "ANALYSIS_IMAGE",
                        DocumentPage.page_number.in_(numbers),
                    )
                    .order_by(DocumentPage.page_number)
                )
            )
        assert tuple(number for _, number in rows) == numbers
        for artifact, number in rows:
            with closing(ctx["storage"].get(artifact.storage_key)) as stream:
                original = stream.read(artifact.size_bytes + 1)
            assert len(original) == artifact.size_bytes and digest(original) == artifact.sha256
            assert artifact.width_px * artifact.height_px <= profile.max_image_pixels
            image = rendition_bytes(original, profile)
            request = ExtractionRequest(
                work_unit_id=artifact.id,
                unit_key=f"{RECOGNITION}:{number}",
                attempt_number=1,
                model=profile.model,
                instructions=profile.instructions_for(RECOGNITION),
                schema_version=stage_schema_version(RECOGNITION),
                timeout_seconds=profile.timeout_seconds,
                max_output_tokens=profile.max_output_tokens,
                input_version=profile.manifest["stages"][0]["input_version"],
                request_digest_version=profile.request_digest_for(RECOGNITION),
                image=image,
                image_mime_type="image/png",
                response_model=profile.response_model_for(RECOGNITION),
                stage=RECOGNITION,
                image_detail="high",
                reasoning_effort=profile.reasoning_effort_for(RECOGNITION),
            )
            packet = encode_request(request)
            assert len(packet.content) <= profile.max_transport_bytes
            case = f"{prefix}{number:02}"
            pages[case] = (
                source | {"pages": [number]},
                {
                    "case": case,
                    "page": number,
                    "pdf_sha256": pdf_digest,
                    "analysis_sha256": artifact.sha256,
                    "image_sha256": digest(image),
                    "image_width_px": artifact.width_px,
                    "image_height_px": artifact.height_px,
                    "recognition_body_sha256": packet.sha256,
                    "recognition_body_bytes": len(packet.content),
                },
            )
    return pages


def freeze(archive, pages, profile):
    name = PREFLIGHT.name
    preflight = PREFLIGHT.read_bytes()
    (archive / name).write_bytes(preflight)
    slots = []
    for case, (_, pin) in pages.items():
        slots.append(pin | {"slot": case + "R", "stage": RECOGNITION})
        slots.append(pin | {"slot": case + "A", "stage": ATTRIBUTES, "prerequisite": case + "R"})
    assert len(slots) == 24
    matrix = {
        "manifest_sha256": {name: digest(preflight)},
        "model": profile.model,
        "service_tier": "default",
        "profile_sha256": profile.identity_hash,
        "profile": profile.model_dump(mode="json"),
        "max_paid_admissions": len(slots),
        "max_context_tokens_per_call": 1_050_000,
        "max_output_tokens_per_call": profile.max_output_tokens,
        "tariff": {"reserved_per_call_usd": "0.537288", "proposed_hard_cap_usd": "13.00"},
        "slots": slots,
    }
    path = archive / "matrix.json"
    path.write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n")
    return path, [slot["slot"] for slot in slots]


def fixture_rows(case):
    row = dict(
        tag=None,
        type_locations=[],
        tag_locations=[],
        parent_row=None,
        parent_tag=None,
        parent_locations=[],
    )
    if case == "M02":
        return [row | {"type": "TWO_WINDING_TRANSFORMER"}]
    if case == "E01":
        child = row | {
            "type": "LV_BREAKER",
            "parent_row": 3,
            "parent_locations": [
                {"kind": "PAGE", "basis": "Offline fixture printed branch schedule."},
            ],
        }
        return [child, child, row | {"type": "BUS"}]
    return []


@pytest.mark.integration
def test_assembly_screen(operation_context):
    if not (directory := os.environ.get("PF_ASSEMBLY_ARCHIVE")):
        pytest.skip("Requires isolated evaluation services and a private destination")
    live = os.environ.get("PF_ASSEMBLY_EXECUTE") == APPROVAL
    parent = Path(directory)
    assert parent.is_dir() and not parent.is_symlink() and not parent.stat().st_mode & 0o077
    archive = parent / ("live" if live else "offline")
    archive.mkdir(mode=0o700)
    ctx = operation_context
    with ctx["factory"]() as session:
        assert session.scalar(text("SELECT current_database()")) == DATABASE
        assert (
            session.scalar(text("SELECT version_num FROM alembic_version")) == "6r_0014s_assembly"
        )
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_max_attempts = 1
    binary, language_dir = os.environ["PF_ASSEMBLY_OCR"], os.environ["PF_ASSEMBLY_TESSDATA"]
    engine = TesseractProvider(binary, language_dir)
    settings.enrichment_ocr_configuration = json.dumps(
        {
            "identity": engine.identity.model_dump(mode="json"),
            "settings": engine.settings.model_dump(mode="json"),
        }
    )
    profile = extraction_profile(settings)
    assert profile.model == "gpt-6-luna"
    assert profile.max_attempts == 1 and profile.max_output_tokens == 16384
    assert profile.timeout_seconds == 100
    assert (profile.max_input_bytes, profile.max_transport_bytes, profile.max_image_pixels) == (
        12 * 1024**2,
        20 * 1024**2,
        20_000_000,
    )
    audit_reader = verify_audits(
        ctx, prefix="F1C8_AUDIT_", database=DATABASE, role="assembly_live_reader"
    )
    print("Verified both restricted audit prefixes and 30-day retention", flush=True)
    pages = prepare_cases(ctx, profile, Path(os.environ["PF_ASSEMBLY_SOURCE_DIR"]), engine)
    matrix, slots = freeze(archive, pages, profile)
    if live:
        assert (parent / "offline" / "verified.json").is_file()
        assert (parent / "offline" / "matrix.json").read_bytes() == matrix.read_bytes()
    print(
        f"Frozen 12 exact page images and Stage 1 body hashes: {digest(matrix.read_bytes())}",
        flush=True,
    )
    campaign = Campaign(matrix, archive / "dispatch.sqlite", digest(matrix.read_bytes()), slots)
    screen = Screen(campaign, ctx, archive, expected_profile=profile.identity_hash)
    store = InMemoryObjectStorage() if not live else None
    key = dotenv_values(".env")["OPENAI_API_KEY"] if live else None

    def settle(slot, unit, data):
        wait_for_availability(ctx, unit)
        if live:
            return screen.execute(slot, unit, api_key=key, audit_reader=audit_reader)
        raw = json.dumps(data)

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

    for case, (source, pin) in pages.items():
        start = monotonic()
        _, _, units = admit(ctx, source)
        rec_unit, attr_unit = units[RECOGNITION], units[ATTRIBUTES]
        with ctx["factory"]() as session:
            unit = session.get(ExtractionWorkUnit, rec_unit)
            assert validate_plan(session, unit, profile).image.sha256 == pin["analysis_sha256"]
        if not live and case == "M02":
            with pytest.raises(ValueError, match="prerequisite"):
                settle(case + "A", attr_unit, {"assertions": []})
        rec = settle(case + "R", rec_unit, {"equipment": fixture_rows(case)})
        if not live and case == "E01":
            assert [row["parent_ref"] for row in rec["result"]["equipment"]] == [
                "equipment-3",
                "equipment-3",
                None,
            ]
        with ctx["factory"]() as session:
            result = session.get(StageResult, rec_unit)
            eligible = bool(result and attribute_catalog(recognition_result(result)))
        if eligible:
            assertion = canonical_attribute()
            if case == "E01":
                assertion = canonical_attribute(
                    attribute_key="pole_count",
                    proposal={"value": 3, "unit": None},
                    source={"kind": "LITERAL", "expression": "3 Pole"},
                )
            att = settle(case + "A", attr_unit, {"assertions": [assertion]})
            if not live:
                assert att["accepted"] == len(att["candidates"]) == 1
                with pytest.raises(ValueError, match="consumed"):
                    settle(case + "A", attr_unit, {"assertions": []})
            outcome = "published" if att["result"] else "attributes_failed"
        elif rec["result"] is not None:
            wait_for_availability(ctx, attr_unit)
            assert execute_unit(
                attr_unit,
                ctx["factory"],
                ctx["storage"],
                settings,
                lambda _: pytest.fail("Recognition without eligible subjects requested a provider"),
            )
            with ctx["factory"]() as session:
                assert session.get(StageResult, attr_unit).outcome == "NO_ELIGIBLE_ATTRIBUTES"
            outcome = "no_eligible_attributes"
        else:
            outcome = "recognition_failed"
        (archive / f"{case}.page.json").write_text(
            json.dumps(
                {
                    "outcome": outcome,
                    "elapsed_seconds": monotonic() - start,
                }
            )
            + "\n"
        )
        print(case, rec["status"], rec["accepted"], outcome, flush=True)
    count, settled = campaign.db.execute(
        "SELECT count(*), count(*) FILTER (WHERE state='settled') FROM dispatch"
    ).fetchone()
    assert 12 <= count <= 24 and settled == count
    if not live:
        assert count == 14
    (archive / "verified.json").write_text(json.dumps({"verified_slots": count}) + "\n")
