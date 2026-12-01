"""Offline checks for a restored L-head cutover. Run inside the internal clone only."""

import importlib
import json
import os
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from powerforge_api.db import get_session_factory
from powerforge_api.main import app
from powerforge_document_processing.storage.factory import build_s3_storage
from powerforge_shared.config import get_settings

PRIOR_HEAD = "6r_0014l_server_owned_output"
SUCCESSOR_HEAD = "6r_0014o_attribute_publication"
ROOT = Path.cwd()
FILES = Path("/rehearsal")


def checked_settings():
    settings = get_settings()
    url = make_url(settings.database_url)
    assert (url.host, url.database) == ("clone-postgres", "powerforge_restore")
    assert settings.s3_endpoint_url == "http://clone-minio:9000"
    assert settings.s3_public_endpoint() == "http://clone-minio:9000"
    assert settings.extraction_response_audit_endpoint_url in (None, "http://clone-minio:9000")
    assert settings.redis_url == "redis://clone-redis:6379/0"
    assert settings.openai_api_key in (None, "", "offline-test-only")
    return settings


def inventory(name):
    return json.loads((FILES / name).read_text())


def preserved_rows_and_objects(db, storage):
    prior = inventory("preservation-tables-and-source-objects.json")
    shared = {
        "extraction_runs": "t.execution_purpose='SOURCE_ENRICHMENT'",
        "extraction_ai_calls": (
            "EXISTS (SELECT 1 FROM extraction_work_units w JOIN extraction_runs r "
            "ON r.id=w.run_id WHERE w.id=t.work_unit_id "
            "AND r.execution_purpose='SOURCE_ENRICHMENT')"
        ),
    }
    for table in ("extraction_work_units", "extraction_run_execution", "extraction_unit_execution"):
        shared[table] = (
            "EXISTS (SELECT 1 FROM extraction_runs r WHERE r.id=t.run_id "
            "AND r.execution_purpose='SOURCE_ENRICHMENT')"
        )
    for table, expected in prior["table_digests"].items():
        digest = sha256()
        count = 0
        for row in db.scalars(
            text(
                f"SELECT to_jsonb(t)::text FROM {table} t WHERE {shared.get(table, 'true')} "
                "ORDER BY convert_to(to_jsonb(t)::text,'UTF8')"
            )
        ):
            digest.update(row.encode() + b"\n")
            count += 1
        assert {"count": count, "sha256": digest.hexdigest()} == expected, table
    for obj in prior["source_objects"]:
        with closing(storage.get(obj["storage_key"])) as stream:
            data = stream.read(obj["size_bytes"] + 1)
        assert len(data) == obj["size_bytes"] and sha256(data).hexdigest() == obj["sha256"]
    print(
        f"Preserved {len(prior['table_digests'])} row sets "
        f"and {len(prior['source_objects'])} objects"
    )


def signed_evidence(client, route, evidence_id):
    proof = client.get(f"{route}/evidence/{evidence_id}")
    assert proof.status_code == 200, proof.status_code
    artifact = proof.json()["page_image"]
    assert urlsplit(artifact["url"]).hostname == "clone-minio"
    with httpx.Client(trust_env=False) as transport:
        image = transport.get(artifact["url"])
    assert image.status_code == 200
    assert sha256(image.content).hexdigest() == artifact["sha256"]


