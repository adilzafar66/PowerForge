"""Exercise the two frozen arms through the shared, no-network screen."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
from live_driver import Campaign, digest
from screen_dispatch import ATTRIBUTES, RECOGNITION, Screen
from sqlalchemy import text
from test_offline import output

from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction import extraction_profile as installed
from powerforge_extraction.audit_reader import read_audit
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.provider_body import encode_request
from powerforge_extraction.stage_execution import StageResult, request_for
from powerforge_shared.config import Settings
from test_extraction_operations import admitted_page, canonical_attribute, new_source
from test_extraction_operations import operation_context as operation_context


@pytest.mark.integration
def test_stage2_paired_screen(tmp_path, operation_context):
    if not (export := os.environ.get("PF_E1_EXPORT")):
        pytest.skip("Use arms.py with a disposable rehearsal database")
    assert Path(installed.__file__).resolve().is_relative_to(Path(export).resolve())
    ctx = operation_context
    factory = ctx["factory"]
    with factory() as session:
        assert session.scalar(text("SELECT current_database()")) == "pf_stage2_e1"
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.extraction_max_attempts = 1
    settings.extraction_backoff_seconds = Settings(_env_file=None).extraction_backoff_seconds
    profile = installed.extraction_profile(settings)
    assert profile.identity_hash == os.environ["PF_E1_ARM_PROFILE"]

    units = {
        case: admitted_page(ctx, new_source(ctx, "e1-" + case + ".pdf"))[2]
        for case in ("positive", "empty")
    }

    def bound_request(unit_id):
        with factory() as session:
            unit_key = session.get(ExtractionWorkUnit, unit_id).unit_key
        return request_for(
            factory,
            ctx["storage"],
            SimpleNamespace(profile=profile, unit_id=unit_id, unit_key=unit_key, attempt_number=1),
        )[1]

    slots = []
    for case, pair in units.items():
        request = bound_request(pair[RECOGNITION])
        with factory() as session:
            pdf = session.get(ExtractionWorkUnit, pair[RECOGNITION]).document_id
            pdf_hash = session.scalar(
                text("SELECT sha256 FROM documents WHERE id=:id"), {"id": pdf}
            )
        common = {"page": 1, "pdf_sha256": pdf_hash, "image_sha256": digest(request.image)}
        slots.extend(
            (
                common
                | {
                    "slot": case + "R",
                    "stage": RECOGNITION,
                    "recognition_body_sha256": encode_request(request).sha256,
                },
                common | {"slot": case + "A", "stage": ATTRIBUTES, "prerequisite": case + "R"},
            )
        )
    matrix = {
        "manifest_sha256": {},
        "slots": slots,
        "model": profile.model,
        "service_tier": "default",
        "max_paid_admissions": 3,
        "max_context_tokens_per_call": 1_050_000,
        "max_output_tokens_per_call": 16_384,
        "tariff": {"reserved_per_call_usd": "0.537288", "proposed_hard_cap_usd": "1.62"},
    }
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(matrix))
    campaign = Campaign(
        path,
        tmp_path / "ledger.sqlite",
        digest(path.read_bytes()),
        [spec["slot"] for spec in slots],
    )
    screen = Screen(campaign, ctx, tmp_path, expected_profile=profile.identity_hash)
    store = InMemoryObjectStorage()
    bodies = {}

    def settle(case, stage, slot, raw):
        def respond(request):
            assert request.url.host == "offline.invalid"
            bodies[slot] = json.loads(request.content)
            token = request.headers["x-client-request-id"]
            return httpx2.Response(
                200,
                json=output(raw) | {"id": "resp_" + token, "service_tier": "default"},
                headers={"x-request-id": "req_" + token},
            )

        unit = units[case][stage]
        result = screen.execute(
            slot, unit, transport=httpx2.MockTransport(respond), offline_store=store
        )
        assert result["audit_sha256"] == digest(raw.encode())
        assert read_audit(factory.kw["bind"], store, unit) == raw.encode()
        return result

    attrs = json.dumps(
        {"assertions": [canonical_attribute(), canonical_attribute(owner_refs=["equipment-99"])]}
    )
    with pytest.raises(ValueError, match="prerequisite"):
        settle("positive", ATTRIBUTES, "positiveA", attrs)
    equipment = [
        {
            "type": "TWO_WINDING_TRANSFORMER",
            "tag": "TX-1",
            "parent_row": 2,
            "type_locations": [
                {
                    "kind": "REGION",
                    "region": {"x": "0.1", "y": "0.2", "width": "0.3", "height": "0.4"},
                }
            ],
            "tag_locations": [{"kind": "PAGE", "basis": "Synthetic tag fixture."}],
        },
        {"type": "BUS", "tag": None, "type_locations": [], "tag_locations": []},
    ]
    recognize = settle("positive", RECOGNITION, "positiveR", json.dumps({"equipment": equipment}))
    assert recognize["result"]["equipment"][0]["parent_ref"] == "equipment-2"
    result = settle("positive", ATTRIBUTES, "positiveA", attrs)
    assert result["status"] == "COMPLETED" and result["accepted"] == result["quarantined"] == 1
    assert len(result["candidates"]) == len(result["extraction_attribute_owners"]) == 1
    with pytest.raises(ValueError, match="consumed"):
        settle("positive", ATTRIBUTES, "positiveA", attrs)
    settle("empty", RECOGNITION, "emptyR", '{"equipment":[]}')
    with pytest.raises(ValueError, match="Empty recognition"):
        settle("empty", ATTRIBUTES, "emptyA", attrs)
    assert execute_unit(
        units["empty"][ATTRIBUTES],
        factory,
        ctx["storage"],
        settings,
        lambda _: pytest.fail("Empty recognition entered the provider"),
        audit_storage=store,
    )
    with factory() as session:
        assert (
            session.get(StageResult, units["empty"][ATTRIBUTES]).outcome == "NO_ELIGIBLE_ATTRIBUTES"
        )
    assert campaign.db.execute(
        "SELECT count(*) FROM dispatch WHERE state='settled'"
    ).fetchone() == (3,)

    body = bodies["positiveA"]
    full_body_hash = identity_hash(body)
    context_item = body["input"][0]["content"][0]
    context = json.loads(context_item["text"])
    assert context["upstream"]["equipment"][0]["tag"] == "TX-1"
    assert context["upstream"]["equipment"][0]["parent_ref"] == "equipment-2"
    del body["instructions"]
    context.pop("equipment_extraction_guidance")
    for definition in context["attribute_catalog"]:
        del definition["notes"]
    context_item["text"] = json.dumps(context, sort_keys=True)
    Path(os.environ["PF_E1_RESULT"]).write_text(
        json.dumps(
            {
                "recognition_body_sha256": slots[0]["recognition_body_sha256"],
                "admitted_equipment_sha256": identity_hash(recognize["result"]["equipment"]),
                "attribute_body_sha256": full_body_hash,
                "attribute_body_without_instruction_resources_sha256": digest(
                    json.dumps(body, sort_keys=True).encode()
                ),
                "settled": 3,
                "quarantined": 1,
                "zero_call_skips": 1,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
