from dataclasses import replace

import pytest
from equivalence_e import Claim, Member, compare, partition, same_subject_union

BASE = Member(
    "document",
    "1/a",
    "LV_BREAKER",
    None,
    {"model": Claim("GBH3020"), "trip_rating": Claim(20, "A")},
    True,
    ("1/evidence-a",),
)


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ({}, {}, "ESTABLISHED"),
        ({"tag": "A"}, {"tag": "A"}, "ESTABLISHED"),
        ({"tag": "A"}, {"tag": "B"}, "DISTINCT"),
        ({"tag": "A"}, {}, "DISTINCT"),
        ({"tag": "A"}, {"tag": "A", "attributes": {"trip_rating": Claim(25, "A")}}, "CONFLICT"),
        (
            {},
            {"attributes": {"model": Claim("GBH3020"), "trip_rating": Claim(25, "A")}},
            "CONFLICT",
        ),
        (
            {},
            {"attributes": {"model": Claim("GBH3020"), "trip_rating": Claim("0.02", "kA")}},
            "ESTABLISHED",
        ),
        ({}, {"raw_unmapped": ("different literal",)}, "ESTABLISHED"),
        ({}, {"attributes": {"model": Claim("GBH3020")}}, "POSSIBLE"),
        ({"attributes": {}}, {"attributes": {}}, "POSSIBLE"),
        ({}, {"attributes": {"model": Claim("GBH3020"), "trip_rating": None}}, "POSSIBLE"),
        ({}, {"coverage_established": False}, "POSSIBLE"),
        ({}, {"document": "another"}, "DISTINCT"),
    ],
)
def test_registry_equivalence(left, right, expected):
    assert compare(replace(BASE, **left), replace(BASE, ref="2/b", **right)) == expected


def test_eligible_inferred_value_compares_like_established_extraction():
    # Review admits the inferred value before comparison. Provenance lives on the member.
    inferred = replace(BASE, ref="2/b", evidence=("2/inference-review",))
    assert compare(BASE, inferred) == "ESTABLISHED"


def test_reversible_groups_split_and_preserve_every_member_and_evidence():
    second = replace(BASE, ref="2/b", evidence=("2/evidence-b",))
    conflict = replace(BASE, ref="2/c", attributes={"trip_rating": Claim(25, "A")})
    assert partition([BASE, second, conflict], [["1/a", "2/c"]]) == ((BASE, second), (conflict,))
    with pytest.raises(ValueError, match="source-bound"):
        partition([BASE, second], [["1/a", "missing"]])


def test_complementary_pages_require_reviewed_identity_and_do_not_inherit():
    first = replace(BASE, attributes={"model": Claim("GBH3020")})
    second = replace(BASE, ref="2/b", attributes={"trip_rating": Claim(20, "A")})
    assert compare(first, second) == "POSSIBLE"
    with pytest.raises(ValueError, match="source identity"):
        same_subject_union([first, second], reviewed_identity=False)
    values, sources = same_subject_union([first, second], reviewed_identity=True)
    assert set(values) == {"model", "trip_rating"}
    assert sources == (first, second) and "trip_rating" not in first.attributes
    with pytest.raises(ValueError, match="Conflicting"):
        same_subject_union(
            [BASE, replace(second, attributes={"trip_rating": Claim(25, "A")})],
            reviewed_identity=True,
        )


def test_missing_unit_cannot_establish_quantity():
    with pytest.raises(ValueError, match="verified unit"):
        compare(BASE, replace(BASE, attributes={"trip_rating": Claim(20)}))


def test_grouping_metrics_separates_uncertain_merges_and_missed_equivalence():
    from equivalence_e import grouping_metrics

    assert grouping_metrics(
        [["a", "b"], ["c", "d"]], [["a", "b"], ["e", "f"], ["g", "h"]], [["e", "f"]]
    ) == {
        "established_pairs_recovered": 1,
        "missed_established_pairs": 1,
        "incorrect_merge_pairs": 1,
        "unresolved_merge_pairs": 1,
    }
