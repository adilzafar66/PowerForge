import json
import tomllib
from dataclasses import replace
from importlib.resources import files
from io import BytesIO

import pymupdf
import pytest
from PIL import Image

from powerforge_extraction.identities import canonical_json, content_hash, identity_hash
from powerforge_extraction.unified.admission import (
    SourceDescription,
    admit_attributes,
    admit_recognition,
)
from powerforge_extraction.unified.profile import (
    ATTRIBUTE_PROMPT,
    CONTEXT_HEADER,
    PROFILE,
    RECOGNITION_PROMPT,
    RECOGNITION_USER,
    REGISTRY_HEADER,
    SHARED_SENTENCE,
    attribute_instructions,
    response_format,
)
from powerforge_extraction.unified.requests import (
    TransportLimits,
    build_attribute_request,
    build_recognition_request,
)
from powerforge_extraction.unified.routing import VerifiedConfiguration, plan_extraction
from powerforge_extraction.unified.source import SourceBinding, digest, prepare_source


def _binding(wire, count):
    return SourceBinding(
        project_id="project",
        revision_id="rev",
        revision_document_id="doc",
        processing_run_id="processing",
        source_sha256=digest(wire),
        page_ids=tuple(f"page-id-{i}" for i in range(1, count + 1)),
    )


def _pdf(count):
    with pymupdf.open() as doc:
        for i in range(1, count + 1):
            page = doc.new_page(width=200, height=300)
            if i != 2:
                page.insert_text((20, 30), f"Original page {i}")
            if i == 2:
                page.draw_rect(pymupdf.Rect(10, 20, 40, 60), fill=(0, 0, 0))
            if i == 3:
                page.set_rotation(90)
        return doc.tobytes()


@pytest.fixture(scope="module")
def source():
    wire = _pdf(3)
    return prepare_source(wire, _binding(wire, 3))


def _provider(payload, *, model=PROFILE.model, status="completed", message_status="completed"):
    return canonical_json(
        {
            "model": model,
            "status": status,
            "output": [
                {"type": "reasoning"},
                {
                    "type": "message",
                    "role": "assistant",
                    "status": message_status,
                    "content": [{"type": "output_text", "text": canonical_json(payload)}],
                },
            ],
        }
    ).encode()


def _row(*, equipment_type="BUS", kind="individual", quantity=1, pages=(1, 3), **changes):
    return {
        "equipment_type": equipment_type,
        "kind": kind,
        "scope": "supplied",
        "tag": None,
        "position": None,
        "parent_assembly": None,
        "quantity": quantity,
        "uncertainties": [],
        "sources": [
            {"page": p, "description": "Named project equipment in schedule"} for p in pages
        ],
    } | changes


def _inventory(source, rows, *, selection=None):
    request = build_recognition_request(source, selection=selection)
    return admit_recognition(
        request,
        _provider({"equipment": rows, "unresolved": []}),
        result_id="attempt-1",
    )


def _attribute_request(source, row):
    recognized = _inventory(source, [row])
    return build_attribute_request(
        source,
        recognized,
        occurrence_ids=(recognized.occurrences[0].occurrence_id,),
    )


def _content(request):
    return json.loads(request.wire)["input"][0]["content"]


def test_normative_resources_and_catalogue_note():
    assert content_hash(RECOGNITION_PROMPT) == (
        "f9967aef396a9fb57eacd9bac01fbdcd54862112c8841e5a82330440ce639b9b"
    )
    assert content_hash(RECOGNITION_USER) == (
        "621757347f3e1eca75905dc87f69120af6383705974f7bbe5011ee31863653dc"
    )
    assert content_hash(ATTRIBUTE_PROMPT) == (
        "a98add47b809adddaecc0f2b10a5c0d450d8ee7b36b62c3686afb2dd28da7c0e"
    )
    assert identity_hash(response_format("recognition")) == (
        "92e609bd1de4de97021743e1abb8a0f9afdd3b15600b12ea6054ae84124ef342"
    )
    assert identity_hash(response_format("attributes")) == (
        "37640806c9389e1deb4a819ae92a39a068cc8d968982ad3b999272c80b3c1de5"
    )
    overrides = files("powerforge_extraction.unified").joinpath("resources/overrides.toml")
    assert identity_hash(tomllib.loads(overrides.read_text(encoding="utf-8"))) == (
        "30c7bc22971100f38fc3b253b99fd0c8bf3fbdba9cc92ffe5e7a9c5d0e76e028"
    )
    body = attribute_instructions("LV_BREAKER")
    prefix, _, fields = body.partition(REGISTRY_HEADER)
    assert prefix.startswith(ATTRIBUTE_PROMPT) and "Interpret AMP/P, AF, AT and AS" in prefix
    catalog = next(f for f in json.loads(fields) if f["key"] == "catalog_number")
    assert catalog["notes"].startswith(
        "Extract the catalogue number or product identifier exactly as printed for the "
        "selected device, even if it is incomplete relative to the manufacturer's full "
        "ordering format. Do not invent missing suffixes or options. Preserve any "
        "uncertainty about completeness in the accompanying explanation."
    )


