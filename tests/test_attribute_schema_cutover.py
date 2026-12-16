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
def test_prior_head_upgrade_is_scoped(request, obsolete_run):
    if os.getenv("RUN_ATTRIBUTE_CUTOVER_REHEARSAL") != ("blocked" if obsolete_run else "preserve"):
        pytest.skip("Use a dedicated prior-head disposable database for this arm")
    url = make_url(os.environ["DATABASE_URL"])
    assert url.host == "127.0.0.1" and url.database.startswith("f1c5c_prior_")
    ctx = request.getfixturevalue("operation_context")
    source = new_source(ctx, "preservation.pdf")
    preparation_run_id = preparation(ctx, source)
    if obsolete_run:
        # Seed the N-head row that the O migration refuses. Current operation
        # admission requires columns introduced after N.
        with ctx["factory"].begin() as db:
            obsolete_run_id = db.execute(
                text(
                    """
                    INSERT INTO extraction_runs (
                        document_id, processing_run_id, extractor_version, schema_version,
                        registry_version, profile_version, profile_hash, input_identity_hash,
                        provider, model, prompt_version, prompt_hash, selected_pages, stages,
                        input_artifact_ids, status
                    )
                    SELECT document_id, processing_run_id, 'prior-fixture', 'prior-fixture',
                           'prior-fixture', 'phase-6r-profile-v1', repeat('a', 64),
                           repeat('b', 64), 'fake', 'prior-fixture', 'prior-fixture',
                           repeat('c', 64), selected_pages,
                           '["EQUIPMENT_RECOGNITION","ATTRIBUTE_EXTRACTION"]',
                           input_artifact_ids, 'FAILED'
                    FROM extraction_runs
                    WHERE id = :preparation
                    RETURNING id
                    """
                ),
                {"preparation": preparation_run_id},
            ).scalar_one()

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
        if obsolete_run:
            assert (
                session.scalar(
                    text("SELECT execution_purpose FROM extraction_runs WHERE id = :id"),
                    {"id": obsolete_run_id},
                )
                == "EXTRACTION"
            )
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == (
            "6r_0014n_recognition_persistence" if obsolete_run else "6r_0014t_parent_evidence"
        )
        columns = session.scalars(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name='extraction_candidates'"
            )
        ).all()
        assert ("raw_value" in columns) is obsolete_run
        assert ("normalization" in columns) is not obsolete_run


