"""Cutover guards on a disposable database."""

import json
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction.attributes import batching, routing
from powerforge_extraction.configuration.versions import (
    HISTORICAL_WORKFLOW_VERSION,
    WORKFLOW_VERSION,
)
from powerforge_extraction.orchestration import dispatch, launch, recovery
from powerforge_extraction.orchestration.requests import build_recognition_request
from powerforge_extraction.persistence import schema, workflow
from powerforge_extraction.persistence.operations import ExtractionOperation
from powerforge_extraction.persistence.results import read_plan
from powerforge_extraction.persistence.workflow import create_workflow
from powerforge_shared.config import Settings
from test_document_extraction import HISTORICAL_PROFILE
from test_document_extraction_persistence import PREVIOUS, _source
from test_extraction_execution import Provider, control, jobs, start, status, worker
from test_migration_0006 import _alembic
from test_migration_0006 import scratch_url as scratch_url
from test_phase4_constraints import PREDICTION_SQL, make_classification_run, prediction_params

pytestmark = pytest.mark.integration


@contextmanager
def old_document_metadata_columns(engine):
    """Run today's worker in historical test fixtures before the metadata column rename."""

    def bind_old_column(_connection, _cursor, statement, parameters, _context, _many):
        return statement.replace(
            "revision_documents.metadata_revision", "revision_documents.decision_revision"
        ), parameters

    event.listen(engine, "before_cursor_execute", bind_old_column, retval=True)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", bind_old_column)


@contextmanager
def prior_version(monkeypatch, revision, engine=None):
    """Use the prior database contract while creating and draining legacy fixture work."""
    with monkeypatch.context() as patch:
        patch.setattr(schema, "EXTRACTION_DATABASE_HEAD", revision)
        for module in (launch, dispatch, recovery, workflow):
            patch.setattr(module, "PROFILE", HISTORICAL_PROFILE)
        for module in (launch, dispatch, recovery):
            patch.setattr(module, "WORKFLOW_VERSION", HISTORICAL_WORKFLOW_VERSION)
        for module in (launch, dispatch, recovery, batching):
            patch.setattr(module, "BATCH_VERSION", "stage2-parent-overlap-v2")
        patch.setattr(routing, "ROUTING_VERSION", "unified-admitted-inventory-v1")
        if engine is None:
            yield patch
        else:
            with old_document_metadata_columns(engine):
                yield patch


def test_document_cutover_drains_work_and_rolls_back_interrupted_cleanup(scratch_url, monkeypatch):
    _alembic(scratch_url, "upgrade", PREVIOUS)
    engine = create_engine(scratch_url)
    upgrade = ("-x", f"extraction_cutover={scratch_url.database}", "upgrade", "head")
    try:
        with Session(engine) as session:
            source = _source(session)
            with prior_version(monkeypatch, PREVIOUS):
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


