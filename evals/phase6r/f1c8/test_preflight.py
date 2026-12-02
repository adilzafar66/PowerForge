"""Freeze and rehearse F1-C8 using the existing isolated Screen and Campaign."""

import json
import os
import zlib
from pathlib import Path
from uuid import UUID

import httpx2
import PIL
import pymupdf
import pytest
from live_driver import Campaign, digest
from screen_dispatch import ATTRIBUTES, RECOGNITION, Screen
from sqlalchemy import text
from test_offline import admit, output, prepare

from extraction_worker.tesseract import TesseractProvider
from powerforge_ai.extraction import ExtractionRequest
from powerforge_document_model.profile import DEFAULT_PROFILE
from powerforge_document_processing.rendering import open_rendered_pages
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.audit_reader import read_audit
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.pinned_sources import rendition_bytes
from powerforge_extraction.provider_body import encode_request
from powerforge_extraction.recognition import INPUT_VERSION
from powerforge_extraction.stage_execution import StageResult, validate_plan
from powerforge_shared.config import get_settings
from test_extraction_operations import canonical_attribute, new_source, wait_for_availability
from test_extraction_operations import operation_context as operation_context

ROOT = Path(__file__).parent
REPEATS = ("F03", "F01", "F02", "D01", "H02", "D02", "D03", "D06", "H04")
HEAD = "6r_0014q_numeric_policy"
BASELINE = "758c03ecc756d08870af1cf09084388bcc35d91b"
FROZEN_HOLDOUTS = {
    "N01": "ed493264bafbefe924e2247a74095e5180a319cad406f384bb992f9e9c2304b3",
    "N02": "6d79329788c211455b259b815f2f2965b04363ee8f3314192252765130d83be9",
    "N03": "63fb6a69c4f85906cc262837dd282871e7e837007f17af94b5958d94ae0ccffe",
}


def read(path):
    return json.loads(path.read_bytes())


def freeze(ctx, source_roots, annotations, engine):
    profile = extraction_profile(ctx["settings"])
    prior = read(ROOT.parent / "f1c6/validation-matrix.json")
    baseline = {row["id"]: row for row in prior["slots"] if row["stage"] == RECOGNITION}
    slots, activated = [], {}
    for case, gold in annotations.items():
        archived = baseline.get(case)
        filename = archived["pdf"] if archived else f"holdout-{case[1:]}.pdf"
        expected_sha = archived["pdf_sha256"] if archived else FROZEN_HOLDOUTS[case]
        path = next(
            folder / filename
            for folder in source_roots
            if (folder / filename).is_file()
            and digest((folder / filename).read_bytes()) == expected_sha
        )
        page = gold["page"]
        source = new_source(ctx, filename, path.read_bytes())
        with open_rendered_pages(path, ".pdf", DEFAULT_PROFILE, 600_000_000, 1000) as document:
            rendered = next(row for row in document if row.page_number == page)
        source_image = rendered.analysis_png
        source_hash = digest(source_image)
        if archived:
            assert source_hash == archived["image_sha256"]
        image = rendition_bytes(source_image, profile)
        request = ExtractionRequest(
            work_unit_id=UUID(int=0),
            unit_key=f"{RECOGNITION}:page:{page:06d}",
            attempt_number=1,
            stage=RECOGNITION,
            model=profile.model,
            instructions=profile.instructions_for(RECOGNITION),
            schema_version=profile.manifest["stages"][0]["version"],
            timeout_seconds=profile.timeout_seconds,
            max_output_tokens=profile.max_output_tokens,
            input_version=INPUT_VERSION,
            request_digest_version=profile.request_digest_for(RECOGNITION),
            image=image,
            image_mime_type="image/png",
            image_detail="high",
            response_model=profile.response_model_for(RECOGNITION),
        )
        body = encode_request(request)
        assert len(body.content) <= profile.max_transport_bytes
        assert rendered.width_px * rendered.height_px <= profile.max_image_pixels
        selection = source | {"pages": [page]}
        prepare(ctx, selection, engine)
        _, _, activated[case] = admit(ctx, selection)
        with ctx["factory"]() as session:
            unit = session.get(ExtractionWorkUnit, activated[case][RECOGNITION])
            assert validate_plan(session, unit, profile).image.sha256 == source_hash
        for stage, suffix in ((RECOGNITION, "R"), (ATTRIBUTES, "A")):
            slots.append(
                {
                    "id": case,
                    "slot": case + suffix,
                    "stage": stage,
                    "cohort": ("negative" if case == "H04" else "repeat") if archived else "unseen",
                    "page": page,
                    "pdf": filename,
                    "pdf_sha256": expected_sha,
                    "analysis_image_sha256": source_hash,
                    "image_sha256": digest(image),
                    "image_bytes": len(image),
                    "dimensions": [rendered.width_px, rendered.height_px],
                    "recognition_body_sha256": body.sha256,
                    "recognition_body_bytes": len(body.content),
                    "prerequisite": case + "R" if suffix == "A" else None,
                }
            )
    return {
        "state": "OFFLINE_PREFLIGHT_LIVE_NOT_AUTHORIZED",
        "implementation_commit": BASELINE,
        "renderer": {
            "processing_profile_sha256": DEFAULT_PROFILE.profile_hash,
            "pymupdf": pymupdf.VersionBind,
            "pillow": PIL.__version__,
            "zlib": zlib.ZLIB_RUNTIME_VERSION,
            "ocr_identity": engine.identity.model_dump(mode="json"),
        },
        "profile_sha256": profile.identity_hash,
        "profile": profile.model_dump(mode="json"),
        "max_paid_admissions": len(slots),
        "max_context_tokens_per_call": 1050000,
        "max_output_tokens_per_call": profile.max_output_tokens,
        "model": profile.model,
        "service_tier": "default",
        "slots": slots,
        "tariff": {"reserved_per_call_usd": "0.537288", "proposed_hard_cap_usd": "13.00"},
    }, activated


