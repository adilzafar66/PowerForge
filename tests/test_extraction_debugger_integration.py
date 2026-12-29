"""The restricted operator can inspect admitted document results."""

from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from test_migration_0006 import scratch_url as scratch_url
from test_unified_execution import Provider, control, jobs, start, worker
from test_unified_execution import database as database
from test_unified_execution import runtime as runtime

pytestmark = pytest.mark.integration


def test_document_and_batch_results_are_visible_with_only_debugger_grants(runtime, monkeypatch):
    debugger = Path(__file__).resolve().parents[1] / "tools" / "extraction-debugger"
    monkeypatch.syspath_prepend(str(debugger))
    from queries import attempt_detail, list_attempts

    operation = start(runtime)
    provider = Provider()
    recognition = jobs(runtime, operation)[0]
    worker(runtime, recognition, provider)
    control(runtime, operation)
    batch = jobs(runtime, operation, "ATTRIBUTE_EXTRACTION")[0]
    worker(runtime, batch, provider)

    role = f"debugger_{uuid4().hex}"
    database_engine = runtime[0].kw["bind"]
    with database_engine.connect() as connection:
        connection.exec_driver_sql(f'CREATE ROLE "{role}"')
        grants = (debugger / "grant-operator.sql").read_text()
        grants = grants.replace(':"debugger_operator"', f'"{role}"')
        grants = grants.replace(':"DBNAME"', f'"{database_engine.url.database}"')
        connection.exec_driver_sql(grants)
        connection.exec_driver_sql(f'SET LOCAL ROLE "{role}"')
        engine = Mock(connect=lambda: nullcontext(connection))
        listed = list_attempts(
            engine,
            identity=recognition.run_id,
            validation=None,
            status=None,
            retention=None,
            cursor=None,
            limit=5,
        )
        assert {item.attempt_id for item in listed.items} == {recognition.id, batch.id}
        inventory = attempt_detail(engine, recognition.id).validated["inventory"]
        assert len(inventory) == 2
        result = attempt_detail(engine, batch.id).validated
        assert len(result["owners"]) == 2
        assert len(result["assertions"]) == 2
        with pytest.raises(DBAPIError, match="permission denied"):
            connection.exec_driver_sql("DELETE FROM extraction_document_results")
