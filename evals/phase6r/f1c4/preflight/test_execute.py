import httpx2
import pytest
from execute import run_slot
from harness import HERE, digest, load
from live_driver import Campaign


@pytest.mark.parametrize("mode", ["normal", "foreign-correlation"])
def test_actual_transport_adapter_offline(tmp_path, mode):
    matrix = HERE / "manifest.json"
    packets = load("packets.json")
    approved = digest(matrix.read_bytes())
    campaign = Campaign(matrix, tmp_path / "ledger", approved, [p["id"] for p in packets])

    def mock(request):
        attempt = request.headers["x-client-request-id"]
        return httpx2.Response(
            200,
            headers={
                "x-request-id": f"fixture-{attempt}",
                "x-client-request-id": attempt if mode == "normal" else "foreign",
            },
            json={
                "id": f"fixture-{attempt}",
                "model": "gpt-6-luna",
                "service_tier": "default",
                "status": "completed",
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
            if mode == "normal":
                for packet in packets:
                    assert (
                        run_slot(campaign, client, tmp_path, packet)["result"]["semantic_status"]
                        == "COMPLETE"
                    )
                with pytest.raises(ValueError, match="exhausted"):
                    run_slot(campaign, client, tmp_path, packets[-1])
                assert campaign.db.execute(
                    "SELECT count(*),sum(reservation) FROM dispatch"
                ).fetchone() == (
                    6,
                    3223728,
                )
            else:
                with pytest.raises(RuntimeError, match="correlation"):
                    run_slot(campaign, client, tmp_path, packets[0])
                with pytest.raises(ValueError, match="stopped"):
                    run_slot(campaign, client, tmp_path, packets[1])
                assert campaign.db.execute("SELECT state FROM dispatch").fetchone() == ("reserved",)
    finally:
        campaign.db.close()