def test_extraction_only_cleanup_and_successor(request, monkeypatch, tmp_path):
    """An explicit disposable-only rehearsal with an actual prior-head database."""
    import shutil
    import subprocess
    from hashlib import sha256
    from types import SimpleNamespace

    from sqlalchemy import select

    from documents_support import client
    from extraction_worker import extraction_tasks
    from powerforge_ai.extraction import AttributeOutput, ExecutionUsage
    from powerforge_document_processing.models import RevisionDocument
    from powerforge_extraction.enrichment_service import start_preparation
    from powerforge_extraction.execution import execute_unit
    from powerforge_extraction.layout_execution import execute_enrichment
    from powerforge_extraction.models import ExtractionRun, ExtractionWorkUnit
    from powerforge_extraction.operation_models import ExtractionOperation
    from powerforge_extraction.operations import cancel_operation
    from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult
    from test_extraction_operations import (
        advance,
        canonical_attribute,
        detail_operation,
        reviewed,
        start_operation,
        wait_for_availability,
    )

    if os.getenv("RUN_ATTRIBUTE_CUTOVER_REHEARSAL") != "cleanup":
        pytest.skip("Requires an explicitly isolated prior-head cutover database")
    url = make_url(os.environ["DATABASE_URL"])
    assert url.host == "127.0.0.1" and url.database == "f1c5d_cutover"
    root = Path(__file__).resolve().parents[1]
    ctx = request.getfixturevalue("operation_context")
    source = new_source(ctx, "cutover-preserved-source.pdf")
    factory = ctx["factory"]
    with factory.begin() as db:
        membership = db.get(RevisionDocument, UUID(source["revision_document_id"]))
        native_run = start_preparation(
            db,
            ctx["settings"],
            membership.document_id,
            UUID(source["processing_run_id"]),
            [1],
            [],
            membership.id,
        )
        native_unit = db.scalar(
            select(ExtractionWorkUnit.id).where(ExtractionWorkUnit.run_id == native_run.id)
        )
    assert execute_enrichment(
        native_unit,
        factory,
        ctx["storage"],
        ctx["settings"],
        lambda: pytest.fail("The native cutover fixture must not invoke OCR"),
    )
    with monkeypatch.context() as prior:
        prior.setattr(stage_execution, "require_extraction_schema", lambda _: None)
        operation_id, run_id, units = admitted_page(ctx, source)

    with factory.begin() as db:
        ids = (UUID(ctx["project_id"]), UUID(ctx["revision_id"]))
        model = EngineeringModelService(db, commit=False)
        bus = model.create_equipment(*ids, "BUS", tag="CUTOVER-CONTROL")
        model.set_attribute(*ids, bus.id, "nominal_voltage", InformationState.PRESENT, value=1)
        topology = TopologyService(db, commit=False)
        a = topology.create_electrical_node(*ids, label="Upstream")
        b = topology.create_electrical_node(*ids, label="Downstream")
        topology.create_connection(*ids, a.id, b.id)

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
        "equipment",
        "equipment_attributes",
        "equipment_lineages",
        "model_nodes",
        "model_connections",
    )
    retired = (
        "extraction_operations",
        "extraction_operation_requests",
        "extraction_operation_items",
        "extraction_operation_previews",
        "extraction_stage_results",
        "extraction_candidates",
        "extraction_evidence",
        "extraction_response_audits",
        "extraction_response_audit_reads",
        "run_source_enrichment_bindings",
    )

    def snapshot(tables):
        with factory() as db:
            return {
                table: db.execute(
                    text(
                        f"SELECT count(*), md5(coalesce(string_agg(to_jsonb(t)::text, ',' "
                        f"ORDER BY to_jsonb(t)::text), '')) FROM {table} t"
                    )
                ).one()
                for table in tables
            }

    def source_objects():
        return {key: sha256(obj.data).hexdigest() for key, obj in ctx["storage"].objects.items()}

    psql = shutil.which("psql")
    assert psql, "Add PostgreSQL client utilities to PATH"
    client_url = url.set(drivername="postgresql").render_as_string(hide_password=False)
    with factory() as db:
        cluster_id = db.scalar(text("SELECT system_identifier FROM pg_control_system()"))
        pins = {
            "target_db": url.database,
            "target_system_identifier": str(cluster_id),
            "source_head": "6r_0014n_recognition_persistence",
        }
        for name, query in {
            "run_ids": "SELECT id FROM extraction_runs WHERE execution_purpose='EXTRACTION'",
            "operation_ids": "SELECT id FROM extraction_operations",
            "preview_ids": "SELECT id FROM extraction_operation_previews",
        }.items():
            pins[name] = ",".join(map(str, db.scalars(text(query))))

    def cleanup(**overrides):
        args = [psql, "-X", "--no-password", "-d", client_url]
        for key, value in (pins | overrides).items():
            args += ["-v", f"{key}={value}"]
        return subprocess.run(
            [*args, "-f", str(root / "database/maintenance/page_attribute_cutover.sql")],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    originals = snapshot(preserve)
    objects = source_objects()
    assert objects and all(count > 0 for count, _ in originals.values())
    with factory() as db:
        old_work = db.scalars(
            select(ExtractionWorkUnit.id)
            .join(ExtractionRun)
            .where(
                ExtractionRun.execution_purpose == "EXTRACTION",
            )
        ).all()
        retained_source = db.execute(
            text(
                "SELECT count(*), md5(string_agg(to_jsonb(r)::text, ',' ORDER BY r.id)) "
                "FROM extraction_runs r WHERE execution_purpose<>'EXTRACTION'"
            )
        ).one()
    assert set(units.values()) <= set(old_work)
    with factory.begin() as db:
        db.execute(
            text(
                "INSERT INTO extraction_response_audit_reads(work_unit_id) "
                "SELECT work_unit_id FROM extraction_response_audits LIMIT 1"
            )
        )
    active_history = snapshot(retired)
    assert active_history["extraction_stage_results"][0] > 0
    assert active_history["extraction_candidates"][0] > 0
    assert active_history["extraction_evidence"][0] > 0
    assert active_history["extraction_response_audits"][0] > 0

    for overrides, error in (
        ({"target_db": "wrong_database"}, "Wrong cutover target"),
        ({"target_system_identifier": "0"}, "Wrong cutover target"),
        ({"source_head": "6r_0014l_server_owned_output"}, "Wrong cutover target"),
        ({"run_ids": ""}, "Cutover allowlists differ"),
        ({"operation_ids": ""}, "Cutover allowlists differ"),
        ({"preview_ids": ""}, "Cutover allowlists differ"),
        ({}, "Drain active extraction attempts"),
    ):
        failed = cleanup(**overrides)
        assert failed.returncode and error in failed.stderr, failed.stderr
        assert snapshot(retired) == active_history

    with factory.begin() as db:
        cancel_operation(db, ctx["settings"], db.get(ExtractionOperation, UUID(operation_id)))
        db.execute(
            text("CREATE TABLE cutover_negative_fixture (id uuid REFERENCES extraction_runs(id))")
        )
    drained_history = snapshot(retired)
    try:
        failed = cleanup()
        assert failed.returncode and "Unexpected cutover foreign-key dependency" in failed.stderr
        assert snapshot(retired) == drained_history
    finally:
        with factory.begin() as db:
            db.execute(text("DROP TABLE cutover_negative_fixture"))

    pg_dump, pg_restore = shutil.which("pg_dump"), shutil.which("pg_restore")
    assert pg_dump and pg_restore
    archive = tmp_path / "prior.dump"
    subprocess.run([pg_dump, "-Fc", "-f", archive, client_url], check=True, timeout=30)
    restored_url = url.set(drivername="postgresql", database="f1c5d_restore").render_as_string(
        hide_password=False
    )
    subprocess.run(
        [pg_restore, "--exit-on-error", "--no-owner", "-d", restored_url, archive],
        check=True,
        timeout=30,
    )
    backup_history = subprocess.check_output(
        [psql, "-XAt", "-d", restored_url, "-c", "SELECT count(*) FROM extraction_stage_results"],
        text=True,
        timeout=10,
    )
    assert int(backup_history) == active_history["extraction_stage_results"][0]

    completed = cleanup()
    assert completed.returncode == 0, completed.stderr
    assert snapshot(preserve) == originals
    assert source_objects() == objects
    assert all(count == 0 for count, _ in snapshot(retired).values())
    with factory() as db:
        assert db.get(ExtractionRun, run_id) is None
        assert (
            db.execute(
                text(
                    "SELECT count(*), md5(string_agg(to_jsonb(r)::text, ',' ORDER BY r.id)) "
                    "FROM extraction_runs r WHERE execution_purpose<>'EXTRACTION'"
                )
            ).one()
            == retained_source
        )

    command.upgrade(Config(str(root / "database/alembic.ini")), "head")
    route = ctx["operation_base"].removesuffix("/extraction")
    route += f"/documents/{source['revision_document_id']}/extraction"
    assert client.get(f"{route}/runs/{run_id}").status_code == 404
    with monkeypatch.context() as worker:
        worker.setattr(extraction_tasks, "_engine", lambda: factory.kw["bind"])
        worker.setattr(extraction_tasks, "get_settings", lambda: ctx["settings"])
        worker.setattr(extraction_tasks, "build_s3_storage", lambda _: ctx["storage"])
        worker.setattr(
            extraction_tasks,
            "provider_for",
            lambda _: pytest.fail("Stale queued execution must not construct a provider"),
        )
        for unit in old_work:
            extraction_tasks.execute_work_unit.run(str(unit))
    assert snapshot(preserve) == originals

    plan, body = reviewed(ctx, [source])
    (pinned_page,) = plan["items"][0]["pages"]
    assert pinned_page["reuse_layout"] and pinned_page["reuse_preparation"]
    started = start_operation(ctx, body)
    assert started.status_code == 202, started.text
    successor_operation = started.json()["id"]
    advance(ctx, successor_operation)
    detail = detail_operation(ctx, successor_operation)
    new_run = UUID(detail["items"][0]["extraction"]["run_id"])
    with factory() as db:
        new_units = dict(
            db.execute(
                select(ExtractionWorkUnit.stage, ExtractionWorkUnit.id).where(
                    ExtractionWorkUnit.run_id == new_run
                )
            ).all()
        )
    assert new_run != run_id

    def fake_provider(req):
        if req.stage == "EQUIPMENT_RECOGNITION":
            return FakeExtractionProvider("success").execute(req)
        from json import dumps

        return AttributeOutput(
            dumps({"assertions": [canonical_attribute()]}).encode(),
            ExecutionUsage(input_tokens=10, output_tokens=10),
            req,
        )

    for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
        wait_for_availability(ctx, new_units[stage])
        assert execute_unit(
            new_units[stage],
            factory,
            ctx["storage"],
            ctx["settings"],
            lambda _: SimpleNamespace(execute=fake_provider),
        )
    with factory() as db:
        assert db.get(ExtractionRun, new_run).status == "COMPLETED"
        stage = db.get(StageResult, new_units["ATTRIBUTE_EXTRACTION"])
        assert stage.payload["version"] == "attribute-assertions-v1"
        assert stage.payload["assertions"]
    reviewed = client.get(f"{route}/runs/{new_run}/candidates", params={"kind": "ATTRIBUTE"})
    assert reviewed.status_code == 200 and reviewed.json()["total"] > 0
    assert snapshot(preserve) == originals
    assert source_objects() == objects
