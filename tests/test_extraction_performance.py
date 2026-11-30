import pytest
from pydantic import ValidationError

from powerforge_extraction import performance


def test_failed_phase_uses_monotonic_time_and_leaves_unreached_phases_null(monkeypatch):
    values = iter((20_000_000, 24_900_000, 25_000_000, 32_000_000))
    monkeypatch.setattr(performance.time, "perf_counter_ns", lambda: next(values))
    metrics = performance.AttemptPerformance()
    token = performance.active_performance.set(metrics)
    try:
        with performance.measure("request_build"):
            pass
        with pytest.raises(ValueError), performance.measure("provider_call"):
            raise ValueError("private request")
    finally:
        performance.active_performance.reset(token)
    assert metrics.request_build_ms == 4 and metrics.provider_call_ms == 7
    assert metrics.failure_stage == "provider_call" and metrics.admission_ms is None
    with pytest.raises(ValidationError):
        performance.AttemptPerformance.model_validate({"source_text": "private request"})
    with pytest.raises(ValidationError):
        performance.AttemptPerformance(provider_call_ms=-1)
