"""Cutover guards on a disposable database."""

import json
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from powerforge_extraction import schema
from powerforge_extraction.unified.persistence import create_workflow
from powerforge_extraction.unified.requests import build_recognition_request
from test_migration_0006 import _alembic
from test_migration_0006 import scratch_url as scratch_url
from test_unified_extraction_persistence import PREVIOUS, _source

pytestmark = pytest.mark.integration


def test_document_cutover_drains_work_and_rolls_back_interrupted_cleanup(scratch_url, monkeypatch):
    _alembic(scratch_url, "upgrade", PREVIOUS)
    engine = create_engine(scratch_url)
    upgrade = ("-x", f"extraction_cutover={scratch_url.database}", "upgrade", "head")
    try:
        with Session(engine) as session:
            source = _source(session)
            with monkeypatch.context() as patch:
                patch.setattr(schema, "EXTRACTION_DATABASE_HEAD", PREVIOUS)
                run = create_workflow(
                    session, source, build_recognition_request(source), provider="fake"
                )
                run_id = run.id
            session.commit()
        with pytest.raises(AssertionError, match="drained and settled"):
            _alembic(scratch_url, *upgrade)
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE extraction_runs SET status='CANCELLED', finished_at=now()")
            )
            connection.execute(
                text(
                    "CREATE TABLE cutover_interruption (run_id uuid REFERENCES extraction_runs(id))"
                )
            )
            connection.execute(
                text("INSERT INTO cutover_interruption VALUES (:run_id)"), {"run_id": run_id}
            )
        with pytest.raises(AssertionError, match="ForeignKeyViolation"):
            _alembic(scratch_url, *upgrade)
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS
            assert (
                connection.scalar(text("SELECT count(*) FROM extraction_document_workflows")) == 1
            )
            assert "extraction_candidates" in inspect(connection).get_table_names()
            assert (
                connection.scalar(
                    text("""
                SELECT tgenabled FROM pg_trigger WHERE tgrelid='extraction_runs'::regclass
                 AND tgname='extraction_run_guard'
            """)
                )
                == "O"
            )
            connection.execute(text("DROP TABLE cutover_interruption"))
        _alembic(scratch_url, *upgrade)
        with engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == schema.EXTRACTION_DATABASE_HEAD
            )
            assert connection.scalar(text("SELECT count(*) FROM extraction_runs")) == 0
            assert connection.scalar(text("SELECT count(*) FROM documents")) == 1
            assert "extraction_candidates" not in inspect(connection).get_table_names()
    finally:
        engine.dispose()


def test_fresh_cutover_install_does_not_require_legacy_settlement_manifest(scratch_url):
    _alembic(scratch_url, "upgrade", "head")
    engine = create_engine(scratch_url)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
                schema.EXTRACTION_DATABASE_HEAD
            )
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM extraction_legacy_cutover_settlements")
                )
                == 0
            )
    finally:
        engine.dispose()


def test_cutover_requires_and_retains_attempt_bound_legacy_settlements(scratch_url, tmp_path):
    _alembic(scratch_url, "upgrade", PREVIOUS)
    engine = create_engine(scratch_url)
    authorize = ("-x", f"extraction_cutover={scratch_url.database}")
    upgrade = ("upgrade", "head")
    manifest = tmp_path / "verified-settlements.json"
    with_settlements = (*authorize, "-x", f"extraction_legacy_settlements={manifest}", *upgrade)
    try:
        with Session(engine) as session:
            source = _source(session)
        with engine.begin() as connection:
            entries = _legacy_attempts(connection, source.binding)

        with pytest.raises(AssertionError, match="Explicit cutover authorization"):
            _alembic(scratch_url, *upgrade)
        with pytest.raises(AssertionError, match="settled legacy provider work"):
            _alembic(scratch_url, *authorize, *upgrade)
        manifest.write_text(json.dumps(entries[:1]))
        with pytest.raises(AssertionError, match="settled legacy provider work"):
            _alembic(scratch_url, *with_settlements)
        manifest.write_text(json.dumps([entries[0], entries[1] | {"request_sha256": "d" * 64}]))
        with pytest.raises(AssertionError, match="does not match"):
            _alembic(scratch_url, *with_settlements)
        manifest.write_text(json.dumps([entries[0], entries[0]]))
        with pytest.raises(AssertionError, match="Invalid or duplicate legacy cutover settlement"):
            _alembic(scratch_url, *with_settlements)

        manifest.write_text(json.dumps(entries))
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE hold_cutover (run_id uuid REFERENCES extraction_runs(id))"
            )
            connection.execute(
                text("INSERT INTO hold_cutover VALUES (:run_id)"),
                {"run_id": entries[0]["run_id"]},
            )
        with pytest.raises(AssertionError, match="ForeignKeyViolation"):
            _alembic(scratch_url, *with_settlements)
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS
            assert (
                "extraction_legacy_cutover_settlements" not in inspect(connection).get_table_names()
            )
            assert connection.scalar(text("SELECT count(*) FROM extraction_work_units")) == 2
            connection.exec_driver_sql("DROP TABLE hold_cutover")

        _alembic(scratch_url, *with_settlements)
        with engine.connect() as connection:
            rows = (
                connection.execute(
                    text("""
                SELECT verified_usd, evidence_sha256, original_attempt, recorded_by
                FROM extraction_legacy_cutover_settlements ORDER BY verified_usd
            """)
                )
                .mappings()
                .all()
            )
            assert [row["verified_usd"] for row in rows] == [Decimal(0), Decimal("0.012")]
            assert [row["original_attempt"]["profile"] for row in rows] == [
                "phase-6r-profile-v1",
                "phase-65-direct-v1",
            ]
            assert (
                rows[1]["original_attempt"]["call_records"][0]["error_code"] == "PROVIDER_TIMEOUT"
            )
            assert (
                rows[0]["original_attempt"]["error_code"] == "EXTRACTION_PROVIDER_OUTCOME_UNKNOWN"
            )
            assert all(row["evidence_sha256"] == "e" * 64 and row["recorded_by"] for row in rows)
            assert connection.scalar(text("SELECT count(*) FROM extraction_work_units")) == 0
            with pytest.raises(DBAPIError, match="immutable"):
                connection.exec_driver_sql("DELETE FROM extraction_legacy_cutover_settlements")
    finally:
        engine.dispose()


