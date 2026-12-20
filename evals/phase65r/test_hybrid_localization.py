"""Offline localization and normalization regression cases."""

import pymupdf
import pytest
from evals.phase65r.experimental_normalization import normalize_labeled_quantity
from evals.phase65r.hybrid_localization import PageIndex, Reading, locate, native_index
from evals.phase65r.stage4_contract import admit_output

from powerforge_extraction.identities import canonical_json
from powerforge_provenance.spatial_geometry import NormalizedRegion

GENERATOR = {"equipment_type": "SYNCHRONOUS_GENERATOR", "subject_id": "generator"}


def box(x, y, w="0.1", h="0.02"):
    return NormalizedRegion(x=x, y=y, width=w, height=h)


def reading(ref, text, x, y="0.1", trusted=True):
    return Reading(ref, text, box(x, y), trusted)


def row(label, value, ref, y):
    return (reading(ref + "a", label, "0.1", y), reading(ref + "b", value, "0.2", y))


def test_exact_and_contextual_localization_retain_repeated_matches():
    index = PageIndex(
        [row("Standby", "Rating 200", "s", "0.1"), row("Prime", "Rating 200", "p", "0.5")]
    )
    assert locate(index, "200").status == "unresolved"
    ambiguous = locate(index, "Rating 200")
    assert ambiguous.status == "ambiguous"
    assert len(ambiguous.hits) == 2
    result = locate(index, "Rating 200", context="Standby Rating 200")
    assert result.selected.refs == ("sb",)
    assert result.basis == "text_and_context"
    spatial = locate(index, "Rating 200", region=box("0.19", "0.49", "0.12", "0.04"))
    assert spatial.selected.refs == ("pb",)
    assert spatial.basis == "text_and_spatial_hint"
    assert locate(index, "Rating 200", region=box("0.1", "0.2")).status == "ambiguous"


def test_not_confused_by_decimal_suffixes_untrusted_tokens_or_empty_pages():
    index = PageIndex(
        [
            row("Power factor", "0.80%", "a", "0.2"),
            (reading("b", "Exact OR123", "0.2", trusted=False),),
        ]
    )
    assert locate(index, "Power factor 0.80").status == "unresolved"
    bound = PageIndex([row("Power factor", "<0.80", "c", "0.2")])
    assert locate(bound, "Power factor 0.80").status == "unresolved"
    assert locate(index, "Power factor 0.8%").status == "unresolved"
    assert locate(index, "Power factor 0.80%").status == "located"
    assert locate(index, "Exact OR123").status == "unresolved"
    assert locate(PageIndex([]), "Power factor 0.80%").status == "no_text"


def test_unique_match_can_recover_from_wrong_box_but_keeps_it_separate():
    index = PageIndex([row("Rated speed", "1800 rpm", "a", "0.2")])
    original = box("0.2", "0.6")
    result = locate(index, "Rated speed 1800 rpm", region=original)
    assert result.selected.region.y == box("0.1", "0.2").y
    assert result.basis == "unique_text"
    assert original.y != result.selected.region.y
    assert locate(index, "Rated speed 2250 rpm", region=original).status == "unresolved"


def test_rotated_pdf_uses_upright_production_transform():
    with pymupdf.open() as document:
        page = document.new_page(width=200, height=400)
        page.insert_text((20, 40), "OR123XYZ")
        page.set_rotation(90)
        index = native_index(document.tobytes(), 1)
    hit = locate(index, "OR123XYZ").selected
    assert hit.region.x > 0.8
    assert hit.region.y == box("0.1", "0.1").y


def claim(expression, value="0.8", unit=None):
    return {
        "attribute_key": "rated_power_factor",
        "owner_mode": "INDIVIDUAL",
        "owner_refs": ["generator"],
        "disposition": "SPECIFIED",
        "origin": "EXTRACTED",
        "proposal": {"value": value, "unit": unit},
        "source": {"kind": "LITERAL", "expression": expression},
        "condition": None,
        "rationale": None,
        "inputs": [],
        "evidence": [{"page": 1, "region": None, "whole_page_basis": "Ratings heading"}],
    }


