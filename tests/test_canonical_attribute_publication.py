"""Exercise the successor writer, constraints and query projections on PostgreSQL."""

import json
from dataclasses import replace
from uuid import uuid4

import pymupdf
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from documents_support import client
from powerforge_ai.extraction import AttributeOutput, ExecutionUsage
from powerforge_document_processing.storage import InMemoryObjectStorage
from powerforge_extraction import evidence_localization, publication_records
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.publication_records import AttributeOwner, Candidate, Fragment
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_execution import FakeExtractionProvider, StageResult
from test_enrichment_native import native_pdf
from test_extraction_operations import admitted_page, canonical_attribute, new_source
from test_extraction_operations import operation_context as operation_context

pytestmark = pytest.mark.integration

BOX = {
    "region": {"x": "0.08", "y": "0.7", "width": "0.7", "height": "0.2"},
    "whole_page_basis": None,
}


@pytest.fixture
def page(operation_context, request):
    ctx = operation_context
    ctx["settings"].extraction_use_fake_provider = False
    with pymupdf.open(stream=native_pdf(), filetype="pdf") as doc:
        pdf_page = doc[0]
        pdf_page.insert_text(
            (0.15 * pdf_page.rect.width, 0.81 * pdf_page.rect.height),
            "Primary Voltage: 600 V",
        )
        pdf = doc.tobytes()
    source = new_source(ctx, "canonical-review-fixture.pdf", pdf)
    _, run, units = admitted_page(ctx, source)
    audit = InMemoryObjectStorage()

    def provider(request):
        if request.stage == "EQUIPMENT_RECOGNITION":
            result = FakeExtractionProvider("success").execute(request)
            first = json.loads(result.output_text)["equipment"][0]
            return replace(
                result,
                output_text=json.dumps(
                    {
                        "equipment": [first | {"tag": "TX-A"}, first | {"tag": "TX-B"}],
                    }
                ).encode(),
            )
        shared = dict(owner_mode="SHARED", owner_refs=["equipment-1", "equipment-2"])
        first_region = (
            BOX | {"region": BOX["region"] | {"x": "0.16"}}
            if getattr(request, "param", False)
            else BOX
        )
        return AttributeOutput(
            json.dumps(
                {
                    "assertions": [
                        canonical_attribute(
                            **shared, evidence=[first_region], condition="At normal load"
                        ),
                        canonical_attribute(source=None),
                        canonical_attribute(
                            **shared,
                            proposal={"value": "605", "unit": "V"},
                            evidence=[BOX],
                        ),
                        canonical_attribute(
                            origin="CALCULATED",
                            source=None,
                            rationale="Derived from the rated inputs",
                            inputs=[
                                {
                                    "name": "Base",
                                    "value": "600",
                                    "unit": "V",
                                    "origin": "EXTRACTED",
                                    "uncertain": True,
                                    "evidence": [
                                        {"region": None, "whole_page_basis": "Base rating note"},
                                        None,
                                    ],
                                }
                            ],
                            evidence=[],
                        ),
                        canonical_attribute(
                            owner_mode="UNCERTAIN",
                            owner_refs=["equipment-1", "equipment-2"],
                            evidence=[BOX] * 13,
                        ),
                    ]
                },
                ensure_ascii=False,
            ).encode(),
            ExecutionUsage(input_tokens=50, output_tokens=25),
            request,
        )

    def execute(stage):
        from types import SimpleNamespace

        return execute_unit(
            units[stage],
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: SimpleNamespace(execute=provider),
            audit_storage=audit,
        )

    assert execute("EQUIPMENT_RECOGNITION")
    return ctx, source, run, units, audit, execute