def test_stage_model_upgrade_preserves_and_resumes_an_authorized_run(scratch_url, monkeypatch):
    predecessor = "65_0026_document_only"
    _alembic(scratch_url, "upgrade", predecessor)
    engine = create_engine(scratch_url)
    try:
        runtime = (
            sessionmaker(engine, expire_on_commit=False),
            InMemoryObjectStorage(),
            InMemoryObjectStorage("audit"),
            Settings(_env_file=None, extraction_use_fake_provider=True),
        )
        prepare = launch.prepare_preview

        def old_preview(*args):
            preview = prepare(*args)
            return replace(
                preview, policy={k: v for k, v in preview.policy.items() if k != "stages"}
            )

        stage_models = "65_0027_stage_models"
        authorize = launch.launch
        submissions = []

        def remember_submission(*args):
            submissions.append(args[4:])
            return authorize(*args)

        with prior_version(monkeypatch, predecessor, engine) as patch:
            patch.setattr(launch, "prepare_preview", old_preview)
            patch.setattr(launch, "launch", remember_submission)
            operation = start(runtime)
            (attempt,) = jobs(runtime, operation)

        _alembic(scratch_url, "upgrade", stage_models)
        assert [job.id for job in jobs(runtime, operation)] == [attempt.id]
        with pytest.raises(AssertionError, match="drained and settled"):
            _alembic(scratch_url, "upgrade", "head")
        with engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version")) == stage_models
            )

        provider = Provider()
        replacement = (
            *runtime[:3],
            runtime[3].model_copy(
                update={
                    "extraction_stage1_model": "gpt-6-luna",
                    "extraction_stage2_model": "gpt-6-luna",
                }
            ),
        )
        with prior_version(monkeypatch, stage_models, engine):
            worker(replacement, attempt, provider)
            control(replacement, operation)
            (batch,) = jobs(replacement, operation, "ATTRIBUTE_EXTRACTION")
            worker(replacement, batch, provider)
            control(replacement, operation)
        with old_document_metadata_columns(engine):
            assert status(runtime, operation)["phase"] == "settled"
        assert {json.loads(wire)["model"] for wire in provider.generated} == {"gpt-6.1-terra"}
        with runtime[0]() as session:
            assert read_plan(session, batch.run_id)["manifest"]["version"] == (
                "unified-admitted-inventory-v1"
            )

        def historical_records():
            with engine.connect() as connection:
                return tuple(
                    connection.execute(
                        text(f"SELECT to_jsonb(r) FROM {table} r ORDER BY to_jsonb(r)::text")
                    )
                    .scalars()
                    .all()
                    for table in (
                        "extraction_operations",
                        "extraction_runs",
                        "extraction_document_plans",
                        "extraction_document_dispatch",
                        "extraction_response_audits",
                    )
                )

        historical = historical_records()
        _alembic(scratch_url, "upgrade", "head")
        assert historical_records() == historical
        past = status(runtime, operation)
        assert past["phase"] == "settled" and past["workflow"] == HISTORICAL_WORKFLOW_VERSION

        with runtime[0].begin() as session:
            prior = session.get(ExtractionOperation, operation)
            replay = launch.launch(
                session,
                runtime[3],
                runtime[1],
                prior.project_id,
                *submissions[0],
            )
            assert replay.id == operation

        luna_operation = start(replacement)
        (luna_attempt,) = jobs(replacement, luna_operation)
        worker(replacement, luna_attempt, provider)
        control(replacement, luna_operation)
        (luna_batch,) = jobs(replacement, luna_operation, "ATTRIBUTE_EXTRACTION")
        worker(replacement, luna_batch, provider)
        control(replacement, luna_operation)
        latest = status(replacement, luna_operation)
        assert latest["phase"] == "settled"
        assert latest["workflow"] == WORKFLOW_VERSION
        with runtime[0]() as session:
            assert read_plan(session, luna_batch.run_id)["manifest"]["version"] == "routing-v1"
        assert json.loads(provider.generated[-1])["model"] == "gpt-6-luna"
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT model FROM extraction_runs WHERE id=:id"),
                    {"id": luna_attempt.run_id},
                )
                == "gpt-6-luna"
            )
    finally:
        engine.dispose()


def test_version_cutover_preserves_unsettled_provider_exposure(scratch_url, monkeypatch):
    previous = "65_0027_stage_models"
    _alembic(scratch_url, "upgrade", previous)
    engine = create_engine(scratch_url)
    try:
        runtime = (
            sessionmaker(engine, expire_on_commit=False),
            InMemoryObjectStorage(),
            InMemoryObjectStorage("audit"),
            Settings(_env_file=None, extraction_use_fake_provider=True),
        )
        with prior_version(monkeypatch, previous, engine):
            operation = start(runtime)
            (attempt,) = jobs(runtime, operation)
            provider = Provider()
            provider.failure = True
            worker(runtime, attempt, provider)
            control(runtime, operation)
            before = status(runtime, operation)
            assert before["phase"] == "awaiting_reconciliation"
            assert Decimal(before["reserved_usd"]) > 0
            # Even a lost recovery schedule must not hide the unsettled ledger entry.
            with runtime[0].begin() as session:
                session.get(ExtractionOperation, operation).next_check_at = None
            with pytest.raises(AssertionError, match="drained and settled"):
                _alembic(scratch_url, "upgrade", "head")
            with engine.connect() as connection:
                assert (
                    connection.scalar(text("SELECT version_num FROM alembic_version")) == previous
                )
            assert status(runtime, operation)["reserved_usd"] == before["reserved_usd"]
            with runtime[0].begin() as session:
                recovery.reconcile_charge(
                    session,
                    operation,
                    attempt.id,
                    verified_cost=Decimal("0.001"),
                    reference="Synthetic billing receipt",
                )
            control(runtime, operation)
        _alembic(scratch_url, "upgrade", "head")
        assert Decimal(status(runtime, operation)["settled_usd"]) == Decimal("0.001")
    finally:
        engine.dispose()