def _legacy_attempts(connection, binding):
    # Seed historical billing boundary records while omitting retired planning payloads.
    connection.exec_driver_sql("""
        ALTER TABLE extraction_runs DISABLE TRIGGER extraction_direct_owner_required;
        ALTER TABLE extraction_work_units DISABLE TRIGGER extraction_stage_guard;
        ALTER TABLE extraction_ai_calls DISABLE TRIGGER extraction_fence_guard;
    """)
    artifact = connection.scalar(
        text("""
        INSERT INTO page_artifacts (
            document_page_id, processing_run_id, artifact_type, storage_key, mime_type,
            size_bytes, sha256, width_px, height_px
        ) VALUES (:page,:processing,'ANALYSIS_IMAGE','fixture/image','image/png',1,:hash,1,1)
        RETURNING id
    """),
        {"page": binding.page_ids[0], "processing": binding.processing_run_id, "hash": "a" * 64},
    )
    entries = []
    for direct in (False, True):
        profile = "phase-65-direct-v1" if direct else "phase-6r-profile-v1"
        stage = "ATTRIBUTE_EXTRACTION" if direct else "EQUIPMENT_RECOGNITION"
        stages = [stage] if direct else [stage, "ATTRIBUTE_EXTRACTION"]
        error = "PROVIDER_TIMEOUT" if direct else "EXTRACTION_PROVIDER_OUTCOME_UNKNOWN"
        args = {
            "run_id": uuid4(),
            "unit_id": uuid4(),
            "profile": profile,
            "stage": stage,
            "stages": json.dumps(stages),
            "error": error,
            "hash": "a" * 64,
            "association": binding.revision_document_id,
            "revision": binding.revision_id,
            "processing": binding.processing_run_id,
            "artifacts": json.dumps([str(artifact)]),
        }
        connection.execute(
            text("""
            INSERT INTO extraction_runs (
                id, document_id, processing_run_id, initiated_from_revision_document_id,
                context_revision_id, context_fingerprint, extractor_version, schema_version,
                registry_version, profile_version, profile_hash, input_identity_hash, provider,
                model, prompt_version, prompt_hash, selected_pages, stages, input_artifact_ids,
                status, started_at, finished_at
            )
            SELECT :run_id, document_id, :processing, id, :revision, :hash, 'fixture', :profile,
                'fixture', :profile, :hash, :hash, 'openai', 'fixture', 'fixture', :hash,
                '[1]', CAST(:stages AS jsonb), CAST(:artifacts AS jsonb), 'RUNNING', now(), NULL
            FROM revision_documents WHERE id=:association
        """),
            args,
        )
        connection.execute(
            text("""
            INSERT INTO extraction_work_units (
                id, run_id, document_id, processing_run_id, unit_key, stage, attempt_number,
                required, page_numbers, status, started_at, finished_at, error_code
            )
            SELECT :unit_id, id, document_id, processing_run_id, :stage, :stage, 1,
                true, '[1]', 'PENDING', NULL, NULL, NULL
            FROM extraction_runs WHERE id=:run_id
        """),
            args,
        )
        started = connection.scalar(
            text("""
            INSERT INTO extraction_unit_execution (
                work_unit_id, run_id, unit_key, available_at, dispatch_after,
                provider_started_at, provider_request_hash
            ) VALUES (:unit_id,:run_id,:stage,now(),now(),now(),:hash)
            RETURNING provider_started_at
        """),
            args,
        )
        if direct:
            connection.execute(
                text("""
                INSERT INTO extraction_ai_calls (
                    work_unit_id, run_id, document_id, processing_run_id, provider, model,
                    prompt_version, prompt_hash, schema_version, outcome, error_code,
                    started_at, finished_at, duration_ms
                )
                SELECT :unit_id, id, document_id, processing_run_id, provider, model,
                    prompt_version, prompt_hash, schema_version, 'FAILED', :error, now(), now(), 0
                FROM extraction_runs WHERE id=:run_id
            """),
                args,
            )
        connection.execute(
            text("""
            UPDATE extraction_work_units SET status='FAILED', finished_at=now(), error_code=:error
            WHERE id=:unit_id
        """),
            args,
        )
        connection.execute(
            text("""
            UPDATE extraction_runs SET status='FAILED', finished_at=now() WHERE id=:run_id
        """),
            args,
        )
        entries.append(
            {
                "work_unit_id": str(args["unit_id"]),
                "run_id": str(args["run_id"]),
                "provider_started_at": started.isoformat(),
                "request_sha256": args["hash"],
                "verified_usd": "0.012" if direct else "0",
                "evidence_sha256": "e" * 64,
                "evidence_reference": "Restricted billing review fixture",
            }
        )
    connection.exec_driver_sql("""
        SET CONSTRAINTS ALL IMMEDIATE;
        ALTER TABLE extraction_ai_calls ENABLE TRIGGER extraction_fence_guard;
        ALTER TABLE extraction_work_units ENABLE TRIGGER extraction_stage_guard;
        ALTER TABLE extraction_runs ENABLE TRIGGER extraction_direct_owner_required;
    """)
    return entries
