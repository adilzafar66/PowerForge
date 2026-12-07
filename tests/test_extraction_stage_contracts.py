"""Exercise the v1 contracts against the existing native source pipeline."""

import json
from pathlib import Path
from uuid import uuid4

import pymupdf
import pytest

from powerforge_document_processing.layout_readings import selected_readings
from powerforge_engineering_model.registry_v1 import REGISTRY
from powerforge_extraction.stage_contracts import (
    ImageRecognitionRequest,
    PageAttributeRequest,
    PinnedPageContext,
    attribute_catalog,
    contract_hash,
    validate_request,
)
from spatial_layout_support import derive, drawn_table, prepare_pdf, sources

FIXTURE = Path("evals/tables/v1/sources/positioned_schedule.pdf")


@pytest.fixture
def recognition_request(request):
    data = drawn_table() if getattr(request, "param", False) else FIXTURE.read_bytes()
    prepared = prepare_pdf(data)
    layout, projection = derive(prepared)
    geometry, text = sources(prepared)
    readings, _ = selected_readings(prepared.manifest, geometry, text)
    by_support = {reading.model.preferred: reading for reading in readings}
    image = next(
        artifact
        for artifact in prepared.manifest.base_artifacts
        if artifact.role == "ANALYSIS_IMAGE"
    )
    page = PinnedPageContext(
        owner=prepared.manifest.owner,
        source_sha256=prepared.manifest.original.sha256,
        page_image_id=image.id,
        image_sha256=image.sha256,
        image_bytes=image.size_bytes,
        image_width=image.width_px,
        image_height=image.height_px,
        preparation_sha256=prepared.manifest.identity_hash,
        layout_sha256=layout.identity_hash,
        layout=layout,
        readings=tuple(
            {
                "reading_ref": reading.ref,
                "text": by_support[reading.preferred].text,
                "modality": by_support[reading.preferred].kind,
                "alternate_texts": tuple(
                    by_support[member].text
                    for member in reading.members
                    if member != reading.preferred
                ),
            }
            for reading in layout.readings
        ),
    )
    assert projection["tables"]
    return ImageRecognitionRequest(
        page_context_hash=contract_hash(page),
        page=page,
        registry_version=REGISTRY.registry_version,
    )


def recognition_envelope():
    return {
        "equipment": [
            dict(type="TWO_WINDING_TRANSFORMER", tag="TX-1", type_locations=[], tag_locations=[])
        ]
    }


def committed_prerequisite(request, payload):
    from powerforge_extraction.recognition_admission import admit_recognition

    result = admit_recognition(request, json.dumps(payload).encode())
    assert result.result is not None and not result.fatal
    return result.result


@pytest.fixture
def attribute_request(recognition_request):
    request = recognition_request
    upstream = committed_prerequisite(request, recognition_envelope())
    return PageAttributeRequest(
        stage="ATTRIBUTE_EXTRACTION",
        page_context_hash=request.page_context_hash,
        page=request.page,
        registry_version=request.registry_version,
        upstream_hash=contract_hash(upstream),
        upstream=upstream,
        attribute_catalog=attribute_catalog(upstream),
    )


def test_empty_recognition_leaves_no_eligible_catalog(recognition_request):
    assert attribute_catalog(committed_prerequisite(recognition_request, {"equipment": []})) == ()


@pytest.mark.parametrize("stage_fixture", ["recognition_request", "attribute_request"])
@pytest.mark.parametrize(
    "field", ["document_id", "document_page_id", "processing_run_id", "page_number"]
)
def test_request_rejects_foreign_owner_even_with_recomputed_hash(request, stage_fixture, field):
    stage_request = request.getfixturevalue(stage_fixture)
    expected_owner = stage_request.page.layout.owner
    foreign_owner = expected_owner.model_copy(
        update={field: 2 if field == "page_number" else uuid4()}
    )
    foreign_page = stage_request.page.model_copy(update={"owner": foreign_owner})
    tampered = stage_request.model_copy(
        update={"page": foreign_page, "page_context_hash": contract_hash(foreign_page)}
    )
    with pytest.raises(ValueError, match="ownership"):
        validate_request(tampered, expected_owner=expected_owner)


def test_layout_owner_must_match_the_authorized_page(recognition_request):
    owner = recognition_request.page.owner
    layout = recognition_request.page.layout.model_copy(
        update={
            "owner": owner.model_copy(update={"document_page_id": uuid4()}),
        }
    )
    page = recognition_request.page.model_copy(
        update={"layout": layout, "layout_sha256": layout.identity_hash}
    )
    tampered = recognition_request.model_copy(
        update={"page": page, "page_context_hash": contract_hash(page)}
    )
    with pytest.raises(ValueError, match="ownership"):
        validate_request(tampered, expected_owner=owner)


def test_attribute_request_rejects_recognition_from_another_page(attribute_request):
    upstream = attribute_request.upstream.model_copy(update={"page_context_hash": "9" * 64})
    tampered = attribute_request.model_copy(
        update={
            "upstream": upstream,
            "upstream_hash": contract_hash(upstream),
        }
    )
    with pytest.raises(ValueError, match="prerequisite"):
        validate_request(tampered, expected_owner=attribute_request.page.owner)


