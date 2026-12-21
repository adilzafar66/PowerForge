from decimal import Decimal

from evals.phase65r.h8_basis import BasisFact, BasisScope
from evals.phase65r.h9_archive import candidate_envelope, select_review_targets
from evals.phase65r.h9_contract import Association, Evidence, Node, Relationship
from evals.phase65r.h9_pipeline import (
    EMPTY,
    BasisPacket,
    FocusScope,
    PageSignal,
    VerifiedDecision,
    admit_review,
    apply_focus_reply,
    consolidate,
    eligible_attribute,
    targeting,
)

from powerforge_extraction.identities import identity_hash


def locator(key, text, page=1):
    return Evidence(id=key, page=page, modality="literal", text=text, context="", region=None)


def node(key, *, kind="principal", position="bay A", qty=None):
    return Node(
        id=key,
        kind=kind,
        registry_type="BUS",
        scope="supplied",
        identity=[],
        evidence=["loc"],
        quantity=qty,
        position=position,
    )


def edge(key, first, second, kind="same", evidence=None):
    return Relationship(
        id=key,
        kind=kind,
        source=first,
        target=second,
        evidence=evidence or ["loc"],
        rationale="See source-specific relationship.",
    )


def decision(packet, link):
    locs = {item.id: item.model_dump(mode="json") for item in packet.evidence}
    return VerifiedDecision(
        "doc",
        identity_hash(packet.model_dump(mode="json")),
        identity_hash(link.model_dump(mode="json")),
        "independent_engineer",
        tuple(identity_hash(locs[key]) for key in link.evidence),
    )


def sample(nodes, edges=()):
    return EMPTY.model_copy(
        update={
            "evidence": [locator("loc", "Independent source cross-reference")],
            "nodes": nodes,
            "relationships": list(edges),
        }
    )


def test_repeated_view_merges_only_with_bound_positive_evidence():
    from evals.phase65r.h9_contract import Identity

    a, b = node("A"), node("B")
    claim = Identity(role="tag", value="F1", evidence="loc")
    a = a.model_copy(update={"identity": [claim]})
    b = b.model_copy(update={"identity": [claim]})
    link = edge("same", "A", "B")
    packet = sample([a, b], [link])
    native = {1: "Independent source cross-reference"}
    assert len(consolidate("doc", packet, native)["handoffs"]) == 2
    merged = consolidate("doc", packet, native, reviews={"same": decision(packet, link)})
    assert len(merged["handoffs"]) == 1
    assert len(merged["handoffs"][0]["observations"]) == 2
    assert (
        len(
            consolidate("different", packet, native, reviews={"same": decision(packet, link)})[
                "handoffs"
            ]
        )
        == 2
    )


def test_competing_positions_block_entire_transitive_merge():
    first, second, distinct = (
        edge("ab", "A", "B"),
        edge("bc", "B", "C"),
        edge("ac", "A", "C", "distinct"),
    )
    packet = sample([node("A"), node("B"), node("C", position="bay B")], [first, second, distinct])
    result = consolidate(
        "doc",
        packet,
        {1: "Independent source cross-reference"},
        reviews={item.id: decision(packet, item) for item in (first, second)},
    )
    assert len(result["handoffs"]) == 3
    assert result["relationships"]["ab"] == result["relationships"]["bc"] == "conflict"


def test_group_keeps_quantity_and_configuration_cannot_route_as_individual():
    packet = sample([node("G", kind="group", qty=3), node("C", kind="configuration")])
    results = consolidate("doc", packet, {})["handoffs"]
    group = next(row for row in results if row["id"] == "G")
    assert group["observations"][0]["quantity"] == 3
    assert len(results) == 2 and all(item["route"] == "held" for item in results)


