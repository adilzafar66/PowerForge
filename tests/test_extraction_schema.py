"""Cutover guards on a disposable database."""

import pytest
from sqlalchemy import create_engine, inspect, text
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