def test_image_recognition_request_retains_prepared_readings_without_transmitting_them():
    from types import SimpleNamespace

    import httpx
    import openai

    from extraction_worker.openai_extraction import OpenAIExtractionProvider
    from powerforge_document_processing.layout_readings import selected_readings
    from powerforge_extraction.extraction_profile import STAGES, extraction_profile
    from powerforge_extraction.pinned_sources import PinnedSources
    from powerforge_extraction.provider_body import dispatch_hash, encoded_body, responses_body
    from powerforge_extraction.recognition import INPUT_VERSION, recognition_catalog_text
    from powerforge_extraction.stage_execution import _build_request, publication_request_hash
    from powerforge_shared.config import Settings

    pdf = drawn_table()
    prepared = prepare_pdf(pdf)
    layout, _ = derive(prepared)
    geometry, text = sources(prepared)
    readings, bodies = selected_readings(prepared.manifest, geometry, text)
    image = next(ref for ref in prepared.manifest.base_artifacts if ref.role == "ANALYSIS_IMAGE")
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        image_bytes = doc[0].get_pixmap().tobytes("png")
    unit = SimpleNamespace(
        run_id=uuid4(),
        id=uuid4(),
        unit_key=f"{STAGES[0]}:1",
        stage=STAGES[0],
        attempt_number=1,
    )
    source = PinnedSources(
        SimpleNamespace(prepared=prepared, layout=layout, image=image),
        geometry,
        text,
        bodies,
        tuple(readings),
        image_bytes,
        unit.run_id,
        unit.id,
        unit.unit_key,
        unit.stage,
    )
    settings = Settings(_env_file=None, extraction_external_enabled=True)
    profile = extraction_profile(settings)
    claim = SimpleNamespace(
        profile=profile, unit_id=unit.id, unit_key=unit.unit_key, attempt_number=unit.attempt_number
    )
    wire, request, _ = _build_request(unit, None, layout.owner, source, claim)
    assert request.input_version == INPUT_VERSION and request.text is None
    assert wire.page.owner == layout.owner and wire.page.readings
    assert "TX-1" in {reading.text for reading in wire.page.readings}
    content = responses_body(request, request.response_model)["input"][0]["content"]
    assert [item["type"] for item in content] == ["input_image"]
    assert publication_request_hash(unit, wire, request) == dispatch_hash(request)
    captured = []

    def respond(http_request):
        captured.append(http_request.content)
        return httpx.Response(
            200,
            json={
                "id": "offline",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": '{"equipment":[]}'}],
                    }
                ],
                "usage": {"input_tokens": 50, "output_tokens": 10},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        sdk = openai.OpenAI(api_key="offline", max_retries=0, http_client=http)
        OpenAIExtractionProvider(settings, profile, sdk).execute(request)

    (encoded,) = captured
    assert encoded == encoded_body(responses_body(request, request.response_model))
    instructions = json.loads(encoded)["instructions"]
    assert instructions == profile.instructions_for(unit.stage)
    assert instructions.endswith(recognition_catalog_text())
    assert "Recognize equipment exclusively from independently presented textual" in instructions
    assert "Use null if no eligible tag is shown." in instructions
    assert "Read schedule rows, accessory entries" not in instructions

    for update in (
        {"work_unit_id": uuid4()},
        {"unit_key": "foreign"},
        {"attempt_number": 2},
        {"image": None},
        {"image": image_bytes[:-1] + bytes([image_bytes[-1] ^ 1])},
        {"text": ""},
        {"text": "null"},
        {"request_digest_version": None},
    ):
        with pytest.raises(ValueError):
            publication_request_hash(unit, wire, request.model_copy(update=update))

    with pytest.raises(ValueError, match="authorized binding"):
        _build_request(
            unit, None, layout.owner.model_copy(update={"document_page_id": uuid4()}), source, claim
        )
    exact_size = len(encoded_body(responses_body(request, request.response_model)))
    claim.profile = profile.model_copy(update={"max_transport_bytes": exact_size})
    _build_request(unit, None, layout.owner, source, claim)
    claim.profile = profile.model_copy(update={"max_transport_bytes": exact_size - 1})
    with pytest.raises(ValueError, match=f"exceeds the {exact_size - 1:,}-byte limit"):
        _build_request(unit, None, layout.owner, source, claim)


