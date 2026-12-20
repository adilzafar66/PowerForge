import json

import pytest
from evals.phase65r import direct_review
from evals.phase65r.attribute_trial_admission import (
    AttributeResult,
    admit_output,
    admit_preview_response,
    admit_provider_response,
)
from evals.phase65r.attribute_trial_preview import prepare_previews
from evals.phase65r.direct_review import LUNA, admit_response, preflight_profile, save_preflight
from evals.phase65r.ledger import publish, read_json
from evals.phase65r.requests import sha
from evals.phase65r.test_direct_review import proposal, receipt, subject
from evals.phase65r.test_offline import pdf_path
from jsonschema import Draft202012Validator


def anchor(page=2):
    return {"page": page, "anchor": "Table 11, selected G column and rating cell"}


def extracted(**changes):
    return {
        "attribute": "interrupting_rating",
        "conditions": "At 600 Vac on the selected UL rating basis",
        "origin": "EXTRACTED",
        "value": "18000",
        "unit": "A",
        "reason": "Marked rating in the selected column",
        "evidence": [anchor()],
    } | changes


def inferred(**changes):
    return (
        extracted(
            attribute="breaker_type",
            origin="INFERRED",
            value="MCCB",
            unit=None,
            reason="Selected order code links the molded-case device family to this breaker",
        )
        | changes
    )


def unresolved(**changes):
    return (
        extracted(
            attribute="frame_rating",
            value=None,
            unit=None,
            origin="UNRESOLVED",
            reason="Marked frame group and exact order table headings conflict",
            needed_evidence="Obtain an exact-order frame rating or nameplate",
        )
        | changes
    )


def calculated(**changes):
    return (
        extracted(
            attribute="pole_count",
            value=4,
            unit=None,
            origin="CALCULATED",
            relationship="P = 120 × frequency / speed",
            reason="Rated alternator speed and frequency belong to the selected variant",
            inputs=[
                {"name": "frequency", "value": 60, "unit": "Hz", "evidence": [anchor()]},
                {"name": "speed", "value": 1800, "unit": "rpm", "evidence": [anchor(3)]},
            ],
        )
        | changes
    )


def run(items, equipment="LV_BREAKER"):
    return admit_output(json.dumps({"assertions": items}).encode(), equipment, {2, 3})


def test_preserves_source_values_units_and_unresolved_rows():
    rows = [extracted(), inferred(), unresolved()]
    Draft202012Validator(AttributeResult.model_json_schema()).validate({"assertions": rows})
    result = run(rows)
    assert result["status"] == "completed"
    assert result["accepted"] == [
        {"index": index, "assertion": row} for index, row in enumerate(rows)
    ]
    calc = run([calculated()], "SYNCHRONOUS_GENERATOR")
    assert calc["accepted"][0]["assertion"] == calculated()


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        (extracted(attribute="continuous_current_rating"), "attribute_outside_equipment_registry"),
        (extracted(attribute="pole_count", value="3", unit=None), "registry_proposal_value"),
        (extracted(attribute="pole_count", value=True, unit=None), "registry_proposal_value"),
        (extracted(value=18.0), "invalid_assertion_shape"),
        (extracted(value="1e3"), "registry_proposal_value"),
        (extracted(value="NaN"), "registry_proposal_value"),
        (extracted(unit="V"), "registry_proposal_unit"),
        (extracted(unit=None), "registry_proposal_unit_required"),
        (
            extracted(attribute="normally_closed", value="true", unit=None),
            "registry_proposal_value",
        ),
        (inferred(value="INVALID_KIND"), "registry_proposal_value"),
        (inferred(reason=anchor()["anchor"]), "inference_requires_engineering_basis"),
        (inferred(reason="unknown"), "invalid_assertion_shape"),
        (extracted(value=None), "invalid_assertion_shape"),
        (extracted(origin="anything"), "invalid_assertion_origin"),
        (extracted(evidence=[]), "invalid_assertion_shape"),
        (extracted(evidence=[anchor(0)]), "invalid_assertion_shape"),
        (extracted(evidence=[anchor(True)]), "invalid_assertion_shape"),
        (extracted(evidence=[anchor(4)]), "evidence_outside_occurrence_pages"),
        (extracted(evidence=[{"page": 2, "anchor": "page 2"}]), "invalid_assertion_shape"),
        (extracted(evidence=[{"page": 2, "anchor": "    "}]), "invalid_assertion_shape"),
        (unresolved(value=400), "invalid_assertion_shape"),
        (unresolved(unit="A"), "invalid_assertion_shape"),
        (unresolved(needed_evidence="n/a"), "invalid_assertion_shape"),
        (calculated(inputs=[]), "invalid_assertion_shape"),
        (calculated(relationship="unknown"), "invalid_assertion_shape"),
        (calculated(inputs=calculated()["inputs"][:1] * 2), "duplicate_calculation_inputs"),
        (
            calculated(
                inputs=[{"name": "speed", "value": 1800, "unit": "rpm", "evidence": [anchor(4)]}]
            ),
            "evidence_outside_occurrence_pages",
        ),
        (
            calculated(
                inputs=[{"name": "speed", "value": 1800, "unit": "volts", "evidence": [anchor(2)]}]
            ),
            "invalid_assertion_shape",
        ),
    ],
)
def test_invalid_assertion_quarantines_only_its_own_index(item, reason):
    result = run([extracted(), item])
    assert result["status"] == "partial"
    assert result["accepted"] == [{"index": 0, "assertion": extracted()}]
    assert [(row["index"], row["reason"]) for row in result["rejected"]] == [(1, reason)]


