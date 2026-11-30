import json
import os
from pathlib import Path

import httpx2
import pytest
from g2_execute import run_slot
from g2r import HERE, MATRIX, SLOT, derive
from live_driver import Campaign
from preflight import digest, read


def test_exact_prompt_only_and_one_shot(tmp_path):
    private = os.getenv("F1C_PRIVATE")
    if not private:
        pytest.skip("Restricted G2 audit directory required")
    original = (Path(private) / "f1c4-g2" / "08.request").read_bytes()
    matrix, wire = derive(original)
    assert matrix == read(MATRIX)
    a, b = map(json.loads, (original, wire))
    assert b.pop("instructions") == (HERE / "g2r-prompt.txt").read_bytes().decode()
    assert a.pop("instructions")
    assert a == b
    with pytest.raises(ValueError, match="frozen pin"):
        derive(original + b" ")
    calls = []

    def mock(request):
        assert request.content == wire
        calls.append(request)
        return httpx2.Response(
            200,
            headers={"x-request-id": "mock-g2r"},
            json={
                "id": "mock",
                "model": matrix["model"],
                "service_tier": "default",
                "usage": {"input_tokens": 60000, "output_tokens": 10},
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {"type": "output_text", "text": '{"equipment":[]}'},
                        ],
                    }
                ],
            },
        )

    ledger = tmp_path / "ledger.sqlite"
    campaign = Campaign(MATRIX, ledger, digest(MATRIX.read_bytes()), [SLOT])
    try:
        with httpx2.Client(transport=httpx2.MockTransport(mock)) as client:
            result = run_slot(campaign, client, tmp_path, SLOT, wire)
            assert result["result"]["equipment"] == []
            with pytest.raises(ValueError, match="exhausted"):
                run_slot(campaign, client, tmp_path, SLOT, wire)
        assert campaign.db.execute("SELECT reservation,state FROM dispatch").fetchall() == [
            (537288, "settled"),
        ]
        assert len(calls) == 1
    finally:
        campaign.db.close()
