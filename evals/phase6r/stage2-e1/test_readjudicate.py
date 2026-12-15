"""Checks for E3-R reference separation, source preservation and uncertainty."""

from copy import deepcopy

from readjudicate import DECISIONS, revise


def corpus():
    original = {}
    labels = ("A", "B", "Z")
    for case, rules in DECISIONS.items():
        page = original[case] = {"recognition": [], "arms": {}}
        for arm in labels:
            ordinals = sorted({n for a, ns, _, _, _ in rules if arm == a for n in ns})
            page["arms"][arm] = {
                "claims": [
                    {
                        "ordinal": n,
                        "origin": "INFERRED",
                        "dimensions": {"condition": "incorrect"},
                        "evidence": {"locator_verdict": "unresolved"},
                        "unsupported": "yes",
                        "reason": "first pass",
                    }
                    for n in ordinals
                ],
                "opportunities": [],
            }
    for case, arm, number, ordinal in (("D04", "B", 6, 8), ("E02", "Z", 3, 3), ("E07", "B", 1, 1)):
        claims = original[case]["arms"][arm]["claims"]
        if case != "D04":
            next(c for c in claims if c["ordinal"] == ordinal)["dimensions"] = {
                "origin": "incorrect"
            }
        original[case]["arms"][arm]["opportunities"].append(
            {
                "index": number,
                "id": f"op-{number}",
                "claims": [ordinal],
                "covered": True,
                "recall": "incorrect",
                "claim_verdicts": {str(ordinal): "incorrect"},
                "failure": "engineering_interpretation",
            }
        )
    return original


def test_reference_views_and_review_are_isolated():
    original = corpus()
    before = deepcopy(original)
    frozen, reviewed, changes, opportunities = revise(original, {"A": "A", "B": "B"})
    assert original == before
    assert frozen["D04"]["arms"]["B"]["opportunities"][0]["recall"] == "incorrect"
    assert reviewed["D04"]["arms"]["B"]["opportunities"][0]["recall"] == "correct"
    assert reviewed["E02"]["arms"]["Z"]["opportunities"][0]["recall"] == "correct"
    assert reviewed["E07"]["arms"]["B"]["opportunities"][0]["recall"] == "incorrect"
    assert {row["arm"] for row in opportunities} == {"B", "Z"}
    assert any(row.get("arm") == "Z" for row in changes)
    for case, page in original.items():
        for arm, value in page["arms"].items():
            for old, new in zip(
                value["claims"], reviewed[case]["arms"][arm]["claims"], strict=True
            ):
                assert new["evidence"] == old["evidence"]
                assert new["origin"] == old["origin"]


def test_unqualified_e05_scalars_remain_engineering_errors_without_unsupported_flag():
    _, revised, _, _ = revise(corpus(), {"A": "A", "B": "B"})
    claims = {claim["ordinal"]: claim for claim in revised["E05"]["arms"]["B"]["claims"]}
    for n in (3, 4):
        assert claims[n]["dimensions"]["condition"] == "incorrect"
        assert claims[n]["unsupported"] == "no"


def test_d03_frame_origin_and_d07_trip_derivation_are_accepted():
    original = corpus()
    for case, arm, ordinals, dimension in (
        ("D03", "B", {18}, "origin"),
        ("D07", "A", {26, 32, 38, 44}, "derivation"),
        ("D07", "B", {27, 32, 37, 43}, "derivation"),
    ):
        claims = original[case]["arms"][arm]["claims"]
        for claim in claims:
            if claim["ordinal"] in ordinals:
                claim["dimensions"] = {dimension: "unresolved"}
                claim["unsupported"] = "unresolved"

    frozen, revised, _, _ = revise(original, {"A": "A", "B": "B"})
    for view in (frozen, revised):
        frame = next(c for c in view["D03"]["arms"]["B"]["claims"] if c["ordinal"] == 18)
        assert frame["dimensions"] == {"origin": "correct", "value": "correct"}
        for arm, ordinals in (("A", {26, 32, 38, 44}), ("B", {27, 32, 37, 43})):
            claims = [c for c in view["D07"]["arms"][arm]["claims"] if c["ordinal"] in ordinals]
            assert len(claims) == 4
            for claim in claims:
                assert claim["dimensions"]["derivation"] == "correct"
                assert claim["unsupported"] == "no"