def test_document_request_and_original_selected_pages(source):
    full = build_recognition_request(source)
    assert full == build_recognition_request(source)
    body = json.loads(full.wire)
    assert body["model"] == "gpt-6.1-terra"
    assert body["reasoning"] == {"effort": "low"}
    assert body["max_output_tokens"] == 32768
    assert body["truncation"] == "disabled" and not body["store"]
    assert body["service_tier"] == "default" and body["prompt_cache_options"] == {
        "mode": "explicit"
    }
    assert json.loads(full.count_wire) == {
        key: body[key]
        for key in ("model", "input", "instructions", "reasoning", "text", "truncation")
    }
    blank_header = "Original PDF page 2 of 3.\nNative PDF text follows:\n"
    assert _content(full)[3]["text"] == blank_header
    assert _content(full)[4]["image_url"].startswith("data:image/webp;base64,")
    assert source.pages[2].rotation == 90 and source.pages[2].width == 1152
    subset = build_recognition_request(source, selection=(1, 3))
    assert subset.partial_coverage and not full.partial_coverage
    assert subset.scope_digest != full.scope_digest and subset.identity != full.identity
    assert "Omitted pages are unavailable." in json.loads(subset.wire)["instructions"]
    assert _content(subset)[0]["text"].startswith("Review only the supplied original pages")
    assert _content(subset)[1:] == _content(full)[1:3] + _content(full)[5:7]
    for bad in ((3, 1), (1, 1), (True,), (4,), ()):
        with pytest.raises(ValueError, match="distinct valid original"):
            build_recognition_request(source, selection=bad)


def test_actual_limits_and_long_document():
    wire = _pdf(65)
    material = prepare_source(wire, _binding(wire, 65))
    full = build_recognition_request(material)
    assert full.pages == tuple(range(1, 66))
    full.check_exact_input(200_000)
    with pytest.raises(ValueError, match="stage token"):
        full.check_exact_input(200_001)
    with pytest.raises(ValueError, match="context limit"):
        full.check_exact_input(200_000, TransportLimits(max_context_tokens=232_767))
    with pytest.raises(ValueError, match="image-count"):
        build_recognition_request(material, limits=TransportLimits(max_images=64))
    with pytest.raises(ValueError, match="encoded body"):
        build_recognition_request(
            material, limits=TransportLimits(max_body_bytes=len(full.wire) - 1)
        )
    with pytest.raises(ValueError, match="pixel"):
        build_recognition_request(material, limits=TransportLimits(max_image_pixels=100))


def test_standalone_image_and_selected_only_preparation():
    image = Image.new("RGBA", (2, 3), (1, 2, 3, 0))
    with BytesIO() as buf:
        image.save(buf, "PNG")
        wire = buf.getvalue()
    prepared = prepare_source(wire, _binding(wire, 1), extension=".png")
    assert prepared.pages[0].native_text == ""
    assert (prepared.pages[0].width, prepared.pages[0].height) == (768, 1152)
    pdf = _pdf(3)
    selected = prepare_source(pdf, _binding(pdf, 3), selection=(3,))
    assert build_recognition_request(selected, selection=(3,)).pages == (3,)
    with pytest.raises(ValueError, match="not prepared"):
        build_recognition_request(selected)
    with pytest.raises(ValueError, match="Original source bytes differ"):
        prepare_source(wire, _binding(pdf, 3))