@pytest.mark.parametrize("page", [False, True], indirect=True, ids=["full-field", "clipped-label"])
def test_shared_candidate_signed_evidence_and_trace(page):
    ctx, source, run, units, audit_store, execute = page
    root = ctx["operation_base"].removesuffix("/extraction")
    route = f"{root}/documents/{source['revision_document_id']}/extraction"
    sources_url = f"{route}/runs/{run}/sources"
    recognition_only = client.get(sources_url)
    assert recognition_only.status_code == 200, recognition_only.text
    assert recognition_only.json()["items"][0]["assertion_counts"] is None
    stage_id = units["ATTRIBUTE_EXTRACTION"]
    assert execute("ATTRIBUTE_EXTRACTION")
    assert not execute("ATTRIBUTE_EXTRACTION")
    with ctx["factory"]() as session:
        recognition_audit = session.get(ResponseAudit, units["EQUIPMENT_RECOGNITION"])
        assert recognition_audit.stage == "EQUIPMENT_RECOGNITION"
        assert recognition_audit.received is None
        result = session.get(StageResult, stage_id)
        assert result is not None
        a, b, c, overflow = result.payload["assertions"]
        assert [item["local_ref"] for item in (a, b, c, overflow)] == [
            "attribute-1",
            "attribute-3",
            "attribute-4",
            "attribute-5",
        ]
        assert a["support_trace"]["competing_refs"] == ["attribute-3"]
        assert b["support_trace"]["competing_refs"] == ["attribute-1"]
        assert (a["source_support"], b["source_support"]) == ("TEXT_MATCH", "TEXT_MISMATCH")
        assert c["canonical_value"]["value"] == "0.6"
        assert "UNCERTAIN_DERIVATION" in c["review_reasons"]
        assert overflow["locator_overflow"] and overflow["locator_count"] == 13
        assert overflow["evidence"] == []

        audit = session.get(ResponseAudit, stage_id)
        assert (audit.received, audit.accepted, audit.quarantined) == (5, 4, 1)
        assert (
            json.loads(audit_store.get(audit.object_key).read())["assertions"][1]["source"] is None
        )

        rows = session.scalars(
            select(Candidate).where(Candidate.work_unit_id == stage_id).order_by(Candidate.ordinal)
        ).all()
        first, _, calc, _ = rows
        members = session.scalars(
            select(AttributeOwner)
            .where(AttributeOwner.candidate_id == first.id)
            .order_by(AttributeOwner.ordinal)
        ).all()
        assert len(members) == 2
        equipment_ids = [str(item.equipment_id) for item in members]
        input_evidence = session.scalars(
            select(Fragment).where(Fragment.candidate_id == calc.id).order_by(Fragment.ordinal)
        ).all()
        assert [item.input_ordinal for item in input_evidence] == [1, 1]
        assert [item.localization for item in input_evidence] == ["PAGE_REPORTED", "UNRESOLVED"]

        for table, where in (
            ("extraction_candidates", "work_unit_id=:id"),
            ("extraction_stage_results", "work_unit_id=:id"),
            ("extraction_attribute_owners", "work_unit_id=:id"),
            ("extraction_evidence", "work_unit_id=:id"),
        ):
            with pytest.raises(DBAPIError, match="immutable"), session.begin_nested():
                session.execute(text(f"DELETE FROM {table} WHERE {where}"), {"id": stage_id})
        row_id, fragment_id = first.id, input_evidence[0].id

    browse = f"{route}/runs/{run}/candidates"
    sources = client.get(sources_url)
    assert sources.status_code == 200, sources.text
    (source_page,) = sources.json()["items"]
    assert source_page["assertion_counts"] == {"received": 5, "accepted": 4, "quarantined": 1}
    for term in ("0.6", "kV", "0.6 kV"):
        matches = client.get(browse, params={"kind": "ATTRIBUTE", "search": term})
        assert matches.status_code == 200, matches.text
        assert str(calc.id) in {item["id"] for item in matches.json()["items"]}
    flat = client.get(browse, params={"kind": "ATTRIBUTE", "normalization": "NORMALIZED"})
    assert flat.status_code == 200, flat.text
    assert flat.json()["total"] == 4
    uncertain = client.get(
        browse, params={"view": "members", "group_id": "unassigned", "search": "TX-B"}
    )
    assert uncertain.status_code == 200, uncertain.text
    (review_item,) = uncertain.json()["items"]
    assert review_item["owner_mode"] == "UNCERTAIN"
    assert uncertain.json()["group"]["matching_attribute_count"] == 1
    expected = None
    for owner in equipment_ids:
        selected = client.get(
            browse,
            params={
                "view": "members",
                "group_id": owner,
                "candidate_id": str(row_id),
            },
        )
        assert selected.status_code == 200, selected.text
        (item,) = selected.json()["items"]
        assert item["id"] == str(row_id) and item["owner_mode"] == "SHARED"
        assert [owner["equipment_id"] for owner in item["proposed_owners"]] == equipment_ids
        assert item["reconciliation_eligibility"] == "RECONCILIATION_ELIGIBLE"
        assert "UNRESOLVED_OWNER" in item["review_reasons"]
        assert item["condition"] == "At normal load"
        assert item == (expected or item)
        expected = item
    evidence = client.get(f"{route}/evidence/{fragment_id}")
    assert evidence.status_code == 200, evidence.text
    assert evidence.json()["input_ordinal"] == 1 and evidence.json()["page_image"]["url"]
    foreign = new_source(ctx, "foreign.pdf")
    assert (
        client.get(
            f"{root}/documents/{foreign['revision_document_id']}/extraction/evidence/{fragment_id}"
        ).status_code
        == 404
    )


