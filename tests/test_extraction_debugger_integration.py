"""The restricted operator can inspect admitted document results."""

from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from powerforge_extraction.attributes.admission import (
    _ASSERTIONS,
    _Calculated,
    _Established,
    _Unresolved,
)
from powerforge_extraction.persistence.relations import CLAIMS
from powerforge_extraction.persistence.results import read_claims
from test_document_extraction import _assertion
from test_extraction_execution import Provider, control, jobs, start, worker
from test_extraction_execution import database as database
from test_extraction_execution import runtime as runtime
from test_migration_0006 import scratch_url as scratch_url

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("origin", ["EXTRACTED", "CALCULATED", "UNRESOLVED"])
def test_document_and_batch_results_are_visible_with_only_debugger_grants(
    runtime, monkeypatch, origin
):
    debugger = Path(__file__).resolve().parents[1] / "tools" / "extraction-debugger"
    monkeypatch.syspath_prepend(str(debugger))
    from queries import attempt_detail, list_attempts

    operation = start(runtime)
    conflict = _assertion(
        "nominal_voltage",
        None,
        None,
        origin="UNRESOLVED",
        reason="Two ratings conflict at the same operating point",
        conditions="At the scheduled operating point",
    )
    if origin != "UNRESOLVED":
        conflict.update(origin=origin, value=208, unit="V")
    if origin == "CALCULATED":
        conflict.update(
            relationship="Voltage equals the documented contribution",
            inputs=[
                {
                    "name": "Documented voltage",
                    "value": 208,
                    "unit": "V",
                    "evidence": [{"page": 1, "anchor": "Bus rated voltage 208 V"}],
                }
            ],
        )
    historical = (
        conflict | {"needed_evidence": "Original panel nameplate"}
        if origin == "UNRESOLVED"
        else conflict
    )
    provider = Provider(assertions=[historical])
    recognition = jobs(runtime, operation)[0]
    worker(runtime, recognition, provider)
    control(runtime, operation)
    batch = jobs(runtime, operation, "ATTRIBUTE_EXTRACTION")[0]

    class LegacyUnresolved(_Unresolved):
        needed_evidence: str

    class LegacyEstablished(_Established):
        reason: str

    class LegacyCalculated(_Calculated):
        reason: str

    with monkeypatch.context() as patch:
        patch.setitem(
            _ASSERTIONS,
            origin,
            {
                "EXTRACTED": LegacyEstablished,
                "CALCULATED": LegacyCalculated,
                "UNRESOLVED": LegacyUnresolved,
            }[origin],
        )
        worker(runtime, batch, provider)

    with runtime[0]() as session:
        raw = session.scalars(select(CLAIMS.c.proposal).where(CLAIMS.c.work_unit_id == batch.id))
        assert list(raw) == [historical, historical]
        claims = read_claims(session, recognition.run_id)
        assert [row["proposal"] for row in claims] == [conflict, conflict]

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
        for assertion in result["assertions"]:
            assert "needed_evidence" not in assertion
            assert {key: assertion[key] for key in conflict} == conflict
        with pytest.raises(DBAPIError, match="permission denied"):
            connection.exec_driver_sql("DELETE FROM extraction_document_results")