def test_admission_keeps_ordinals_and_explicit_invalid_sources(source):
    recognized = _inventory(
        source,
        [
            _row(quantity=2),
            _row(
                kind="group",
                quantity=8,
                pages=(),
                sources=[
                    {"page": 1, "description": "See p. 1"},
                    {"page": 2, "description": "Original branch schedule"},
                    {"page": 3, "description": "Selected line item and count"},
                ],
                uncertainties=["Supplier scope is not verified"],
            ),
            _row(equipment_type="OTHER", kind="context", quantity=None, pages=()),
        ],
        selection=(1, 3),
    )
    assert recognized.status == "partial"
    group, context = recognized.occurrences
    assert (group.ordinal, group.quantity, group.sources[0].page) == (2, 8, 3)
    assert (context.ordinal, context.equipment_type, context.sources) == (3, "OTHER", ())
    assert [d.code for d in recognized.diagnostics] == [
        "invalid_individual_quantity",
        "invalid_source",
        "source_outside_request",
        "no_usable_sources",
    ]
    assert recognized == _inventory(
        source,
        json.loads(json.loads(recognized.raw_response)["output"][1]["content"][0]["text"])[
            "equipment"
        ],
        selection=(1, 3),
    )


@pytest.mark.parametrize(
    "payload,options",
    [
        ({"equipment": [], "unresolved": []}, {"message_status": "in_progress"}),
        ({"equipment": []}, {}),
        ({"equipment": [], "unresolved": []}, {"model": "wrong"}),
        ({"equipment": [None], "unresolved": []}, {}),
    ],
)
def test_invalid_recognition_never_becomes_successful_empty(source, payload, options):
    req = build_recognition_request(source)
    result = admit_recognition(req, _provider(payload, **options), result_id="1")
    assert result.status == "invalid" and result.diagnostics


def test_panel_subject_isolated_and_blocks_retained(source):
    stage1 = build_recognition_request(source)
    request = _attribute_request(
        source,
        _row(
            tag="2A",
            parent_assembly="Code Electric panel 2A mounting enclosure",
            uncertainties=["The nameplate is blank; 2A is the drawing designation."],
        ),
    )
    first, context = _content(request)[0]["text"].split(CONTEXT_HEADER)
    assert json.loads(first.split("\n", 1)[1]) == {
        "equipment_type": "BUS",
        "tag": "2A",
        "model": None,
        "subject_id": request.unit.unit_id,
    }
    observations = json.loads(context)
    assert observations["reported_parent_assembly"] == {
        "description": "Code Electric panel 2A mounting enclosure",
        "status": "unverified",
    }
    assert observations["reported_position"] is None and observations["reported_uncertainties"]
    assert [c["page"] for c in observations["proposed_source_descriptions"]] == [1, 3]
    assert _content(request)[1:] == _content(stage1)[1:3] + _content(stage1)[5:]
    request.check_exact_input(60_000)
    with pytest.raises(ValueError, match="stage token"):
        request.check_exact_input(60_001)
    altered = replace(
        source.pages[0], native_text="replacement", text_sha256=digest(b"replacement")
    )
    changed = replace(source, pages=(altered, *source.pages[1:]))
    recognition = _inventory(source, [_row()])
    with pytest.raises(ValueError, match="differ from the pages supplied"):
        build_attribute_request(
            changed,
            recognition,
            occurrence_ids=(recognition.occurrences[0].occurrence_id,),
        )