def prepare_campaign(ctx, directory, private, database):
    runtime = get_settings()
    assert runtime.database_url.endswith("/" + database)
    with ctx["factory"]() as session:
        assert session.scalar(text("SELECT current_database()")) == database
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_max_attempts = 1
    settings.extraction_operation_max_concurrent_documents = 2
    settings.extraction_recovery_interval_seconds = 15
    settings.extraction_redispatch_seconds = 30
    engine = TesseractProvider(
        runtime.enrichment_tesseract_binary, runtime.enrichment_tessdata_directory
    )
    settings.enrichment_ocr_configuration = json.dumps(
        {
            "identity": engine.identity.model_dump(mode="json"),
            "settings": engine.settings.model_dump(mode="json"),
        }
    )
    archive = Path(private)
    repeated = archive / "f1c6/live/annotations.json"
    holdout = ROOT / "holdout-annotations.json"
    prior = read(ROOT.parent / "f1c6/validation-matrix.json")
    assert digest(repeated.read_bytes()) == prior["manifest_sha256"]["annotations.json"]
    old = read(repeated)
    annotations = {case: old[case] for case in REPEATS} | read(holdout)["pages"]
    matrix, units = freeze(
        ctx,
        (
            archive / "f1c8/sources",
            archive / "f1c6",
            archive / "f1c5-live-preflight/approved-h04/sources",
            Path("/dev1"),
            Path("/dev2"),
        ),
        annotations,
        engine,
    )
    manifest = {
        "repeat-annotations.json": repeated,
        holdout.name: holdout,
        "review-protocol.json": ROOT / "review-protocol.json",
    }
    matrix["manifest_sha256"] = {}
    for name, fixture in manifest.items():
        contents = fixture.read_bytes()
        (directory / name).write_bytes(contents)
        matrix["manifest_sha256"][name] = digest(contents)
    path = directory / "validation-matrix.json"
    path.write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n")
    frozen = ROOT / path.name
    if frozen.exists():
        assert path.read_bytes() == frozen.read_bytes()
    return path, matrix, units, annotations


@pytest.mark.integration
def test_f1c8_mock_preflight(operation_context, tmp_path):
    if not (private := os.environ.get("F1C8_PRIVATE")):
        pytest.skip("Requires privately staged source PDFs and archived F1-C6 annotations")
    ctx = operation_context
    path, matrix, units, annotations = prepare_campaign(ctx, tmp_path, private, "pf_f1c8_rehearsal")
    settings = ctx["settings"]
    archive = Path(private)

    slots = [row["slot"] for row in matrix["slots"]]
    # The negative control's attribute slot remains approved but can be cleanly skipped.
    campaign = Campaign(path, tmp_path / "dispatch.sqlite", digest(path.read_bytes()), slots)
    screen = Screen(campaign, ctx, tmp_path, expected_profile=matrix["profile_sha256"])
    store = InMemoryObjectStorage()

    def settle(slot, unit, raw):
        def respond(request):
            stage_index = int(slot.endswith("A"))
            schema = json.loads(request.content)["text"]["format"]["schema"]
            assert (
                identity_hash(schema)
                == matrix["profile"]["manifest"]["stages"][stage_index]["transport_schema_hash"]
            )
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

    for case, gold in annotations.items():
        r, a = units[case][RECOGNITION], units[case][ATTRIBUTES]
        equipment = [
            {
                "type": owner["registry_type"],
                "tag": owner["exact_tag"],
                "type_locations": [],
                "tag_locations": [],
            }
            for owner in gold["owners"].values()
        ]
        wait_for_availability(ctx, r)
        if case == "F03":
            with pytest.raises(ValueError, match="prerequisite"):
                settle(case + "A", a, '{"assertions":[]}')
        assert len(
            settle(case + "R", r, json.dumps({"equipment": equipment}))["candidates"]
        ) == len(equipment)
        wait_for_availability(ctx, a)
        if not equipment:
            assert execute_unit(
                a,
                ctx["factory"],
                ctx["storage"],
                settings,
                lambda _: pytest.fail("Empty recognition must skip provider"),
            )
            with ctx["factory"]() as session:
                assert session.get(StageResult, a).outcome == "NO_ELIGIBLE_ATTRIBUTES"
            continue
        row = next(
            o
            for o in gold["opportunities"]
            if o["origin"] == "EXTRACTED" and o["value"] is not None
        )
        ordinal = list(gold["owners"]).index(row["owner"]) + 1
        fixture = canonical_attribute(
            attribute_key=row["attribute"],
            owner_refs=[f"equipment-{ordinal}"],
            proposal={"value": row["value"], "unit": row["unit"]},
            source={"kind": "LITERAL", "expression": str(row["value"])},
            condition=row["condition"],
        )
        claims = [fixture]
        if case == "F03":
            claims.append(fixture | {"owner_refs": ["equipment-999"]})
        result = settle(case + "A", a, json.dumps({"assertions": claims}))
        assert result["accepted"] == len(result["candidates"]) == 1
        if case == "F03":
            assert result["quarantined"] == 1
            with pytest.raises(ValueError, match="consumed"):
                settle(case + "A", a, '{"assertions":[]}')
    assert (
        campaign.db.execute("SELECT count(*) FROM dispatch WHERE state='settled'").fetchone()[0]
        == 23
    )
    (archive / "f1c8/validation-matrix.json").write_bytes(path.read_bytes())
