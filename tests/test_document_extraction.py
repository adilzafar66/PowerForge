import json
import re
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from powerforge_ai.serialization import canonical_json, content_hash, identity_hash
from powerforge_ai.transport.providers import adapter
from powerforge_extraction.attributes import batching
from powerforge_extraction.attributes.admission import admit_attributes
from powerforge_extraction.attributes.batching import (
    BATCH_OUTPUT,
    BatchRequest,
    admit_batch,
    plan_batches,
    rebuild_batch,
)
from powerforge_extraction.attributes.routing import (
    VerifiedConfiguration,
    plan_extraction,
)
from powerforge_extraction.configuration import profile as extraction_profile
from powerforge_extraction.configuration import versions
from powerforge_extraction.configuration.guidance import GUIDANCE, _load_guidance
from powerforge_extraction.configuration.profile import (
    ATTRIBUTE_PROMPT,
    CONTEXT_HEADER,
    EQUIPMENT_HEADER,
    PROFILE,
    RECOGNITION_PROMPT,
    RECOGNITION_USER,
    REGISTRY_HEADER,
    RESPONSE_NAMES,
    SHARED_SENTENCE,
    attribute_instructions,
    recognition_instructions,
    response_schema,
)
from powerforge_extraction.configuration.versions import BATCH_VERSION
from powerforge_extraction.orchestration.requests import (
    TransportLimits,
    build_attribute_request,
    build_recognition_request,
)
from powerforge_extraction.recognition.admission import (
    SourceDescription,
    admit_recognition,
)
from powerforge_extraction.sources.document import (
    SourceBinding,
    digest,
    prepare_source,
)

