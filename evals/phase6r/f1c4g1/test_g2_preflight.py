import json
import os
import sqlite3
from pathlib import Path

import httpx2
import pytest
from g2_preflight import HERE, reserve_verified, verified_matrix
from live_driver import Campaign
from preflight import digest, encoded


def test_frozen_matrix_and_one_shot_no_network(tmp_path):
    private = os.environ.get("F1C_PRIVATE")
    sources = os.environ.get("F1C_SOURCES")
    if not private or not sources:
        pytest.skip("Restricted source archive required")
    private = Path(private)
    matrix_path = HERE / "g2_preflight.json"
    requests = verified_matrix(
        matrix_path,
        private,
        private.parent / ".f1b3-c-c-private",
        [Path(p) for p in sources.split(os.pathsep)],
    )
    matrix = json.loads(matrix_path.read_bytes())
    slots = [entry["slot"] for entry in matrix["slots"]]
    assert len(slots) == len(set(slots)) == 25
    assert len(matrix["documents"]["Schneider-package"]["pages"]) == 17
    ledger = tmp_path / "ledger.sqlite"
    approval = digest(matrix_path.read_bytes())
    campaign = Campaign(matrix_path, ledger, approval, slots)
    sent = []

    def mock(request):
        sent.append(digest(request.content))
        return httpx2.Response(200, json={"fixture": True})

    def submit(slot, wire, *, method="POST", endpoint=matrix["endpoint"]):
        with httpx2.Client(transport=httpx2.MockTransport(mock)) as client:
            request = client.build_request(method, endpoint, content=wire)
            reserve_verified(
                campaign,
                slot,
                request.content,
                slot,
                endpoint=str(request.url),
                method=request.method,
            )
            return client.send(request)

    first = slots[0]
    with pytest.raises(ValueError, match="order"):
        submit(slots[1], requests[slots[1]])
    with pytest.raises(ValueError, match="endpoint"):
        submit(first, requests[first], endpoint="https://offline.invalid")
    with pytest.raises(ValueError, match="receipt"):
        submit(first, requests[first] + b" ")
    payload = json.loads(requests[first])
    payload["input"][0]["content"][1:] = reversed(payload["input"][0]["content"][1:])
    with pytest.raises(ValueError, match="receipt"):
        submit(first, encoded(payload))
    assert sent == []
    assert submit(first, requests[first]).status_code == 200
    campaign.db.close()
    campaign = Campaign(matrix_path, ledger, approval, slots)
    with pytest.raises(ValueError, match="stopped"):
        submit(slots[1], requests[slots[1]])
    assert len(sent) == 1
    # Mock audit readback has completed. Settlement is never inferred from HTTP alone.
    campaign.finish(first)
    with pytest.raises(ValueError, match="order"):
        submit(first, requests[first])
    for slot in slots[1:]:
        submit(slot, requests[slot])
        campaign.finish(slot)
    campaign.db.close()
    with sqlite3.connect(ledger) as db:
        assert db.execute("SELECT count(*), sum(reservation) FROM dispatch").fetchone() == (
            25,
            13_432_200,
        )
    assert len(set(sent)) == 25