def test_group_and_explicit_shared_configuration_keep_distinct_owners(source):
    proof = (SourceDescription(3, "Schedule assigns the same selection to the named members"),)
    a = _row(position="Circuit 1")
    b = _row(position="Circuit 2")
    recognition = _inventory(source, [a, b, _row(kind="group", quantity=5)])
    first, second, group = (row.occurrence_id for row in recognition.occurrences)
    one = build_attribute_request(source, recognition, occurrence_ids=(first,))
    two = build_attribute_request(source, recognition, occurrence_ids=(second,))
    assert one.identity != two.identity and one.pages == two.pages
    with pytest.raises(ValueError, match="explicit in-scope common selection"):
        build_attribute_request(source, recognition, occurrence_ids=(first, second))
    combined = build_attribute_request(
        source,
        recognition,
        occurrence_ids=(second, first),
        common_selection=proof,
    )
    assert combined == build_attribute_request(
        source,
        recognition,
        occurrence_ids=(first, second),
        common_selection=proof,
    )
    assert combined.unit.member_ids == (first, second) and combined.unit.quantity == 2
    assert SHARED_SENTENCE in json.loads(combined.wire)["instructions"]
    intro, context = _content(combined)[0]["text"].split(CONTEXT_HEADER)
    assert "tag" not in json.loads(intro.split("\n", 1)[1])
    assert [member["occurrence_id"] for member in json.loads(context)["members"]] == [first, second]
    grouped = build_attribute_request(
        source,
        recognition,
        occurrence_ids=(group,),
        common_selection=proof,
    )
    assert grouped.unit.quantity == 5 and grouped.unit.member_ids == (group,)
    group_intro, group_context = _content(grouped)[0]["text"].split(CONTEXT_HEADER)
    assert json.loads(group_intro.split("\n", 1)[1])["group_id"] == group
    assert "members" not in json.loads(group_context)


def _assertion(attribute, value, unit, **changes):
    return {
        "attribute": attribute,
        "value": value,
        "unit": unit,
        "origin": "EXTRACTED",
        "conditions": None,
        "reason": "Listed for selected equipment",
        "evidence": [{"page": 1, "anchor": "Selected device schedule rating row"}],
    } | changes


def test_attributes_keep_qualifiers_and_reject_only_invalid_siblings(source):
    req = _attribute_request(source, _row(equipment_type="LV_BREAKER"))
    printed = _assertion("catalog_number", "PDG23P0035", None, reason="Printed code lacks suffixes")
    scheduled = _assertion("interrupting_rating", 25, "kA", conditions="Project schedule")
    catalogued = _assertion("interrupting_rating", 35, "kA", conditions="Catalogue P, 600 Vac")
    null = _assertion(
        "interrupting_rating",
        None,
        None,
        origin="UNRESOLVED",
        reason="Two applicable ratings conflict",
        needed_evidence="Installed breaker nameplate",
    )
    rejected = [
        _assertion("interrupting_rating", "up to 10", "kA"),
        _assertion("interrupting_rating", 10, "kA", evidence=[{"page": 3, "anchor": "See p. 3"}]),
        _assertion("interrupting_rating", 10, "kA", evidence=[{"page": 2, "anchor": "Exact row"}]),
        _assertion(
            "interrupting_rating",
            10,
            "kA",
            origin="CALCULATED",
            relationship="Sum of contributions",
            inputs=[
                {
                    "name": "Fault current",
                    "value": 10,
                    "unit": "kA",
                    "evidence": [{"page": 2, "anchor": "Independent input row"}],
                }
            ],
        ),
    ]
    result = admit_attributes(
        req, _provider({"assertions": [printed, *rejected, scheduled, catalogued, null]})
    )
    assert result.status == "partial"
    assert [a.ordinal for a in result.assertions] == [1, 6, 7, 8]
    assert [a.submitted for a in result.assertions] == [printed, scheduled, catalogued, null]
    assert [a.canonical_value for a in result.assertions] == ["PDG23P0035", "25", "35", None]
    assert [d.code for d in result.diagnostics] == [
        "registry_proposal_value",
        "invalid_assertion_shape",
        "evidence_outside_request",
        "evidence_outside_request",
    ]
    invalid = admit_attributes(req, _provider({"assertions": rejected}))
    assert invalid.status == "invalid" and not invalid.assertions
    empty = admit_attributes(req, _provider({"assertions": []}))
    assert empty.status == "completed" and not empty.assertions


def test_unresolved_document_and_duplicate_source_descriptions(source):
    request = build_recognition_request(source, selection=(3,))
    row = _row(kind="individual", quantity=None, pages=(3, 3), position="Circuit 8")
    raw = _provider({"equipment": [row], "unresolved": ["Second assembly scope unclear."]})
    result = admit_recognition(request, raw, result_id="attempt-1")
    repeat = admit_recognition(request, raw, result_id="attempt-2")
    occurrence = result.occurrences[0]
    assert result.unresolved == ("Second assembly scope unclear.",)
    assert len(occurrence.sources) == 2 and result.status == "completed"
    assert occurrence.occurrence_id != repeat.occurrences[0].occurrence_id
    unit = build_attribute_request(source, result, occurrence_ids=(occurrence.occurrence_id,))
    assert unit.pages == (3,) and len(_content(unit)) == 3


