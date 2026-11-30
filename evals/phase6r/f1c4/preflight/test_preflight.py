import os
from pathlib import Path

import httpx2
import pytest
from harness import HERE, deterministic, digest, finalize, load, reduce, score, wire
from live_driver import Campaign, response_metadata
from preflight import freeze, provider_body


def packet_named(name):
    return next(p for p in load("packets.json") if p["id"] == name)


def proposal(candidate, action, witnesses):
    return {"candidate": candidate, "action": action, "witnesses": witnesses, "basis": "Fixture"}


def test_hybrid_reducer_recovers_configuration_via_two_distinct_subject_links():
    packet = packet_named("H1")
    assert reduce(packet, deterministic(packet))["configurations"] == [
        ["o1"],
        ["o2"],
        ["o3"],
        ["o4"],
        ["o5"],
        ["o6"],
    ]
    reply = {
        "proposals": [
            proposal("i:o1:o5", "SAME", ["w7", "w5"]),
            proposal("i:o2:o6", "SAME", ["w8", "w6"]),
            proposal("i:o3:o4", "SAME", ["w3", "w4"]),
            proposal("i:o5:o6", "SAME", ["w5", "w4"]),  # foreign endpoint witness
        ]
    }
    out = reduce(packet, reply)
    assert out["physical"] == [["o1", "o5"], ["o2", "o6"], ["o3", "o4"]]
    assert out["configurations"] == [["o1", "o2"], ["o3"]]
    assert out["rejected"] == [(4, "action_or_binding")]
    assert all(r["actual"] == r["expected"] for r in score(packet, load("gold.json")["H1"], out))


def test_precedence_retains_claims_and_conflicts_without_cross_owner_use():
    packet = packet_named("H3")
    reply = {"proposals": [proposal("c:a1:a3", "COMPARABLE", ["w1"])]}
    out = reduce(packet, reply)
    row = next(r for r in out["effective"] if r["assertions"] == ["a1", "a3"])
    assert row["support"] == ["a1"] and row["precedence_alternatives"] == ["a3"]
    assert {r["id"] for r in row["retained"]} == {"a1", "a3"}
    packet["assertions"][-1]["origin"] = "EXTRACTED"
    out = reduce(packet, reply)
    assert (
        next(r for r in out["effective"] if r["assertions"] == ["a1", "a3"])["state"] == "CONFLICT"
    )
    packet["assertions"][-1]["owner"] = "o2"
    packet["assertions"][-1]["witnesses"] = ["w2"]
    out = reduce(packet, {"proposals": [proposal("c:a1:a3", "COMPARABLE", ["w1", "w2"])]})
    assert ["a1", "a3"] not in out["contexts"]


def test_duplicate_and_transitive_bridge_cannot_force_a_merge():
    packet = packet_named("H1")
    p = proposal("i:o1:o5", "SAME", ["w7", "w5"])
    q = proposal("i:o1:o6", "SAME", ["w7", "w6"])
    out = reduce(packet, {"proposals": [p, q]})
    assert all(len(group) == 1 for group in out["physical"])
    assert reduce(packet, {"proposals": [p, p]})["rejected"] == [(2, "duplicate")]


def test_frozen_inputs_and_all_six_no_network_slots(tmp_path):
    private = os.getenv("F1C_PRIVATE")
    dirs = os.getenv("F1C_SOURCES")
    if not private or not dirs:
        pytest.skip("Restricted archive and original documents required")
    manifest, baseline = freeze([Path(p) for p in dirs.split(os.pathsep)], Path(private))
    assert manifest == load("manifest.json")
    assert baseline == load("baseline.json")
    matrix_path = HERE / "manifest.json"
    slots = {p["id"]: p for p in load("packets.json")}
    campaign = Campaign(matrix_path, tmp_path / "ledger", digest(matrix_path.read_bytes()), slots)

    def mock(request):
        assert str(request.url) == manifest["endpoint"]
        slot = request.headers["x-client-request-id"]
        assert digest(request.content) == campaign.slots[slot]["body_sha256"]
        campaign.reserve(slot, slot, campaign.slots[slot]["source_sha256"], digest(request.content))
        return httpx2.Response(
            200,
            headers={"x-request-id": "mock-" + slot},
            json={
                "id": "fixture-" + slot,
                "model": manifest["model"],
                "service_tier": "default",
                "usage": {"input_tokens": 900, "output_tokens": 10},
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {"type": "output_text", "text": '{"proposals":[]}'},
                        ],
                    }
                ],
            },
        )

    try:
        with httpx2.Client(transport=httpx2.MockTransport(mock)) as client:
            for slot, packet in slots.items():
                request = wire(provider_body(packet))
                response = client.post(
                    manifest["endpoint"], content=request, headers={"x-client-request-id": slot}
                )
                output = response.json()["output"][0]["content"][0]["text"].encode()
                path = tmp_path / f"{slot}.response"
                path.write_bytes(output)
                campaign.verify_response(
                    slot, slot, response_metadata(response), digest(path.read_bytes())
                )
                result = finalize(packet, path.read_bytes())
                assert result["semantic_status"] == "COMPLETE"
                assert result["physical"] == baseline[slot]["result"]["physical"]
                campaign.finish(slot)
            with pytest.raises(ValueError, match="exhausted"):
                client.post(
                    manifest["endpoint"], content=request, headers={"x-client-request-id": slot}
                )
        assert campaign.db.execute("SELECT count(*),sum(reservation) FROM dispatch").fetchone() == (
            6,
            3223728,
        )
    finally:
        campaign.db.close()


def test_missing_or_malformed_response_completes_with_baseline():
    packet = packet_named("D2")
    fallback = reduce(packet, deterministic(packet))
    for payload, status in ((None, "UNAVAILABLE"), (b'{"proposals":false}', "INVALID_ENVELOPE")):
        result = finalize(packet, payload)
        assert result["semantic_status"] == status
        assert result["physical"] == fallback["physical"]
        assert result["record_ids"] == fallback["record_ids"]


def test_positive_inapplicability_can_close_bounded_coverage_without_optional_defaults():
    packet = packet_named("H1")
    packet["roles"]["LV_BREAKER"].append("rating_plug")
    for w in packet["witnesses"]:
        if w["id"] in {"w5", "w6", "w7", "w8"}:
            w["text"] += " Synthetic control: fixed trip, no rating plug."
    links = [
        proposal("i:o1:o5", "SAME", ["w7", "w5"]),
        proposal("i:o2:o6", "SAME", ["w8", "w6"]),
    ]
    assert reduce(packet, {"proposals": links})["configurations"] == [
        ["o1"],
        ["o2"],
        ["o3"],
        ["o4"],
    ]
    facts = [
        proposal(f"n:o{i}:rating_plug", "INAPPLICABLE", [w])
        for i, w in ((1, "w7"), (2, "w8"), (5, "w5"), (6, "w6"))
    ]
    result = finalize(packet, wire({"proposals": links + facts}))
    assert ["o1", "o2"] in result["configurations"]
