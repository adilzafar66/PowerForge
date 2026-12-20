"""Offline localization and normalization regression cases."""

import pymupdf
import pytest
from evals.phase65r.experimental_normalization import normalize_labeled_quantity
from evals.phase65r.hybrid_localization import PageIndex, Reading, locate, native_index
from evals.phase65r.localization_replay import stage4_citations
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
        "evidence": [
            {
                "page": 14,
                "region": box("0.05", "0.08", "0.55", "0.08").model_dump(mode="json"),
                "whole_page_basis": None,
            }
        ],
    }


def bound_claim(raw):
    output = canonical_json({"assertions": [raw]}).encode()
    result = admit_output(output, GENERATOR, {14, 17})
    result |= {"source_sha256": "source-a", "request_identity": "approved-request"}
    return output, result, next(stage4_citations(result))


def position_index(text, *, page=14, source="source-a", y="0.1"):
    return PageIndex(
        [(reading(f"native:{page}:1", text, "0.1", y=y),)], source_sha256=source, page=page
    )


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
    output, original, citation = bound_claim(raw)
    decision = original["accepted"][0]["assertion"]
    assert decision["normalization"] == "UNRESOLVED"
    assert "UNIT_AMBIGUOUS" in decision["review_reasons"]
    before = canonical_json(original)
    correction = normalize_labeled_quantity(
        output, original, GENERATOR, citation, position_index(expression)
    )
    assert (correction and correction["canonical_value"]["value"]) == expected
    assert raw["source"]["expression"] == expression
    assert canonical_json(original) == before


@pytest.mark.parametrize("change", ["page", "source", "region", "text", "output"])
def test_unrelated_or_unbound_witness_cannot_correct_normalization(change):
    expression = "3 Ø Ratings (0.8 power factor)"
    output, original, citation = bound_claim(claim(expression))
    index = {
        "page": position_index(expression, page=17),
        "source": position_index(expression, source="source-b"),
        "region": position_index(expression, y="0.5"),
        "text": position_index("Power factor 0.8"),
        "output": position_index(expression),
    }[change]
    if change == "output":
        output += b" "
    assert normalize_labeled_quantity(output, original, GENERATOR, citation, index) is None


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


@pytest.mark.parametrize(
    ("source", "query"),
    [
        (("Resistance", "100", "mΩ"), "Resistance 100 MΩ"),
        (("Power", "10", "mW"), "Power 10 MW"),
        (("Power factor", "0.80", "%"), "Power factor 0.80"),
        ((".8", "power factor"), "8 power factor"),
    ],
)
def test_engineering_query_never_drops_case_or_markers(source, query):
    index = PageIndex([tuple(reading(str(i), text, f"0.{i + 1}") for i, text in enumerate(source))])
    assert locate(index, query).status == "unresolved"


def test_unique_value_does_not_bypass_missing_standby_context():
    index = PageIndex([row("Prime", "Rating 200", "p", "0.5")])
    assert locate(index, "Rating 200", context="Standby Rating 200").status == "unresolved"


def test_table_lexical_hit_cannot_select_first_matching_cell():
    index = PageIndex(
        [
            (
                reading("label", "DC", "0.1"),
                reading("first", "0.030", "0.3"),
                reading("second", "0.03", "0.5"),
                reading("third", "0.030", "0.6"),
                reading("fourth", "0.030", "0.7"),
            )
        ]
    )
    located = locate(index, "DC 0.030", region=box("0.1", "0.09", "0.3", "0.05"))
    assert located.selected is None
    assert located.status == "ambiguous"
    assert len(located.hits) == 4


def test_citation_cannot_be_rebound_to_another_assertion():
    from dataclasses import replace

    expression = "3 Ø Ratings (0.8 power factor)"
    output, original, citation = bound_claim(claim(expression))
    fabricated = replace(citation, index=1)
    assert (
        normalize_labeled_quantity(
            output, original, GENERATOR, fabricated, position_index(expression)
        )
        is None
    )


def test_safe_prose_notation_does_not_erase_identifier_punctuation_or_signs():
    index = PageIndex(
        [
            row("rated SPEED", "1800 rpm", "a", "0.1"),
            row("Limit", "≤ .8", "b", "0.2"),
            row("Order code", "AB2_77", "c", "0.3"),
            row("Maximum", "-10 MW", "d", "0.4"),
        ]
    )
    assert locate(index, "Rated speed 1800 rpm").selected is not None
    assert locate(index, "Limit <= 0.8").selected is not None
    assert locate(index, "Order code AB2_77").selected is not None
    assert locate(index, "Order code AB277").selected is None
    assert locate(index, "Maximum 10 MW").selected is None


