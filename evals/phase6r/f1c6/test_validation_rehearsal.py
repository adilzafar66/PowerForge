"""Opt-in F1-C6 rehearsal. The only provider transport is an in-process mock."""

import json
import os
from collections import Counter
from pathlib import Path

import httpx2
import pytest
from live_driver import Campaign, digest
from screen_dispatch import ATTRIBUTES, RECOGNITION, Screen
from sqlalchemy import text
from test_offline import admit, output, prepare

from extraction_worker.tesseract import TesseractProvider
from powerforge_document_model.profile import DEFAULT_PROFILE
from powerforge_document_processing.rendering import open_rendered_pages
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.audit_reader import read_audit
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.provider_body import dispatch_hash, encoded_body, responses_body
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_execution import StageResult, validate_plan
from powerforge_shared.config import get_settings
from test_extraction_operations import canonical_attribute, new_source, wait_for_availability
from test_extraction_operations import operation_context as operation_context

ROOT = Path(__file__).parent
REPEATS = ("D01", "D02", "D03", "D04", "D06", "D07", "H02", "H03", "H04")
FRESH = (
    ("F01", "fresh-1.pdf", 7, "c0d342fddf798aae7dcbeb7c30881bc13766eb8e6021e7e051523aef63fa3dd0"),
    ("F02", "fresh-2.pdf", 2, "a63efa6d67b15129ea53486381b293ad777322eee34c9f51c94aae569aa7a48f"),
    ("F03", "fresh-3.pdf", 1, "d2bcb54dfbcaa5e6f80eb63d8846fad50934c94c27d1179fa671e1c1b9854d3a"),
    ("F04", "fresh-4.pdf", 1, "2bf785f85cca56970befa146007558f25987912f427dac77b7e967fa712b4237"),
    ("F05", "fresh-4.pdf", 2, "2bf785f85cca56970befa146007558f25987912f427dac77b7e967fa712b4237"),
)