def test_lossless_rendition_keeps_transparency_and_accounts_for_json_overhead(canonical_dispatch):
    from io import BytesIO
    from random import Random

    from PIL import Image

    from powerforge_extraction.extraction_profile import extraction_profile
    from powerforge_extraction.pinned_sources import rendition_bytes
    from powerforge_extraction.provider_body import encode_request
    from powerforge_shared.config import Settings

    rgb = BytesIO()
    transparent = BytesIO()
    colors = [(i, i * 101 % 256, i * 71 % 256) for i in range(128)]
    palette = bytes(channel for color in colors for channel in color)
    with Image.frombytes(
        "P", (384, 384), Random(7).randbytes(384**2).translate(bytes(i % 128 for i in range(256)))
    ) as indexed:
        indexed.putpalette(palette)
        with indexed.convert("RGB") as image:
            image.save(rgb, "PNG")
            image.save(transparent, "PNG", transparency=colors[9])
    original, color_key = rgb.getvalue(), transparent.getvalue()
    profile = extraction_profile(Settings(_env_file=None))
    # Raw Base64 fits by itself. Including the JSON envelope requires compression.
    raw_base64_bytes = 4 * ((len(original) + 2) // 3)
    profile = profile.model_copy(update={"max_transport_bytes": raw_base64_bytes})
    assert len(original) < 2_000_000
    compressed = rendition_bytes(original, profile)
    assert len(compressed) < len(original)
    assert rendition_bytes(color_key, profile) == color_key
    *_, request = canonical_dispatch
    direct = len(encode_request(request.model_copy(update={"image": original})).content)
    lossless = len(encode_request(request.model_copy(update={"image": compressed})).content)
    assert lossless <= raw_base64_bytes < direct


def test_lossless_rendition_keeps_true_color_and_enforces_exact_byte_limit():
    from io import BytesIO
    from random import Random

    from PIL import Image

    from powerforge_extraction.extraction_profile import extraction_profile
    from powerforge_extraction.pinned_sources import rendition_bytes
    from powerforge_shared.config import Settings

    buffer = BytesIO()
    with Image.frombytes("RGB", (64, 64), Random(11).randbytes(64 * 64 * 3)) as raster:
        assert raster.getcolors(maxcolors=256) is None
        raster.save(buffer, "PNG")
    original = buffer.getvalue()
    profile = extraction_profile(Settings(_env_file=None, extraction_lossless_image_rendition=True))
    profile = profile.model_copy(update={"max_input_bytes": len(original)})
    assert rendition_bytes(original, profile) == original
    profile = profile.model_copy(update={"max_input_bytes": len(original) - 1})
    with pytest.raises(ValueError, match=f"exceeds the {len(original) - 1:,}-byte limit"):
        rendition_bytes(original, profile)


def test_worker_request_caches_body_but_copied_requests_rebind(canonical_dispatch, monkeypatch):
    from powerforge_extraction import provider_body

    *_, request = canonical_dispatch
    expected = provider_body.encode_request(request)
    original = provider_body.responses_body
    builds = []

    def observed(candidate, model):
        builds.append(candidate)
        return original(candidate, model)

    monkeypatch.setattr(provider_body, "responses_body", observed)
    assert provider_body.encode_request(request) is expected
    assert provider_body.dispatch_hash(request) == expected.sha256
    assert not builds
    altered = request.model_copy(update={"image": request.image + b"changed"})
    actual = provider_body.encode_request(altered)
    assert actual.sha256 != expected.sha256 and actual.content != expected.content
    assert provider_body.encode_request(altered) is actual
    assert len(builds) == 1 and builds[0] is altered


@pytest.fixture
def canonical_dispatch(request):
    """Use the real native producer and the same committed prerequisite as the worker."""
    from types import SimpleNamespace

    from powerforge_extraction.extraction_profile import STAGES, extraction_profile
    from powerforge_extraction.pinned_sources import PinnedSources
    from powerforge_extraction.stage_execution import _build_request
    from powerforge_shared.config import Settings

    with pymupdf.open() as doc:
        pdf_page = doc.new_page(width=600, height=400)
        pdf_page.insert_text((60, 100), "Rated Apparent Power: 1.5 MVA", fontsize=12)
        pdf_page.insert_text((60, 120), "TX-1", fontsize=12)
        pdf_page.insert_text((320, 100), "Rated Apparent Power: 9.0 MVA", fontsize=12)
        pdf = doc.tobytes()
        png = pdf_page.get_pixmap().tobytes("png")
    prepared = prepare_pdf(pdf)
    layout, _ = derive(prepared)
    geometry, text = sources(prepared)
    readings, bodies = selected_readings(prepared.manifest, geometry, text)
    image = next(item for item in prepared.manifest.base_artifacts if item.role == "ANALYSIS_IMAGE")
    unit = SimpleNamespace(
        run_id=uuid4(),
        id=uuid4(),
        unit_key=f"{STAGES[1]}:1",
        stage=STAGES[1],
        attempt_number=1,
        execution_metadata={
            "attribute_reasoning_effort": "medium",
            "attribute_output_version": "attribute-assertions-v1",
        },
    )
    source = PinnedSources(
        SimpleNamespace(prepared=prepared, layout=layout, image=image),
        geometry,
        text,
        bodies,
        tuple(readings),
        png,
        unit.run_id,
        unit.id,
        unit.unit_key,
        unit.stage,
    )
    settings = Settings(_env_file=None, extraction_external_enabled=True)
    profile = extraction_profile(settings)
    claim = SimpleNamespace(
        profile=profile,
        unit_id=unit.id,
        unit_key=unit.unit_key,
        attempt_number=unit.attempt_number,
    )
    from powerforge_extraction.stage_execution import project_page

    page = project_page(source)
    recognition_request = ImageRecognitionRequest(
        page_context_hash=contract_hash(page),
        page=page,
        registry_version=REGISTRY.registry_version,
    )
    equipment = [
        {
            "type": "TWO_WINDING_TRANSFORMER",
            "tag": "TX-1",
            "type_locations": [
                {
                    "kind": "REGION",
                    "region": {"x": "0.05", "y": "0.18", "width": "0.39", "height": "0.2"},
                }
            ],
            "tag_locations": [],
        }
    ]
    if getattr(request, "param", False):
        equipment.extend(
            {"type": kind, "tag": None, "type_locations": [], "tag_locations": []}
            for kind in ("HV_BREAKER", "LV_BREAKER", "SYNCHRONOUS_GENERATOR", "INDUCTION_MOTOR")
        )
    upstream = committed_prerequisite(recognition_request, {"equipment": equipment})
    parent = SimpleNamespace(
        stage=upstream.stage,
        outcome="RESULT",
        page_context_hash=upstream.page_context_hash,
        result_hash=contract_hash(upstream),
        payload=upstream.model_dump(mode="json"),
    )
    wire, dispatch, _ = _build_request(unit, parent, layout.owner, source, claim)
    return unit, source, claim, parent, wire, dispatch


@pytest.mark.parametrize("canonical_dispatch", [True], indirect=True)
def test_canonical_attribute_request_body_and_exact_binding(canonical_dispatch):
    from hashlib import sha256

    import httpx
    import openai

    from extraction_worker.openai_extraction import OpenAIExtractionProvider
    from powerforge_engineering_model.registry import get_attribute_definition
    from powerforge_extraction.performance import AttemptPerformance, active_performance
    from powerforge_extraction.provider_body import dispatch_hash
    from powerforge_extraction.stage_execution import publication_request_hash
    from powerforge_shared.config import Settings

    unit, source, claim, parent, wire, request = canonical_dispatch
    capture = []

    def respond(http_request):
        capture.append(http_request.content)
        return httpx.Response(
            200,
            json={
                "id": "offline",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": '{"assertions":[]}'}],
                    }
                ],
                "usage": {"input_tokens": 50, "output_tokens": 10},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        sdk = openai.OpenAI(api_key="offline", max_retries=0, http_client=http)
        settings = Settings(_env_file=None, extraction_external_enabled=True)
        perf = AttemptPerformance()
        token = active_performance.set(perf)
        try:
            output = OpenAIExtractionProvider(settings, claim.profile, sdk).execute(request)
        finally:
            active_performance.reset(token)

    assert perf.request.body_bytes == len(capture[0])
    assert not perf.request.native_sent and not perf.request.ocr_sent
    assert perf.request.registry_definition_count == len(wire.attribute_catalog)
    assert perf.request.recognition_bytes > 0 and perf.request.page_bytes == 0
    assert output.request is request
    assert output.usage.input_tokens == 50 and output.usage.output_tokens == 10
    (encoded,) = capture
    assert sha256(encoded).hexdigest() == dispatch_hash(request)
    assert publication_request_hash(unit, wire, request) == dispatch_hash(request)
    body = json.loads(encoded)
    assert body["instructions"] == claim.profile.instructions_for(unit.stage)
    instruction_text = " ".join(body["instructions"].split())
    assert "use only independently presented textual engineering information" in instruction_text
    assert (
        "Do not derive phase relationships from winding connection types alone." in instruction_text
    )
    assert (
        "Disregard excluded information, even when it conflicts with eligible information."
        in instruction_text
    )
    assert "permitted by the graphical exception as DEPICTED." in instruction_text
    assert (
        "Locate support independently within eligible information on the image." in instruction_text
    )
    assert "when the reported or proposed value applies" in instruction_text
    assert "Otherwise return null." in instruction_text
    assert "table references, diagram callouts, evidence descriptions" in instruction_text
    assert "Leave condition equivalence to downstream reconciliation." in instruction_text
    assert "frame, accessory and equipment tag roles" in body["instructions"]
    context, image = body["input"][0]["content"]
    assert context["type"] == "input_text" and image["type"] == "input_image"
    assert image["detail"] == "high"
    assert body["store"] is False and "tools" not in body
    model_input = json.loads(context["text"])
    assert "readings" not in model_input and "page" not in model_input
    assert "page_context_hash" not in model_input and "upstream_hash" not in model_input
    assert "Rated Apparent Power: 9.0 MVA" not in context["text"]
    assert model_input["upstream"]["equipment"][0]["tag"] == "TX-1"
    assert model_input["attribute_catalog"] and model_input["equipment_extraction_guidance"]
    notes = {
        (item["equipment_type"], item["key"]): item["notes"]
        for item in model_input["attribute_catalog"]
    }
    assert {kind for kind, _ in notes} == {
        "TWO_WINDING_TRANSFORMER",
        "HV_BREAKER",
        "LV_BREAKER",
        "SYNCHRONOUS_GENERATOR",
        "INDUCTION_MOTOR",
    }
    assert all(note == get_attribute_definition(*key).notes for key, note in notes.items())
    assert "line-to-line" in notes["TWO_WINDING_TRANSFORMER", "secondary_voltage"]
    assert "IEC short-time withstand" in notes["HV_BREAKER", "short_time_withstand_current"]
    breaker_note = notes["LV_BREAKER", "interrupting_rating"]
    assert "UL interrupting rating" in breaker_note and "(Icu)" in breaker_note
    assert "Exclude IEC service breaking capacity (Ics)" in breaker_note
    assert ("LV_BREAKER", "service_breaking_capacity") not in notes
    transformer = "TWO_WINDING_TRANSFORMER"
    for key in ("positive_sequence_impedance", "positive_sequence_x_r"):
        assert (
            "Use EXTRACTED for the reported value even if sequence is implicit"
            in notes[transformer, key]
        )
    assert "source statement" in notes[transformer, "zero_sequence_impedance"]
    assert "source establishes" in notes[transformer, "zero_sequence_x_r"]
    assert (
        "distinct from rated apparent power"
        in notes["SYNCHRONOUS_GENERATOR", "reactance_base_power"]
    )
    assert (
        "distinct from rated terminal voltage"
        in notes["SYNCHRONOUS_GENERATOR", "reactance_base_voltage"]
    )
    assert "does not by itself establish" in notes["INDUCTION_MOTOR", "rated_speed"]
    for changes in (
        {"image": b"wrong"},
        {"attempt_number": 2},
        {"work_unit_id": uuid4()},
        {"text": "{}"},
        {"input_version": "image-only-v1"},
    ):
        with pytest.raises(ValueError):
            publication_request_hash(unit, wire, request.model_copy(update=changes))


def test_stage_two_wrong_prerequisite_and_zero_call_empty_path(canonical_dispatch):
    from powerforge_extraction.stage_contracts import NoEligibleAttributes
    from powerforge_extraction.stage_execution import _build_request

    unit, source, claim, parent, wire, _ = canonical_dispatch
    for change in ({"result_hash": "f" * 64}, {"page_context_hash": "f" * 64}):
        from types import SimpleNamespace

        with pytest.raises(ValueError):
            _build_request(
                unit, SimpleNamespace(**(vars(parent) | change)), wire.page.owner, source, claim
            )
    upstream = wire.upstream.model_copy(update={"equipment": ()})
    parent.payload = upstream.model_dump(mode="json")
    parent.result_hash = contract_hash(upstream)
    skip, request, _ = _build_request(unit, parent, wire.page.owner, source, claim)
    assert isinstance(skip, NoEligibleAttributes)
    assert skip.provider_calls == 0 and request is None


def _source_claim(*, value="1.5", unit="MVA", owner="equipment-1", evidence=None, **change):
    if evidence is None:
        evidence = [
            {
                "region": {"x": "0.09", "y": "0.18", "width": "0.31", "height": "0.1"},
                "whole_page_basis": None,
            }
        ]
    return {
        "origin": "EXTRACTED",
        "attribute_key": "rated_apparent_power",
        "owner_mode": "INDIVIDUAL",
        "owner_refs": [owner],
        "proposal": {"value": value, "unit": unit},
        "source": {"kind": "DEPICTED", "expression": "Rating shown by the transformer symbol"},
        "rationale": None,
        "disposition": "SPECIFIED",
        "condition": None,
        "inputs": [],
        "evidence": evidence,
    } | change


def _assess(wire, source, *claims):
    from powerforge_extraction.attribute_admission import admit_page_attributes
    from powerforge_extraction.evidence_localization import assess_page_attribute_evidence

    admission = admit_page_attributes(
        json.dumps({"assertions": claims}).encode(),
        upstream=wire.upstream,
        page_context_hash=wire.page_context_hash,
        upstream_hash=wire.upstream_hash,
    )
    assert admission.result and not admission.rejected
    return assess_page_attribute_evidence(wire, admission.result, source)


def test_eligible_winding_symbol_keeps_depicted_extracted_provenance(canonical_dispatch):
    _, source, *_, wire, _ = canonical_dispatch
    result = _assess(
        wire,
        source,
        _source_claim(
            value="DELTA",
            unit=None,
            attribute_key="primary_connection",
            source={"kind": "DEPICTED", "expression": "Primary winding shows a delta connection"},
        ),
    )
    (assertion,) = result.assertions
    assert assertion.origin == "EXTRACTED"
    assert assertion.source.kind == "DEPICTED"
    assert assertion.canonical_value.value == "DELTA"
    assert assertion.evidence[0].locator.region is not None


def test_autonomous_visual_support_and_exact_unit_conversion(canonical_dispatch):
    _, source, *_, wire, request = canonical_dispatch
    result = _assess(wire, source, _source_claim())
    (assertion,) = result.assertions
    assert assertion.evidence[0].locator.region is not None
    assert assertion.canonical_value.value == "1500.0" and assertion.canonical_value.unit == "kVA"
    assert assertion.source_support == "UNVERIFIED"
    assert assertion.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"
    assert "UNRESOLVED_OWNER" in assertion.review_reasons
    trace = assertion.support_trace
    assert set(trace.witnesses[0].reading_refs) <= {item.reading_ref for item in wire.page.readings}
    assert trace.witnesses[0].locator_ordinal == 1


def test_competing_claims_require_same_source_field_and_claimed_owner(canonical_dispatch):
    _, source, *_, wire, request = canonical_dispatch
    remote = [
        {
            "region": {"x": "0.5", "y": "0.18", "width": "0.4", "height": "0.1"},
            "whole_page_basis": None,
        }
    ]
    result = _assess(
        wire,
        source,
        _source_claim(),
        _source_claim(value="5"),
        _source_claim(value="9", evidence=remote),
    )
    first, wrong, different = result.assertions
    assert first.support_trace.competing_refs == (wrong.local_ref,)
    assert wrong.support_trace.competing_refs == (first.local_ref,)
    assert different.support_trace.competing_refs == ()
    assert wrong.source_support == "TEXT_MISMATCH"
    assert "UNRESOLVED_OWNER" in different.review_reasons
    assert all(
        row.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE" for row in result.assertions
    )


def test_unavailable_source_and_ineligible_regions_retain_review_claims(canonical_dispatch):
    _, source, *_, wire, request = canonical_dispatch
    result = _assess(
        wire,
        source,
        _source_claim(evidence=[None]),
        _source_claim(evidence=[{"region": None, "whole_page_basis": "Sheet note"}]),
    )
    invalid, page = result.assertions
    assert invalid.evidence[0].issue is not None
    assert page.evidence[0].locator.whole_page_basis == "Sheet note"
    assert all(
        row.support_trace is None and row.canonical_value.value == "1500.0"
        for row in result.assertions
    )
    assert all(row.proposal.value == "1.5" for row in result.assertions)


@pytest.fixture
def dispatch_boundary(canonical_dispatch, monkeypatch):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import Mock

    from powerforge_extraction import operations, stage_execution
    from powerforge_extraction.controls import UnitExecution
    from powerforge_extraction.models import ExtractionWorkUnit
    from powerforge_extraction.orchestration import ExtractionCoordinator
    from powerforge_shared.config import Settings

    unit, source, claim, parent, wire, request = canonical_dispatch
    now = datetime.now(UTC)
    token = uuid4()
    unit.status = "RUNNING"
    unit.lease_expires_at = now + timedelta(seconds=20)
    unit.heartbeat_at = now
    run = SimpleNamespace(id=unit.run_id, status="RUNNING")
    delivery = SimpleNamespace(
        token=token,
        provider_started_at=None,
        provider_request_hash=None,
        hard_deadline_at=now + timedelta(seconds=30),
    )
    control = SimpleNamespace(cancel_requested_at=None, configuration=claim.profile.model_dump())
    session = Mock()
    session.get.side_effect = lambda model, *_args, **_kw: {
        ExtractionWorkUnit: unit,
        UnitExecution: delivery,
    }[model]
    # This is the only head where the successor may spend a provider call.
    session.scalars.return_value.all.return_value = ["6r_0014r_document_cancel"]
    coordinator = ExtractionCoordinator(
        session, Settings(_env_file=None, extraction_external_enabled=True)
    )
    monkeypatch.setattr(coordinator, "now", lambda: now)
    monkeypatch.setattr(coordinator, "_run", lambda _: run)
    monkeypatch.setattr(coordinator, "_execution", lambda _: control)
    monkeypatch.setattr(operations, "live_admission_authorized", lambda *_: True)
    snapshot = source.snapshot
    # Pinned loading and planning are exercised by request tests and existing
    # source tests. Substitute the owned rows for this in-memory transaction.
    monkeypatch.setattr(stage_execution, "validate_plan", lambda *_: snapshot)
    monkeypatch.setattr(stage_execution, "prerequisite_result", lambda *_: parent)
    return coordinator, session, unit, delivery, control, token, wire, request, parent, now


def test_dispatch_pins_stage_two_hash_and_fences_duplicate_or_late_settlement(dispatch_boundary):
    from datetime import timedelta

    from powerforge_extraction.errors import LeaseLost
    from powerforge_extraction.provider_body import dispatch_hash

    coordinator, session, unit, delivery, control, token, wire, request, parent, now = (
        dispatch_boundary
    )
    coordinator.mark_provider_started(unit.id, token, request, wire=wire)
    assert delivery.provider_request_hash == dispatch_hash(request)
    assert delivery.provider_started_at == now
    with pytest.raises(LeaseLost, match="already crossed"):
        coordinator.mark_provider_started(unit.id, token, request, wire=wire)
    delivery.hard_deadline_at = now - timedelta(milliseconds=1)
    with pytest.raises(LeaseLost):
        coordinator.complete_stage(unit.id, token, wire, object(), None, publication=())
    session.add.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        "previous_head",
        "expired_lease",
        "canceled",
        "missing_consent",
        "wrong_page",
        "replaced_prerequisite",
        "corrupt_image",
        "wrong_text",
    ],
)
def test_dispatch_fails_before_call_on_stale_or_unauthorized_inputs(
    dispatch_boundary, failure, monkeypatch
):
    from datetime import timedelta

    from powerforge_ai.extraction import ProviderFailure
    from powerforge_extraction import operations
    from powerforge_extraction.errors import LeaseLost

    coordinator, session, unit, delivery, control, token, wire, request, parent, now = (
        dispatch_boundary
    )
    if failure == "previous_head":
        session.scalars.return_value.all.return_value = ["6r_0014n_recognition_persistence"]
    elif failure == "expired_lease":
        unit.lease_expires_at = now - timedelta(milliseconds=1)
    elif failure == "canceled":
        control.cancel_requested_at = now
    elif failure == "missing_consent":
        monkeypatch.setattr(operations, "live_admission_authorized", lambda *_: False)
    elif failure == "wrong_page":
        wire = wire.model_copy(update={"page_context_hash": "f" * 64})
    elif failure == "replaced_prerequisite":
        parent.result_hash = "f" * 64
    elif failure == "corrupt_image":
        request = request.model_copy(update={"image": b"corrupt"})
    elif failure == "wrong_text":
        request = request.model_copy(update={"text": "{}"})
    with pytest.raises((ValueError, LeaseLost, ProviderFailure)):
        coordinator.mark_provider_started(unit.id, token, request, wire=wire)
    assert delivery.provider_started_at is None and delivery.provider_request_hash is None