@pytest.mark.parametrize(
    "corruption",
    [
        "omitted-candidate",
        "wrong-number",
        "missing-owner",
        "extra-owner",
        "different-page",
        "missing-evidence",
        "wrong-evidence-input",
        "wrong-image",
        "overflow",
        "bad-binding",
        "foreign-reading",
        "wrong-peer",
        "omitted-peer",
    ],
)
def test_postgresql_rolls_back_inconsistent_attribute_publication(page, monkeypatch, corruption):
    ctx, _, _, units, _, execute = page
    publish = publication_records.publish

    def tamper_projection(session, stage, image, observations):
        if corruption == "omitted-candidate":
            observations = observations[:-1]
        elif corruption == "wrong-number":
            observations[0].fields["value_number"] += 1
        elif corruption == "missing-owner":
            observations[0].owner_refs = ("equipment-1",)
        elif corruption == "extra-owner":
            observations[0].owner_refs += ("equipment-2",)
        elif corruption == "different-page":
            stage.document_page_id = uuid4()
        elif corruption == "missing-evidence":
            observations[0].evidence.clear()
        elif corruption == "wrong-evidence-input":
            observations[2].evidence[0]["input_ordinal"] = 2
        elif corruption == "wrong-image":
            image = uuid4()
        return publish(session, stage, image, observations)

    assess = evidence_localization.assess_page_attribute_evidence

    def tamper_result(wire, result, source):
        result = assess(wire, result, source)
        rows = list(result.assertions)
        first = rows[0]
        trace = first.support_trace
        if corruption == "bad-binding":
            trace = trace.model_copy(update={"binding_sha256": "0" * 64})
        if corruption == "foreign-reading":
            witness = trace.witnesses[0].model_copy(update={"reading_refs": ("foreign-ref",)})
            trace = trace.model_copy(update={"witnesses": (witness,)})
        if corruption == "wrong-peer":
            trace = trace.model_copy(update={"competing_refs": ("attribute-4",)})
        if corruption == "omitted-peer":
            trace = trace.model_copy(update={"competing_refs": ()})
            first = first.model_copy(
                update={
                    "review_reasons": tuple(
                        r for r in first.review_reasons if r != "COMPETING_CLAIM"
                    )
                }
            )
        rows[0] = first.model_copy(update={"support_trace": trace})
        return result.model_copy(update={"assertions": tuple(rows)})

    if corruption == "overflow":
        from powerforge_extraction.stage_contracts import PageAttributeResult

        original_dump = PageAttributeResult.model_dump

        def bad_dump(self, *args, **kw):
            payload = original_dump(self, *args, **kw)
            if kw.get("mode") == "json":
                payload["assertions"][0]["locator_count"] = 13
            return payload

        monkeypatch.setattr(PageAttributeResult, "model_dump", bad_dump)
    elif corruption in {"bad-binding", "foreign-reading", "wrong-peer", "omitted-peer"}:
        monkeypatch.setattr(evidence_localization, "assess_page_attribute_evidence", tamper_result)
    else:
        monkeypatch.setattr(publication_records, "publish", tamper_projection)

    assert execute("ATTRIBUTE_EXTRACTION")
    unit_id = units["ATTRIBUTE_EXTRACTION"]
    with ctx["factory"]() as session:
        assert session.get(StageResult, unit_id) is None
        assert session.get(ExtractionWorkUnit, unit_id).status == "FAILED"
        for table in (Candidate, AttributeOwner, Fragment):
            assert session.scalar(select(table).where(table.work_unit_id == unit_id)) is None