# Version labels from the qualified profile before the v1 naming cutover.
# The fingerprint also includes renderer versions, so pin the labels independently.
HISTORICAL_PROFILE = replace(
    PROFILE,
    key="unified-terra-low-v1",
    recognition_prompt_version="i7g1a-inventory-v3",
    scoped_prompt_version="original-page-selection-v1",
    recognition_schema_version="refined-inventory-v1",
    attribute_prompt_version="i7g1c-attributes-v6",
    attribute_schema_version="multi-page-assertions-v3",
    registry_version="appendix-b-h11d-i7g1c-v3",
    handoff_version="role-labelled-context-v1",
    shared_request_version="explicit-common-selection-v1",
    admission_version="unified-structural-admission-v1",
    source_representation="numbered-native-text-lossless-webp-v1",
)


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
    assert PROFILE.recognition_prompt_version == "recognition-v2"
    assert PROFILE.attribute_prompt_version == "attributes-v2"
    assert PROFILE.registry_version == "registry-guidance-v2"
    assert PROFILE.attribute_schema_version == "attributes-schema-v1"
    assert content_hash(RECOGNITION_PROMPT) == (
        "0a62fb9f56b982a63d68e6299f2234f5dfbd324ab7a63b2ae7f888d9b7463308"
    )
    assert content_hash(RECOGNITION_USER) == (
        "621757347f3e1eca75905dc87f69120af6383705974f7bbe5011ee31863653dc"
    )
    assert content_hash(ATTRIBUTE_PROMPT) == (
        "1c9d6e51cc9d793b61977d8ab854fed72043c67944fa4493bdd377c50222b94b"
    )
    assert identity_hash(
        adapter("openai").structured_output(
            RESPONSE_NAMES["recognition"], response_schema("recognition")
        )
    ) == ("92e609bd1de4de97021743e1abb8a0f9afdd3b15600b12ea6054ae84124ef342")
    assert identity_hash(
        adapter("openai").structured_output(
            RESPONSE_NAMES["attributes"], response_schema("attributes")
        )
    ) == ("07cbcb7ec0fd1eb060f599a48a0316f566bbe53eaa5e340a79bf18c6d26e72ca")
    assert identity_hash(GUIDANCE) == (
        "6fd163d2726bf6a571bf0b0ddfdc6e816afcdbcd199b801cade15af175f891a4"
    )
    projection = {
        key: attribute_instructions(key)
        .removeprefix(ATTRIBUTE_PROMPT + EQUIPMENT_HEADER)
        .split(REGISTRY_HEADER, 1)
        for key in GUIDANCE
    }
    assert len(projection) == 20
    assert identity_hash(projection) == (
        "632f3d954af191e2f0e3ba5c80ebca56c4f4b92813a7029ee7c327b1d644d30c"
    )
    spec = (
        Path(__file__).resolve().parents[1] / "docs/specs/phase-6.5r-production-integration.md"
    ).read_text(encoding="utf-8")

    def appendix_block(section: str, language: str) -> str:
        heading = re.search(rf"(?m)^### {re.escape(section)} .+$", spec)
        assert heading is not None, section
        content = spec[heading.end() :].partition("\n### ")[0]
        block = re.search(rf"(?ms)^```{language}\n(.*?)\n```$", content)
        assert block is not None, section
        return block[1]

    # The fence consumes the display newline. Only the Stage 2 prefix uses it on the wire.
    assert appendix_block("A.1", "text") == RECOGNITION_PROMPT
    assert appendix_block("A.2", "text") == RECOGNITION_USER
    assert appendix_block("B.1", "text") + "\n" == ATTRIBUTE_PROMPT
    resource_checks = spec.partition("### C.3 Resource checks")[2].partition("### I.7G.2")[0]
    expected = {
        "Stage 1 instructions": content_hash(RECOGNITION_PROMPT),
        "Stage 1 preamble": content_hash(RECOGNITION_USER),
        "Stage 2 prefix": content_hash(ATTRIBUTE_PROMPT),
        "Consolidated equipment guidance": identity_hash(GUIDANCE),
        "Stage 2 registry projection": identity_hash(projection),
    }
    for number, (stage, name) in enumerate(RESPONSE_NAMES.items(), 1):
        text_object = adapter("openai").structured_output(name, response_schema(stage))
        assert json.loads(appendix_block(f"C.{number}", "json")) == text_object
        expected[f"Stage {number} text object"] = identity_hash(text_object)
    for label, sha in expected.items():
        assert f"| {label} | `{sha}` |" in resource_checks
    version_table = spec.partition("| Responsibility | Versions for new extraction |")[2].split(
        "\n\n", 1
    )[0]
    assert set(re.findall(r"`([^`]+)`", version_table)) == {
        value
        for name, value in vars(versions).items()
        if name.endswith("_VERSION") and not name.startswith("HISTORICAL_")
    }
    body = attribute_instructions("LV_BREAKER")
    prefix, _, fields = body.partition(REGISTRY_HEADER)
    assert prefix.startswith(ATTRIBUTE_PROMPT) and "Interpret AMP/P, AF, AT and AS" in prefix
    catalog = next(f for f in json.loads(fields) if f["key"] == "catalog_number")
    assert catalog["notes"] == (
        "Extract the catalogue number or product identifier exactly as printed for the "
        "selected device, even if it is incomplete relative to the manufacturer's full "
        "ordering format. Do not invent missing suffixes or options. Identify whether the "
        "printed code represents the complete breaker or a separately specified frame. "
        "A generic product family or an unselected catalogue example does not establish "
        "the selected device identifier."
    )


