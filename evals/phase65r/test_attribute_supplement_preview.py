import pytest
from evals.phase65r import direct_review
from evals.phase65r.attribute_supplement_preview import (
    SUPPLEMENT_PROFILE,
    Supplement,
    prepare_supplement_previews,
    supplement_body,
    verified_baseline,
)
from evals.phase65r.attribute_trial_admission import admit_preview_response
from evals.phase65r.attribute_trial_preview import build_preview, prepare_previews
from evals.phase65r.direct_review import LUNA, admit_response, preflight_profile, save_preflight
from evals.phase65r.ledger import publish, read_json
from evals.phase65r.requests import sha
from evals.phase65r.test_direct_review import proposal, receipt, subject
from evals.phase65r.test_offline import pdf_path

from powerforge_extraction.identities import canonical_json, identity_hash


@pytest.fixture
def reviewed_trial(monkeypatch, tmp_path):
    monkeypatch.setattr(direct_review, "PRIVATE_ROOT", tmp_path)
    preflight, archive = tmp_path / "review", tmp_path / "archive"
    archive.mkdir()
    manifest = save_preflight(pdf_path(tmp_path, 5), preflight, preflight_profile())
    equipment = subject("one", [3])
    raw = receipt(manifest, proposal(equipment), model=LUNA)
    publish(archive / "receipt.json", raw)
    admitted = admit_response(manifest, raw)
    publish(archive / "admission.json", admitted)
    publish(
        archive / "attempt.json",
        {
            "state": "recorded",
            "request_identity": manifest["request_identity"],
            "body_sha256": manifest["body_sha256"],
            "receipt_sha256": sha((archive / "receipt.json").read_bytes()),
        },
    )
    previews, result = tmp_path / "previews", tmp_path / "result"
    base = prepare_previews(preflight, archive, ["one"], {}, previews)
    response = receipt(
        {"request_identity": base["requests"][0]["body_sha256"]},
        {"assertions": []},
        model=LUNA,
    )
    response["response"]["output"][0].update(role="assistant", status="completed")
    path = tmp_path / "receipt.json"
    publish(path, response)
    result.mkdir()
    publish(result / "provider-response.bin", response["response"])
    publish(
        result / "attempt.json",
        {
            "state": "recorded",
            "request_body_sha256": response["request_identity"],
            "response_sha256": sha((result / "provider-response.bin").read_bytes()),
            "latency_ms": 123,
            "usage": response["response"]["usage"],
            "price_estimate_usd": "0.001",
        },
    )
    admitted_trial = admit_preview_response(previews, 1, path, result / "settlement")
    assert admitted_trial["status"] == "completed"
    return preflight, archive, manifest, equipment, Supplement(previews, 1, result, 2)


def test_archive_bound_one_page_addition_verifies_same_prompt_and_contract(
    reviewed_trial, tmp_path
):
    preflight, archive, _, _, spec = reviewed_trial
    original_path = spec.baseline_previews / "request-01.json"
    original_wire = original_path.read_bytes()
    original = read_json(original_path)
    out = tmp_path / "supplement"
    result = prepare_supplement_previews(preflight, archive, [spec], out)
    updated = read_json(out / "request-01.json")
    (entry,) = result["requests"]
    assert entry["original_pages"] == [1, 2, 3]
    assert entry["baseline"]["pages"] == [1, 3]
    assert entry["additional_page"] == 2
    assert entry["baseline"]["max_output_tokens"] == 8192
    assert updated["max_output_tokens"] == SUPPLEMENT_PROFILE.output_limit == 32768
    assert {key for key in updated if updated[key] != original[key]} == {
        "input",
        "max_output_tokens",
    }
    assert original_path.read_bytes() == original_wire
    original_archive = read_json(preflight / "request.json")["input"][0]["content"]
    assert updated["input"][0]["content"] == original["input"][0]["content"][:3] + (
        original_archive[3:5] + original["input"][0]["content"][3:]
    )
    assert sha((out / "request-01.json").read_bytes()) == entry["body_sha256"]
    assert result["reservation_at_verified_gates_usd"] == "0.020384"
    assert result["generation_attempts"] == result["proposed_count_attempts"] == 1
    assert result["requires_live_approval"] and result["automatic_retries"] == 0
    assert prepare_supplement_previews(preflight, archive, [spec], tmp_path / "repeat") == result
    assert (tmp_path / "repeat/request-01.json").read_bytes() == (
        out / "request-01.json"
    ).read_bytes()


def test_supplement_rejects_prompt_or_existing_page_changes(reviewed_trial):
    preflight, _, manifest, equipment, spec = reviewed_trial
    body = read_json(preflight / "request.json")
    baseline = read_json(spec.baseline_previews / "request-01.json")
    with pytest.raises(ValueError, match="would change archived"):
        supplement_body(
            body, manifest, equipment, baseline | {"instructions": "Changed"}, [1, 3], 2
        )
    with pytest.raises(ValueError, match="one distinct"):
        supplement_body(body, manifest, equipment, baseline, [1, 3], 3)
    with pytest.raises(ValueError, match="Invalid request page scope"):
        supplement_body(body, manifest, equipment, baseline, [1, 3], 6)


def test_supplement_rejects_changed_baseline_bytes_or_receipt(reviewed_trial, tmp_path):
    preflight, archive, manifest, _, spec = reviewed_trial
    stored = read_json(spec.baseline_previews / "manifest.json")
    body_path = spec.baseline_previews / "request-01.json"
    original = body_path.read_bytes()
    body_path.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="request body fingerprint"):
        verified_baseline(spec, manifest, stored["parent_proposal_identity"])
    body_path.write_bytes(original)
    bad_receipt = spec.baseline_result / "settlement/receipt.json"
    bad_receipt.write_bytes(bad_receipt.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="result fingerprint"):
        prepare_supplement_previews(preflight, archive, [spec], tmp_path / "blocked")


def test_supplement_regenerates_offline_request_for_same_raised_generator_cap(reviewed_trial):
    preflight, _, manifest, equipment, _ = reviewed_trial
    original = read_json(preflight / "request.json")
    baseline, _ = build_preview(original, manifest, equipment, {1, 3})
    raised = baseline | {"max_output_tokens": 32768}
    wire, entry = supplement_body(original, manifest, equipment, raised, [1, 3], 2)
    expected, _ = build_preview(original, manifest, equipment, {1, 2, 3})
    assert wire == canonical_json(expected | {"max_output_tokens": 32768}).encode()
    assert entry["schema_sha256"] == identity_hash(raised["text"]["format"]["schema"])