@pytest.mark.parametrize(
    ("expression", "value", "unit", "expected"),
    [
        ("3 Ø Ratings (0.8 power factor)", "0.8", None, "0.8"),
        ("3-phase Ratings (80% power factor)", "80", "%", "0.80"),
        ("3 Ø Ratings (80% power factor)", "0.8", None, None),
        ("3 Ø Ratings (0.8 power factor)", "0.7", None, None),
        ("3200 Ratings (0.8 power factor)", "0.8", None, None),
        ("3 Ø Ratings (0.8–0.9 power factor)", "0.8", None, None),
        ("3 Ø Ratings (1.8 power factor)", "1.8", None, None),
        ("3 Ø Ratings (0.8 power factor / 0.9 power factor)", "0.8", None, None),
        ("3 Ø Ratings (0.8 output coefficient)", "0.8", None, None),
    ],
)
def test_normalization_preserves_scale_bounds_and_unresolved_compounds(
    expression, value, unit, expected
):
    raw = claim(expression, value, unit)
    original = admit_output(canonical_json({"assertions": [raw]}).encode(), GENERATOR, {1})
    decision = original["accepted"][0]["assertion"]
    assert decision["normalization"] == "UNRESOLVED"
    assert "UNIT_AMBIGUOUS" in decision["review_reasons"]
    witness = locate(PageIndex([(reading("p1", expression, "0.1"),)]), expression).selected
    correction = normalize_labeled_quantity(raw, decision, GENERATOR, witness)
    assert (correction and correction["canonical_value"]["value"]) == expected
    assert raw["source"]["expression"] == expression
    assert decision["canonical_value"] is None


def test_no_normalization_from_different_matched_literal():
    expression = "3 Ø Ratings (0.8 power factor)"
    raw = claim(expression)
    original = admit_output(canonical_json({"assertions": [raw]}).encode(), GENERATOR, {1})
    witness = locate(PageIndex([(reading("p1", "Power factor 0.8", "0.1"),)]), "Power factor 0.8")
    assert (
        normalize_labeled_quantity(
            raw, original["accepted"][0]["assertion"], GENERATOR, witness.selected
        )
        is None
    )


def test_table_values_keep_repeated_cells_and_retain_label_once():
    index = PageIndex(
        [
            (
                reading("label", "Negative sequence", "0.1"),
                reading("other", "0.117", "0.3"),
                reading("left", "0.14", "0.4"),
                reading("right", "0.14", "0.6"),
                reading("empty", "N/A", "0.8"),
            )
        ]
    )
    candidates = index.table_values("Negative sequence 0.14")
    assert len(candidates) == 2
    assert [pair["cell"].refs for pair in candidates] == [("left",), ("right",)]
    assert all(pair["label"].refs == ("label",) for pair in candidates)
    assert locate(index, "Negative sequence 0.14").selected is None


def test_nearby_geometry_can_rank_one_literal_but_never_tie_break_automatically():
    index = PageIndex(
        [
            (reading("first", "Maker Inc.", "0.1", "0.5"),),
            (reading("second", "Maker Inc.", "0.1", "0.8"),),
        ]
    )
    result = locate(index, "Maker Inc.", region=box("0.1", "0.518"))
    assert result.basis == "text_and_nearby_spatial_hint"
    assert result.selected.refs == ("first",)
    assert locate(index, "Maker Inc.", region=box("0.1", "0.6")).status == "ambiguous"


def test_replay_refuses_out_of_scope_and_preserves_untranscribed_calculation_input():
    from evals.phase65r.localization_replay import Citation, replay_citation

    evidence = Citation(0, ("inputs", 0, "evidence", 0), 3, "", "untranscribed_calculation_input")
    index = PageIndex([row("Rating", "200", "a", "0.1")])
    with pytest.raises(ValueError, match="unsupplied"):
        replay_citation(evidence, {2: index})
    result = replay_citation(evidence, {3: index})
    assert result["hybrid"]["status"] == "unresolved"
    assert result["original"]["path"] == evidence.path


def test_prose_parts_do_not_supply_complete_anchor_or_invent_a_region():
    from evals.phase65r.localization_replay import Citation, replay_citation

    anchor = 'Catalog cover says "Order PF123". A separate page sets the voltage.'
    evidence = Citation(0, ("evidence", 0), 3, anchor, "prose_anchor")
    replay = replay_citation(evidence, {3: PageIndex([row("Order", "PF123", "p", "0.1")])})
    assert replay["text"]["status"] == replay["hybrid"]["status"] == "unresolved"
    assert replay["quoted_fragments"][0]["result"]["status"] == "located"
    assert replay["original"]["box"] is None