def check_prior(factory, storage):
    with factory() as db:
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == PRIOR_HEAD
        preserved_rows_and_objects(db, storage)
        inv = inventory("working-inventory.json")
        for table, count in inv["counts"].items():
            condition = {
                "extraction_runs": "execution_purpose='EXTRACTION'",
            }.get(table)
            if table in {
                "extraction_work_units",
                "extraction_run_execution",
                "extraction_unit_execution",
            }:
                condition = (
                    "run_id IN (SELECT id FROM extraction_runs "
                    "WHERE execution_purpose='EXTRACTION')"
                )
            where = f" WHERE {condition}" if condition else ""
            assert db.scalar(text(f"SELECT count(*) FROM {table}{where}")) == count, table
        unknown = db.scalar(
            text("""
            SELECT jsonb_agg(jsonb_build_object('attempt_id',u.id,'run_id',u.run_id,
                'stage',u.stage,'provider_started_at',e.provider_started_at,
                'request_sha256',e.provider_request_hash) ORDER BY u.id)
            FROM extraction_work_units u JOIN extraction_runs r ON r.id=u.run_id
            LEFT JOIN extraction_unit_execution e ON e.work_unit_id=u.id
            WHERE r.execution_purpose='EXTRACTION'
                AND u.error_code='EXTRACTION_PROVIDER_OUTCOME_UNKNOWN'
        """)
        )
        assert unknown == inventory("unknown-outcomes.json")
        assert db.scalar(
            text(
                "SELECT has_table_privilege('audit_adil','extraction_response_audits','SELECT') "
                "AND has_column_privilege('audit_adil','extraction_response_audit_reads',"
                "'work_unit_id','INSERT') "
                "AND NOT has_table_privilege('audit_adil','extraction_response_audits','UPDATE')"
            )
        )
        scope = (
            db.execute(
                text("""
          SELECT rd.project_id, rd.revision_id, rd.id AS membership, r.id AS run_id,
                 r.processing_run_id, p.page_number, e.id AS evidence_id
          FROM extraction_evidence e JOIN extraction_candidates c ON c.id=e.candidate_id
          JOIN extraction_runs r ON r.id=c.run_id JOIN document_pages p ON p.id=c.document_page_id
          JOIN revision_documents rd ON rd.id=r.initiated_from_revision_document_id
          JOIN project_revisions pr ON pr.id=rd.revision_id
          WHERE c.kind='ATTRIBUTE' AND r.status='COMPLETED'
            AND rd.status='INCLUDED' AND pr.status='ACTIVE'
          ORDER BY r.id,e.id LIMIT 1
        """)
            )
            .mappings()
            .one()
        )
    selected = {key: str(value) for key, value in scope.items()}
    (FILES / "selected.json").write_text(json.dumps(selected))
    route = routes(selected)[1]
    with TestClient(app) as client:
        assert client.get(f"{route}/runs/{scope['run_id']}").status_code == 200
        candidates = client.get(f"{route}/runs/{scope['run_id']}/candidates")
        assert candidates.status_code == 200 and candidates.json()["total"] > 0
        signed_evidence(client, route, scope["evidence_id"])
    print("Prior application loaded actual run history, candidates and a verified signed page")


def routes(scope):
    root = f"/api/projects/{scope['project_id']}/revisions/{scope['revision_id']}"
    return root + "/extraction", root + f"/documents/{scope['membership']}/extraction"


