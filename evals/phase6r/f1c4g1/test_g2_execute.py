import json

import httpx2
import pytest
from g2_execute import run_slot
from g2_preflight import HERE
from live_driver import Campaign
from preflight import digest, encoded

PAGE = "p1"
PNG = b"x"
WIRE = encoded(
    {
        "input": [
            {
                "content": [
                    {},
                    {"type": "input_text", "text": PAGE},
                    {
                        "type": "input_image",
                        "detail": "high",
                        "image_url": "data:image/png;base64,eA==",
                    },
                ]
            }
        ]
    }
)


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "integer_limit",
        "correlation",
        "throttle",
        "association",
        "incomplete",
        "refused",
        "usage_missing",
    ],
)
def test_g2_transport_audit_admission_and_settlement(tmp_path, fault):
    matrix = json.loads((HERE / "g2_preflight.json").read_bytes())
    doc = {"pages": [{"id": PAGE, "image_sha256": digest(PNG)}]}
    slot = "fixture"
    matrix.update(
        manifest_sha256={},
        max_paid_admissions=1,
        documents={"doc": doc},
        slots=[
            {
                "slot": slot,
                "document": "doc",
                "arm": "global",
                "pages": [PAGE],
                "manifest_sha256": digest(encoded(doc)),
                "body_sha256": digest(WIRE),
            }
        ],
    )
    p = tmp_path / "matrix.json"
    p.write_bytes(encoded(matrix))
    campaign = Campaign(p, tmp_path / "ledger", digest(p.read_bytes()), [slot])

    def respond(request):
        association = "foreign" if fault == "association" else PAGE
        output = encoded(
            {
                "equipment": [
                    {
                        "tag": None,
                        "type": "BUS",
                        "relevant_pages": [association],
                        "type_locations": [],
                        "tag_locations": [
                            {"page": PAGE, "region": None, "whole_page_basis": "fixture"}
                        ],
                    }
                ]
            }
        ).decode()
        part = {"type": "output_text", "text": output}
        if fault == "refused":
            part = {"type": "refusal", "refusal": "fixture"}
        return httpx2.Response(
            429 if fault == "throttle" else 200,
            headers={
                "x-request-id": "req_fixture",
                "x-client-request-id": (
                    "foreign" if fault == "correlation" else request.headers["x-client-request-id"]
                ),
            },
            json={
                "id": "resp_fixture",
                "model": matrix["model"],
                "service_tier": "default",
                "status": "incomplete" if fault == "incomplete" else "completed",
                "incomplete_details": {"reason": "max_output_tokens"},
                "usage": {
                    "input_tokens": 1050001 if fault == "integer_limit" else 10,
                    "output_tokens": None if fault == "usage_missing" else 20,
                },
                "output": [{"type": "message", "content": [part]}],
            },
        )

    with httpx2.Client(transport=httpx2.MockTransport(respond)) as client:
        if fault in {"integer_limit", "correlation", "throttle", "usage_missing"}:
            with pytest.raises((ValueError, RuntimeError)):
                run_slot(campaign, client, tmp_path, slot, WIRE)
            assert not (tmp_path / "01.result").exists()
            assert (tmp_path / "01.envelope").exists()
            expected_state = "reserved"
        else:
            record = run_slot(campaign, client, tmp_path, slot, WIRE)
            assert (
                record["issue"]
                == {
                    None: None,
                    "association": "INVALID_ASSOCIATION",
                    "incomplete": "OUTPUT_CAPACITY",
                    "refused": "REFUSED",
                }[fault]
            )
            if fault is None:
                assert record["result"]["equipment"][0]["tag_locations"] == []
                assert any(d["reason"] == "Null tag" for d in record["result"]["diagnostics"])
            expected_state = "settled"
        assert campaign.db.execute("SELECT state FROM dispatch").fetchone() == (expected_state,)
        with pytest.raises(ValueError):
            run_slot(campaign, client, tmp_path, slot, WIRE)
    campaign.db.close()