def test_attribute_calculation_and_strict_envelope(source):
    request = _attribute_request(source, _row(equipment_type="LV_BREAKER"))
    calculated = _assertion(
        "interrupting_rating",
        10,
        "kA",
        origin="CALCULATED",
        relationship="Total inferred from the two documented input contributions",
        inputs=[
            {
                "name": "Contribution A",
                "value": "2.5",
                "unit": "kA",
                "evidence": [{"page": 1, "anchor": "Table A contribution row"}],
            },
            {
                "name": "Contribution B",
                "value": "7.5",
                "unit": "kA",
                "evidence": [{"page": 3, "anchor": "Table B contribution row"}],
            },
        ],
    )
    result = admit_attributes(request, _provider({"assertions": [calculated]}))
    assert result.status == "completed"
    assert result.assertions[0].submitted == calculated
    copied = result.assertions[0].submitted
    copied["value"] = 1
    assert result.assertions[0].submitted["value"] == 10
    assert result.assertions[0].canonical_value == "10"
    duplicate = calculated | {"inputs": [calculated["inputs"][0]] * 2}
    bad = admit_attributes(request, _provider({"assertions": [duplicate]}))
    assert bad.status == "invalid" and bad.diagnostics[0].code == "duplicate_calculation_inputs"
    raw = json.loads(_provider({"assertions": []}))
    raw["output"][1]["role"] = "user"
    assert admit_attributes(request, canonical_json(raw).encode()).status == "invalid"
    assert admit_attributes(request, _provider({"assertions": []}, status="incomplete")).status == (
        "invalid"
    )


def test_planner_keeps_individuals_distinct_and_groups_once(source):
    repeated = {"page": 3, "description": "Additional selection notes on the drawing"}
    recognition = _inventory(
        source,
        [
            _row(
                equipment_type="LV_BREAKER",
                pages=(),
                sources=[
                    {"page": 3, "description": "Populated breaker positions"},
                    {"page": 1, "description": "Associated project schedule"},
                    repeated,
                ],
                uncertainties=["Parent uncertain; a different type appears on the same page."],
                parent_assembly="Panel or enclosure",
            ),
            _row(equipment_type="LV_BREAKER", position=None, tag=None),
            _row(equipment_type="LV_BREAKER", kind="group", quantity=15, pages=(3,)),
            _row(equipment_type="LV_BREAKER", kind="group", quantity=3, pages=(3,)),
        ],
    )
    plan = plan_extraction(source, recognition)
    assert plan.status == "ready"
    assert plan.identity == plan_extraction(source, recognition).identity
    assert plan.requests == plan_extraction(source, recognition).requests
    assert [request.unit.kind for request in plan.requests] == [
        "individual",
        "individual",
        "group",
        "group",
    ]
    assert [request.unit.quantity for request in plan.requests] == [1, 1, 15, 3]
    assert len({request.unit.unit_id for request in plan.requests}) == 4
    assert len({request.body_sha256 for request in plan.requests}) == 4
    assert plan.requests[0].pages == (1, 3)
    assert len(_content(plan.requests[0])) == 5
    assert [loc.page for loc in plan.decisions[0].occurrence.sources] == [3, 1, 3]
    group = plan.requests[2]
    assert group.unit.member_ids == (recognition.occurrences[2].occurrence_id,)
    _, context = _content(group)[0]["text"].split(CONTEXT_HEADER)
    assert "members" not in json.loads(context)
    assert any(
        item.other_occurrence_id == recognition.occurrences[0].occurrence_id
        for item in plan.shared_group_sources
    )
    assert "data:image" not in canonical_json(plan.manifest())