def test_missing_and_competing_physical_parents_are_not_system_membership():
    left = edge("left", "B", "P", "physical_parent")
    right = edge("right", "B", "Q", "physical_parent")
    membership = edge("system", "B", "S", "system_member")
    packet = sample(
        [
            node("B"),
            node("P", kind="assembly"),
            node("Q", kind="assembly"),
            node("S", kind="system"),
        ],
        [left, right, membership],
    )
    native = {1: "Independent source cross-reference"}
    first = consolidate("doc", packet, native, reviews={"system": decision(packet, membership)})
    assert first["handoffs"][0]["physical_parent"] is None
    second = consolidate(
        "doc", packet, native, reviews={item.id: decision(packet, item) for item in (left, right)}
    )
    assert second["relationships"]["left"] == second["relationships"]["right"] == "conflict"


def test_silent_omission_nominates_a_page_without_minting_an_occurrence():
    signals = [PageSignal(1, False, 0, False), PageSignal(2, True, 3, False)]
    found = targeting(EMPTY, signals)
    assert found == [{"page": 2, "reasons": ["independent_inventory_gap"], "state": "target"}]
    assert not consolidate("doc", EMPTY, {})["handoffs"]
    archived = {
        "doc": {
            "original_targets": [1],
            "targets": [
                {"page": 1, "reasons": ["declared_group"]},
                {"page": 2, "reasons": ["adjacent_inventory_continuation"]},
                {"page": 3, "reasons": ["independent_inventory_gap"]},
            ],
        }
    }
    assert [entry["page"] for entry in select_review_targets(archived)] == [1, 2, 3]


def test_focused_ai_reply_discovers_relationships_and_locators_without_verifying():
    link = edge("ask", "A", "B")
    packet = sample([node("A"), node("B"), node("C")], [link])
    response = candidate_envelope(
        {
            "evidence": [
                locator("new", "New relationship evidence", 2).model_dump(mode="json"),
                locator("wrong", "New relationship evidence", 1).model_dump(mode="json"),
            ],
            "relationships": [
                edge("new-link", "A", "B", "physical_parent", ["new"]).model_dump(mode="json")
                | {"counterevidence": ["loc"]},
                edge("other", "B", "C", "same", ["new"]).model_dump(mode="json")
                | {"counterevidence": []},
            ],
            "unresolved": [
                {"endpoints": ["A", "B"], "evidence": ["loc"], "reason": "Boundary is unclear."}
            ],
        }
    )
    native = {1: "Independent source cross-reference", 2: "New relationship evidence"}
    scope = FocusScope(
        frozenset({"A", "B"}),
        frozenset({1, 2}),
        frozenset({"loc"}),
        frozenset({"physical_parent", "same"}),
    )
    result = apply_focus_reply(packet, response, scope, native)
    assert len(result.diagnostics) == 2
    assert len(result.packet.relationships) == 2
    assert len(result.packet.evidence) == 2
    assert result.findings[0]["counterevidence"] == ["loc"]
    assert result.findings[1]["authority"] == "unresolved"
    states = consolidate("doc", result.packet, native)["relationships"]
    assert set(states.values()) == {"focus"}


def test_wrong_page_cannot_grant_relationship_or_route_credit():
    link = edge("same", "A", "B")
    packet = sample([node("A"), node("B")], [link]).model_copy(
        update={
            "associations": [
                Association(node="A", role="primary", evidence="loc", rationale="Marked row")
            ],
        }
    )
    result = consolidate(
        "doc",
        packet,
        {2: "Independent source cross-reference"},
        reviews={"same": decision(packet, link)},
    )
    assert len(result["handoffs"]) == 2
    assert result["relationships"]["same"] == "review"
    assert result["handoffs"][0]["associations"][0]["location_status"] == "literal_unverified"
    assert result["handoffs"][0]["candidate_pages"] == []


