import gzip
import json
import os
import threading
from pathlib import Path

import httpx2
import pytest
from preflight import HERE, frozen_sources, read
from screen import Screen


@pytest.fixture
def campaign_sources():
    base = os.environ.get("F1C_PRIVATE")
    sources = os.environ.get("F1C_SOURCES")
    if not base or not sources:
        pytest.skip("Private source directories required")
    base = Path(base)
    return frozen_sources(
        base, base.parent / ".f1b3-c-c-private", [Path(p) for p in sources.split(os.pathsep)]
    )[2]


def output(req, number, *, wrong=False):
    body = json.loads(req.content)
    user = json.loads(body["input"][0]["content"][0]["text"])
    task = body["text"]["format"]["name"]
    equipment = {
        "type": "BUS",
        "tag": None,
        "type_locations": [
            {"page": user["scope"][0], "region": None, "whole_page_basis": "Mock fixture"}
        ],
        "tag_locations": [],
    }
    reply = (
        {"equipment": [equipment]}
        if task.endswith("recognition")
        else {"equipment": [equipment | {"ref": "x"}], "assertions": []}
        if task.endswith("combined")
        else {"assertions": []}
    )
    return httpx2.Response(
        200,
        json={
            "id": f"resp_{number}",
            "model": "wrong" if wrong else "gpt-6-luna",
            "service_tier": "default",
            "status": "completed",
            "output": [
                {"type": "message", "content": [{"type": "output_text", "text": json.dumps(reply)}]}
            ],
            "usage": {"input_tokens": 1000, "output_tokens": 50},
        },
        headers={
            "x-request-id": f"req_{number}",
            "x-client-request-id": req.headers["x-client-request-id"],
        },
    )


def test_full_no_network_rehearsal(tmp_path, campaign_sources):
    counter = iter(range(1, 31))
    lock = threading.Lock()
    tmp_path.chmod(0o700)

    def respond(req):
        assert str(req.url) == "https://api.openai.com/v1/responses"
        with lock:
            number = next(counter)
        original = output(req, number)
        return httpx2.Response(
            200,
            content=gzip.compress(original.content),
            headers=dict(original.headers) | {"content-encoding": "gzip"},
        )

    matrix = read(HERE / "preflight.json")
    runner = Screen(matrix, tmp_path, campaign_sources, httpx2.MockTransport(respond))
    runner.run()
    assert runner.db.execute(
        "SELECT count(*),sum(reservation) FROM slots WHERE state='settled'"
    ).fetchone() == (30, 16_192_368)
    for spec in matrix["slots"]:
        slot = spec["slot"]
        rec = read(tmp_path / f"{slot:02}.json")
        assert rec["result"] is not None
        transport = read(tmp_path / f"{slot:02}.transport.json")
        assert transport["status"] == 200
        assert transport["ids"]["x-client-request-id"] == transport["client_request_id"]
        if spec["task"] == "attributes":
            assert rec["parent_hash"]
            request = read(tmp_path / f"{slot:02}.request")
            catalog = json.loads(request["input"][0]["content"][0]["text"])["attributes"]
            assert {row["equipment_type"] for row in catalog} == {"BUS"}


def test_wrong_model_latches_stop_and_keeps_provider_output(tmp_path, campaign_sources):
    tmp_path.chmod(0o700)
    matrix = read(HERE / "preflight.json")
    runner = Screen(
        matrix,
        tmp_path,
        campaign_sources,
        httpx2.MockTransport(lambda req: output(req, 1, wrong=True)),
    )
    with pytest.raises(ValueError, match="Provider identity"):
        runner.dispatch(matrix["slots"][0])
    assert (tmp_path / "01.envelope").exists()
    assert runner.db.execute("SELECT state FROM slots").fetchone() == ("reserved",)
    with pytest.raises(RuntimeError, match="Campaign stopped"):
        runner.dispatch(matrix["slots"][2])


def test_interruption_recovery_and_resume(tmp_path, campaign_sources, monkeypatch):
    from preflight import body, digest, encoded

    tmp_path.chmod(0o700)
    matrix = read(HERE / "preflight.json")
    stop = Screen(
        matrix,
        tmp_path,
        campaign_sources,
        httpx2.MockTransport(lambda req: pytest.fail("Offline setup must not dispatch")),
    )
    pins = {}
    for slot in (1, 3):
        spec = matrix["slots"][slot - 1]
        raw = encoded(body("recognition", spec["pages"], campaign_sources))
        req = httpx2.Request(
            "POST",
            "https://api.openai.com/v1/responses",
            content=raw,
            headers={"x-client-request-id": str(slot)},
        )
        original = output(req, slot)
        data = original.json()
        response_text = data["output"][0]["content"][0]["text"].encode()
        pins[slot] = dict(
            pages=spec["pages"],
            request_sha256=digest(raw),
            envelope_sha256=digest(original.content),
            output_sha256=digest(response_text),
            response_id_sha256=digest(data["id"].encode()),
            usage=data["usage"],
        )
        stop.write(f"{slot:02}.request", raw)
        stop.write(f"{slot:02}.envelope", original.content)
        with stop.db:
            stop.db.execute(
                "INSERT INTO slots VALUES (?,'reserved',?,?,NULL,NULL,NULL)",
                (slot, digest(raw), spec["reservation_microusd"]),
            )
    stop.close()
    monkeypatch.setattr(Screen, "recovery_pins", staticmethod(lambda: pins))
    with pytest.raises(ValueError, match="both recovered"):
        Screen(matrix, tmp_path, campaign_sources, mode="resume")
    recoverer = Screen(matrix, tmp_path, campaign_sources, mode="recover")
    good = (tmp_path / "03.envelope").read_bytes()
    (tmp_path / "03.envelope").write_bytes(good + b" ")
    with pytest.raises(ValueError, match="envelope differs"):
        recoverer.recover()
    assert not (tmp_path / "01.json").exists()
    (tmp_path / "03.envelope").write_bytes(good)
    records = recoverer.recover()
    assert records == recoverer.recover()
    assert all(row["duration_ms"] is None and row["start"] is None for row in records)
    recoverer.close()

    def respond(req):
        return output(req, int(req.headers["x-client-request-id"].replace("-", ""), 16))

    screen = Screen(
        matrix, tmp_path, campaign_sources, httpx2.MockTransport(respond), mode="resume"
    )
    screen.run()
    all_slots = screen.db.execute(
        "SELECT slot,state,reservation FROM slots ORDER BY slot"
    ).fetchall()
    assert len(all_slots) == 30
    assert {slot for slot, state, _ in all_slots if state == "recovered"} == {1, 3}
    assert sum(row[2] for row in all_slots) == 16_192_368
    for slot in (2, 4):
        request = read(tmp_path / f"{slot:02}.request")
        actual = json.loads(request["input"][0]["content"][0]["text"])["committed_recognition"]
        assert actual == read(tmp_path / f"{slot - 1:02}.json")["result"]["equipment"]
    assert not (tmp_path / "Simson-A.time").exists()
    assert read(tmp_path / "Simson-A.continuation.json")["prior_slots"] == [1, 3]
    screen.close()
