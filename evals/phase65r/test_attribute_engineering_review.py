import pytest
from evals.phase65r.attribute_engineering_review import (
    CatalogueDecoding,
    CatalogueLookup,
    EngineeringReview,
    ProvenanceRequirement,
    compare_engineering,
    load_engineering_review,
    reviewed_reference,
    score_field,
)
from evals.phase65r.ledger import publish
from evals.phase65r.test_attribute_coverage import claim, locator, occurrence, reference, route
from evals.phase65r.test_direct_review import subject

from powerforge_extraction.identities import identity_hash


def setup_review():
    select = locator(4)
    number = claim(route(4))
    field = claim(route(3, 1), key="manufacturer").model_copy(update={"value": "Manufacturer"})
    model = claim(route(3, 1), key="model").model_copy(update={"value": "Family"})
    variant = claim(route(5, 4, 1, basis="recoverable"), key="pole_count").model_copy(
        update={"value": 3}
    )
    item = occurrence("fixture", number, field, model, variant)
    ref = reference(item).model_copy(update={"page_count": 6})
    overlay = EngineeringReview(
        frozen_identity=identity_hash(ref.model_dump()),
        lookups=[
            CatalogueLookup(
                occurrence_id=item.id,
                attribute_keys=["pole_count"],
                supplied_code=number.value,
                row_code=number.value,
                matching_rows=1,
                supplied_selection=select,
                row=locator(5),
                heading=locator(5).model_copy(update={"anchor": "Applicable heading"}),
                rationale="Use the exact catalogue row and its heading",
            )
        ],
        decodings=[
            CatalogueDecoding(
                occurrence_id=item.id,
                field=key,
                supplied_code=number.value,
                decoded_value=value,
                supplied_selection=select,
                numbering_table=locator(2),
                rationale="Decode the project code with the manufacturer's table",
            )
            for key, value in [("manufacturer", "Manufacturer"), ("model", "Family")]
        ],
        provenance=[
            ProvenanceRequirement(
                occurrence_id=item.id,
                field="pole_count",
                evidence=locator(6),
                rationale="Additional applicability qualification",
            )
        ],
    )
    return ref, overlay


def test_exact_row_changes_technical_recovery_independently_of_project_provenance():
    ref, overlay = setup_review()
    matched = {"fixture": subject("proposal", [4, 5])}
    original = ref.model_dump()
    result = compare_engineering(ref, matched, overlay)
    frozen = result["frozen"]["fixture"]["A"]
    alternative = result["alternative"]["fixture"]["A"]
    assert frozen["attributes"]["pole_count"]["status"] == "ambiguous"
    field = alternative["attributes"]["pole_count"]
    assert field["status"] == "recoverable"
    assert not field["complete_provenance"]
    assert not field["extracted_origin_supported"]
    assert field["unavailable_required_provenance"] == [locator(6).model_dump()]
    assert alternative["unavailable_project_anchors"] == frozen["unavailable_project_anchors"]
    assert ref.model_dump() == original
    changed, provenance = reviewed_reference(ref, overlay)
    pole = next(claim for claim in changed.occurrences[0].attributes if claim.key == "pole_count")
    assert score_field(pole, {4, 5, 6}, provenance[("fixture", "pole_count")])[
        "complete_provenance"
    ]
    assert changed.occurrences[0].unresolved == ref.occurrences[0].unresolved


def test_category_decoding_needs_the_numbering_table_and_project_code():
    ref, overlay = setup_review()
    changed, _ = reviewed_reference(ref, overlay)
    claims = {row.key: row for row in changed.occurrences[0].attributes}
    for key in ("manufacturer", "model"):
        assert not score_field(claims[key], {4, 5}, [])["extracted_origin_supported"]
        assert not score_field(claims[key], {2}, [])["extracted_origin_supported"]
        assert score_field(claims[key], {2, 4}, [])["extracted_origin_supported"]


@pytest.mark.parametrize(
    ("override", "problem"),
    [
        ({"row_code": "REF_ONLY_001_SUFFIX"}, "one exact row"),
        ({"matching_rows": 2}, "one exact row"),
        ({"heading": locator(3)}, "applicable catalogue heading"),
        ({"supplied_code": "OTHER"}, "exact frozen project selection"),
        ({"supplied_selection": locator(2)}, "exact frozen project selection"),
        ({"attribute_keys": ["frame_rating"]}, "cannot change the frozen denominator"),
    ],
)
def test_invalid_lookup_cannot_override_frozen_evidence(override, problem):
    ref, overlay = setup_review()
    reviewed = overlay.model_copy(
        update={"lookups": [overlay.lookups[0].model_copy(update=override)]}
    )
    with pytest.raises(ValueError, match=problem):
        reviewed_reference(ref, reviewed)


def test_private_review_fingerprint_and_unmodified_frozen_binding(tmp_path):
    ref, review = setup_review()
    private = tmp_path / "engineering.json"
    publish(
        private, {"review": review.model_dump(), "identity": identity_hash(review.model_dump())}
    )
    assert load_engineering_review(private) == review
    with pytest.raises(ValueError, match="bind the frozen"):
        reviewed_reference(ref.model_copy(update={"page_count": 7}), review)
    publish(private, {"review": review.model_dump(), "identity": "tampered"})
    with pytest.raises(ValueError, match="fingerprint"):
        load_engineering_review(private)