def test_applicability_requires_verified_links_and_exact_scope():
    qualifiers = ("60 Hz", "wye")
    scope = BasisScope("doc", "G", "C", "rated", "T")
    facts = (
        BasisFact(scope, "apparent_power_va", Decimal(1_000_000), "power"),
        BasisFact(scope, "voltage_ll_v", Decimal(600), "voltage"),
        BasisFact(scope, "impedance_ohm", Decimal("0.36"), "impedance"),
    )
    selected = edge("sel", "G", "C", "selected_component")
    technical = edge("tech", "C", "T", "technical_reference", [fact.witness for fact in facts])
    packet = sample(
        [node("G"), node("C", kind="component"), node("T", kind="configuration")],
        [selected, technical],
    )
    native = {1: "Independent source cross-reference\nBase 1000 kVA\n600 V\n0.36 ohms"}
    packet = packet.model_copy(
        update={
            "evidence": packet.evidence
            + [
                locator("power", "Base 1000 kVA"),
                locator("voltage", "600 V"),
                locator("impedance", "0.36 ohms"),
            ]
        }
    )
    basis = BasisPacket(scope, "sel", "tech", facts, ("xd", "model"), qualifiers)
    result = consolidate(
        "doc",
        packet,
        native,
        reviews={link.id: decision(packet, link) for link in (selected, technical)},
        basis_packets=[basis],
    )
    assert (
        len(next(row for row in result["handoffs"] if row["id"] == "G")["applicability_and_bases"])
        == 1
    )
    candidate = {
        "owner": "G",
        "attribute": "xd",
        "operating_point": "rated",
        "conditions": qualifiers,
        "local_value_verified": True,
    }
    assert eligible_attribute(basis, **candidate)
    for patch in (
        {"owner": "C"},
        {"attribute": "model"},
        {"local_value_verified": False},
        {"operating_point": "standby"},
        {"conditions": ()},
    ):
        assert not eligible_attribute(basis, **(candidate | patch))


def test_dense_response_retains_good_siblings_and_missing_coverage():
    count = 180
    packet = sample([node(f"R{i}", position=f"row {i}") for i in range(count)]).model_dump(
        mode="json"
    )
    packet["nodes"].extend([packet["nodes"][0], {"id": "malformed"}])
    packet["evidence"].append(locator("bad_page", "outside source", 3).model_dump(mode="json"))
    projected, diagnostics = admit_review(candidate_envelope(packet), 2)
    assert len(projected.nodes) == count - 1
    assert any(row["code"] == "unreported_pages" for row in diagnostics)
    assert sum(row["code"] == "quarantined" for row in diagnostics) == 4
    incomplete = candidate_envelope(packet) | {"status": "incomplete"}
    assert admit_review(incomplete, 2)[0] == EMPTY


def test_stage1_fixture_pins_input_before_output_admission():
    import json

    import pymupdf
    import pytest
    from evals.phase65r.h9_archive import replay_stage1_fixture
    from evals.phase65r.h9_contract import EngineeringReview
    from evals.phase65r.requests import sha

    with pymupdf.open() as document:
        document.new_page().insert_text((50, 50), "Equipment Schedule")
        pdf = document.tobytes()
    wire = json.dumps(
        {"text": {"format": {"schema": EngineeringReview.model_json_schema()}}}
    ).encode()
    raw = json.dumps(candidate_envelope(EMPTY.model_dump(mode="json"))).encode()
    pin = {
        "source_sha256": sha(pdf),
        "request_sha256": sha(wire),
        "response_sha256": sha(raw),
        "pages": [1],
    }
    _, diagnostics, targets, handoff = replay_stage1_fixture(pdf, wire, pin, raw)
    assert diagnostics[0]["code"] == "unreported_pages"
    assert targets[0]["page"] == 1 and not handoff["handoffs"]
    with pytest.raises(ValueError, match="differs"):
        replay_stage1_fixture(pdf, wire, pin, raw + b" ")


def test_quantity_only_observation_does_not_trigger_an_automatic_page_request():
    packet = sample([node("group", kind="group", qty=3)])
    assert targeting(packet, [PageSignal(1, False, 0, False)]) == []


