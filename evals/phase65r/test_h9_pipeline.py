from decimal import Decimal

from evals.phase65r.h8_basis import BasisFact, BasisScope
from evals.phase65r.h9_archive import candidate_envelope, select_review_targets
from evals.phase65r.h9_contract import Association, Evidence, Node, Relationship
from evals.phase65r.h9_pipeline import (
    EMPTY,
    BasisPacket,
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


def test_focused_ai_reply_never_verifies_and_cannot_change_endpoints():
    link = edge("ask", "A", "B")
    packet = sample([node("A"), node("B"), node("C")], [link])
    response = candidate_envelope(
        {
            "relationships": [
                link.model_dump(mode="json"),
                link.model_copy(update={"id": "other", "target": "C"}).model_dump(mode="json"),
            ],
            "unresolved": [],
        }
    )
    updated, errors = apply_focus_reply(packet, response, {"ask"})
    assert len(errors) == 1
    assert len(updated.relationships) == 2
    states = consolidate("doc", updated, {1: "Independent source cross-reference"})["relationships"]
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
