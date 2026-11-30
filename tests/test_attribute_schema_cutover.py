"""Opt-in, prior-head upgrade rehearsal using a dedicated disposable database."""

import os
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from powerforge_api.services.engineering_model_service import EngineeringModelService
from powerforge_api.services.topology_service import TopologyService
from powerforge_engineering_model import InformationState
from powerforge_extraction import stage_execution
from test_extraction_operations import admitted_page, new_source, preparation
from test_extraction_operations import operation_context as operation_context

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("obsolete_run", [False, True])
def test_prior_head_upgrade_is_scoped(operation_context, monkeypatch, obsolete_run):
    if os.getenv("RUN_ATTRIBUTE_CUTOVER_REHEARSAL") != ("blocked" if obsolete_run else "preserve"):
        pytest.skip("Use a dedicated prior-head disposable database for this arm")
    url = make_url(os.environ["DATABASE_URL"])
    assert url.host == "127.0.0.1" and url.database.startswith("f1c5c_prior_")
    ctx = operation_context
    source = new_source(ctx, "preservation.pdf")
    if obsolete_run:
        with monkeypatch.context() as prior:
            prior.setattr(stage_execution, "require_extraction_schema", lambda _: None)
            admitted_page(ctx, source)
    else:
        preparation(ctx, source)

    def hashes(session, tables):
        return {
            table: session.scalar(
                text(
                    f"SELECT md5(coalesce(string_agg(to_jsonb(t)::text, ',' "
                    f"ORDER BY to_jsonb(t)::text), '')) FROM {table} t"
                )
            )
            for table in tables
        }

    preserve = (
        "projects",
        "project_revisions",
        "documents",
        "revision_documents",
        "document_processing_runs",
        "document_pages",
        "page_artifacts",
        "source_preparation_receipts",
        "source_enrichment_page_results",
        "source_enrichment_artifacts",
        "source_spatial_results",
        "extraction_runs",
        "equipment",
        "equipment_attributes",
        "model_nodes",
        "model_connections",
    )
    with ctx["factory"]() as session:
        ids = (UUID(ctx["project_id"]), UUID(ctx["revision_id"]))
        model = EngineeringModelService(session)
        bus = model.create_equipment(*ids, "BUS", tag="MANUAL-BUS")
        model.set_attribute(*ids, bus.id, "nominal_voltage", InformationState.PRESENT, value=1)
        topology = TopologyService(session)
        first = topology.create_electrical_node(*ids, label="Upstream")
        second = topology.create_electrical_node(*ids, label="Downstream")
        topology.create_connection(*ids, first.id, second.id)
        before = hashes(session, preserve)
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == (
            "6r_0014n_recognition_persistence"
        )
    config = Config(str(Path(__file__).resolve().parents[1] / "database/alembic.ini"))
    if obsolete_run:
        with pytest.raises(DBAPIError, match="clear incompatible extraction history"):
            command.upgrade(config, "head")
    else:
        command.upgrade(config, "head")
    with ctx["factory"]() as session:
        assert before == hashes(session, preserve)
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == (
            "6r_0014n_recognition_persistence" if obsolete_run else "6r_0014o_attribute_publication"
        )
        columns = session.scalars(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name='extraction_candidates'"
            )
        ).all()
        assert ("raw_value" in columns) is obsolete_run
        assert ("normalization" in columns) is not obsolete_run
