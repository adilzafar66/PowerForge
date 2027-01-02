"""Exercise document extraction and the migration against disposable PostgreSQL."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from engineering_support import seed_revision
from powerforge_document_model import ProcessingRunStatus, SourceUnit
from powerforge_document_processing.models import (
    Document,
    DocumentPage,
    DocumentProcessingRun,
    RevisionDocument,
)
from powerforge_extraction.attributes.routing import VerifiedConfiguration
from powerforge_extraction.audit.storage import (
    ResponseAudit,
    RetainedOutput,
    audit_prefix,
)
from powerforge_extraction.orchestration.requests import build_recognition_request
from powerforge_extraction.persistence.controls import (
    RunExecution,
    UnitExecution,
)
from powerforge_extraction.persistence.enums import (
    AICallOutcome,
    ExtractionRunStatus,
    WorkUnitStatus,
)
from powerforge_extraction.persistence.models import (
    ExtractionAICall,
    ExtractionRun,
    ExtractionWorkUnit,
)
from powerforge_extraction.persistence.relations import (
    APPLICABILITY,
    CITATIONS,
    MEMBERS,
    OCCURRENCES,
    PAGES,
    RESULTS,
    WORKFLOWS,
)
from powerforge_extraction.persistence.results import (
    read_claims,
    read_plan,
    read_result_history,
    record_review,
)
from powerforge_extraction.persistence.schema import require_extraction_schema
from powerforge_extraction.persistence.workflow import (
    attempt_binding,
    create_workflow,
    publish_result,
    read_recognition,
    seal_plan,
)
from powerforge_extraction.recognition.admission import SourceDescription
from powerforge_extraction.sources.document import (
    SourceBinding,
    digest,
    prepare_source,
)
from test_document_extraction import _assertion, _pdf, _provider, _row
from test_migration_0006 import _alembic
from test_migration_0006 import scratch_url as scratch_url

pytestmark = pytest.mark.integration
PREVIOUS = "65_0025_parent_batches"
HEAD = "65_0029_document_types"


def _source(session):
    project, revision = seed_revision(session)
    raw = _pdf(3)
    document = Document(
        project_id=project,
        original_filename="fixture.pdf",
        storage_key=f"test/{uuid4()}",
        mime_type="application/pdf",
        file_extension="pdf",
        size_bytes=len(raw),
        sha256=digest(raw),
    )
    session.add(document)
    session.flush()
    now = datetime.now(UTC)
    processing = DocumentProcessingRun(
        document_id=document.id,
        processor_version="fixture",
        profile_version="fixture",
        profile_hash="a" * 64,
        status=ProcessingRunStatus.COMPLETED,
        pages_processed=3,
        pages_total=3,
        started_at=now,
        completed_at=now,
    )
    # Use the columns shared by both sides of the migration.
    association_id = session.execute(
        text("""INSERT INTO revision_documents
            (project_id, revision_id, document_id, origin, description)
            VALUES (:project, :revision, :document, 'UPLOADED', 'PRESERVE') RETURNING id"""),
        {"project": project, "revision": revision, "document": document.id},
    ).scalar_one()
    pages = [
        DocumentPage(
            document_id=document.id,
            page_number=n,
            source_width=200,
            source_height=300,
            source_unit=SourceUnit.POINTS,
            rotation_degrees=0,
        )
        for n in range(1, 4)
    ]
    session.add_all([processing, *pages])
    session.flush()
    binding = SourceBinding(
        project_id=str(project),
        revision_id=str(revision),
        revision_document_id=str(association_id),
        processing_run_id=str(processing.id),
        source_sha256=document.sha256,
        page_ids=tuple(str(page.id) for page in pages),
    )
    session.commit()
    return prepare_source(raw, binding)


@pytest.fixture
def database(scratch_url):
    _alembic(scratch_url, "upgrade", HEAD)
    engine = create_engine(scratch_url)
    try:
        yield sessionmaker(engine, expire_on_commit=False)
    finally:
        engine.dispose()


def _launch(factory, source, request):
    with factory.begin() as session:
        run = create_workflow(session, source, request, provider="fake")
        assert create_workflow(session, source, request, provider="fake").id == run.id
        run.status = ExtractionRunStatus.RUNNING
        run.started_at = datetime.now(UTC)
        session.add(RunExecution(run_id=run.id, configuration={"max_calls": 20}))
        return run.id


def _attempt(session, run_id, request, *, retry=None):
    run = session.get(ExtractionRun, run_id)
    binding = attempt_binding(session, run_id, request.unit.unit_id if request.unit else None)
    now = datetime.now(UTC)
    work = ExtractionWorkUnit(
        run_id=run_id,
        document_id=run.document_id,
        processing_run_id=run.processing_run_id,
        unit_key=binding.key,
        stage=binding.stage,
        attempt_number=2 if retry else 1,
        retry_of_work_unit_id=retry,
        required=True,
        page_numbers=list(binding.pages),
        execution_metadata=binding.execution_metadata,
        status=WorkUnitStatus.RUNNING,
        started_at=now,
        heartbeat_at=now,
        lease_expires_at=now + timedelta(minutes=5),
    )
    session.add(work)
    session.flush()
    token = uuid4()
    session.add(
        UnitExecution(
            work_unit_id=work.id,
            run_id=run_id,
            unit_key=work.unit_key,
            token=token,
            available_at=now,
            dispatch_after=now,
            hard_deadline_at=now + timedelta(minutes=5),
            provider_started_at=now,
            provider_request_hash=binding.body_sha256,
        )
    )
    session.flush()
    _lease(session, token)
    return work, token


def _lease(session, token):
    session.execute(
        text("SELECT set_config('powerforge.extraction_lease_token', :token, true)"),
        {"token": str(token)},
    )


def _retained_fixture(work, response, now):
    return RetainedOutput(
        f"{audit_prefix(30, work.stage)}{work.id}/response.json",
        digest(response),
        len(response),
        now + timedelta(days=30),
    )


def _publish(session, work, request, response):
    now = datetime.now(UTC)
    retained = _retained_fixture(work, response, now)
    telemetry = ExtractionAICall(
        work_unit_id=work.id,
        run_id=work.run_id,
        document_id=work.document_id,
        processing_run_id=work.processing_run_id,
        provider="fake",
        model="gpt-6.1-terra",
        prompt_version="fixture",
        prompt_hash=request.body_sha256,
        schema_version="fixture",
        outcome=AICallOutcome.SUCCEEDED,
        started_at=work.started_at,
        finished_at=now,
        duration_ms=0,
        input_tokens=10,
        output_tokens=5,
    )
    identity = publish_result(
        session, work, request, response, retained, finished_at=now, telemetry=telemetry
    )
    later_receipt = replace(retained, expires_at=now + timedelta(days=31))
    assert (
        publish_result(session, work, request, response, later_receipt, finished_at=now) == identity
    )
    return identity


def test_document_inventory_and_claims_with_bound_membership(database):
    with database() as session:
        source = _source(session)
    stage1 = build_recognition_request(source, selection=(1, 3))
    run_id = _launch(database, source, stage1)
    eligible = _row(equipment_type="LV_BREAKER")
    raw = _provider(
        {
            "equipment": [
                eligible,
                eligible,
                eligible | {"kind": "group", "quantity": 7},
                eligible
                | {
                    "position": "A separately identified position",
                    "sources": [
                        {"page": 1, "description": "Breaker schedule"},
                        {"page": 2, "description": "Unselected reference"},
                    ],
                },
            ],
            "unresolved": ["The group may overlap with named equipment."],
        }
    )
    with database.begin() as session:
        work, _ = _attempt(session, run_id, stage1)
        recognition_id = _publish(session, work, stage1, raw)
        recognition_work_id = work.id
    with database.begin() as session:
        recognition = read_recognition(session, run_id)
        assert recognition.raw_response == b"" and recognition.result_identity == recognition_id
        assert [occ.ordinal for occ in recognition.occurrences] == [1, 2, 3, 4]
        assert recognition.unresolved == ("The group may overlap with named equipment.",)
        assert [diag.code for diag in recognition.diagnostics] == ["source_outside_request"]
        a, b, group, individual = recognition.occurrences
        proof = VerifiedConfiguration(
            recognition_id,
            (a.occurrence_id, b.occurrence_id),
            (SourceDescription(1, "Schedule explicitly selects the common breaker"),),
        )
        plan = seal_plan(session, run_id, source, verified_configurations=(proof,))
        assert seal_plan(session, run_id, source, verified_configurations=(proof,)) == plan
        with pytest.raises(ValueError, match="different sealed plan"):
            seal_plan(session, run_id, source)
    shared, grouped, single = plan.requests
    assert [request.unit.quantity for request in plan.requests] == [2, 7, 1]
    assert grouped.unit.member_ids == (group.occurrence_id,)
    assert single.unit.member_ids == (individual.occurrence_id,)
    assert a.occurrence_id != b.occurrence_id

    response = _provider(
        {
            "assertions": [
                _assertion("interrupting_rating", 25, "kA", conditions="Project schedule"),
                _assertion(
                    "interrupting_rating",
                    35,
                    "kA",
                    conditions="Catalogue at 600 Vac",
                    evidence=[{"page": 3, "anchor": "Catalogue selection row"}],
                ),
                _assertion(
                    "interrupting_rating",
                    "37.5",
                    "kA",
                    origin="CALCULATED",
                    relationship="Calculated using reported contributions",
                    inputs=[
                        {
                            "name": "Contribution",
                            "value": "37.5",
                            "unit": "kA",
                            "evidence": [{"page": 3, "anchor": "Reported contributions"}],
                        }
                    ],
                ),
                _assertion(
                    "interrupting_rating",
                    None,
                    None,
                    origin="UNRESOLVED",
                    reason="Nominal schedule and reference data disagree",
                ),
                _assertion(
                    "interrupting_rating",
                    45,
                    "kA",
                    evidence=[{"page": 2, "anchor": "Out-of-scope source"}],
                ),
            ]
        }
    )
    with database.begin() as session:
        work, _ = _attempt(session, run_id, shared)
        _publish(session, work, shared, response)
        attribute_work_id = work.id
    for request in (grouped, single):
        with database.begin() as session:
            work, _ = _attempt(session, run_id, request)
            _publish(
                session,
                work,
                request,
                _provider(
                    {
                        "assertions": [
                            _assertion("pole_count", 3, None),
                        ]
                    }
                ),
            )
    with database.begin() as session:
        assert read_plan(session, run_id)["plan_hash"] == plan.identity
        audit = session.get(ResponseAudit, recognition_work_id)
        assert audit.document_page_id is None and audit.output_sha256 == digest(raw)
        shared_claims = read_claims(session, run_id, unit_id=shared.unit.unit_id)
        assert [claim["proposal"]["value"] for claim in shared_claims] == [25, 35, "37.5", None]
        assert [claim["canonical_value"] for claim in shared_claims] == ["25", "35", "37.5", None]
        assert {
            (loc["input_ordinal"], loc["page_number"]) for loc in shared_claims[2]["citations"]
        } == {(0, 1), (1, 3)}
        assert {str(loc["document_page_id"]) for loc in shared_claims[2]["citations"]} == {
            source.binding.page_ids[0],
            source.binding.page_ids[2],
        }
        assert all(len(item["members"]) == 2 for item in shared_claims)
        assert {m["disposition"] for m in shared_claims[3]["members"]} == {"unresolved"}
        assert len(read_claims(session, run_id, unit_id=grouped.unit.unit_id)[0]["members"]) == 1
        assert (
            session.scalar(
                select(RESULTS.c.status).where(RESULTS.c.work_unit_id == attribute_work_id)
            )
            == "partial"
        )
        assert session.scalar(text("SELECT count(*) FROM equipment")) == 0

        note = {
            "actor": "engineer",
            "disposition": "supported",
            "rationale": "Verified in sources",
            "evidence": ({"page": 1, "anchor": "Selected project schedule"},),
        }
        first_review = record_review(
            session,
            run_id,
            attribute_work_id,
            1,
            a.occurrence_id,
            previous_id=None,
            **note,
        )
        record_review(
            session,
            run_id,
            attribute_work_id,
            2,
            a.occurrence_id,
            previous_id=None,
            prerequisites=(first_review,),
            **note,
        )
        assert {
            m["effective_disposition"]
            for m in read_claims(session, run_id, unit_id=shared.unit.unit_id)[1]["members"]
        } == {"supported", None}
        record_review(
            session,
            run_id,
            attribute_work_id,
            1,
            a.occurrence_id,
            previous_id=first_review,
            actor="engineer",
            disposition="withheld",
            rationale="Selection was revised",
            correction={"value": 25, "unit": "kA", "conditions": "Schedule value only"},
        )
        corrected = read_claims(session, run_id, unit_id=shared.unit.unit_id)[0]
        assert corrected["proposal"]["conditions"] == "Project schedule"
        assert any(
            (owner["reviewed_correction"] or {}).get("conditions") == "Schedule value only"
            for owner in corrected["members"]
        )
        assert {
            m["effective_disposition"]
            for m in read_claims(session, run_id, unit_id=shared.unit.unit_id)[1]["members"]
        } == {"withheld", None}

        # SQL must reject attempts to attach a new subject or alter the admitted record.
        claim = shared_claims[0]
        with pytest.raises(DBAPIError), session.begin_nested():
            session.execute(
                APPLICABILITY.insert().values(
                    work_unit_id=attribute_work_id,
                    run_id=run_id,
                    unit_id=claim["unit_id"],
                    assertion_ordinal=1,
                    occurrence_id=group.occurrence_id,
                    disposition="proposed",
                )
            )
        with pytest.raises(DBAPIError), session.begin_nested():
            session.execute(OCCURRENCES.update().values(observation={}))
        with pytest.raises(DBAPIError), session.begin_nested():
            session.execute(
                CITATIONS.insert().values(
                    work_unit_id=attribute_work_id,
                    run_id=run_id,
                    unit_id=claim["unit_id"],
                    assertion_ordinal=1,
                    input_ordinal=0,
                    locator_ordinal=4,
                    page_number=2,
                    anchor="Foreign locator",
                )
            )


def test_cross_run_source_and_lease_rollback(database):
    with database() as session:
        source = _source(session)
        foreign = _source(session)
    request = build_recognition_request(source, selection=(1, 3))
    run_id = _launch(database, source, request)
    foreign_run_id = _launch(database, foreign, build_recognition_request(foreign))
    with database.begin() as session:
        with pytest.raises(DBAPIError), session.begin_nested():
            session.execute(
                PAGES.insert().values(
                    run_id=run_id,
                    document_id=session.get(ExtractionRun, foreign_run_id).document_id,
                    document_page_id=foreign.binding.page_ids[1],
                    page_number=2,
                )
            )
        work, token = _attempt(session, run_id, request)
        work_id = work.id
    raw = _provider({"equipment": [_row(equipment_type="LV_BREAKER")], "unresolved": []})
    with pytest.raises(DBAPIError, match="lease does not authorize publication"):
        with database.begin() as session:
            _lease(session, uuid4())
            _publish(session, session.get(ExtractionWorkUnit, work_id), request, raw)
    with database.begin() as session:
        assert session.get(ResponseAudit, work_id) is None
        assert read_recognition(session, run_id) is None
        work = session.get(ExtractionWorkUnit, work_id)
        assert work.status == "RUNNING"
        _lease(session, token)
        _publish(session, work, request, raw)
    with database.begin() as session:
        plan = seal_plan(session, run_id, source)
        foreign_occurrence = read_recognition(session, run_id).occurrences[0]
        assert len(plan.requests) == 1
        with pytest.raises(DBAPIError), session.begin_nested():
            session.execute(
                MEMBERS.insert().values(
                    run_id=foreign_run_id,
                    unit_id=plan.requests[0].unit.unit_id,
                    occurrence_id=foreign_occurrence.occurrence_id,
                )
            )
        with pytest.raises(DBAPIError), session.begin_nested():
            _attempt(session, run_id, request)


def test_populated_predecessor_migrates_without_rewriting_document_state(scratch_url):
    _alembic(scratch_url, "upgrade", PREVIOUS)
    engine = create_engine(scratch_url)
    try:
        with Session(engine) as session:
            source = _source(session)
            project = UUID(source.binding.project_id)
            revision = UUID(source.binding.revision_id)
            lineage = session.scalar(
                text("INSERT INTO equipment_lineages(project_id) VALUES (:p) RETURNING id"),
                {"p": project},
            )
            equipment = session.scalar(
                text("""
                INSERT INTO equipment(project_id,revision_id,lineage_id,equipment_type)
                VALUES (:p,:r,:l,'BUS') RETURNING id
                """),
                {"p": project, "r": revision, "l": lineage},
            )
            session.commit()
        with pytest.raises(AssertionError, match="Explicit cutover authorization required"):
            _alembic(scratch_url, "upgrade", HEAD)
        _alembic(scratch_url, "-x", f"extraction_cutover={scratch_url.database}", "upgrade", HEAD)
        with Session(engine) as session:
            require_extraction_schema(session)
            assert session.scalar(select(RevisionDocument.description)) == "PRESERVE"
            assert session.scalar(text("SELECT id FROM equipment")) == equipment
            assert session.scalars(select(DocumentPage.id).order_by(DocumentPage.page_number)).all()
            assert session.scalar(select(func.count()).select_from(WORKFLOWS)) == 0
            create_workflow(session, source, build_recognition_request(source), provider="fake")
            session.commit()
    finally:
        engine.dispose()


def test_invalid_recognition_is_audited_and_can_retry_to_empty_plan(database):
    with database() as session:
        source = _source(session)
    request = build_recognition_request(source)
    run_id = _launch(database, source, request)
    with database.begin() as session:
        attempt, _ = _attempt(session, run_id, request)
        _publish(
            session,
            attempt,
            request,
            _provider({"equipment": [], "unresolved": []}, status="incomplete"),
        )
        assert attempt.status == "FAILED"
        failed_id = attempt.id
    with database.begin() as session:
        assert read_recognition(session, run_id) is None
        assert read_result_history(session, run_id)[0]["status"] == "invalid"
        with pytest.raises(ValueError, match="committed recognition"):
            seal_plan(session, run_id, source)
        attempt, _ = _attempt(session, run_id, request, retry=failed_id)
        _publish(session, attempt, request, _provider({"equipment": [], "unresolved": []}))
        different = _provider({"equipment": [_row()], "unresolved": []})
        now = datetime.now(UTC)
        retained = _retained_fixture(attempt, different, now)
        with pytest.raises(ValueError, match="Conflicting publication"):
            publish_result(session, attempt, request, different, retained, finished_at=now)
    with database.begin() as session:
        run = session.get(ExtractionRun, run_id)
        with pytest.raises(DBAPIError, match="sealed and settled"), session.begin_nested():
            run.status = ExtractionRunStatus.COMPLETED
            session.flush()
        plan = seal_plan(session, run_id, source)
        assert plan.status == "empty" and plan.requests == ()
        run.status = ExtractionRunStatus.COMPLETED


def test_database_rolls_back_missing_claims_and_the_response_audit(database, monkeypatch):
    from powerforge_extraction.persistence import workflow as persistence

    with database() as session:
        source = _source(session)
    stage1 = build_recognition_request(source)
    run_id = _launch(database, source, stage1)
    with database.begin() as session:
        work, _ = _attempt(session, run_id, stage1)
        _publish(session, work, stage1, _provider({"equipment": [_row()], "unresolved": []}))
    with database.begin() as session:
        (request,) = seal_plan(session, run_id, source).requests
        work, token = _attempt(session, run_id, request)
        work_id = work.id
    response = _provider({"assertions": [_assertion("nominal_voltage", 208, "V")]})
    with monkeypatch.context() as patch:
        patch.setattr(persistence, "_store_claims", lambda *args: None)
        with pytest.raises(DBAPIError, match="missing admitted ordinals"):
            with database.begin() as session:
                _lease(session, token)
                _publish(session, session.get(ExtractionWorkUnit, work_id), request, response)
    with database.begin() as session:
        assert session.get(ResponseAudit, work_id) is None
        assert session.get(ExtractionWorkUnit, work_id).status == "RUNNING"
        assert (
            session.scalar(select(ExtractionAICall).where(ExtractionAICall.work_unit_id == work_id))
            is None
        )
        assert not read_claims(session, run_id)
        _lease(session, token)
        _publish(session, session.get(ExtractionWorkUnit, work_id), request, response)