def test_stage_two_audit_binds_bytes_and_dispatch_receipt(dispatch_boundary):
    from dataclasses import replace

    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_extraction.attribute_admission import admit_page_attributes
    from powerforge_extraction.response_audit import record_audit, retain_output

    coordinator, session, unit, delivery, control, token, wire, request, parent, now = (
        dispatch_boundary
    )
    coordinator.mark_provider_started(unit.id, token, request, wire=wire)
    raw = b'{ "assertions": [null] }'
    admission = admit_page_attributes(
        raw,
        upstream=wire.upstream,
        page_context_hash=wire.page_context_hash,
        upstream_hash=wire.upstream_hash,
    )
    retained = retain_output(InMemoryObjectStorage(), unit.id, 30, raw, now)
    record_audit(session, unit, wire, retained, admission, request)
    audit = session.add.call_args.args[0]
    assert audit.request_hash == delivery.provider_request_hash
    assert audit.output_sha256 == admission.output_sha256
    assert (audit.received, audit.accepted, audit.quarantined) == (1, 0, 1)
    with pytest.raises(ValueError, match="admitted bytes"):
        record_audit(session, unit, wire, replace(retained, digest="0" * 64), admission, request)
    delivery.provider_request_hash = "f" * 64
    with pytest.raises(ValueError, match="dispatched request"):
        record_audit(session, unit, wire, retained, admission, request)
    session.add.assert_called_once()


