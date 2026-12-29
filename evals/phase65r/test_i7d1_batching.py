from math import ceil, comb

import pytest
from evals.phase65r.i7d1_batching_benchmark import measure


@pytest.mark.parametrize("count", [50, 100, 300])
@pytest.mark.parametrize("mode", ["feasible", "oversized", "mixed"])
def test_strategy_d_full_build_scaling(count, mode):
    result = measure(count, mode)
    if mode == "feasible":
        requests = ceil(count / 4)
        expected = (requests, count - requests, 0)
    elif mode == "oversized":
        expected = (count, 0, comb(count, 2))
    else:
        # Short-context pairs fit, long-context members and larger batches do not.
        pairs = count // 4
        fallbacks = {50: 1135, 100: 4650, 300: 42075}
        expected = (count - pairs, pairs, fallbacks[count])
    assert (result["requests"], result["builds"], result["fallbacks"]) == expected