def test_extraction_v1_keeps_the_qualified_fingerprint_namespace(monkeypatch):
    assert PROFILE.key == "extraction-v1"
    cable = (
        "An electrical cable circuit. Recognize parallel cable runs or\n"
        "sets serving the same circuit as one individual occurrence."
    )
    for partial in (False, True):
        assert f"\nCABLE: {cable}\n" in recognition_instructions(partial)[0]
    previous = replace(
        PROFILE,
        recognition_prompt_version="recognition-v1",
        attribute_prompt_version="attributes-v1",
        registry_version="registry-guidance-v1",
    )
    with monkeypatch.context() as patch:
        prior_prompt = RECOGNITION_PROMPT.replace(
            cable, "Electrical cable or cable run described by its construction."
        )
        assert content_hash(prior_prompt) == (
            "d6808ce2d0343c8c802f9f52df0482ac2e4c40d1e7ca85f4f459e815b20cf153"
        )
        patch.setattr(extraction_profile, "RECOGNITION_PROMPT", prior_prompt)
        assert previous.fingerprint == HISTORICAL_PROFILE.fingerprint
        previous_fingerprint = previous.fingerprint
    assert PROFILE.fingerprint != previous_fingerprint
    assert replace(PROFILE, attribute_prompt_version="attributes-v1").fingerprint != (
        PROFILE.fingerprint
    )


def test_guidance_rejects_unknown_equipment_and_attribute_keys():
    with pytest.raises(ValueError, match="equipment keys"):
        _load_guidance(json.dumps(GUIDANCE | {"UNKNOWN": GUIDANCE["LV_BREAKER"]}))
    breaker = GUIDANCE["LV_BREAKER"]
    unknown_attribute = breaker | {"notes": breaker["notes"] | {"unknown_attribute": "Extra note"}}
    with pytest.raises(ValueError, match="attribute notes"):
        _load_guidance(json.dumps(GUIDANCE | {"LV_BREAKER": unknown_attribute}))


@pytest.mark.parametrize(
    ("key", "discarded"),
    [
        ("LV_BREAKER", {}),
        ("catalog_number", "Earlier note"),
        ("recognition", "Earlier guidance"),
    ],
)
def test_guidance_rejects_duplicate_keys_even_when_the_valid_value_comes_last(key, discarded):
    member = f"{json.dumps(key)}:"
    raw = json.dumps(GUIDANCE).replace(member, f"{member} {json.dumps(discarded)}, {member}", 1)
    assert json.loads(raw) == GUIDANCE
    with pytest.raises(ValueError, match=f"Duplicate guidance key: {key}"):
        _load_guidance(raw)


def test_document_request_and_original_selected_pages(source):
    full = build_recognition_request(source)
    assert full == build_recognition_request(source)
    body = json.loads(full.wire)
    assert body["instructions"] == RECOGNITION_PROMPT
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
    scoped = json.loads(subset.wire)["instructions"]
    assert content_hash(scoped) == (
        "7f079fb2829ee8092986d7556ad141f780f8eeca4dbbde651c76d2060c76e576"
    )
    assert json.loads(subset.count_wire)["instructions"] == scoped
    assert "Omitted pages are unavailable." in scoped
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
        "reason": (
            "Engineering basis for the reported evidence"
            if changes.get("origin") in {"INFERRED", "UNRESOLVED"}
            else None
        ),
        "evidence": [{"page": 1, "anchor": "Selected device schedule rating row"}],
    } | changes


def test_compound_numeric_guidance_reaches_all_attribute_request_paths(source):
    recognition = _inventory(
        source, [_row(position="First"), _row(position="Second"), _row(kind="group", quantity=2)]
    )
    first, second, group = (row.occurrence_id for row in recognition.occurrences)
    controls = tuple(
        build_attribute_request(source, recognition, occurrence_ids=(member,))
        for member in (first, second)
    )
    shared = tuple(
        build_attribute_request(
            source,
            recognition,
            occurrence_ids=members,
            common_selection=(SourceDescription(1, "Selected bus configuration"),),
        )
        for members in ((group,), (first, second))
    )
    batch = rebuild_batch(source, recognition, controls, TransportLimits())
    guidance = (
        "For numeric attributes, return one numeric value per assertion.\n"
        "Interpret compound expressions according to their engineering\n"
        "meaning and extract the quantity specified by the attribute.\n"
        "Preserve the original expression in the source evidence.\n\n"
    )
    for request in (controls[0], *shared, batch.request):
        instructions, _, fields = json.loads(request.wire)["instructions"].partition(
            REGISTRY_HEADER
        )
        assert instructions.count(guidance + "Use the specified registry types") == 1
        voltage = next(field for field in json.loads(fields) if field["key"] == "nominal_voltage")
        assert voltage["notes"] == (
            "Nominal system voltage of the bus, line-to-line for three-phase\n"
            "and split-phase systems, or the applicable terminal voltage for\n"
            "other single-phase systems."
        )

    scalar = _assertion("nominal_voltage", 208, "V", evidence=[{"page": 1, "anchor": "208Y/120 V"}])
    compound = scalar | {"value": "208Y/120"}
    result = admit_attributes(controls[0], _provider({"assertions": [scalar, compound]}))
    assert result.status == "partial"
    assert [assertion.submitted for assertion in result.assertions] == [scalar]
    assert [diagnostic.code for diagnostic in result.diagnostics] == ["registry_proposal_value"]