def test_legacy_and_stage1_coverage_have_equivalent_continuation_targets():
    from evals.phase65r.h9_archive import adapt_target_coverage
    from evals.phase65r.h9_contract import Coverage

    first = sample([node("group", kind="group")])
    archived = adapt_target_coverage(first, {1: ["unresolved_enumeration"]})
    current, _ = admit_review(
        candidate_envelope(
            first.model_copy(
                update={
                    "coverage": [
                        Coverage(
                            page=1,
                            role="inventory",
                            completeness="uncertain",
                            depicted_count=None,
                            evidence=["loc"],
                        )
                    ]
                }
            ).model_dump(mode="json"),
        ),
        2,
    )
    signals = [PageSignal(1, False, 0, False), PageSignal(2, False, 1, False)]
    assert targeting(archived, signals) == targeting(current, signals)
    assert (targeting(current, signals)[1]["page"], targeting(current, signals)[1]["reasons"]) == (
        2,
        ["adjacent_inventory_continuation"],
    )


def test_missing_ambiguous_tags_and_unresolved_identity_require_specific_source():
    from evals.phase65r.h9_contract import Identity

    original = node("same", position="Bay A")
    other = node("untagged", position="Bay B")
    packet = sample([original, other])
    blank = PageSignal(1, False, 0, False, ("Bay C Equipment Tag: X1",))
    assert targeting(packet, [blank]) == []
    explicit = PageSignal(1, False, 0, False, ("Bay A Equipment Tag: X1",))
    assert targeting(packet, [explicit])[0]["reasons"] == ["missing_tag_with_source"]
    contentious = original.model_copy(
        update={
            "scope": "unresolved",
            "identity": [Identity(role="tag", value="X2", evidence="loc")],
        }
    )
    packet = sample([contentious, other])
    assert targeting(packet, [explicit])[0]["reasons"] == [
        "ambiguous_tag_with_source",
        "unresolved_identity_with_source",
    ]


def test_graphical_variant_keeps_production_control_and_wire_contract():
    import json

    from evals.phase65r.h9_archive import graphical_body

    original = {
        "instructions": "Separate production control",
        "input": [{"content": [{"type": "input_image", "image_url": "test"}]}],
        "text": {"format": {"name": "existing_qualified_contract"}},
    }
    control = json.dumps(original).encode()
    variant = json.loads(
        graphical_body(control, {"page": 2, "reasons": ["adjacent_inventory_continuation"]}, EMPTY)
    )
    assert json.loads(control) == original
    assert variant["text"] == original["text"]
    assert variant["input"][0]["content"][0] == original["input"][0]["content"][0]
    assert "graphical evidence" in variant["instructions"]
    assert "stated quantity" in variant["instructions"]


def test_independent_sighting_review_can_grant_extraction_candidate_with_eligibility():
    from dataclasses import replace

    from evals.phase65r.h9_promotion import SightingReview, resolve_sightings

    row = node("sighting", position=None).model_copy(update={"scope": "unresolved"})
    packet = sample([row])
    native = {1: "Independent source cross-reference"}
    witness = identity_hash(packet.evidence[0].model_dump(mode="json"))
    proof = SightingReview(
        "doc",
        identity_hash(packet.model_dump(mode="json")),
        identity_hash(row.model_dump(mode="json")),
        (witness,),
        "new",
        "loc",
        "loc",
        "occupied slot A",
        None,
        (),
        "standalone",
        None,
        None,
        ("loc",),
        ("loc",),
        "Project selection and specific slot checked.",
        ("loc",),
    )

    def run(decisions):
        return resolve_sightings("doc", packet, {"sighting"}, native, decisions=decisions)[
            "decisions"
        ]["sighting"]

    assert run({})["authority"] == "ai_proposed"
    assert run({"sighting": proof})["state"] == "extraction_candidate"
    assert run({"sighting": replace(proof, eligibility=())})["state"] == "canonical_identity_only"
    assert (
        run({"sighting": replace(proof, evidence_sha256=("changed",))})["authority"]
        == "deterministic_rejection"
    )
    assert run({"sighting": replace(proof, parent_state="member")})["state"] == "held"
    assert run({"sighting": replace(proof, position=None)})["state"] == "held"


