"""Opt-in corpus replay across production processing, admission, transport and publication."""

from __future__ import annotations

import base64
import json
import os
from decimal import ROUND_DOWN, Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID

import httpx2
import openai
import pytest
from investigation_a import checked_gold
from PIL import Image, ImageChops
from sqlalchemy import select

from extraction_worker.openai_extraction import OpenAIExtractionProvider
from extraction_worker.tesseract import TesseractProvider
from powerforge_document_processing.models import RevisionDocument
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.controls import RunExecution, UnitExecution
from powerforge_extraction.enrichment_models import RunSourceEnrichmentBinding
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.extraction_profile import extraction_profile, image_recognition_manifest
from powerforge_extraction.layout_execution import execute_enrichment
from powerforge_extraction.layout_service import start_layout
from powerforge_extraction.models import ExtractionRun, ExtractionWorkUnit
from powerforge_extraction.orchestration import ExtractionCoordinator
from powerforge_extraction.provider_body import encoded_body
from powerforge_extraction.publication_records import Candidate, Fragment
from powerforge_extraction.recognition import instructions as recognition_instructions
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_execution import StageResult, validate_plan
from powerforge_shared.config import get_settings
from test_extraction_operations import (
    advance,
    detail_operation,
    new_source,
    reviewed,
    start_operation,
    wait_for_availability,
)
from test_extraction_operations import operation_context as operation_context

HERE = Path(__file__).resolve().parent
STAGE1 = "EQUIPMENT_RECOGNITION"
STAGE2 = "ATTRIBUTE_EXTRACTION"
pytestmark = pytest.mark.integration


def digest(payload):
    return sha256(payload).hexdigest()


def fixture_occurrences(page, rules):
    width, height = page.frame

    def fraction(value, dimension):
        return str(
            (Decimal(value) / dimension).quantize(Decimal("0.000000000001"), rounding=ROUND_DOWN)
        )

    equipment = []
    for entry in page.occurrences:
        key = f"{page.pdf_page}/{entry.id}"
        if key in rules.get("additional_exclusions", {}):
            continue
        x, y, right, bottom = entry.box
        tag = rules.get("tag_overrides", {}).get(key, entry.tag)
        equipment.append(
            {
                "type": entry.registry_type.value,
                "tag": tag,
                "type_locations": [
                    {
                        "kind": "REGION",
                        "region": dict(
                            x=fraction(x, width),
                            y=fraction(y, height),
                            width=fraction(right - x, width),
                            height=fraction(bottom - y, height),
                        ),
                    }
                ],
                "tag_locations": (
                    [{"kind": "PAGE", "basis": "Deterministic corpus test fixture."}] if tag else []
                ),
            }
        )
    return equipment


def output(raw):
    return {
        "id": "resp_offline",
        "object": "response",
        "status": "completed",
        "created_at": 0,
        "model": "gpt-6-luna",
        "output": [
            {
                "id": "msg_offline",
                "role": "assistant",
                "status": "completed",
                "type": "message",
                "content": [{"type": "output_text", "text": raw, "annotations": []}],
            }
        ],
        "usage": {"input_tokens": 100, "output_tokens": 30, "total_tokens": 130},
    }


def prepare(ctx, source, engine, *, wait_for_unit=wait_for_availability):
    with ctx["factory"].begin() as session:
        membership = session.get(RevisionDocument, UUID(source["revision_document_id"]))
        run = start_layout(
            session,
            ctx["settings"],
            membership.document_id,
            UUID(source["processing_run_id"]),
            source["pages"],
            [],
            UUID(source["revision_document_id"]),
        )
        run_id = run.id
        unit_ids = session.scalars(
            select(ExtractionWorkUnit.id)
            .where(ExtractionWorkUnit.run_id == run_id)
            .order_by(ExtractionWorkUnit.stage)
        ).all()
    for unit_id in unit_ids:
        wait_for_unit(ctx, unit_id)
        assert execute_enrichment(
            unit_id, ctx["factory"], ctx["storage"], ctx["settings"], lambda: engine
        )
    with ctx["factory"]() as session:
        run = session.get(ExtractionRun, run_id)
        assert run.status == "COMPLETED", (run.status, run.error_code)


def admit(ctx, source):
    _, body = reviewed(ctx, [source], mode="reextract")
    response = start_operation(ctx, body)
    assert response.status_code == 202, response.text
    operation_id = response.json()["id"]
    advance(ctx, operation_id)
    row = detail_operation(ctx, operation_id)["items"][0]
    assert row["extraction"], row
    run_id = UUID(row["extraction"]["run_id"])
    with ctx["factory"]() as session:
        return (
            operation_id,
            run_id,
            {
                unit.stage: unit.id
                for unit in session.scalars(
                    select(ExtractionWorkUnit).where(ExtractionWorkUnit.run_id == run_id)
                )
            },
        )


