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