def test_tag_and_missing_tag_metrics_do_not_count_unrecognized_equipment():
    from evals.phase65r.h9_scoring import tag_metrics

    expected = {"a": "A1", "b": None, "c": "C3", "d": "D4"}
    score = tag_metrics(
        expected,
        {"a": {None}, "b": {None}, "c": {None}},
        {"a": {"A1"}, "b": {None}, "c": {"C3", "foo"}},
    )
    assert score["baseline_printed_tag"] == score["exposed_missing_tag"] == 2
    assert score["recovered_missing_tag"] == score["targeted_tag_correct"] == 1
    assert score["targeted_competing_tags"] == 1
    assert score["baseline_correct_null"] == score["targeted_correct_null"] == 1


def test_consolidation_keeps_verified_relationships_when_no_sighting_changes():
    from evals.phase65r.h9_promotion import resolve_sightings

    matched = edge("same", "A", "B")
    parent = edge("parent", "B", "P", "physical_parent")
    packet = sample([node("A"), node("B"), node("P", kind="assembly")], [matched, parent])
    native = {1: "Independent source cross-reference"}
    reviews = {link.id: decision(packet, link) for link in (matched, parent)}
    result = resolve_sightings("doc", packet, set(), native, relationship_reviews=reviews)
    assert result["handoff"] == consolidate("doc", packet, native, reviews=reviews)
    rows = {item["id"]: item for item in result["handoff"]["handoffs"]}
    assert rows.keys() == {"A", "P"}
    assert rows["A"]["physical_parent"] == "P"


def promotion_review(packet, subject, *, disposition="new", duplicate=None, parent=None, link=None):
    from evals.phase65r.h9_promotion import SightingReview

    loc = next(item for item in packet.evidence if item.id == subject.evidence[0])
    return SightingReview(
        source_sha256="doc",
        packet_sha256=identity_hash(packet.model_dump(mode="json")),
        node_sha256=identity_hash(subject.model_dump(mode="json")),
        evidence_sha256=(identity_hash(loc.model_dump(mode="json")),),
        disposition=disposition,
        supply=loc.id,
        physical=loc.id,
        position="bay A",
        duplicate=duplicate,
        distinct_from=(),
        parent_state="member" if parent else "standalone",
        parent=parent,
        parent_link=link,
        primary=(loc.id,),
        selection=(),
        rationale="Source roles reviewed.",
        eligibility=(loc.id,),
    )


def test_new_sighting_rebinds_original_parent_without_reviving_stale_review():
    from dataclasses import replace

    from evals.phase65r.h9_promotion import resolve_sightings

    sighting = node("N").model_copy(update={"scope": "unresolved"})
    first, second = node("P", kind="assembly"), node("Q", kind="assembly")
    good = edge("parent", "N", "Q", "physical_parent")
    parent_alias = edge("same_parent", "P", "Q")
    stale = edge("stale", "N", "P", "physical_parent")
    packet = sample([sighting, first, second], [good, parent_alias, stale])
    native = {1: "Independent source cross-reference"}
    reviews = {link.id: decision(packet, link) for link in (good, parent_alias)}
    reviews[stale.id] = replace(decision(packet, stale), packet_sha256="prior packet")
    result = resolve_sightings(
        "doc",
        packet,
        {"N"},
        native,
        relationship_reviews=reviews,
        decisions={"N": promotion_review(packet, sighting, parent="Q", link=good.id)},
    )
    handoff = next(item for item in result["handoff"]["handoffs"] if item["id"] == "N")
    assert handoff["route"] == "extraction_candidate"
    assert handoff["physical_parent"] == "P"
    assert result["decisions"]["N"]["physical_parent"] == "P"
    assert result["handoff"]["relationships"] == {
        "parent": "verified_review",
        "same_parent": "verified_review",
        "stale": "focus",
    }