def test_cutover_requires_and_retains_attempt_bound_legacy_settlements(scratch_url, tmp_path):
    _alembic(scratch_url, "upgrade", PREVIOUS)
    engine = create_engine(scratch_url)
    authorize = ("-x", f"extraction_cutover={scratch_url.database}")
    upgrade = ("upgrade", "65_0028_extraction_versions")
    manifest = tmp_path / "verified-settlements.json"
    with_settlements = (*authorize, "-x", f"extraction_legacy_settlements={manifest}", *upgrade)
    try:
        with Session(engine) as session:
            source = _source(session)
        with engine.begin() as connection:
            entries = _legacy_attempts(connection, source.binding)
            association = source.binding.revision_document_id
            document = connection.scalar(
                text("SELECT document_id FROM revision_documents WHERE id=:id"),
                {"id": association},
            )
            classification = make_classification_run(
                connection, document, source.binding.processing_run_id, status="COMPLETED"
            )
            prediction = connection.scalar(
                text(PREDICTION_SQL), prediction_params(classification, document)
            )
            connection.execute(
                text("""
                    UPDATE revision_documents SET document_type='OTHER',
                        accepted_classification_prediction_id=:prediction
                    WHERE id=:association
                """),
                {"prediction": prediction, "association": association},
            )
            protected = _protected_document_rows(connection)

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
            assert _protected_document_rows(connection) == protected
            with pytest.raises(DBAPIError, match="immutable"):
                connection.exec_driver_sql("DELETE FROM extraction_legacy_cutover_settlements")
    finally:
        engine.dispose()


def test_development_cutover_archives_exact_unknown_attempts(scratch_url, tmp_path, monkeypatch):
    _alembic(scratch_url, "upgrade", PREVIOUS)
    engine = create_engine(scratch_url)
    database = scratch_url.database
    path = tmp_path / "development-attempts.json"
    args = (
        "-x",
        f"extraction_cutover={database}",
        "-x",
        f"extraction_dev_unverified_legacy={path}",
        "upgrade",
        "65_0028_extraction_versions",
    )
    try:
        with Session(engine) as session:
            source = _source(session)
        with engine.begin() as connection:
            entries = _legacy_attempts(connection, source.binding)
            protected = _protected_document_rows(connection)
        fields = {"work_unit_id", "run_id", "provider_started_at", "request_sha256"}
        attempts = [{k: v for k, v in entry.items() if k in fields} for entry in entries]
        manifest = {"development_database": database, "attempts": attempts}
        path.write_text(json.dumps(manifest))
        monkeypatch.delenv("POWERFORGE_DEV_CUTOVER_DATABASE", raising=False)
        with pytest.raises(AssertionError, match="Explicit local development"):
            _alembic(scratch_url, *args)
        monkeypatch.setenv("POWERFORGE_DEV_CUTOVER_DATABASE", database)
        path.write_text(json.dumps(manifest | {"attempts": attempts[:1]}))
        with pytest.raises(AssertionError, match="settled legacy provider work"):
            _alembic(scratch_url, *args)
        path.write_text(
            json.dumps(
                manifest
                | {
                    "attempts": [attempts[0], attempts[1] | {"request_sha256": "d" * 64}],
                }
            )
        )
        with pytest.raises(AssertionError, match="does not match"):
            _alembic(scratch_url, *args)
        path.write_text(json.dumps(manifest))
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE hold_cutover (run_id uuid REFERENCES extraction_runs(id))"
            )
            connection.execute(
                text("INSERT INTO hold_cutover VALUES (:id)"), {"id": entries[0]["run_id"]}
            )
        with pytest.raises(AssertionError, match="ForeignKeyViolation"):
            _alembic(scratch_url, *args)
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS
            assert "extraction_legacy_cutover_unknown" not in inspect(connection).get_table_names()
            assert connection.scalar(text("SELECT count(*) FROM extraction_work_units")) == 2
            connection.exec_driver_sql("DROP TABLE hold_cutover")
        _alembic(scratch_url, *args)
        with engine.connect() as connection:
            assert _protected_document_rows(connection) == protected
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM extraction_legacy_cutover_settlements")
                )
                == 0
            )
            rows = connection.execute(
                text("""
                SELECT work_unit_id::text, billing_status FROM extraction_legacy_cutover_unknown
            """)
            )
            assert dict(rows.all()) == {entry["work_unit_id"]: "UNKNOWN" for entry in entries}
        with engine.begin() as connection, pytest.raises(DBAPIError, match="immutable"):
            connection.exec_driver_sql("TRUNCATE extraction_legacy_cutover_unknown")
    finally:
        engine.dispose()