def dump(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def freeze(ctx, reviewed, fresh, engine, archive):
    from uuid import UUID

    from powerforge_ai.extraction import ExtractionRequest
    from powerforge_extraction.recognition import INPUT_VERSION
    from powerforge_extraction.stage_contracts import stage_schema_version

    profile = extraction_profile(ctx["settings"])
    old_sources = json.loads((reviewed / "source-pins.json").read_bytes())["source_pins"]
    old_matrix = json.loads((reviewed / "matrix.json").read_bytes())
    previous_gold = json.loads((reviewed / "engineering-opportunities.json").read_bytes())["pages"]
    fresh_gold = json.loads((ROOT / "fresh-holdout-annotations.json").read_bytes())["pages"]
    gold = {case: previous_gold[case] for case in REPEATS} | fresh_gold
    cases = [
        (row["id"], row["pdf"], row["page"], row["pdf_sha256"], row["image_sha256"])
        for row in old_sources
        if row["id"] in REPEATS
    ] + [(*row, None) for row in FRESH]
    prepared, uploaded, slots = {}, {}, []
    for case, filename, page, pdf_hash, historical_image in cases:
        paths = (fresh, reviewed / "sources", Path("/dev1"), Path("/dev2"))
        source = next(folder / filename for folder in paths if (folder / filename).is_file())
        assert gold[case]["page"] == page
        assert gold[case].get("pdf_sha256", pdf_hash) == pdf_hash
        if source not in uploaded:
            raw = source.read_bytes()
            assert raw.startswith(b"%PDF-") and digest(raw) == pdf_hash
            uploaded[source] = new_source(ctx, filename, raw)
        with open_rendered_pages(source, ".pdf", DEFAULT_PROFILE, 600_000_000, 1000) as doc:
            rendered = next(row for row in doc if row.page_number == page)
        image = rendered.analysis_png
        image_hash = digest(image)
        assert historical_image is None or image_hash == historical_image
        request = ExtractionRequest(
            work_unit_id=UUID(int=0),
            unit_key=f"{RECOGNITION}:page:{page:06d}",
            attempt_number=1,
            stage=RECOGNITION,
            model=profile.model,
            instructions=profile.instructions_for(RECOGNITION),
            schema_version=stage_schema_version(RECOGNITION),
            timeout_seconds=profile.timeout_seconds,
            max_output_tokens=profile.max_output_tokens,
            input_version=INPUT_VERSION,
            request_digest_version=profile.request_digest_for(RECOGNITION),
            image=image,
            image_mime_type="image/png",
            image_detail="high",
            response_model=profile.response_model_for(RECOGNITION),
        )
        body = encoded_body(responses_body(request, request.response_model))
        assert dispatch_hash(request) == digest(body)
        assert len(image) <= profile.max_input_bytes and len(body) <= profile.max_transport_bytes
        assert rendered.width_px * rendered.height_px <= profile.max_image_pixels
        selection = {**uploaded[source], "pages": [page]}
        prepare(ctx, selection, engine)
        _, _, units = admit(ctx, selection)
        with ctx["factory"]() as session:
            unit = session.get(ExtractionWorkUnit, units[RECOGNITION])
            assert validate_plan(session, unit, profile).image.sha256 == image_hash
        prepared[case] = units
        for stage, suffix in ((RECOGNITION, "R"), (ATTRIBUTES, "A")):
            slots.append(
                dict(
                    id=case,
                    slot=case + suffix,
                    stage=stage,
                    page=page,
                    pdf=filename,
                    pdf_sha256=pdf_hash,
                    image_sha256=image_hash,
                    image_bytes=len(image),
                    dimensions=[rendered.width_px, rendered.height_px],
                    recognition_body_sha256=digest(body),
                    recognition_body_bytes=len(body),
                    prerequisite=case + "R" if stage == ATTRIBUTES else None,
                )
            )
        print("prepared", case, flush=True)
    dump(archive / "annotations.json", gold)
    matrix = archive / "validation-matrix.json"
    dump(
        matrix,
        {
            "state": "OFFLINE_REHEARSED_LIVE_NOT_AUTHORIZED",
            "profile_sha256": profile.identity_hash,
            "profile": profile.manifest,
            "manifest_sha256": {
                "annotations.json": digest((archive / "annotations.json").read_bytes())
            },
            "slots": slots,
            "max_paid_admissions": 28,
            "max_context_tokens_per_call": old_matrix["max_context_tokens_per_call"],
            "max_output_tokens_per_call": profile.max_output_tokens,
            "model": old_matrix["model"],
            "service_tier": old_matrix["service_tier"],
            "tariff": {"reserved_per_call_usd": "0.537288", "proposed_hard_cap_usd": "15.50"},
        },
    )
    if (ROOT / matrix.name).exists():
        assert matrix.read_bytes() == (ROOT / matrix.name).read_bytes()
    return matrix, prepared, gold


def fixture_assertion(case, page):
    anchor = next(row for row in page["opportunities"] if row["origin"] == "EXTRACTED")
    owner_ordinal = list(page["owners"]).index(anchor["owner"]) + 1
    assertion = canonical_attribute(
        attribute_key=anchor["attribute"],
        owner_refs=[f"equipment-{owner_ordinal}"],
        proposal={"value": anchor["value"], "unit": anchor["unit"]},
        source={"kind": "LITERAL", "expression": str(anchor["value"])},
        condition=anchor.get("condition"),
    )
    if case == "D06":
        assertion.update(
            attribute_key="rated_active_power",
            owner_refs=["equipment-3"],
            proposal={"value": "3", "unit": "Hp"},
            source={"kind": "LITERAL", "expression": "3 Hp"},
        )
    elif case == "F04":
        assertion.update(
            attribute_key="continuous_current_rating",
            owner_mode="SHARED",
            owner_refs=["equipment-1", "equipment-2"],
            proposal={"value": "200", "unit": "A"},
            source={"kind": "LITERAL", "expression": "200 A"},
        )
    return assertion


def configure(ctx, database):
    runtime = get_settings()
    assert runtime.database_url.endswith("/" + database)
    with ctx["factory"]() as session:
        assert session.scalar(text("SELECT current_database()")) == database
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == (
            "6r_0014p_attribute_quality"
        )
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    # Preserve the original profile independently of production defaults.
    settings.extraction_lossless_image_rendition = False
    settings.extraction_max_input_bytes = 2_000_000
    settings.extraction_max_request_bytes = 4 * 1024**2
    settings.extraction_max_image_pixels = 20_000_000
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
    return engine


@pytest.mark.integration
def test_mock_validation_matrix(operation_context, tmp_path):
    base = os.getenv("F1C6_REHEARSAL_DIR")
    if not base:
        pytest.skip("Source PDF and repeat fixture paths are local and opt-in")
    root = Path(base)
    reviewed = Path(os.environ["F1C6_REPEAT_DIR"])
    ctx = operation_context
    engine = configure(ctx, "pf_f1c6_rehearsal")
    settings = ctx["settings"]
    matrix, prepared, gold = freeze(ctx, reviewed, root, engine, tmp_path)
    slots = [case + suffix for case in gold for suffix in ("R", "A")]
    campaign = Campaign(matrix, tmp_path / "dispatch.sqlite", digest(matrix.read_bytes()), slots)
    screen = Screen(
        campaign,
        ctx,
        tmp_path,
        expected_profile=extraction_profile(settings).identity_hash,
    )
    store = InMemoryObjectStorage()
    calls = Counter()
    rows = {}

    def execute(case, stage, raw):
        slot = case + ("R" if stage == RECOGNITION else "A")
        unit = prepared[case][stage]

        def respond(request):
            calls[slot] += 1
            token = request.headers["x-client-request-id"]
            return httpx2.Response(
                200,
                json=output(raw) | {"id": "resp_" + token, "service_tier": "default"},
                headers={"x-request-id": "req_" + token, "x-client-request-id": token},
            )

        result = screen.execute(
            slot, unit, transport=httpx2.MockTransport(respond), offline_store=store
        )
        audit = read_audit(ctx["factory"].kw["bind"], store, unit)
        assert audit == raw.encode() and digest(audit) == result["audit_sha256"]
        assert result["status"] == "COMPLETED"
        return result

    for case, page in gold.items():
        r_id, a_id = (prepared[case][stage] for stage in (RECOGNITION, ATTRIBUTES))
        equipment = [
            {
                "type": owner["registry_type"],
                "tag": owner["exact_tag"],
                "type_locations": [{"kind": "PAGE", "basis": "Offline fixture"}],
                "tag_locations": (
                    [{"kind": "PAGE", "basis": "Offline fixture"}] if owner["exact_tag"] else []
                ),
            }
            for owner in page["owners"].values()
        ]
        r_raw = json.dumps({"equipment": equipment})
        if case == "D01":
            with pytest.raises(ValueError, match="prerequisite"):
                execute(case, ATTRIBUTES, '{"assertions":[]}')
        wait_for_availability(ctx, r_id)
        r = execute(case, RECOGNITION, r_raw)
        assert r["accepted"] is None  # Assertion counts apply only to Stage 2.
        assert len(r["result"]["equipment"]) == len(equipment) == len(r["candidates"])
        wait_for_availability(ctx, a_id)
        row = rows[case] = {"equipment_published": len(equipment), "assertions_published": 0}
        if not equipment:
            with pytest.raises(ValueError, match="Empty recognition"):
                execute(case, ATTRIBUTES, '{"assertions":[]}')
            assert execute_unit(
                a_id,
                ctx["factory"],
                ctx["storage"],
                settings,
                lambda _: pytest.fail("Empty recognition must skip provider"),
                audit_storage=store,
            )
            with ctx["factory"]() as session:
                assert session.get(StageResult, a_id).outcome == "NO_ELIGIBLE_ATTRIBUTES"
                assert session.get(ResponseAudit, a_id) is None
            row["attribute_outcome"] = "NO_ELIGIBLE_ATTRIBUTES"
            continue
        claim = fixture_assertion(case, page)
        assertions = [claim]
        if case == "D01":
            assertions.append(claim | {"owner_refs": ["equipment-99"]})
        if case in ("F01", "F02"):
            anchor = next(row for row in page["opportunities"] if row["origin"] != "EXTRACTED")
            inputs = (
                [
                    {
                        "name": name,
                        "origin": "EXTRACTED",
                        "value": value,
                        "unit": unit,
                        "uncertain": False,
                        "evidence": claim["evidence"],
                    }
                    for name, value, unit in (("frequency", "60", "Hz"), ("pole count", 4, None))
                ]
                if anchor["origin"] == "CALCULATED"
                else []
            )
            assertions.append(
                claim
                | {
                    "attribute_key": anchor["attribute"],
                    "proposal": {"value": anchor["value"], "unit": anchor["unit"]},
                    "source": None,
                    "origin": anchor["origin"],
                    "condition": anchor["condition"],
                    "rationale": anchor["rationale"],
                    "inputs": inputs,
                }
            )
        a_raw = json.dumps({"assertions": assertions})
        result = execute(case, ATTRIBUTES, a_raw)
        saved = result["result"]["assertions"]
        accepted = len(assertions) - (case == "D01")
        assert result["accepted"] == len(result["candidates"]) == len(saved) == accepted
        assert result["quarantined"] == len(assertions) - accepted
        assert [item["proposal"] for item in saved] == [
            item["proposal"] for item in assertions[:accepted]
        ]
        assert all(item["canonical_value"] is not None for item in saved)
        assert len(result["extraction_attribute_owners"]) == sum(
            len(item["owner_refs"]) for item in assertions[:accepted]
        )
        if case == "D06":
            (candidate,) = result["candidates"]
            assert candidate["proposed_unit"] == "Hp" and candidate["normalized_unit"] == "kW"
        row.update(assertions_published=accepted, quarantined=result["quarantined"])
        if case == "D01":
            with pytest.raises(ValueError, match="consumed"):
                execute(case, ATTRIBUTES, a_raw)
        print("settled", case, flush=True)
    assert sum(calls.values()) == 26 and set(calls.values()) == {1}
    assert campaign.db.execute(
        "SELECT count(*), sum(reservation) FROM dispatch WHERE state='settled'"
    ).fetchone() == (26, 13_969_488)
    (root / matrix.name).write_bytes(matrix.read_bytes())
    dump(
        root / "rehearsal-results.json",
        {
            "matrix_sha256": digest(matrix.read_bytes()),
            "mock_calls": 26,
            "paid_calls": 0,
            "mock_reservation_usd": "13.969488",
            "pages": rows,
        },
    )
