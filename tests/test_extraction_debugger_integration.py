"""Exercise the debugger against a genuinely published, synthetic partial result."""

import importlib
import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from powerforge_ai.extraction import AttributeOutput, ExecutionUsage
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.stage_execution import FakeExtractionProvider
from test_direct_extraction import confirm
from test_extraction_operations import admitted_page, canonical_attribute, new_source
from test_extraction_operations import operation_context as operation_context

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("timeout, direct", [(False, False), (True, False), (False, True)])
def test_debugger_partial_attempt_comparison_and_exact_export(
    operation_context, monkeypatch, timeout, direct
):
    from types import SimpleNamespace

    import openai

    from extraction_worker.openai_extraction import OpenAIExtractionProvider

    ctx = operation_context
    if timeout:
        ctx["settings"].extraction_use_fake_provider = False
    source = new_source(ctx, "siemens-pattern-fixture.pdf")
    if direct:
        confirm(ctx, source)
    _, run_id, units = admitted_page(ctx, source)
    store = InMemoryObjectStorage()
    original = recognition_original = None

    class Provider:
        def execute(self, request):
            nonlocal original, recognition_original
            if request.stage == "EQUIPMENT_RECOGNITION":
                response = FakeExtractionProvider("success").execute(request)
                recognition_original = response.output_text
                return response
            payload = {
                "assertions": [
                    canonical_attribute(
                        attribute_key="primary_connection",
                        source=None if i == 24 else {"kind": "LITERAL", "expression": "Wye"},
                        proposal={"value": "WYE", "unit": None},
                    )
                    for i in range(26)
                ]
            }
            payload["assertions"][1] = canonical_attribute(
                proposal={"value": "600.00", "unit": "V"},
                source={"kind": "LITERAL", "expression": "600 V (0.600 kV)"},
            )
            payload["assertions"][2] = canonical_attribute(
                proposal={"value": 9007199254740993, "unit": "V"},
                source={"kind": "LITERAL", "expression": "9007199254740993 V"},
            )
            if direct:
                ref = json.loads(request.text)["confirmed_equipment"]["local_ref"]
                for assertion in payload["assertions"]:
                    assertion["owner_refs"] = [ref]
                payload["equipment_tag"] = None
                payload["discrepancies"] = [
                    {"kind": "AMBIGUOUS_OWNERSHIP", "detail": "Ambiguous option", "evidence": []}
                ]
            original = (" " + json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode()
            return AttributeOutput(
                original, ExecutionUsage(input_tokens=100, output_tokens=50), request
            )

    def timeout_call(*_args, **_kwargs):
        import httpx

        raise openai.APITimeoutError(
            request=httpx.Request("POST", "https://api.openai.com/v1/responses")
        )

    for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
        if stage not in units:
            continue
        assert execute_unit(
            units[stage],
            sessionmaker(ctx["factory"].kw["bind"], autoflush=True)
            if timeout and stage == "ATTRIBUTE_EXTRACTION"
            else ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda claim: (
                OpenAIExtractionProvider(
                    ctx["settings"],
                    claim.profile,
                    SimpleNamespace(post=timeout_call),
                )
                if timeout and claim.unit_key.startswith("ATTRIBUTE_EXTRACTION:")
                else Provider()
            ),
            audit_storage=store,
        )

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "tools/extraction-debugger")
    )
    debugger = importlib.import_module("app")
    role = f"debugger_test_{uuid4().hex}"
    with ctx["factory"].begin() as db:
        engine = db.get_bind()
        db.execute(text(f"CREATE ROLE {role} LOGIN"))
        grant_path = Path(debugger.__file__).with_name("grant-operator.sql")
        quote = engine.dialect.identifier_preparer.quote_identifier
        grants = (
            grant_path.read_text()
            .replace(':"DBNAME"', quote(db.scalar(text("SELECT current_database()"))))
            .replace(':"debugger_operator"', quote(role))
        )
        db.connection().exec_driver_sql(grants)
    reader = create_engine(engine.url.set(username=role, password=None))
    try:
        secret = "test-only-operator-login-secret"
        client = TestClient(
            debugger.create_app(secret, reader, store),
            base_url=debugger.ORIGIN,
            client=("127.0.0.1", 31415),
        )
        assert client.get(f"/api/attempts/{units['ATTRIBUTE_EXTRACTION']}").status_code == 401
        headers = {"Origin": debugger.ORIGIN, "X-Debugger-Request": "1"}
        assert (
            client.post("/api/login", headers=headers, json={"secret": secret}).status_code == 204
        )
        attempt = units["ATTRIBUTE_EXTRACTION"]
        if timeout:
            recognition = units["EQUIPMENT_RECOGNITION"]
            recognition_detail = client.get(f"/api/attempts/{recognition}").json()
            assert recognition_detail["attempt"]["stage"] == "EQUIPMENT_RECOGNITION"
            assert recognition_detail["attempt"]["received"] is None
            assert recognition_detail["validated"]["equipment"]
            assert recognition_detail["request_sha256"]
            assert recognition_detail["performance"]["queue_wait_ms"] >= 0
            assert (
                client.post(f"/api/attempts/{recognition}/original", headers=headers).content
                == recognition_original
            )
            reply = client.get(
                "/api/attempts", params={"identity": str(run_id), "status": "FAILED"}
            )
            assert reply.status_code == 200
            assert [row["attempt_id"] for row in reply.json()["items"]] == [str(attempt)]
            result = client.get(f"/api/attempts/{attempt}").json()
            assert result["attempt"]["input_tokens"] is None
            assert result["attempt"]["retained"] is None
            assert result["validated"] is None and result["candidates"] == []
            assert result["performance"]["provider_call_ms"] >= 0
            assert result["performance"]["response_status"] == "timeout"
            assert result["requested_reasoning_effort"] == "medium"
            assert result["performance"]["failure_stage"] == "provider_call"
            assert result["performance"]["request"]["body_bytes"] > 0
            assert result["performance"]["reasoning_tokens"] is None
            assert (
                client.post(f"/api/attempts/{attempt}/original", headers=headers).status_code == 404
            )
            return
        reply = client.get(
            "/api/attempts",
            params={
                "identity": str(run_id),
                "validation": "partial",
                "status": "COMPLETED",
                "retention": "true",
                "limit": 1,
            },
        )
        assert reply.status_code == 200, reply.text
        assert reply.json()["items"][0]["attempt_id"] == str(attempt)
        assert reply.json()["next_cursor"] is None
        assert (
            client.get(
                "/api/attempts",
                params={
                    "identity": str(run_id),
                    "cursor": str(attempt),
                    "stage": "ATTRIBUTE_EXTRACTION",
                },
            ).json()["items"]
            == []
        )
        assert (
            client.get(
                "/api/attempts", params={"identity": str(attempt), "retention": False}
            ).json()["items"]
            == []
        )
        detail = client.get(f"/api/attempts/{attempt}").json()
        assert detail["performance"]["version"] == 2
        assert detail["performance"]["attempt_total_ms"] >= detail["performance"]["admission_ms"]
        assert detail["performance"]["provider_call_ms"] is None
        assert detail["attempt"]["published"] == 25
        assert detail["rejections"][0]["index"] == 24
        assert detail["validated"]["assertions"][24]["local_ref"] == "attribute-26"
        assert detail["candidates"][24]["local_ref"] == "attribute-26"
        assert detail["candidates"][24]["normalized_value"] == "WYE"
        assert detail["candidates"][24]["proposed_value"] == "WYE"
        expected_owner = detail["confirmed_equipment"]["id"] if direct else "equipment-1"
        assert detail["candidates"][24]["proposed_owners"][0]["local_ref"] == expected_owner
        if direct:
            assert detail["confirmed_equipment"]["decision"]["tag"] == "Confirmed TX"
            assert detail["validated"]["discrepancies"][0]["kind"] == "AMBIGUOUS_OWNERSHIP"
        assert detail["candidates"][1]["proposed_value"] == "600.00"
        assert detail["candidates"][1]["proposed_unit"] == "V"
        assert detail["candidates"][2]["proposed_value"] == 9007199254740993
        assert type(detail["candidates"][2]["proposed_value"]) is int
        assert "object_key" not in json.dumps(detail)
        for action in ("original", "export"):
            reply = client.post(f"/api/attempts/{attempt}/{action}", headers=headers)
            assert reply.content == original
        assert (
            reply.headers["Content-Disposition"]
            == f'attachment; filename="extraction-{attempt}.json"'
        )
        with engine.connect() as db:
            reads = (
                db.execute(
                    text("""
                SELECT operator_name FROM extraction_response_audit_reads WHERE work_unit_id=:id
            """),
                    {"id": attempt},
                )
                .scalars()
                .all()
            )
            assert reads == [role, role]
        from powerforge_extraction.response_audit import ResponseAudit

        with ctx["factory"]() as session:
            key = session.get(ResponseAudit, attempt).object_key
        store.delete(key)
        missing = client.post(f"/api/attempts/{attempt}/original", headers=headers)
        assert missing.status_code == 404 and missing.json()["detail"] == "object_missing"
        from io import BytesIO

        store.put(key, BytesIO(b"X" * len(original)), len(original), "application/json")
        corrupted = client.post(f"/api/attempts/{attempt}/export", headers=headers)
        assert corrupted.status_code == 409 and corrupted.json()["detail"] == "integrity_failed"
        with engine.connect() as db:
            assert (
                db.scalar(
                    text("""
                SELECT count(*) FROM extraction_response_audit_reads WHERE work_unit_id=:id
            """),
                    {"id": attempt},
                )
                == 2
            )
        with reader.begin() as db:
            with pytest.raises(Exception, match="permission denied"):
                db.execute(text("DELETE FROM extraction_candidates WHERE false"))
        with reader.begin() as db:
            with pytest.raises(Exception, match="permission denied"):
                db.execute(text("SELECT search_terms FROM extraction_candidates LIMIT 1"))
    finally:
        reader.dispose()
        with engine.begin() as db:
            db.execute(text(f"DROP OWNED BY {role}"))
            db.execute(text(f"DROP ROLE {role}"))
