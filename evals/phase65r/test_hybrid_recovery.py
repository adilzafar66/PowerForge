"""Regression cases for the evidence recovery policies, independent of references."""

from evals.phase65r.hybrid_localization import PageIndex, Reading
from evals.phase65r.localization_replay import Citation
from evals.phase65r.stage4_hybrid_evidence import _quotation_location

from powerforge_provenance.spatial_geometry import NormalizedRegion


def positioned(*lines):
    return PageIndex(
        [
            tuple(
                Reading(
                    f"{y}:{x}",
                    text,
                    NormalizedRegion(x=str(x / 10), y=str(y / 10), width="0.08", height="0.02"),
                )
                for x, text in enumerate(line, 1)
            )
            for y, line in enumerate(lines, 1)
        ]
    )


def query(quote, context):
    return Citation(0, ("evidence", 0), 1, quote, "hybrid_literal", distinguishing_context=context)


def test_optional_context_preserves_quote_and_refuses_conflicting_context():
    index = positioned(("Prime", "Rated", "speed", "1800", "rpm"), ("Standby", "Other", "rating"))
    descriptive = query("Rated speed 1800 rpm", "Engine section headline")
    assert _quotation_location(index, descriptive, "A").selected is None
    assert _quotation_location(index, descriptive, "B").basis == "optional_context_unlocated"
    conflict = _quotation_location(
        index, query("Rated speed 1800 rpm", "Standby Other rating"), "D"
    )
    assert conflict.basis == "context_conflict"
    assert conflict.selected is None and conflict.hits


def test_short_number_requires_an_exact_distinctive_enclosure_with_units_intact():
    index = positioned(("Open", "circuit", "0.030"), ("DC", "time", "constant", "0.030"))
    citation = query("0.030", "DC time constant 0.030")
    assert _quotation_location(index, citation, "B").selected is None
    selected = _quotation_location(index, citation, "C").selected
    assert selected and selected.refs == ("2:4",)
    scaled = positioned(("DC", "time", "constant", "0.030", "%"))
    assert _quotation_location(scaled, citation, "D").selected is None


def test_repeat_in_one_enclosing_row_stays_ambiguous():
    index = positioned(("Selected", "Row", "0.030", "0.030"))
    citation = query("0.030", "Selected Row 0.030 0.030")
    result = _quotation_location(index, citation, "C")
    assert result.status == "ambiguous"
    assert result.selected is None
    assert len(result.hits) == 2
