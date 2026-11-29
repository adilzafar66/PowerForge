import json

import pytest
from evidence_c import coordinates, evaluate_evidence, exposed_readings
from investigation_a import digest

HEADER = "Positioned readings. Coordinates are normalized page x, y, width, height."
REGION = {"kind": "REGION", "region": {"x": "0.1", "y": "0.2", "width": "0.3", "height": "0.4"}}
READING = {"kind": "READING", "reading_ref": "q1"}
PAGE = {"kind": "PAGE", "basis": "Information is distributed across the sheet."}


@pytest.mark.parametrize(
    ("key", "bad"), [("x", 0.1), ("width", "0"), ("height", "1"), ("y", "NaN")]
)
def test_normalized_wire_boxes(key, bad):
    assert coordinates(REGION["region"]) is not None
    assert coordinates(REGION["region"] | {key: bad}) is None


def test_frozen_reading_ids_and_geometry():
    text = HEADER + '\nq1 [0.1,0.2,0.3,0.4] "bus"\nq2 [unpositioned] "tag"'
    assert exposed_readings(text, digest(text.encode())) == {"q1": True, "q2": False}
    with pytest.raises(ValueError, match="frozen projection"):
        exposed_readings(text, "different")


def score(
    types,
    tags,
    type_verdicts,
    tag_verdicts,
    *,
    arm="C3",
    readings=None,
    tag_collective="INSUFFICIENT",
):
    raw = json.dumps(
        {
            "equipment": [
                {
                    "type": "BUS",
                    "tag": "P1",
                    "type_locations": types,
                    "tag_locations": tags,
                }
            ]
        }
    ).encode()
    sha = digest(raw)
    review = {
        "output_sha256": sha,
        "observations": [
            {
                "anchor": "panel",
                "semantic_classification": "CORRECT",
                "type_locations": type_verdicts,
                "tag_locations": tag_verdicts,
                "collective": {"type_locations": "SUFFICIENT", "tag_locations": tag_collective},
            }
        ],
    }
    return evaluate_evidence(
        raw,
        review,
        {"panel": ("BUS", "P1"), "breaker": ("LV_BREAKER", None)},
        {},
        {"BUS", "LV_BREAKER"},
        readings or {},
        sha,
        arm=arm,
    )


def test_evidence_quality_does_not_change_semantic_recall():
    actual = score([READING, REGION, PAGE], [], ["OCCURRENCE", "WRONG_OCCURRENCE", "CONTEXT"], [])
    assert actual["quality"]["supplied_detected"] == 1
    assert actual["registry_type_correct_supplied"] == 1
    evidence = actual["evidence"]
    assert evidence["type_locations"] == {
        "expected_occurrences": 1,
        "invalid_reference": 1,
        "wrong_occurrence": 1,
        "justified_page": 1,
        "supported_occurrences": 1,
        "occurrence_specific": 0,
        "collectively_sufficient": 1,
        "sufficient_and_occurrence_specific": 0,
        "missed_occurrences": 1,
    }
    assert evidence["tag_locations"]["missing"] == 1


def test_only_positioned_exposed_c4_readings_can_localize():
    actual = score(
        [READING], [REGION], ["OCCURRENCE"], ["UNSUPPORTED"], arm="C4", readings={"q1": True}
    )
    assert actual["evidence"]["type_locations"]["occurrence_specific"] == 1
    assert actual["evidence"]["tag_locations"]["supported_occurrences"] == 0
    with pytest.raises(ValueError, match="Unpositioned"):
        score([READING], [], ["OCCURRENCE"], [], arm="C4", readings={"q1": False})
    with pytest.raises(ValueError, match="Whole-page"):
        score([PAGE], [], ["OCCURRENCE"], [])


def test_valid_tag_fragment_requires_collective_review():
    partial = score(
        [REGION],
        [READING],
        ["OCCURRENCE"],
        ["OCCURRENCE"],
        arm="C4",
        readings={"q1": True, "q2": True},
    )
    tag = partial["evidence"]["tag_locations"]
    assert tag["supported_occurrences"] == 1
    assert tag["collectively_sufficient"] == 0
    full = score(
        [REGION],
        [READING, READING | {"reading_ref": "q2"}],
        ["OCCURRENCE"],
        ["OCCURRENCE", "OCCURRENCE"],
        arm="C4",
        readings={"q1": True, "q2": True},
        tag_collective="SUFFICIENT",
    )
    assert full["evidence"]["tag_locations"]["collectively_sufficient"] == 1


def test_collective_review_cannot_credit_ineligible_citations():
    with pytest.raises(ValueError, match="eligible supporting citation"):
        score([REGION], [READING], ["OCCURRENCE"], ["OCCURRENCE"], tag_collective="SUFFICIENT")


def test_export_keeps_malformed_attempt_and_fails_closed_on_tampering(tmp_path, monkeypatch):
    import sqlite3

    import evidence_c
    import summarize_a
    from investigation_a import revised_gold

    original, _, gold_sha = revised_gold()
    doc = next(doc for doc in original.development if doc.pdf.startswith("schneider-"))
    name = doc.pdf.removesuffix(".pdf")
    approved = {
        "version": "f1b3-c-b-preflight-v1",
        "gold_sha256": gold_sha,
        "pdf": doc.pdf,
        "pdf_page": 1,
        "order": ["C3", "C4"],
        "requests": {arm: {"body_sha256": arm, "body_bytes": 10} for arm in ("C3", "C4")},
    }
    approved["requests"]["C4"]["source_projection_sha256"] = digest(HEADER.encode())
    (tmp_path / "c-b-preflight.json").write_text(json.dumps(approved))
    (tmp_path / f"{name}-C4.json").write_text(
        json.dumps({"input": [{"content": [{"text": HEADER}]}]})
    )
    monkeypatch.setattr(summarize_a, "HERE", tmp_path)
    monkeypatch.setattr(evidence_c, "preflight", lambda _: approved)
    good = b'{"equipment":[]}'
    review = {f"{name}/1/C4": {"output_sha256": digest(good), "observations": []}}
    adjudication = tmp_path / "c-b-adjudication.json"
    adjudication.write_text(json.dumps({"slots": review}))
    with sqlite3.connect(tmp_path / "dispatches.sqlite3") as db:
        db.execute("CREATE TABLE dispatches (slot, work_unit, digest, reserved, result)")
        for arm, raw in [("C3", b"{"), ("C4", good)]:
            (tmp_path / f"{arm}.response").write_bytes(raw)
            audit = {"sha256": digest(raw), "size": len(raw), "expires_at": "2999-01-01T00:00:00Z"}
            db.execute(
                "INSERT INTO dispatches VALUES (?, ?, ?, ?, ?)",
                (f"{name}/1/{arm}", arm, arm, 0, json.dumps({"state": "CAPTURED", "audit": audit})),
            )
    result = summarize_a.summarize(tmp_path, "c-b", bundle=tmp_path)["attempts"]
    assert [row["state"] for row in result] == ["ADMISSION_FAILED", "ADMITTED"]
    assert [row["expected_supplied"] for row in result] == [9, 9]
    assert result[0]["admission_reason"] == "INVALID_JSON"
    review[f"{name}/1/C4"]["observations"] = [{}]
    adjudication.write_text(json.dumps({"slots": review}))
    with pytest.raises(ValueError, match="Adjudication observation count"):
        summarize_a.summarize(tmp_path, "c-b", bundle=tmp_path)
    (tmp_path / "C3.response").write_bytes(b"}")
    with pytest.raises(ValueError, match="fails its audit receipt"):
        summarize_a.summarize(tmp_path, "c-b", bundle=tmp_path)