def stage2_fixture():
    assertion = {
        "display_label": None,
        "equipment_ref": "equipment-1",
        "association": "ASSERTED",
        "raw_label": "Offline owner probe",
        "raw_value": "probe",
        "raw_unit": None,
        "qualifiers": [],
        "value_form": "SINGLE",
        "evidence": [],
    }
    return {
        "attributes": [],
        "raw_unmapped": [
            assertion,
            dict(assertion, equipment_ref="foreign-equipment", raw_value="foreign"),
            dict(assertion, raw_value=""),
        ],
    }


def verify_c3(body, archived, pins):
    archived_bytes = archived.read_bytes()
    assert digest(archived_bytes) == pins["body_sha256"]
    previous = json.loads(archived_bytes)
    schema = body["text"]["format"]["schema"]
    old_schema = previous["text"]["format"]["schema"]
    assert body["text"]["format"]["name"] == "equipment_recognition"
    assert previous["text"]["format"]["name"] == "f1b3_recognition_c_evidence_v1"
    assert body["text"]["format"]["strict"] is previous["text"]["format"]["strict"] is True
    fields = old_schema["properties"]["equipment"]["items"]["properties"]
    for field in ("type_locations", "tag_locations"):
        variants = fields[field]["items"]["anyOf"]
        assert [item["properties"]["kind"]["enum"] for item in variants] == [
            ["REGION"],
            ["PAGE"],
            ["READING"],
        ]
        variants.pop()
    assert schema == old_schema
    assert body["instructions"] == previous["instructions"].replace(
        "Use a reading identifier only if supplied in the input. ", ""
    )
    assert body["instructions"] == recognition_instructions()
    assert all(
        body[key] == previous[key]
        for key in ("model", "service_tier", "max_output_tokens", "store")
    )
    assert "reasoning" not in body and "reasoning" not in previous
    old_image = previous["input"][0]["content"][0]
    (image,) = body["input"][0]["content"]
    assert image["detail"] == old_image["detail"] == "high"
    assert image["type"] == old_image["type"] == "input_image"
    assert body["input"][0]["role"] == "user"
    old_png = base64.b64decode(old_image["image_url"].split(",", 1)[1], validate=True)
    assert digest(old_png) == pins["image_sha256"]
    return old_png