def test_repeated_sighting_keeps_existing_occurrence_and_verified_parent():
    from evals.phase65r.h9_promotion import resolve_sightings

    sighting = node("A").model_copy(update={"scope": "unresolved"})
    existing = node("B")
    parent = node("P", kind="assembly")
    repeated = edge("same", "A", "B")
    containment = edge("parent", "B", "P", "physical_parent")
    packet = sample([sighting, existing, parent], [repeated, containment])
    native = {1: "Independent source cross-reference"}
    reviews = {link.id: decision(packet, link) for link in (repeated, containment)}
    proof = promotion_review(
        packet,
        sighting,
        disposition="same",
        duplicate="B",
        parent="P",
        link="parent",
    )
    result = resolve_sightings(
        "doc",
        packet,
        {"A"},
        native,
        relationship_reviews=reviews,
        decisions={"A": proof},
    )
    rows = {item["id"]: item for item in result["handoff"]["handoffs"]}
    assert set(rows) == {"B", "P"}
    assert [item["id"] for item in rows["B"]["observations"]] == ["A", "B"]
    assert rows["B"]["physical_parent"] == "P"
    assert result["decisions"]["A"]["existing_occurrence"] == "B"
    assert result["decisions"]["A"]["state"] == "repeated_sighting"
    assert rows["B"]["route"] != "extraction_candidate"


def test_repeat_cannot_carry_authority_across_conflicting_verified_parents():
    from evals.phase65r.h9_promotion import resolve_sightings

    sighting = node("A").model_copy(update={"scope": "unresolved"})
    matched = edge("same", "A", "B")
    original_parent = edge("old", "B", "P", "physical_parent")
    different_parent = edge("competing", "A", "Q", "physical_parent")
    packet = sample(
        [sighting, node("B"), node("P", kind="assembly"), node("Q", kind="assembly")],
        [matched, original_parent, different_parent],
    )
    result = resolve_sightings(
        "doc",
        packet,
        {"A"},
        {1: "Independent source cross-reference"},
        relationship_reviews={link.id: decision(packet, link) for link in packet.relationships},
        decisions={
            "A": promotion_review(
                packet,
                sighting,
                disposition="same",
                duplicate="B",
                parent="Q",
                link="competing",
            )
        },
    )
    assert result["decisions"]["A"]["state"] == "held"
    assert result["handoff"]["relationships"]["same"] == "conflict"
    rows = {item["id"]: item for item in result["handoff"]["handoffs"]}
    assert rows["B"]["physical_parent"] == "P"
    assert rows["A"]["route"] == "held"


def test_graphical_context_includes_source_bound_claims_and_leaves_continuation_neutral():
    from evals.phase65r.h9_archive import graphical_context
    from evals.phase65r.h9_contract import Identity

    packet = sample(
        [
            node("A").model_copy(
                update={
                    "identity": [
                        Identity(role="tag", value="R1", evidence="loc"),
                        Identity(role="model", value="Only-Elsewhere", evidence="elsewhere"),
                    ]
                }
            ),
            node("group", kind="group", qty=42),
        ]
    ).model_copy(
        update={
            "evidence": [
                locator("loc", "Bay A equipment tag R1"),
                locator("elsewhere", "Only-Elsewhere", 3),
            ]
        }
    )
    question = graphical_context(
        {"page": 1, "reasons": ["adjacent_inventory_continuation"]}, packet
    )
    assert "adjacent_inventory_continuation" not in str(question)
    assert "occupied equipment positions" in question["recognition_questions"][0]
    prior = question["stage1_proposals_to_check"]
    assert [item["occurrence_id"] for item in prior] == ["A"]
    assert prior[0]["physical_discriminator"] == "bay A"
    assert prior[0]["identity_observations"] == [{"role": "tag", "value": "R1", "evidence": "loc"}]
    assert prior[0]["same_page_locators"][0]["literal"] == "Bay A equipment tag R1"
    assert "42" not in str(question) and "Only-Elsewhere" not in str(question)
    assert (
        graphical_context({"page": 2, "reasons": ["adjacent_inventory_continuation"]}, packet)[
            "stage1_proposals_to_check"
        ]
        == []
    )