def check_debugger(factory, settings, attempt_id, expected):
    from botocore.exceptions import ClientError

    from powerforge_document_processing.storage.s3 import S3ObjectStorage

    sys.path.insert(0, str(ROOT / "tools/extraction-debugger"))
    debugger = importlib.import_module("app")
    operator_url = make_url(os.environ["EXTRACTION_RESPONSE_AUDIT_DATABASE_URL"])
    assert (operator_url.host, operator_url.database, operator_url.username) == (
        "clone-postgres",
        "powerforge_restore",
        "audit_adil",
    )
    operator = create_engine(operator_url, hide_parameters=True)
    bucket = settings.extraction_response_audit_bucket
    storage = S3ObjectStorage(
        endpoint_url=settings.extraction_response_audit_endpoint_url,
        public_endpoint_url=None,
        access_key=os.environ["EXTRACTION_RESPONSE_AUDIT_READ_ACCESS_KEY"],
        secret_key=os.environ["EXTRACTION_RESPONSE_AUDIT_READ_SECRET_KEY"],
        bucket=bucket,
        region=settings.s3_region,
    )
    secret = os.environ["EXTRACTION_DEBUGGER_SECRET"]
    with TestClient(
        debugger.create_app(secret, operator, storage),
        base_url=debugger.ORIGIN,
        client=("127.0.0.1", 31415),
    ) as client:
        path = f"/api/attempts/{attempt_id}"
        assert client.get(path).status_code == 401
        headers = {"Origin": debugger.ORIGIN, "X-Debugger-Request": "1"}
        assert (
            client.post("/api/login", headers=headers, json={"secret": secret}).status_code == 204
        )
        result = client.get(path)
        assert result.status_code == 200, result.status_code
        (assertion,) = result.json()["validated"]["assertions"]
        (persisted,) = result.json()["candidates"]
        assert assertion["local_ref"] == persisted["local_ref"]
        assert assertion["proposal"] == {"value": expected[:-2], "unit": "V"}
        assert persisted["proposed_owners"][0]["local_ref"] == "equipment-1"
        assert persisted["normalized_unit"] == "kV"
        original = client.post(path + "/original", headers=headers)
        export = client.post(path + "/export", headers=headers)
        assert original.status_code == export.status_code == 200
        assert original.content == export.content
        assert json.loads(export.content)["assertions"][0]["proposal"]["value"] == expected[:-2]
        assert (
            export.headers["Content-Disposition"]
            == f'attachment; filename="extraction-{attempt_id}.json"'
        )
    with factory() as db:
        records = db.scalars(
            text(
                "SELECT operator_name FROM extraction_response_audit_reads WHERE work_unit_id=:id"
            ),
            {"id": attempt_id},
        ).all()
        assert records == ["audit_adil", "audit_adil"]
        metadata = db.execute(
            text(
                "SELECT object_key,output_sha256 FROM extraction_response_audits "
                "WHERE work_unit_id=:id"
            ),
            {"id": attempt_id},
        ).one()
        assert sha256(export.content).hexdigest() == metadata.output_sha256
    with operator.connect() as db:
        assert not db.scalar(
            text("SELECT has_table_privilege(current_user,'extraction_candidates','DELETE')")
        )
        assert db.scalar(text("SELECT current_user")) == "audit_adil"
    try:
        storage._client.put_object(
            Bucket=bucket, Key=metadata.object_key + ".denied", Body=b"denied"
        )
    except ClientError as exc:
        assert exc.response["Error"]["Code"] == "AccessDenied"
    else:
        raise AssertionError("Audit reader had write permission")
    operator.dispose()
    return sha256(export.content).hexdigest()


