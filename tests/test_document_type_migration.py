"""Retirement rehearsal with populated pre-retirement documents and extraction results."""

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_shared.config import Settings
from test_extraction_execution import Provider, control, jobs, start, status, worker
from test_extraction_schema import old_document_metadata_columns
from test_migration_0006 import PHASE4_ENUMS, PHASE4_TABLES, _alembic, _version
from test_migration_0006 import scratch_url as scratch_url
from test_phase4_constraints import make_classification_run, make_prediction

pytestmark = pytest.mark.integration
BEFORE, AFTER = "65_0028_extraction_versions", "65_0029_document_types"


def test_retirement_preserves_document_metadata_and_extraction(scratch_url, monkeypatch):
    from powerforge_extraction.persistence import schema

    _alembic(scratch_url, "upgrade", BEFORE)
    engine = create_engine(scratch_url)
    try:
        runtime = (
            sessionmaker(engine, expire_on_commit=False),
            InMemoryObjectStorage(),
            InMemoryObjectStorage("audit"),
            Settings(_env_file=None, extraction_use_fake_provider=True),
        )
        with monkeypatch.context() as patch, old_document_metadata_columns(engine):
            patch.setattr(schema, "EXTRACTION_DATABASE_HEAD", BEFORE)
            operation = start(runtime, count=2)
            provider = Provider()
            for recognition in jobs(runtime, operation):
                worker(runtime, recognition, provider)
            control(runtime, operation)
            for extraction in jobs(runtime, operation, "ATTRIBUTE_EXTRACTION"):
                worker(runtime, extraction, provider)
            control(runtime, operation)
        assert len(provider.generated) == 4
        with engine.begin() as connection:
            first, second = connection.execute(
                text("""
                SELECT rd.id, rd.document_id, p.id AS processing_id
                FROM revision_documents rd JOIN document_processing_runs p
                ON p.document_id = rd.document_id ORDER BY rd.id
            """)
            ).all()
            connection.execute(
                text("""
                INSERT INTO page_artifacts
                    (document_page_id, processing_run_id, artifact_type, storage_key, mime_type,
                     size_bytes, sha256, width_px, height_px, effective_dpi)
                SELECT id, :run, 'THUMBNAIL', 'retirement/thumbnail.webp', 'image/webp',
                       4, repeat('a', 64), 200, 300, 72
                FROM document_pages WHERE document_id=:document AND page_number=1
            """),
                {"run": first.processing_id, "document": first.document_id},
            )
            run = make_classification_run(
                connection, first.document_id, first.processing_id, status="COMPLETED"
            )
            prediction = make_prediction(
                connection, run, first.document_id, predicted_type="SHOP_DRAWING"
            )
            connection.execute(
                text("""
                UPDATE revision_documents SET document_type='SHOP_DRAWING',
                    accepted_classification_prediction_id=:prediction,
                    equipment_type='BUS', equipment_subtype='PANELBOARD',
                    equipment_scope='SINGLE', equipment_tag='MAIN',
                    decision_revision=7, notes='Accepted design metadata'
                WHERE id=:id
            """),
                {"prediction": prediction, "id": first.id},
            )
            run = make_classification_run(
                connection, second.document_id, second.processing_id, status="COMPLETED"
            )
            make_prediction(connection, run, second.document_id, predicted_type="MIXED_DOCUMENT")
            make_classification_run(
                connection,
                second.document_id,
                second.processing_id,
                classifier_identity_hash="unfinished",
            )
            connection.execute(
                text("""
                UPDATE revision_documents SET document_type='PANEL_SCHEDULE', decision_revision=3
                WHERE id=:id
            """),
                {"id": second.id},
            )
            connection.execute(
                text("""
                CREATE VIEW retirement_interruption AS SELECT id FROM classification_predictions
            """)
            )

        def retained(metadata_key):
            with engine.connect() as connection:
                records = {
                    table: connection.scalars(
                        text(f"SELECT to_jsonb(r) FROM {table} r ORDER BY to_jsonb(r)::text")
                    ).all()
                    for table in inspect(connection).get_table_names()
                    if table not in PHASE4_TABLES | {"alembic_version", "revision_documents"}
                }
                records["revision_documents"] = connection.execute(
                    text(f"""
                    SELECT id, project_id, revision_id, document_id, origin,
                           inherited_from_revision_id, status, document_type, document_number,
                           description, notes, equipment_type, equipment_choice, equipment_subtype,
                           equipment_scope, equipment_tag, {metadata_key},
                           added_at, added_by, removed_at, removed_by
                    FROM revision_documents ORDER BY id
                """)
                ).all()
                return records

        before = retained("decision_revision")
        assert before["page_artifacts"]
        assert before["extraction_document_plans"]
        assert before["extraction_document_citations"]
        with pytest.raises(AssertionError, match="pending or running records"):
            _alembic(scratch_url, "upgrade", AFTER)
        approved_args = ("-x", f"document_type_retirement={scratch_url.database}", "upgrade", AFTER)
        with pytest.raises(AssertionError, match="DependentObjectsStillExist"):
            _alembic(scratch_url, *approved_args)
        assert _version(engine) == BEFORE
        assert retained("decision_revision") == before
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT count(*) FROM classification_predictions")) == 2
            assert (
                connection.scalar(
                    text("""
                SELECT tgenabled FROM pg_trigger
                WHERE tgrelid='revision_documents'::regclass
                AND tgname='classification_document_provenance_guard'
            """)
                )
                == "O"
            )
            connection.execute(text("DROP VIEW retirement_interruption"))

        _alembic(scratch_url, *approved_args)
        assert _version(engine) == AFTER
        assert retained("metadata_revision") == before
        inspector = inspect(engine)
        assert PHASE4_TABLES.isdisjoint(inspector.get_table_names())
        types = {item["name"] for item in inspector.get_enums()}
        assert types.isdisjoint(PHASE4_ENUMS | {"document_classification"})
        assert "document_type" in types
        assert status(runtime, operation)["phase"] == "settled"
    finally:
        engine.dispose()
