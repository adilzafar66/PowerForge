from types import SimpleNamespace

import pytest
from evals.phase65r import h6_batch


def test_counts_all_pinned_inputs_before_generation_and_preserves_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(h6_batch, "private_destination", lambda path: path)
    calls = []
    requests = [
        SimpleNamespace(
            key=f"case-{i}",
            arm="targeted",
            entry={},
            wire=b"generation",
            count_wire=b"count",
            reserve=lambda count: h6_batch.Decimal(count) / 1000000,
            admit=lambda raw: {"status": "admitted"},
        )
        for i in range(2)
    ]

    def count(_):
        calls.append("count")
        return b'{"input_tokens":48001}' if len(calls) == 1 else b'{"input_tokens":300}'

    def generate(_):
        calls.append("generation")
        return b'{"status":"completed","usage":{"input_tokens":300,"output_tokens":48}}'

    rows = h6_batch.run_batch(requests, tmp_path / "run", count, generate)
    assert calls == ["count", "count", "generation"]
    assert [item["status"] for item in rows] == ["input_capacity", "admitted"]
    with pytest.raises(ValueError, match="already used"):
        h6_batch.run_batch(requests, tmp_path / "run", count, generate)


def test_count_failure_fails_closed_before_any_generation(tmp_path, monkeypatch):
    monkeypatch.setattr(h6_batch, "private_destination", lambda path: path)
    preview = SimpleNamespace(
        key="case-1",
        arm="targeted",
        entry={},
        wire=b"generation",
        count_wire=b"count",
        reserve=lambda count: h6_batch.Decimal("0.01"),
    )
    with pytest.raises(ValueError, match="before generation"):
        h6_batch.run_batch([preview], tmp_path / "run", lambda _: b"{}", lambda _: pytest.fail())


@pytest.mark.parametrize(
    "artifact", ["count-response.bin", "provider-response.bin", "admission.json"]
)
def test_offline_batch_verification_rejects_modified_receipts(tmp_path, monkeypatch, artifact):
    from evals.phase65r.h6_scoring import verify_receipts

    monkeypatch.setattr(h6_batch, "private_destination", lambda path: path)
    trial = SimpleNamespace(
        key="case-1",
        arm="targeted",
        entry={},
        wire=b"generation",
        count_wire=b"count",
        reserve=lambda _: h6_batch.Decimal("0.01"),
        admit=lambda _: {"status": "admitted", "result": {"equipment": []}},
    )
    h6_batch.run_batch(
        [trial],
        tmp_path,
        lambda _: b'{"input_tokens":300}',
        lambda _: b'{"status":"completed","usage":{"input_tokens":300,"output_tokens":48}}',
    )
    _, admissions = verify_receipts([trial], tmp_path)
    assert admissions[trial.key]["status"] == "admitted"
    path = tmp_path / trial.key / artifact
    path.write_bytes(path.read_bytes().replace(b"300", b"200").replace(b"admitted", b"invalid"))
    with pytest.raises(ValueError, match="[Rr]eceipt"):
        verify_receipts([trial], tmp_path)


def test_targeted_recognition_cannot_grant_duplicate_or_unbound_occurrence_credit():
    from evals.phase65r.h6_scoring import recognition_metrics

    from powerforge_extraction.identities import identity_hash

    observation = {
        "local_ref": "item",
        "registry_type": "LV_BREAKER",
        "tag": "M1",
        "evidence": [{"kind": "REGION"}],
    }
    request = SimpleNamespace(wire=b"request")
    receipt = {"response_sha256": "response"}
    admission = {"result": {"equipment": [observation]}}
    decision = {
        "occurrence_id": "m1",
        "observation_sha256": identity_hash(observation),
        "disposition": "match",
        "rationale": "Verified unique region and source tag.",
    }
    review = {
        "response_sha256": "response",
        "request_sha256": h6_batch.sha(request.wire),
        "rows": {"item": decision},
    }
    reference = SimpleNamespace(
        occurrences=[
            SimpleNamespace(
                id="m1", individual=True, equipment_type="LV_BREAKER", tag="M1", parent_id=None
            )
        ]
    )
    entries = [(request, receipt, admission, review)]
    assert recognition_metrics(reference, set(), entries)["LV_BREAKER"]["match"] == 1
    with pytest.raises(ValueError, match="Invalid targeted"):
        recognition_metrics(reference, {"m1"}, entries)
    observation["tag"] = "changed"
    with pytest.raises(ValueError, match="Invalid targeted"):
        recognition_metrics(reference, set(), entries)