def test_focused_pins_include_nested_identity_locators_only_on_supplied_pages():
    import json

    import pytest
    from evals.phase65r.h9_archive import admit_focused_fixture, focus_body
    from evals.phase65r.h9_contract import Identity
    from evals.phase65r.requests import sha

    child = node("A").model_copy(
        update={
            "identity": [
                Identity(role="tag", value="R1", evidence="tag_loc"),
                Identity(role="position", value="outside", evidence="elsewhere"),
            ]
        }
    )
    link = edge("parent", "A", "P", "physical_parent")
    packet = sample([child, node("P", kind="assembly")], [link]).model_copy(
        update={
            "evidence": [
                locator("loc", "Primary relationship"),
                locator("tag_loc", "Bay A equipment tag R1"),
                locator("elsewhere", "Other page", 2),
            ]
        }
    )
    content = [
        item
        for n in (1, 2)
        for item in (
            {"type": "input_text", "text": f"Original PDF page {n} of 2."},
            {"type": "input_image", "image_url": f"image-{n}"},
        )
    ]
    original = json.dumps({"input": [{"content": content}]}).encode()
    wire, pages = focus_body(original, packet, link)
    body = json.loads(wire)
    items = body["input"][0]["content"]
    context = json.loads(items[0]["text"])
    assert pages == [1] and items[1:] == content[:2]
    assert {item["id"] for item in context["source_locators"]} == {"loc", "tag_loc"}
    assert context["endpoints"][0]["identity"] == [
        {"role": "tag", "value": "R1", "evidence": "tag_loc"}
    ]
    assert context["endpoints"][0]["position"] is None

    # Even a matching digest does not admit evidence outside the pinned relationship context.
    context["endpoints"][0]["identity"].append(
        {"role": "tag", "value": "X", "evidence": "elsewhere"}
    )
    items[0]["text"] = json.dumps(context)
    bad_wire = json.dumps(body).encode()
    pdf, response = b"fixture", b"response"
    pin = {
        "source_sha256": sha(pdf),
        "request_sha256": sha(bad_wire),
        "response_sha256": sha(response),
    }
    with pytest.raises(ValueError, match="inconsistent references"):
        admit_focused_fixture(pdf, bad_wire, pin, response, packet)


def test_tag_outcomes_separate_recognition_from_all_six_tag_dispositions():
    from evals.phase65r.h9_scoring import tag_metrics

    tags = {
        "right": "T1",
        "wrong": "T2",
        "missing": "T3",
        "spurious": None,
        "null": None,
        "conflict": "T4",
        "untagged_conflict": None,
        "unrecognized": "Z",
    }
    baseline = {
        "right": {"T1"},
        "wrong": {"t2"},
        "missing": {None},
        "spurious": {"invented"},
        "null": {None},
        "conflict": {"T4", "Q"},
        "untagged_conflict": {"A", "B"},
    }
    result = tag_metrics(tags, baseline, {"missing": {"T3"}, "wrong": {"T2"}})
    assert result["baseline_tag_correct"] == result["baseline_tag_incorrect"] == 1
    assert result["baseline_missing_tag"] == result["baseline_spurious_tag"] == 1
    assert result["baseline_correct_null"] == 1 and result["baseline_competing_tags"] == 2
    assert result["baseline_printed_tag"] == 4 and result["baseline_untagged"] == 3
    assert result["exposed_missing_tag"] == result["recovered_missing_tag"] == 1