def replay(ctx, source, expected, scenario, *, archive=None, pins=None):
    operation_id, run_id, ids = admit(ctx, source)
    captures = {}
    audit_store = InMemoryObjectStorage()
    payload = expected
    if scenario == "empty":
        payload = []
    elif scenario == "deficient":
        payload = [dict(expected[0], type_locations=[{"kind": "REGION", "region": {}}])]
    original = {
        STAGE1: (
            '{"equipment":[' if scenario == "malformed" else json.dumps({"equipment": payload})
        ),
        STAGE2: json.dumps(stage2_fixture()),
    }

    def respond(request):
        assert request.url.host == "offline.invalid" and request.url.path == "/v1/responses"
        raw = request.content
        body = json.loads(raw)
        stage = STAGE1 if body["text"]["format"]["name"] == "equipment_recognition" else STAGE2
        assert stage not in captures
        if stage == STAGE1:
            assert raw == encoded_body(body, recognition=True)
        captures[stage] = (raw, body)
        return httpx2.Response(200, json=output(original[stage]))

    with httpx2.Client(transport=httpx2.MockTransport(respond)) as transport:
        sdk = openai.OpenAI(
            api_key="offline-fixture",
            base_url="https://offline.invalid/v1",
            max_retries=0,
            http_client=transport,
        )
        stages = (STAGE1,) if scenario == "recognition-only" else (STAGE1, STAGE2)
        for stage in stages:
            if stage != STAGE2 or scenario != "malformed":
                wait_for_availability(ctx, ids[stage])
            execute_unit(
                ids[stage],
                ctx["factory"],
                ctx["storage"],
                ctx["settings"],
                lambda claim: OpenAIExtractionProvider(ctx["settings"], claim.profile, sdk),
                audit_storage=audit_store,
            )

    raw1, body1 = captures[STAGE1]
    (image,) = body1["input"][0]["content"]
    png = base64.b64decode(image["image_url"].split(",", 1)[1], validate=True)
    archived_png = verify_c3(body1, archive, pins) if archive else None
    stage2_expected = scenario not in {"empty", "malformed", "recognition-only"}
    assert set(captures) == ({STAGE1, STAGE2} if stage2_expected else {STAGE1})
    if scenario == "recognition-only":
        with ctx["factory"].begin() as session:
            assert session.get(ExtractionWorkUnit, ids[STAGE2]).status == "PENDING"
            ExtractionCoordinator(session, ctx["settings"]).cancel(run_id)

    row = {
        "scenario": scenario,
        "recognition_body_sha256": digest(raw1),
        "recognition_body_bytes": len(raw1),
        "analysis_image_sha256": digest(png),
        "archived_c3_image_sha256": digest(archived_png) if archived_png else None,
        "archived_c3_body_sha256": pins["body_sha256"] if pins else None,
        "image_matches_c3": png == archived_png if archive else None,
        "stage2_provider_calls": int(stage2_expected),
    }
    if archive and png != archived_png:
        with Image.open(BytesIO(png)) as new, Image.open(BytesIO(archived_png)) as old:
            assert new.size == old.size
            difference = ImageChops.difference(new.convert("RGB"), old.convert("RGB"))
            row["c3_image_delta"] = {
                "changed_pixels": sum(any(pixel) for pixel in difference.get_flattened_data()),
                "max_channel_delta": max(high for _, high in difference.getextrema()),
            }
    with ctx["factory"]() as session:
        control = session.get(RunExecution, run_id)
        assert control.calls_admitted == 1 + int(stage2_expected)
        row["profile_hash"] = session.get(ExtractionRun, run_id).profile_hash
        unit = session.get(ExtractionWorkUnit, ids[STAGE1])
        receipt = session.get(UnitExecution, ids[STAGE1])
        binding = session.scalar(
            select(RunSourceEnrichmentBinding).where(RunSourceEnrichmentBinding.run_id == run_id)
        )
        assert binding.binding_hash and binding.spatial_manifest_hash and binding.manifest_hash
        assert binding.document_page_id == UUID(unit.execution_metadata["source_page_id"])
        snapshot = validate_plan(session, unit, extraction_profile(ctx["settings"]))
        assert snapshot.image.sha256 == digest(png)
        assert receipt.provider_request_hash == digest(raw1)
        assert unit.performance["available_readings"] >= 0
        row["available_readings"] = unit.performance["available_readings"]
        for stage in captures:
            audit = session.get(ResponseAudit, ids[stage])
            assert audit.stage == stage
            assert audit.output_sha256 == digest(original[stage].encode())
            assert audit_store.get(audit.object_key).read() == original[stage].encode()
        recognition = session.get(StageResult, ids[STAGE1])
        candidate_rows = session.scalars(
            select(Candidate)
            .where(Candidate.work_unit_id == ids[STAGE1])
            .order_by(Candidate.ordinal)
        ).all()
        if scenario == "malformed":
            assert recognition is None and not candidate_rows
            assert unit.status == "FAILED"
            assert session.get(ResponseAudit, ids[STAGE1]).fatal_diagnostics
            assert session.get(StageResult, ids[STAGE2]) is None
        else:
            assert recognition.request_hash == digest(raw1)
            assert [item.local_ref for item in candidate_rows] == [
                f"equipment-{index}" for index in range(1, len(payload) + 1)
            ]
            assert [(item.registry_type, item.tag) for item in candidate_rows] == [
                (item["type"], item["tag"]) for item in payload
            ]
        row["published_occurrences"] = len(candidate_rows)
        fragments = session.scalars(
            select(Fragment).where(Fragment.work_unit_id == ids[STAGE1])
        ).all()
        for fragment in fragments:
            assert fragment.localization in {"VISUAL_REPORTED", "PAGE_REPORTED", "UNRESOLVED"}
            assert fragment.document_page_id == recognition.document_page_id
        row["recognition_fragment_counts"] = {
            kind: sum(fragment.localization == kind for fragment in fragments)
            for kind in ("VISUAL_REPORTED", "PAGE_REPORTED", "UNRESOLVED")
        }
        if scenario == "deficient":
            assert row["recognition_fragment_counts"]["UNRESOLVED"] == 1
        attribute = session.get(StageResult, ids[STAGE2])
        if scenario == "empty":
            assert attribute.outcome == "NO_ELIGIBLE_ATTRIBUTES"
        if stage2_expected:
            raw2, stage2 = captures[STAGE2]
            (text_item, _) = stage2["input"][0]["content"]
            wire = json.loads(text_item["text"])
            projected = wire["upstream"]["equipment"]
            assert [
                (item["local_ref"], item["registry_type"], item["tag"]) for item in projected
            ] == [(item.local_ref, item.registry_type, item.tag) for item in candidate_rows]
            assert attribute.upstream_work_unit_id == recognition.work_unit_id
            assert attribute.upstream_hash == recognition.result_hash
            assert attribute.page_context_hash == recognition.page_context_hash
            row["stage2_fixture_wire_sha256"] = digest(raw2)
            row["stage2_fixture_dispatch_sha256"] = attribute.request_hash
            assert "upstream_hash" not in wire and "page_context_hash" not in wire
            assert all(
                set(item)
                == {"local_ref", "registry_type", "tag", "type_locations", "tag_locations"}
                for item in projected
            )
            assert bool(projected[0]["type_locations"]) == (scenario != "deficient")
            candidates = session.scalars(
                select(Candidate)
                .where(Candidate.work_unit_id == ids[STAGE2])
                .order_by(Candidate.ordinal)
            ).all()
            assert len(candidates) == 2
            assert candidates[0].equipment_id == candidate_rows[0].id
            assert candidates[1].equipment_id is None
            assert candidates[1].association == "UNASSIGNED"
            assert all(item.value_source_support == "UNVERIFIED" for item in candidates)
            audit = session.get(ResponseAudit, ids[STAGE2])
            assert (audit.received, audit.accepted, audit.quarantined) == (3, 2, 1)
            row["stage2_fixture_counts"] = {"linked": 1, "unassigned": 1, "quarantined": 1}
    advance(ctx, operation_id)
    return row