def test_mutated_admitted_region_cannot_supply_unreported_normalization_evidence():
    expression = "3 Ø Ratings (0.8 power factor)"
    output, result, _ = bound_claim(claim(expression))
    region = result["accepted"][0]["assertion"]["evidence"][0]["locator"]["region"]
    region["y"] = "0.4"
    citation = next(stage4_citations(result))
    index = position_index(expression, y="0.42")
    assert normalize_labeled_quantity(output, result, GENERATOR, citation, index) is None


def test_workflow_rejects_stale_or_missing_independent_region_review():
    from evals.phase65r.hybrid_investigation import _reviewed_candidates
    from evals.phase65r.localization_replay import Citation, replay_citation

    from powerforge_extraction.identities import identity_hash

    index = PageIndex([row("Rated speed", "1800 rpm", "source", "0.2")])
    citation = Citation(0, ("evidence", 0), 8, "Rated speed 1800 rpm", "assertion_literal")
    output = replay_citation(citation, {8: index})
    run = {"citations": [output]}
    decisions = [
        {
            "locator": "0.evidence.0",
            "arm": arm,
            "verdict": "usable",
            "identity": identity_hash(output[arm]["selected"]),
        }
        for arm in ("text", "hybrid")
    ]
    _reviewed_candidates(run, decisions)
    with pytest.raises(ValueError, match="Every nominated"):
        _reviewed_candidates(run, decisions[:1])
    decisions[1]["identity"] = "stale"
    with pytest.raises(ValueError, match="stale"):
        _reviewed_candidates(run, decisions)


@pytest.mark.parametrize(
    ("label", "cells", "query"),
    [
        ("Current", ("100 A", "100 A"), "Current 100 A"),
        ("DC", ("0.030", "0.030", "s"), "DC 0.030"),
        ("Rated speed", ("1800", "1800", "rpm"), "Rated speed 1800"),
    ],
)
def test_repeated_table_cells_with_units_are_not_unique_lexical_matches(label, cells, query):
    tokens = [reading("label", label, "0.02")] + [
        reading(f"cell{i}", text, f"0.{i + 2}") for i, text in enumerate(cells)
    ]
    index = PageIndex([tokens])
    assert len(index.search(query)) == 1
    result = locate(index, query)
    assert result.status == "ambiguous"
    assert result.selected is None
    assert [hit.refs[0] for hit in result.hits] == ["cell0", "cell1"]


def test_ancillary_table_cells_do_not_hide_repeats_or_merge_prefixes():
    readings = (
        reading("label", "Resistance", "0.02"),
        reading("first", "100 MΩ", "0.15"),
        reading("note", "Cold", "0.28"),
        reading("second", "100", "0.41"),
        reading("unit", "MΩ", "0.54"),
        reading("third", "100 mΩ", "0.68"),
    )
    index = PageIndex([readings])
    # A geometric hint must leave both megaohm cells unresolved.
    result = locate(index, "Resistance 100 MΩ", region=box("0.02", "0.09", "0.25", "0.04"))
    assert result.status == "ambiguous"
    assert [hit.refs for hit in result.hits] == [("first",), ("second", "unit")]


def test_trailing_unit_column_does_not_become_part_of_either_cell_box():
    index = PageIndex(
        [
            (
                reading("label", "Rated speed", "0.02"),
                reading("first", "1800", "0.15"),
                reading("note", "Nominal", "0.28"),
                reading("second", "1800", "0.41"),
                reading("units", "rpm", "0.85"),
            )
        ]
    )
    result = locate(index, "Rated speed 1800 rpm")
    assert result.status == "ambiguous"
    assert [hit.refs for hit in result.hits] == [("first",), ("second",)]


def test_separate_missing_cell_does_not_hide_repeated_values():
    index = PageIndex(
        [
            (
                reading("label", "DC", "0.02"),
                reading("first", "0.030", "0.17"),
                reading("missing", "-", "0.38"),
                reading("second", "0.030", "0.58"),
            )
        ]
    )
    result = locate(index, "DC 0.030")
    assert result.status == "ambiguous"
    assert [hit.refs for hit in result.hits] == [("first",), ("second",)]