@pytest.mark.parametrize("provider", ["fake", "openai"])
def test_interrupted_dispatch_without_call_telemetry(scratch_url, provider):
    _alembic(scratch_url, "upgrade", PREVIOUS)
    engine = create_engine(scratch_url)
    try:
        with Session(engine) as session:
            source = _source(session)
        with engine.begin() as connection:
            legacy = _legacy_attempts(connection, source.binding, provider=provider)
            assert connection.scalar(text("SELECT count(*) FROM extraction_unit_execution")) == 2
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM extraction_ai_calls WHERE work_unit_id=:id"),
                    {"id": legacy[0]["work_unit_id"]},
                )
                == 0
            )
        command = ("-x", f"extraction_cutover={scratch_url.database}", "upgrade", "head")
        if provider == "openai":
            with pytest.raises(AssertionError, match="drained and settled legacy provider work"):
                _alembic(scratch_url, *command)
        else:
            _alembic(scratch_url, *command)
            with engine.connect() as connection:
                assert connection.scalar(text("SELECT count(*) FROM documents")) == 1
                assert connection.scalar(text("SELECT count(*) FROM extraction_work_units")) == 0
                assert (
                    connection.scalar(
                        text("SELECT count(*) FROM extraction_legacy_cutover_settlements")
                    )
                    == 0
                )
    finally:
        engine.dispose()


@pytest.mark.parametrize("provider", ["fake", "openai"])
def test_terminal_unknown_reservation_only_requires_settlement_for_remote(
    scratch_url, monkeypatch, provider
):
    _alembic(scratch_url, "upgrade", PREVIOUS)
    engine = create_engine(scratch_url)
    try:
        settings = Settings(
            _env_file=None,
            extraction_use_fake_provider=provider == "fake",
            extraction_external_enabled=provider == "openai",
            openai_api_key="fixture-only",
        )
        runtime = (
            sessionmaker(engine, expire_on_commit=False),
            InMemoryObjectStorage(),
            InMemoryObjectStorage("audit"),
            settings,
        )
        fixture = Provider()
        fixture.failure = True
        with prior_version(monkeypatch, PREVIOUS, engine):
            operation = start(runtime)
            (attempt,) = jobs(runtime, operation)
            worker(runtime, attempt, fixture)
            control(runtime, operation)
            assert status(runtime, operation)["phase"] == "awaiting_reconciliation"
        with engine.connect() as connection:
            assert connection.scalar(
                text("""
                SELECT reserved_usd IS NOT NULL AND settled_usd IS NULL
                FROM extraction_document_dispatch
            """)
            )
        command = ("-x", f"extraction_cutover={scratch_url.database}", "upgrade", "head")
        if provider == "openai":
            with pytest.raises(AssertionError, match="drained and settled provider work"):
                _alembic(scratch_url, *command)
        else:
            _alembic(scratch_url, *command)
            with engine.connect() as connection:
                assert connection.scalar(text("SELECT count(*) FROM extraction_operations")) == 0
                assert connection.scalar(text("SELECT count(*) FROM documents")) == 1
    finally:
        engine.dispose()


def _protected_document_rows(connection):
    # The disposable database has one seeded source. Compare the original rows verbatim.
    return {
        table: connection.scalars(text(f"SELECT to_jsonb(t) FROM {table} t ORDER BY id")).all()
        for table in (
            "projects",
            "project_revisions",
            "documents",
            "revision_documents",
            "document_pages",
            "document_processing_runs",
            "page_artifacts",
            "document_classification_runs",
            "classification_predictions",
        )
    }


def _legacy_attempts(connection, binding, *, provider="openai"):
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
            "provider": provider,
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
                'fixture', :profile, :hash, :hash, :provider, 'fixture', 'fixture', :hash,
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