def test_private_minio_audit_with_restricted_operator(page, s3_scratch_storage):
    import os
    from contextlib import closing
    from pathlib import Path

    from sqlalchemy import create_engine

    from powerforge_document_processing.storage.base import StorageError
    from powerforge_document_processing.storage.s3 import S3ObjectStorage
    from powerforge_extraction.audit_reader import read_audit

    key = os.environ.get("F1C5_TEST_AUDIT_READER_KEY")
    secret = os.environ.get("F1C5_TEST_AUDIT_READER_SECRET")
    if not key or not secret:
        pytest.skip("Restricted disposable audit-storage principal is not configured")

    ctx, _, _, units, retained, execute = page
    assert execute("ATTRIBUTE_EXTRACTION")
    stage_id = units["ATTRIBUTE_EXTRACTION"]
    with ctx["factory"]() as session:
        audit = session.get(ResponseAudit, stage_id)
        with closing(retained.get(audit.object_key)) as content:
            raw = content.read()
        from io import BytesIO

        s3_scratch_storage.put(audit.object_key, BytesIO(raw), len(raw), "application/json")
        object_key = audit.object_key

    engine = ctx["factory"].kw["bind"]
    role = f"pf_f1c5c_reader_{uuid4().hex}"
    grants = (
        Path("tools/extraction-debugger/grant-operator.sql")
        .read_text()
        .replace(':"DBNAME"', engine.dialect.identifier_preparer.quote(engine.url.database))
        .replace(':"debugger_operator"', role)
    )
    with engine.begin() as db:
        db.exec_driver_sql(f"CREATE ROLE {role} LOGIN")
        db.exec_driver_sql(grants)
    operator = create_engine(engine.url.set(username=role), hide_parameters=True)
    storage = S3ObjectStorage(
        endpoint_url=ctx["settings"].s3_endpoint_url,
        public_endpoint_url=None,
        access_key=key,
        secret_key=secret,
        bucket=s3_scratch_storage.bucket,
        region=ctx["settings"].s3_region,
        head_before_put=False,
    )
    try:
        assert read_audit(operator, storage, stage_id) == raw
        with pytest.raises(StorageError):
            storage.put(object_key + ".denied", BytesIO(raw), len(raw), "application/json")
        with engine.connect() as db:
            assert (
                db.scalar(
                    text(
                        "SELECT operator_name FROM extraction_response_audit_reads "
                        "WHERE work_unit_id=:id"
                    ),
                    {"id": stage_id},
                )
                == role
            )
    finally:
        operator.dispose()
        with engine.begin() as db:
            db.exec_driver_sql(f"DROP OWNED BY {role}")
            db.exec_driver_sql(f"DROP ROLE {role}")


def test_published_ratio_retains_proposals_and_does_not_normalize_unknown_scale(operation_context):
    from types import SimpleNamespace

    ctx = operation_context
    ctx["settings"].extraction_use_fake_provider = False
    source = new_source(ctx, "ratio-attribute-fixture.pdf", native_pdf())
    _, _, units = admitted_page(ctx, source)
    audit_store = InMemoryObjectStorage()

    def provider(request):
        if request.stage == "EQUIPMENT_RECOGNITION":
            result = FakeExtractionProvider("success").execute(request)
            row = json.loads(result.output_text)["equipment"][0]
            return replace(
                result,
                output_text=json.dumps(
                    {
                        "equipment": [
                            row | {"type": "INDUCTION_MOTOR", "tag": None, "tag_locations": []}
                        ]
                    }
                ).encode(),
            )
        return AttributeOutput(
            json.dumps(
                {
                    "assertions": [
                        canonical_attribute(
                            attribute_key="power_factor",
                            proposal={"value": value, "unit": unit},
                            source={"kind": "LITERAL", "expression": expression},
                        )
                        for value, unit, expression in (
                            ("90", "%", "Power Factor: 90%"),
                            ("90", None, "Power Factor: 90"),
                            ("90", "%", "Power Factor: 90"),
                        )
                    ]
                }
            ).encode(),
            ExecutionUsage(input_tokens=40, output_tokens=20),
            request,
        )

    for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
        assert execute_unit(
            units[stage],
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: SimpleNamespace(execute=provider),
            audit_storage=audit_store,
        )

    stage_id = units["ATTRIBUTE_EXTRACTION"]
    with ctx["factory"]() as session:
        audit = session.get(ResponseAudit, stage_id)
        assert (audit.received, audit.accepted, audit.quarantined) == (3, 3, 0)
        result = session.get(StageResult, stage_id).payload["assertions"]
        rows = session.scalars(
            select(Candidate).where(Candidate.work_unit_id == stage_id).order_by(Candidate.ordinal)
        ).all()
        assert result[0]["canonical_value"] == {
            "value_type": "NUMBER",
            "value": "0.90",
            "unit": None,
        }
        assert result[1]["canonical_value"] is None
        assert result[2]["canonical_value"] is None
        assert "NUMERIC_OUT_OF_BOUNDS" in result[1]["review_reasons"]
        assert "SCALE_UNVERIFIED" in result[2]["review_reasons"]
        assert [row.proposed_value for row in rows] == ["90", "90", "90"]
        assert [row.proposed_unit for row in rows] == ["%", None, "%"]
        assert [
            str(row.value_number) if row.value_number is not None else None for row in rows
        ] == [
            "0.90",
            None,
            None,
        ]