@pytest.mark.parametrize("raw", [b'{"assertions": [], "assertions": []}', b'{"assertions": [NaN]}'])
def test_invalid_json_does_not_supply_assertions(raw):
    assert admit_output(raw, "LV_BREAKER", {2})["fatal"] == "invalid_output_envelope"


@pytest.mark.parametrize(
    ("payload", "fatal"),
    [
        ({"model": LUNA, "status": "completed", "output": [None]}, "invalid_provider_output"),
        (
            {
                "model": LUNA,
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "refusal"}],
                    }
                ],
            },
            "refusal",
        ),
        ({"model": LUNA, "status": "incomplete"}, "provider_response_not_completed"),
        ({"model": "wrong-model", "status": "completed"}, "unexpected_model"),
    ],
)
def test_incomplete_and_refused_responses_cannot_supply_assertions(payload, fatal):
    result = admit_provider_response(payload, LUNA, {"equipment_type": "LV_BREAKER"}, {2})
    assert result["fatal"] == fatal and not result["accepted"]


@pytest.mark.parametrize(
    ("overrides", "fatal"),
    [
        ({"status": "incomplete"}, "provider_message_not_completed"),
        ({"status": "in_progress"}, "provider_message_not_completed"),
        ({"status": None}, "provider_message_not_completed"),
        ({"role": "user"}, "unexpected_message_role"),
        ({"role": "developer"}, "unexpected_message_role"),
        ({"role": None}, "unexpected_message_role"),
    ],
)
def test_completed_response_rejects_invalid_nested_message(overrides, fatal):
    message = {
        "type": "message",
        "status": "completed",
        "role": "assistant",
        "content": [{"type": "output_text", "text": json.dumps({"assertions": [extracted()]})}],
    }
    response = {"model": LUNA, "status": "completed", "output": [{"type": "reasoning"}, message]}
    good = admit_provider_response(response, LUNA, {"equipment_type": "LV_BREAKER"}, {2})
    assert good["accepted"][0]["assertion"] == extracted()
    for candidate in ([message | overrides], [message, (message | {"content": []} | overrides)]):
        denied = admit_provider_response(
            response | {"output": candidate}, LUNA, {"equipment_type": "LV_BREAKER"}, {2}
        )
        assert denied["fatal"] == fatal and not denied["accepted"]


@pytest.mark.parametrize("generic", ["See page 2", "See p. 2", "Page 4 of 107", "See PDF page 2."])
def test_page_only_anchors_quarantine_lone_assertion(generic):
    valid = extracted(evidence=[{"page": 2, "anchor": "Page 2, Table 11 selected G column"}])
    invalid = extracted(evidence=[{"page": 2, "anchor": generic}])
    result = run([valid, invalid])
    assert result["status"] == "partial"
    assert result["accepted"] == [{"index": 0, "assertion": valid}]
    assert [item["index"] for item in result["rejected"]] == [1]


def test_preview_arms_and_response_settlement_are_archive_bound(monkeypatch, tmp_path):
    monkeypatch.setattr(direct_review, "PRIVATE_ROOT", tmp_path)
    parent, archive = tmp_path / "parent", tmp_path / "archive"
    archive.mkdir()
    manifest = save_preflight(pdf_path(tmp_path, 4), parent, preflight_profile())
    a = subject("main", [2])
    b = subject("generator", [3], equipment_type="SYNCHRONOUS_GENERATOR")
    original = receipt(manifest, proposal(a, b), model=LUNA)
    publish(archive / "receipt.json", original)
    publish(archive / "admission.json", admit_response(manifest, original))
    publish(
        archive / "attempt.json",
        {
            "state": "recorded",
            "request_identity": manifest["request_identity"],
            "body_sha256": manifest["body_sha256"],
            "receipt_sha256": sha((archive / "receipt.json").read_bytes()),
        },
    )
    target = tmp_path / "previews"
    with pytest.raises(ValueError, match="add distinct pages"):
        prepare_previews(parent, archive, ["main"], {"main": [1]}, target)
    prepared = prepare_previews(parent, archive, ["main", "generator"], {"main": [3]}, target)
    requests = prepared["requests"]
    assert [(row["arm"], row["subject_id"], row["original_pages"]) for row in requests] == [
        ("A", "main", [2]),
        ("B", "main", [1, 2]),
        ("B", "generator", [1, 3]),
        ("B+recovery", "main", [1, 2, 3]),
    ]
    assert len({req["schema_sha256"] for req in requests}) == 1
    assert len({req["instructions_sha256"] for req in requests if req["subject_id"] == "main"}) == 1

    response = tmp_path / "response.json"
    actual = receipt(
        {"request_identity": requests[0]["body_sha256"]},
        {"assertions": [extracted(), extracted(evidence=[anchor(3)])]},
        model=LUNA,
    )
    message = actual["response"]["output"][0]
    message.update(role="assistant", status="completed")
    publish(response, actual)
    settled = tmp_path / "settled"
    result = admit_preview_response(target, 1, response, settled)
    assert result["status"] == "partial"
    assert (settled / "receipt.json").read_bytes() == response.read_bytes()
    assert read_json(settled / "admission.json") == result
    with pytest.raises(ValueError, match="does not bind"):
        admit_preview_response(target, 2, response, tmp_path / "wrong")

    message["status"] = "in_progress"
    publish(response, actual)
    blocked = tmp_path / "blocked"
    result = admit_preview_response(target, 1, response, blocked)
    assert result["fatal"] == "provider_message_not_completed"
    assert (blocked / "receipt.json").read_bytes() == response.read_bytes()

    modified = read_json(target / "manifest.json")
    modified["requests"][0]["original_pages"].append(3)
    publish(target / "manifest.json", modified)
    with pytest.raises(ValueError, match="batch binding"):
        admit_preview_response(target, 1, response, tmp_path / "tampered")