def test_attributes_keep_qualifiers_and_reject_only_invalid_siblings(source):
    req = _attribute_request(source, _row(equipment_type="LV_BREAKER"))
    printed = _assertion("catalog_number", "PDG23P0035", None)
    scheduled = _assertion("interrupting_rating", 25, "kA", conditions="Project schedule")
    catalogued = _assertion("interrupting_rating", 35, "kA", conditions="Catalogue P, 600 Vac")
    null = _assertion(
        "interrupting_rating",
        None,
        None,
        origin="UNRESOLVED",
        reason="The schedule reports 25 kA and the label reports 35 kA",
        conditions="At 600 Vac",
        evidence=[
            {"page": 1, "anchor": "Selected breaker schedule 25 kA"},
            {"page": 3, "anchor": "Selected breaker nameplate 35 kA"},
        ],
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
    malformed = admit_attributes(req, _provider({"assertions": {}}))
    assert malformed.status == "invalid"
    assert [diagnostic.code for diagnostic in malformed.diagnostics] == ["invalid_output_envelope"]


def test_attribute_units_require_registry_spelling(source):
    request = _attribute_request(source, _row(equipment_type="LV_BREAKER"))
    accepted = _assertion("interrupting_rating", 25, "kA")
    alias = accepted | {"unit": "KA"}
    incompatible = accepted | {"unit": "kV"}
    result = admit_attributes(request, _provider({"assertions": [alias, accepted, incompatible]}))
    assert result.status == "partial"
    assert [assertion.submitted for assertion in result.assertions] == [accepted]
    assert [issue.code for issue in result.diagnostics] == ["registry_proposal_unit"] * 2


def test_unresolved_rejects_removed_field_and_keeps_supported_sibling(source):
    request = _attribute_request(source, _row(equipment_type="LV_BREAKER"))
    conflict = _assertion(
        "interrupting_rating",
        None,
        None,
        origin="UNRESOLVED",
        reason="Selected row describes a value representation unavailable in the registry",
    )
    removed = conflict | {"needed_evidence": "Independent confirmation"}
    raw = _provider({"assertions": [removed, conflict]})
    result = admit_attributes(request, raw)
    assert result.status == "partial"
    assert [assertion.submitted for assertion in result.assertions] == [conflict]
    assert [diagnostic.code for diagnostic in result.diagnostics] == ["invalid_assertion_shape"]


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


def test_batch_prioritizes_identical_pages_and_prevents_transitive_growth(source):
    rows = [
        _row(pages=(1,)),
        _row(pages=(1, 2), parent_assembly="Separate reported parent"),
        _row(pages=(2,)),
        _row(pages=(1, 2)),
        _row(pages=(1,), kind="group", quantity=4),
        _row(pages=(1,), equipment_type="LV_BREAKER"),
        _row(pages=(1,), scope="reference"),
        _row(pages=()),
    ]
    recognition = _inventory(source, rows)
    plan = plan_extraction(source, recognition)
    result = plan_batches(source, recognition, plan)
    assert result == plan_batches(source, recognition, plan)
    batch, singleton, group, other = result.requests
    assert isinstance(batch, BatchRequest)
    assert batch.request.pages == (1, 2)
    assert [member.control for member in batch.members] == [
        plan.requests[index] for index in (0, 1, 3)
    ]
    assert (singleton, group, other) == tuple(plan.requests[index] for index in (2, 4, 5))
    body = json.loads(batch.request.wire)
    content = body["input"][0]["content"]
    assert len(content) == 5
    assert [item["type"] for item in content[1:]] == ["input_text", "input_image"] * 2
    subjects = json.loads(content[0]["text"].split("\n", 1)[1])
    assert [item["equipment_id"] for item in subjects] == ["E1", "E2", "E3"]
    assert [item["authorized_pages"] for item in subjects] == [[1], [1, 2], [1, 2]]
    assert "Separate reported parent" in content[0]["text"]
    assert BATCH_OUTPUT in body["instructions"]
    assert (
        "Return an empty assertions collection when there are no reportable assertions "
        "for an occurrence."
    ) in body["instructions"]
    assert "Review all authorized pages together" in body["instructions"]
    assert (
        body["instructions"].split(REGISTRY_HEADER)[1]
        == attribute_instructions("BUS").split(REGISTRY_HEADER)[1]
    )
    definitions = body["text"]["format"]["schema"]["$defs"]
    assert definitions == response_schema("attributes")["$defs"]
    assert body["model"] == PROFILE.model and body["max_output_tokens"] == PROFILE.max_output_tokens
    count = json.loads(batch.request.count_wire)
    assert all(body[key] == value for key, value in count.items())


def test_batch_capacity_splits_and_never_replaces_verified_shared_units(source):
    recognition = _inventory(source, [_row(pages=(1,)) for _ in range(7)])
    plan = plan_extraction(source, recognition)
    first, second = plan_batches(source, recognition, plan).requests
    assert [len(first.members), len(second.members)] == [4, 3]
    split = plan_batches(
        source,
        recognition,
        plan,
        exact_counts={first.request.count_sha256: PROFILE.attribute_input_limit + 1},
    )
    assert all(item != first for item in split.requests)
    assert ("batch_exact_input_capacity") in {code for _, code in split.capacity_fallbacks}
    ids = [
        member.control.unit.unit_id
        for item in split.requests
        if isinstance(item, BatchRequest)
        for member in item.members
    ]
    ids.extend(item.unit.unit_id for item in split.requests if not isinstance(item, BatchRequest))
    assert sorted(ids) == sorted(item.unit.unit_id for item in plan.requests)
    configuration = VerifiedConfiguration(
        recognition.result_identity,
        tuple(row.occurrence_id for row in recognition.occurrences[:2]),
        (SourceDescription(1, "Explicit shared project selection"),),
    )
    shared = plan_extraction(source, recognition, verified_configurations=(configuration,))
    assert plan_batches(source, recognition, shared).requests[0] == shared.requests[0]
    narrow = plan_extraction(
        source, recognition, limits=TransportLimits(max_body_bytes=len(plan.requests[0].wire))
    )
    individual_only = plan_batches(source, recognition, narrow)
    assert individual_only.requests == narrow.requests
    assert {code for _, code in individual_only.capacity_fallbacks} == {"encoded_body_capacity"}


def test_batch_rejects_union_that_exceeds_image_or_context_capacity(source):
    recognition = _inventory(source, [_row(pages=(1, 2, 3)), _row(pages=(1, 2))])
    plan = plan_extraction(source, recognition, limits=TransportLimits(max_context_tokens=33_000))
    assert plan_batches(source, recognition, plan).requests == plan.requests
    data = _pdf(4)
    source = prepare_source(data, _binding(data, 4))
    recognition = _inventory(source, [_row(pages=(1, 2, 3)), _row(pages=(1, 2, 4))])
    plan = plan_extraction(source, recognition, limits=TransportLimits(max_images=3))
    result = plan_batches(source, recognition, plan)
    assert {code for _, code in result.capacity_fallbacks} == {"image_count_capacity"}
    assert result.requests == plan.requests


def test_batch_preflight_matches_wire_limits_and_honors_exact_counts(source, monkeypatch):
    recognition = _inventory(
        source,
        [
            _row(tag='Ø "bus" \\', pages=(1, 2)),
            _row(tag="北\nbus", pages=(2, 3), uncertainties=["209\u202fV?"]),
        ],
    )
    plan = plan_extraction(source, recognition)
    (batch,) = plan_batches(source, recognition, plan).requests
    wire_size = len(batch.request.wire)
    estimate = batching.estimate_input(batch.request)
    assert batch.estimated_input == estimate

    inclusive = replace(
        plan,
        limits=TransportLimits(
            max_body_bytes=wire_size,
            max_context_tokens=PROFILE.max_output_tokens + estimate,
        ),
    )
    assert plan_batches(source, recognition, inclusive).requests == (batch,)

    exact_counts = {batch.request.count_sha256: estimate - 1}
    narrower_context = replace(
        inclusive,
        limits=replace(
            inclusive.limits, max_context_tokens=PROFILE.max_output_tokens + estimate - 1
        ),
    )
    assert plan_batches(
        source, recognition, narrower_context, exact_counts=exact_counts
    ).requests == (batch,)
    built = []
    monkeypatch.setattr(batching, "_build_batch", lambda *args, **kwargs: built.append(args))
    held = plan_batches(source, recognition, narrower_context)
    assert held.requests == plan.requests
    assert [code for _, code in held.capacity_fallbacks] == ["batch_estimated_input_capacity"]

    narrower_body = replace(
        inclusive, limits=replace(inclusive.limits, max_body_bytes=wire_size - 1)
    )
    held = plan_batches(source, recognition, narrower_body, exact_counts=exact_counts)
    assert held.requests == plan.requests
    assert [code for _, code in held.capacity_fallbacks] == ["encoded_body_capacity"]
    assert not built


def test_batch_preflight_reuses_prepared_page_material(source, monkeypatch):
    recognition = _inventory(source, [_row(pages=(1, 2)) for _ in range(8)])
    plan = plan_extraction(source, recognition)
    material = []
    original = batching._page_material

    def counted(block, backend):
        material.append(block.number)
        return original(block, backend)

    monkeypatch.setattr(batching, "_page_material", counted)
    assert len(plan_batches(source, recognition, plan).requests) == 2
    assert material == [1, 2]


def test_batch_admission_preserves_siblings_and_enforces_owner_evidence(source):
    recognition = _inventory(
        source,
        [_row(pages=pages, equipment_type="LV_BREAKER") for pages in [(1,), (1, 2), (1,), (1,)]],
    )
    (batch,) = plan_batches(source, recognition, plan_extraction(source, recognition)).requests
    good = _assertion("interrupting_rating", 25, "kA", conditions="Project schedule")
    qualified = _assertion("interrupting_rating", 35, "kA", conditions="Alternate voltage")
    wrong_page = [{"page": 2, "anchor": "Other breaker schedule row"}]
    calculated = _assertion(
        "interrupting_rating",
        25,
        "kA",
        origin="CALCULATED",
        relationship="Sum of documented currents",
        inputs=[{"name": "Listed contribution", "value": 25, "unit": "kA", "evidence": wrong_page}],
    )
    conflict = _assertion(
        "interrupting_rating",
        None,
        None,
        origin="UNRESOLVED",
        conditions="At 600 Vac",
        reason="The two ratings reported for this breaker disagree",
    )
    rows = [
        {"equipment_id": "E2", "assertions": []},
        {
            "equipment_id": "E1",
            "assertions": [good, good | {"evidence": wrong_page}, calculated, qualified, conflict],
        },
        {"equipment_id": "E3", "assertions": [good]},
        {"equipment_id": "E99", "assertions": [good]},
        {"equipment_id": "E3", "assertions": []},
    ]
    raw = _provider({"equipment": rows})
    result = admit_batch(batch, raw)
    assert result.status == "partial" and result.raw_response == raw
    assert [(row.equipment_id, row.ordinal) for row in result.results] == [("E2", 1), ("E1", 2)]
    first, second = (owner.admission for owner in result.results)
    assert first.status == "completed" and not first.assertions
    assert second.member_ids == batch.members[0].control.unit.member_ids
    assert [item.submitted for item in second.assertions] == [good, qualified, conflict]
    assert [issue.code for issue in second.diagnostics] == ["evidence_outside_request"] * 2
    assert [(issue.code, issue.equipment_id, issue.ordinal) for issue in result.diagnostics] == [
        ("duplicate_equipment_id", "E3", 3),
        ("unknown_or_invalid_equipment_id", None, 4),
        ("duplicate_equipment_id", "E3", 5),
        ("missing_equipment_id", "E4", None),
    ]
    assert admit_batch(batch, _provider({"equipment": []})).status == "invalid"
    assert (
        admit_batch(batch, _provider({"equipment": rows}, message_status="in_progress")).status
        == "invalid"
    )


def test_parent_grouping_precedes_identical_pages_and_then_allows_other_parents(source):
    recognition = _inventory(
        source,
        [
            _row(pages=(1,), parent_assembly="Other"),
            _row(pages=(1,), parent_assembly="MDB"),
            _row(pages=(1, 2), parent_assembly=" MDB "),
            _row(pages=(1, 3), parent_assembly="MDB"),
            _row(pages=(1, 2, 3), parent_assembly="MDB"),
            _row(pages=(1,), parent_assembly=None),
        ],
    )
    plan = plan_extraction(source, recognition)
    result = plan_batches(source, recognition, plan)
    by_ordinal = {row.occurrence_id: row.ordinal for row in recognition.occurrences}
    assert [
        [by_ordinal[member.control.unit.unit_id] for member in batch.members]
        for batch in result.requests
    ] == [[1, 6], [2, 3, 4, 5]]
    assert result == plan_batches(
        source,
        replace(recognition, occurrences=recognition.occurrences[::-1]),
        replace(plan, requests=plan.requests[::-1]),
    )


def test_missing_parents_and_case_variants_do_not_get_matching_priority(source):
    recognition = _inventory(
        source,
        [
            _row(pages=(1, 2), parent_assembly=None),
            _row(pages=(1,), parent_assembly="MDB"),
            _row(pages=(2,)),
            _row(pages=(1,), parent_assembly="mdb"),
            _row(pages=(2,), parent_assembly="Auxiliary"),
        ],
    )
    plan = plan_extraction(source, recognition)
    first, second = plan_batches(source, recognition, plan).requests
    assert [member.control for member in first.members] == list(plan.requests[:2]) + [
        plan.requests[3]
    ]
    assert [member.control for member in second.members] == [plan.requests[2], plan.requests[4]]


def test_parent_labels_are_compared_without_case_folding(source):
    recognition = _inventory(
        source,
        [
            _row(pages=(1,), parent_assembly="MDB"),
            _row(pages=(1, 2), parent_assembly="mdb"),
            *[_row(pages=(1,), parent_assembly=f"Panel {i}") for i in range(3)],
        ],
    )
    plan = plan_extraction(source, recognition)
    group, single = plan_batches(source, recognition, plan).requests
    assert [member.control for member in group.members] == [plan.requests[0], *plan.requests[2:]]
    assert single == plan.requests[1]


def test_batch_prefers_greater_overlap_and_rejects_transitive_members():
    data = _pdf(5)
    source = prepare_source(data, _binding(data, 5))
    recognition = _inventory(
        source,
        [
            _row(pages=(3, 4, 5)),
            _row(pages=(1, 2, 3)),
            _row(pages=(1, 2)),
        ],
    )
    plan = plan_extraction(source, recognition)
    first, second = plan_batches(source, recognition, plan).requests
    assert first == plan.requests[0]
    assert [member.control for member in second.members] == list(plan.requests[1:])

    pair = replace(plan, requests=plan.requests[:2])
    (low_overlap,) = plan_batches(source, recognition, pair).requests
    assert low_overlap.request.pages == (1, 2, 3, 4, 5)
    assert [member.control.pages for member in low_overlap.members] == [(3, 4, 5), (1, 2, 3)]


def test_production_caps_batches_at_four_and_rebuilds_members_in_sealed_order(source):
    recognition = _inventory(
        source, [_row(pages=(1,), equipment_type="LV_BREAKER") for _ in range(8)]
    )
    plan = plan_extraction(source, recognition)
    requests = plan_batches(source, recognition, plan).requests
    assert [len(item.members) for item in requests] == [4, 4]
    with pytest.raises(ValueError, match="membership"):
        rebuild_batch(source, recognition, plan.requests, plan.limits)
    controls = plan.requests[:4][::-1]
    current = rebuild_batch(source, recognition, controls, plan.limits)
    assert [member.control for member in current.members] == list(controls)
    assert current.version == BATCH_VERSION
    binding = [
        current.request.identity,
        [(member.equipment_id, member.control.identity) for member in current.members],
    ]
    assert current.identity == identity_hash(["batching-v1", *binding])
    assert current.identity != identity_hash(["stage2-parent-overlap-v2", *binding])


@pytest.mark.parametrize(
    ("origin", "reason", "accepted"),
    [
        ("EXTRACTED", None, True),
        ("EXTRACTED", "A narrative explanation", False),
        ("INFERRED", "Voltage follows from the documented winding connection", True),
        ("INFERRED", None, False),
        ("INFERRED", "See page 1", False),
        ("CALCULATED", None, True),
        ("CALCULATED", "A narrative explanation", False),
        ("UNRESOLVED", "Two source voltages conflict for the same configuration", True),
        ("UNRESOLVED", None, False),
        ("UNRESOLVED", "Not specified", False),
    ],
)
def test_reason_requirements_follow_assertion_origin(source, origin, reason, accepted):
    request = _attribute_request(source, _row(equipment_type="BUS"))
    assertion = _assertion("nominal_voltage", 208, "V", origin=origin, reason=reason)
    if origin == "UNRESOLVED":
        assertion.update(value=None, unit=None)
    if origin == "CALCULATED":
        assertion.update(
            relationship="Voltage equals the reported contribution",
            inputs=[
                {
                    "name": "Reported voltage",
                    "value": 208,
                    "unit": "V",
                    "evidence": [{"page": 1, "anchor": "Selected bus voltage 208 V"}],
                }
            ],
        )
    good = _assertion("nominal_voltage", 600, "V", conditions="Alternate operating voltage")
    result = admit_attributes(request, _provider({"assertions": [assertion, good]}))
    assert result.status == ("completed" if accepted else "partial")
    assert [a.submitted for a in result.assertions] == ([assertion, good] if accepted else [good])
    for item in (assertion, good):
        item["evidence"] = []
    assert (
        admit_attributes(request, _provider({"assertions": [assertion, good]})).status == "invalid"
    )


@pytest.mark.parametrize("origin", ["EXTRACTED", "INFERRED"])
@pytest.mark.parametrize(
    "condition",
    [None, "At 600 V", "Delta winding configuration", "1000 kVA, 600 V reference base"],
)
def test_optional_conditions_preserve_source_qualifications(source, origin, condition):
    request = _attribute_request(source, _row(equipment_type="BUS"))
    assertion = _assertion("nominal_voltage", 600, "V", origin=origin, conditions=condition)
    result = admit_attributes(request, _provider({"assertions": [assertion]}))
    assert result.status == "completed"
    assert result.assertions[0].submitted == assertion
    assert result.assertions[0].canonical_value == "0.6"