@pytest.mark.parametrize("mode", ["complete", "unbound", "token_limit"])
def test_stage_two_runner_uses_canonical_admission_and_audit(
    canonical_dispatch, dispatch_boundary, monkeypatch, mode
):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from powerforge_ai.extraction import AttributeOutput, ErrorCode, ExecutionUsage
    from powerforge_document_processing.storage import InMemoryObjectStorage
    from powerforge_extraction import execution, stage_execution

    coordinator, session, unit, delivery, control, token, wire, request, parent, now = (
        dispatch_boundary
    )
    _, source, claim, _, _, _ = canonical_dispatch
    claim.token = token
    raw = json.dumps({"assertions": [_source_claim(), {"private": "invalid field"}]}).encode()
    usage = ExecutionUsage(
        output_tokens=request.max_output_tokens + 1 if mode == "token_limit" else 2
    )
    output = AttributeOutput(raw, usage, request if mode != "unbound" else request.model_copy())
    monkeypatch.setattr(stage_execution, "request_for", lambda *_: (wire, request, source))
    monkeypatch.setattr(execution, "heartbeats", lambda *_: nullcontext())
    monkeypatch.setattr(execution, "ExtractionCoordinator", lambda *_: coordinator)
    completed, failed = [], []
    monkeypatch.setattr(
        coordinator, "complete_stage", lambda *args, **kw: completed.append((args, kw))
    )
    monkeypatch.setattr(coordinator, "fail", lambda *args, **kw: failed.append((args, kw)))
    factory = SimpleNamespace(begin=lambda: nullcontext(session))
    assert execution._execute_claim(
        claim,
        factory,
        None,
        coordinator.settings,
        lambda _: SimpleNamespace(execute=lambda _: output),
        InMemoryObjectStorage(),
    )
    assert delivery.provider_request_hash is not None
    if mode == "complete":
        assert not failed
        (((_, _, _, result, measured, _), extras),) = completed
        assert measured.output_tokens == 2
        assert result.assertions[0].reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"
        _, retained, admission, bound = extras["audit"]
        assert retained.digest == admission.output_sha256 and admission.output_text == raw
        assert bound is request and admission.partial
    else:
        assert not completed
        (((_, _, error, measured), extras),) = failed
        assert error == ErrorCode.INVALID
        if mode == "unbound":
            assert extras["audit"] is None
            assert extras["diagnostics"][0].error_type == "request_binding_mismatch"
        else:
            assert extras["audit"][2].output_text == raw
            assert extras["diagnostics"][0].error_type == "output_token_limit"