def test_planner_surfaces_holds_exclusions_and_admission_rejections(source):
    recognition = _inventory(
        source,
        [
            _row(quantity=2),
            _row(scope="reference"),
            _row(scope="auxiliary"),
            _row(scope="unresolved"),
            _row(equipment_type="OTHER"),
            _row(kind="context"),
            _row(kind="group", quantity=None),
            _row(pages=(2,)),
            _row(pages=(2, 3)),
        ],
        selection=(1, 3),
    )
    plan = plan_extraction(source, recognition)
    assert plan.status == "partial"
    assert [(row.ordinal, row.disposition, row.reason) for row in plan.decisions] == [
        (1, "rejected", "invalid_individual_quantity"),
        (2, "excluded", "reference_scope"),
        (3, "excluded", "auxiliary_scope"),
        (4, "held", "unresolved_supply"),
        (5, "held", "unresolved_equipment_type"),
        (6, "excluded", "context_only"),
        (7, "held", "missing_group_quantity"),
        (8, "held", "no_usable_sources"),
        (9, "routed", "individual"),
    ]
    assert plan.requests[0].pages == (3,)
    assert [diag.ordinal for diag in plan.diagnostics if diag.code == "source_outside_request"] == [
        8,
        9,
    ]
    assert all(
        route.unit_id == plan.requests[0].unit.unit_id
        for route in plan.decisions
        if route.disposition == "routed"
    )


def test_planner_isolates_capacity_and_missing_source_holds(source):
    recognition = _inventory(source, [_row(pages=(1, 3)), _row(pages=(1,))])
    limits = TransportLimits(max_images=1)
    plan = plan_extraction(source, recognition, limits=limits)
    assert plan.status == "partial"
    assert plan.decisions[0].reason == "image_count_capacity"
    assert plan.decisions[0].pages == (1, 3)
    assert plan.requests[0].pages == (1,)
    reduced = replace(source, pages=(source.pages[0],))
    missing = plan_extraction(reduced, recognition)
    assert missing.decisions[0].reason == "source_blocks_unavailable"
    assert missing.requests == plan.requests
    unrestricted = plan_extraction(source, recognition)
    assert unrestricted.identity != plan.identity
    assert unrestricted.requests[1] == plan.requests[0]
    different = replace(source, binding=replace(source.binding, revision_id="other"))
    with pytest.raises(ValueError, match="same prepared source"):
        plan_extraction(different, recognition)


def test_planner_requires_explicit_common_configuration_for_reuse(source):
    recognition = _inventory(source, [_row(tag="B", pages=(1,)), _row(tag="B", pages=(3,))])
    first, second = (row.occurrence_id for row in recognition.occurrences)
    assert len(plan_extraction(source, recognition).requests) == 2
    proof = VerifiedConfiguration(
        recognition.result_identity,
        (second, first),
        (SourceDescription(1, "One explicit selection lists both circuits"),),
    )
    plans = plan_extraction(source, recognition, verified_configurations=(proof,))
    assert len(plans.requests) == 1
    shared = plans.requests[0]
    assert shared.unit.member_ids == (first, second) and shared.pages == (1, 3)
    assert {route.unit_id for route in plans.decisions} == {shared.unit.unit_id}
    assert [row.pages for row in plans.decisions] == [(1,), (3,)]
    with pytest.raises(ValueError, match="distinct eligible"):
        plan_extraction(source, recognition, verified_configurations=(proof, proof))
    with pytest.raises(ValueError, match="distinct eligible"):
        plan_extraction(
            source,
            recognition,
            verified_configurations=(replace(proof, recognition_result_identity="stale"),),
        )
    invalid = replace(proof, evidence=(SourceDescription(2, "Unassociated example"),))
    with pytest.raises(ValueError, match="in-scope common selection"):
        plan_extraction(source, recognition, verified_configurations=(invalid,))
    held = plan_extraction(
        source, recognition, verified_configurations=(proof,), limits=TransportLimits(max_images=1)
    )
    assert held.status == "blocked" and not held.requests
    assert {row.reason for row in held.decisions} == {"image_count_capacity"}


def test_planner_distinguishes_empty_inventory_from_unavailable_recognition(source):
    empty = plan_extraction(source, _inventory(source, []))
    assert empty.status == "empty" and not empty.requests
    excluded = plan_extraction(source, _inventory(source, [_row(scope="reference")]))
    assert excluded.status == "empty" and excluded.decisions[0].disposition == "excluded"
    invalid = admit_recognition(build_recognition_request(source), b"invalid JSON", result_id="1")
    blocked = plan_extraction(source, invalid)
    assert blocked.status == "blocked" and blocked.diagnostics and not blocked.requests