def check_successor(factory, settings, storage):
    from celery import Celery

    from celery_integration_support import live_worker, wait_for
    from powerforge_extraction.enqueue import UNIT_TASK
    from test_extraction_parallel import ProviderFixture

    selection = inventory("selected.json")
    old = inventory("working-inventory.json")
    with factory() as db:
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == SUCCESSOR_HEAD
        preserved_rows_and_objects(db, storage)
        for table in old["counts"]:
            if table in {
                "extraction_runs",
                "extraction_work_units",
                "extraction_run_execution",
                "extraction_unit_execution",
            }:
                continue
            assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table
        assert (
            db.scalar(
                text("SELECT count(*) FROM extraction_runs WHERE execution_purpose='EXTRACTION'")
            )
            == 0
        )
    assert (
        settings.extraction_max_concurrent_per_run,
        settings.extraction_max_concurrent_global,
        settings.extraction_operation_max_concurrent_documents,
    ) == (2, 4, 2)
    assert (
        settings.extraction_timeout_seconds,
        settings.extraction_lease_seconds,
        settings.extraction_recovery_interval_seconds,
        settings.extraction_max_attempts,
    ) == (100, 30, 15, 3)

    operation, route = routes(selection)
    provider = ProviderFixture(lambda _: 200)
    ctx = {"settings": settings}
    with TestClient(app) as client, TemporaryDirectory() as tmp, provider.serve() as origin:
        assert client.get(f"{route}/runs/{selection['run_id']}").status_code == 404
        with live_worker(
            ctx,
            storage,
            Path(tmp),
            beat=True,
            app_module="earlier_head_rehearsal:fixture_app",
            extra_env={
                "EXTRACTION_TEST_PROVIDER_ORIGIN": origin,
                "EXTRACTION_EXTERNAL_ENABLED": "true",
                "EXTRACTION_LEASE_SECONDS": "30",
                "EXTRACTION_RECOVERY_INTERVAL_SECONDS": "15",
                "EXTRACTION_REDISPATCH_SECONDS": str(settings.extraction_redispatch_seconds),
                "PYTHONPATH": os.environ["PYTHONPATH"],
            },
            pool="prefork",
            slots=1,
        ):
            broker = Celery("earlier-head-test", broker=settings.redis_url)
            # Dispatch the obsolete identities through the same registered queue task.
            stale_ids = [row["attempt_id"] for row in inventory("unknown-outcomes.json")]
            stale_ids += [next(i for i in old["retired_work_unit_ids"] if i not in stale_ids)]
            for stale in stale_ids:
                broker.send_task(UNIT_TASK, args=[stale], queue="document_extraction")
            wait_for(
                lambda: (
                    (Path(tmp) / "worker.log").read_text().count("benchmark task end")
                    >= len(stale_ids)
                )
            )
            assert provider.calls == []
            with factory() as db:
                assert (
                    db.scalar(
                        text(
                            "SELECT count(*) FROM extraction_runs "
                            "WHERE execution_purpose='EXTRACTION'"
                        )
                    )
                    == 0
                )
            body = {
                "documents": [
                    {
                        "revision_document_id": selection["membership"],
                        "processing_run_id": selection["processing_run_id"],
                        "pages": [int(selection["page_number"])],
                    }
                ]
            }
            preview = client.post(operation + "/operations/preview", json=body)
            assert preview.status_code == 200, preview.status_code
            (item,) = preview.json()["items"]
            assert item["pages"][0]["reuse_preparation"] and item["pages"][0]["reuse_layout"]
            reply = client.post(
                operation + "/operations",
                json={
                    "selection": body,
                    "review_hash": preview.json()["review_hash"],
                    "request_key": "3b058a08-10cc-426a-aa11-1ed56ecb4ebc",
                    "external_processing_consent": True,
                },
            )
            assert reply.status_code == 202, reply.status_code

            def completed():
                with factory() as db:
                    return db.scalar(
                        text(
                            "SELECT id FROM extraction_runs WHERE execution_purpose='EXTRACTION' "
                            "AND status='COMPLETED'"
                        )
                    )

            run_id = wait_for(completed, seconds=50)
            assert [c["stage"] for c in provider.calls] == [
                "EQUIPMENT_RECOGNITION",
                "ATTRIBUTE_EXTRACTION",
            ]
            key = provider.calls[1]["id"]
            expected = str(600 + int(selection["page_number"]))
            normalized = f"{int(expected) / 1000:g} kV"
            results = client.get(
                f"{route}/runs/{run_id}/candidates",
                params={"kind": "ATTRIBUTE", "search": normalized},
            )
            assert results.status_code == 200, results.status_code
            (candidate,) = results.json()["items"]
            assert candidate["canonical_value"]["unit"] == "kV"
            assert len(candidate["proposed_owners"]) == 1
            signed_evidence(client, route, candidate["evidence_ids"][0])
            source = client.get(f"{route}/runs/{run_id}/sources")
            assert source.json()["items"][0]["assertion_counts"] == {
                "received": 1,
                "accepted": 1,
                "quarantined": 0,
            }
            audit_digest = check_debugger(factory, settings, key, expected + " V")
            assert audit_digest == provider.calls[1]["output_sha256"]
    print(f"{len(stale_ids)} obsolete queued deliveries; zero provider admissions")
    print(
        "Two loopback calls, one owned normalized assertion, "
        "verified signed evidence, exact audited export"
    )


if __name__ == "__main__":
    settings = checked_settings()
    factory = get_session_factory()
    storage = build_s3_storage(settings)
    if sys.argv[1:] == ["prior"]:
        check_prior(factory, storage)
    elif sys.argv[1:] == ["successor"]:
        check_successor(factory, settings, storage)
    else:
        raise SystemExit("Choose prior or successor")
elif os.environ.get("EXTRACTION_TEST_PROVIDER_ORIGIN"):
    checked_settings()
    worker = importlib.import_module("extraction_parallel_worker")
    # Reuse the loopback transport with the real private audit writer and control queue.
    worker.extraction_tasks.execute_unit = worker._execute
    fixture_app = worker.celery_app