def test_source_witness_budget_never_confirms_a_truncated_subset(canonical_dispatch, monkeypatch):
    from powerforge_extraction import evidence_localization

    _, source, *_, wire, _ = canonical_dispatch
    monkeypatch.setattr(evidence_localization, "MAX_WITNESS_COMPARISONS", 1)
    result = _assess(wire, source, _source_claim())
    (claim,) = result.assertions
    assert claim.support_trace is None and claim.canonical_value.value == "1500.0"
    assert "SUPPORT_BUDGET_EXHAUSTED" in claim.review_reasons
    assert claim.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"


def test_same_quantity_witness_blocks_contradicted_proposed_unit(canonical_dispatch):
    _, source, *_, wire, _ = canonical_dispatch
    (claim,) = _assess(wire, source, _source_claim(unit="kVA")).assertions
    assert claim.support_trace.witnesses
    assert claim.canonical_value is None
    assert claim.proposal.unit == "kVA"
    assert "UNIT_AMBIGUOUS" in claim.review_reasons
    assert claim.reconciliation_eligibility == "RECONCILIATION_ELIGIBLE"


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("clipped_label", "TEXT_MATCH"),
        ("complete_field", "TEXT_MATCH"),
        ("value_only", "UNVERIFIED"),
        ("unsupported_literal", "UNVERIFIED"),
        ("incomplete_value", "UNVERIFIED"),
        ("neighbor", "UNVERIFIED"),
        ("ambiguous_rows", "UNVERIFIED"),
        ("wrong_field", "UNVERIFIED"),
    ],
)
def test_corroboration_requires_a_unique_explicit_field_in_the_original_region(
    canonical_dispatch, monkeypatch, case, expected
):
    from fractions import Fraction

    from powerforge_extraction import evidence_localization as localization

    _, source, *_, wire, _ = canonical_dispatch

    def box(*coordinates):
        return tuple(map(Fraction, coordinates))

    label = box("0.1", "0.2", "0.2", "0.24")
    value = box("0.21", "0.2", "0.28", "0.24")
    row = localization._PositionedReading(
        ("label", "value"),
        ("Unrelated rating" if case == "wrong_field" else "Rated Apparent Power") + ": 1.5 MVA",
        box("0.1", "0.2", "0.28", "0.24"),
        1,
        (label, value),
    )
    rows = [row]
    if case == "ambiguous_rows":
        rows.append(
            localization._PositionedReading(
                ("adjacent-label", "adjacent-value"),
                "Rated Apparent Power: 1.5 MVA",
                box("0.1", "0.25", "0.28", "0.27"),
                1,
                (box("0.1", "0.25", "0.2", "0.27"), box("0.21", "0.25", "0.28", "0.27")),
            )
        )
    monkeypatch.setattr(localization, "_complete_lines", lambda *_: iter(rows))
    region = {
        "x": {"complete_field": "0.1", "value_only": "0.2"}.get(case, "0.15"),
        "y": "0.24" if case == "neighbor" else "0.19",
        "width": "0.12" if case == "incomplete_value" else "0.2",
        "height": "0.1",
    }
    literal = "Apparent load shown" if case == "unsupported_literal" else "1.5 MVA"
    (claim,) = _assess(
        wire,
        source,
        _source_claim(
            evidence=[{"region": region, "whole_page_basis": None}],
            source={"kind": "LITERAL", "expression": literal},
        ),
    ).assertions
    assert claim.source_support == expected
    assert claim.evidence[0].locator.region.model_dump(mode="json") == region
    assert "UNRESOLVED_OWNER" in claim.review_reasons
    if expected == "TEXT_MATCH":
        assert claim.support_trace.witnesses[0].reading_refs == ("value",)
    else:
        assert claim.support_trace is None


def test_clipped_field_uses_complete_positioned_values_from_the_native_producer(canonical_dispatch):
    _, source, *_, wire, _ = canonical_dispatch
    region = {"x": "0.12", "y": "0.18", "width": "0.28", "height": "0.1"}
    (claim,) = _assess(
        wire,
        source,
        _source_claim(
            evidence=[{"region": region, "whole_page_basis": None}],
            source={"kind": "LITERAL", "expression": "1.5 MVA"},
        ),
    ).assertions
    assert claim.source_support == "TEXT_MATCH"
    assert claim.evidence[0].locator.region.model_dump(mode="json") == region
    readings = {row.reading_ref: row.text for row in wire.page.readings}
    (witness,) = claim.support_trace.witnesses
    assert [readings[ref] for ref in witness.reading_refs] == ["1.5", "MVA"]
    assert "UNRESOLVED_OWNER" in claim.review_reasons