def test_development_preflight(operation_context):
    paths = [os.getenv(f"F1_B5_{key}") for key in ("DEVELOPMENT_DIR", "C3_DIR", "RESULTS")]
    if not all(paths):
        pytest.skip("Set all three F1_B5 corpus replay paths")
    source_dir, archive_dir, result_file = map(Path, paths)
    development, rules, gold_hash = checked_gold(source_dir)
    archive_pins = json.loads((HERE.parent / "f1b3/c-c-preflight.json").read_bytes())
    assert gold_hash == archive_pins["gold_sha256"]
    pins = {(row["pdf"], row["pdf_page"]): row for row in archive_pins["pages"]}
    ctx = operation_context
    settings = ctx["settings"]
    settings.extraction_external_enabled = True
    settings.extraction_use_fake_provider = False
    settings.openai_api_key = "offline-fixture"
    settings.extraction_max_attempts = 1
    settings.extraction_attribute_input_version = "compact-page-v1"
    settings.extraction_attribute_prompt_variant = "core-catalog-v1"
    settings.extraction_attribute_output_version = "server-owned-assertions-v1"
    settings.extraction_attribute_reasoning_effort = "medium"
    runtime = get_settings()
    engine = TesseractProvider(
        runtime.enrichment_tesseract_binary, runtime.enrichment_tessdata_directory
    )
    settings.enrichment_ocr_configuration = json.dumps(
        {
            "identity": engine.identity.model_dump(mode="json"),
            "settings": engine.settings.model_dump(mode="json"),
        }
    )
    profile = extraction_profile(settings)
    rows = []
    for document in development.development:
        content = (source_dir / document.pdf).read_bytes()
        uploaded = new_source(ctx, document.pdf, content)
        for page in document.pages:
            source = {**uploaded, "pages": [page.pdf_page]}
            archive = archive_dir / f"{Path(document.pdf).stem}-{page.pdf_page}-C3.json"
            print(f"Preparing {document.pdf} p{page.pdf_page}", flush=True)
            prepare(ctx, source, engine)
            equipment = fixture_occurrences(page, rules["documents"][document.pdf])
            result = replay(
                ctx,
                source,
                equipment,
                "success",
                archive=archive,
                pins=pins[document.pdf, page.pdf_page],
            )
            rows.append(
                {
                    "pdf": document.pdf,
                    "pdf_sha256": document.sha256,
                    "page": page.pdf_page,
                    **result,
                }
            )
            if document.pdf.startswith("delta-"):
                for scenario in ("empty", "malformed", "deficient", "recognition-only"):
                    rows.append(
                        {
                            "pdf": document.pdf,
                            "page": page.pdf_page,
                            **replay(ctx, source, equipment, scenario),
                        }
                    )
    result_file.write_text(
        json.dumps(
            {
                "development_gold_sha256": gold_hash,
                "recognition": image_recognition_manifest(),
                "offline_profile": profile.model_dump(mode="json"),
                "offline_profile_sha256": profile.identity_hash,
                "rows": rows,
                "paid_provider_calls": 0,
            },
            indent=2,
        )
        + "\n"
    )
