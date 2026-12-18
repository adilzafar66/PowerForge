from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from documents_support import client, docs_url, make_revision, set_historical_type, upload
from powerforge_api.db import get_engine
from powerforge_document_classification.decision import (
    WRITABLE_DOCUMENT_TYPES,
    ClassificationDecision,
)
from powerforge_document_classification.taxonomy import DOCUMENT_TYPES
from powerforge_engineering_model.enums import EquipmentType


def decision(**changes):
    return {
        "document_type": "SHOP_DRAWING",
        "equipment": {"registry_type": "BUS", "subtype": "PANELBOARD"},
        "equipment_scope": "SINGLE",
        "equipment_tag": "Pnl-[A]",
        **changes,
    }


def test_current_taxonomy_and_frozen_provider_vocabulary():
    assert len(WRITABLE_DOCUMENT_TYPES) == 19
    assert len(DOCUMENT_TYPES) == 17
    assert "SHOP_DRAWING" not in DOCUMENT_TYPES
    for key in EquipmentType:
        ClassificationDecision.model_validate(decision(equipment={"registry_type": key}))
    for key in WRITABLE_DOCUMENT_TYPES - {"UNKNOWN", "SINGLE_LINE_DIAGRAM"}:
        ClassificationDecision.model_validate(decision(document_type=key))
    for hint in ("SWITCHGEAR", "SWITCHBOARD", "PANELBOARD", "MCC", "JUNCTION_BOX"):
        ClassificationDecision.model_validate(
            decision(equipment={"registry_type": "BUS", "subtype": hint})
        )
    for scope, general in (
        ("MULTIPLE", "MIXED_EQUIPMENT"),
        ("UNKNOWN", "UNKNOWN"),
        ("SINGLE", "OTHER_EQUIPMENT"),
        ("NOT_APPLICABLE", "NOT_APPLICABLE"),
    ):
        ClassificationDecision.model_validate(
            decision(equipment_scope=scope, equipment={"general": general}, equipment_tag=None)
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"equipment_scope": "MULTIPLE", "equipment": {"general": "MIXED_EQUIPMENT"}},
        {"equipment_scope": "NOT_APPLICABLE", "equipment": {"general": "NOT_APPLICABLE"}},
        {"equipment": {"registry_type": "THREE_WINDING_TRANSFORMER"}},
        {"equipment": {"registry_type": "CT", "subtype": "PANELBOARD"}},
        {"equipment": {"general": "MIXED_EQUIPMENT"}},
        {"document_type": "SINGLE_LINE_DIAGRAM"},
        {"document_type": "TRANSFORMER_SHOP_DRAWING"},
        {"equipment_tag": "  "},
    ],
)
def test_reject_invalid_decision(changes):
    with pytest.raises(ValidationError):
        ClassificationDecision.model_validate(decision(**changes))


def test_classification_revision_inheritance_and_reuse_of_principal_tag(ctx):
    project, revision = ctx["project_id"], ctx["revision_id"]
    row = upload(project, revision).json()
    set_historical_type(row["id"], "TRANSFORMER_SHOP_DRAWING")
    row = client.get(f"{docs_url(project, revision)}/{row['id']}").json()
    assert row["document_type"] == "TRANSFORMER_SHOP_DRAWING"
    assert row["display_document_type"] == "SHOP_DRAWING"
    assert row["classification_decision"] is None
    url = f"{docs_url(project, revision)}/{row['id']}"

    def save(tag):
        return client.patch(
            url,
            json={
                "classification_decision": {
                    "expected_decision_revision": 0,
                    "decision": decision(equipment_tag=tag, equipment_scope="MULTIPLE"),
                }
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(save, ("Pnl-[A]", "Pnl-B")))
    assert sorted(r.status_code for r in responses) == [200, 409]
    saved = next(r.json() for r in responses if r.status_code == 200)
    assert saved["decision_revision"] == 1
    assert client.patch(url, json={"document_type": "OTHER"}).status_code == 409

    child = make_revision(
        project, "child", based_on_revision_id=revision, carry_forward_documents=True
    )
    assert child.status_code == 201, child.text
    inherited = client.get(docs_url(project, child.json()["id"])).json()["items"][0]
    assert inherited["classification_decision"] == saved["classification_decision"]
    assert inherited["decision_revision"] == 0

    target = make_revision(project, "reuse", carry_forward_documents=False).json()
    reused = client.post(
        f"{docs_url(project, target['id'])}/reuse",
        json={
            "source_revision_document_id": row["id"],
        },
    )
    assert reused.status_code == 201, reused.text
    reused_row = reused.json()
    assert reused_row["classification_decision"] == saved["classification_decision"]
    reused_url = f"{docs_url(project, target['id'])}/{reused_row['id']}"
    cleared = client.patch(
        reused_url,
        json={
            "classification_decision": {
                "expected_decision_revision": 0,
                "decision": decision(
                    equipment_scope="UNKNOWN",
                    equipment_tag=saved["classification_decision"]["equipment_tag"],
                ),
            }
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert (
        cleared.json()["classification_decision"]["equipment_tag"]
        == saved["classification_decision"]["equipment_tag"]
    )
    assert client.get(url).json()["classification_decision"] == saved["classification_decision"]

    with get_engine().connect() as conn, pytest.raises(IntegrityError), conn.begin():
        conn.exec_driver_sql(
            "UPDATE revision_documents SET equipment_scope='MULTIPLE', equipment_type=NULL, "
            "equipment_subtype=NULL, equipment_choice='MIXED_EQUIPMENT', equipment_tag='bad' "
            "WHERE id=%s",
            (row["id"],),
        )


def test_direct_owner_relational_prototype(require_db):
    """Test the proposed owner binding in temporary tables only."""
    with get_engine().begin() as conn:
        conn.exec_driver_sql("""
            CREATE TEMP TABLE route_plan (
                id integer PRIMARY KEY, revision integer NOT NULL, document integer NOT NULL,
                owner integer, digest text,
                CHECK ((owner IS NULL) = (digest IS NULL)),
                UNIQUE (id, revision, document, owner, digest)
            ) ON COMMIT DROP;
            CREATE TEMP TABLE confirmed_owner (
                run integer PRIMARY KEY, revision integer NOT NULL, document integer NOT NULL,
                id integer NOT NULL UNIQUE, digest text NOT NULL,
                UNIQUE (run, id, digest),
                FOREIGN KEY (run,revision,document,id,digest)
                    REFERENCES route_plan(id,revision,document,owner,digest)
            ) ON COMMIT DROP;
            ALTER TABLE route_plan ADD FOREIGN KEY (id,owner,digest)
                REFERENCES confirmed_owner(run,id,digest) DEFERRABLE INITIALLY DEFERRED;
            CREATE TEMP TABLE page_binding (
                run integer, page integer, PRIMARY KEY (run,page)
            ) ON COMMIT DROP;
            CREATE TEMP TABLE direct_result (
                run integer, page integer, owner integer NOT NULL, digest text NOT NULL,
                PRIMARY KEY (run,page),
                FOREIGN KEY (run,page) REFERENCES page_binding(run,page),
                FOREIGN KEY (run,owner,digest) REFERENCES confirmed_owner(run,id,digest)
            ) ON COMMIT DROP;
            INSERT INTO route_plan VALUES (1,10,20,100,'a'),(2,11,20,200,'b'),(3,10,20,NULL,NULL);
            INSERT INTO confirmed_owner VALUES (1,10,20,100,'a'),(2,11,20,200,'b');
            INSERT INTO page_binding VALUES (1,1),(1,2),(2,1),(3,1);
            INSERT INTO direct_result VALUES (1,1,100,'a'),(1,2,100,'a');
            SET CONSTRAINTS ALL IMMEDIATE;
        """)
        for statement in (
            "INSERT INTO route_plan VALUES (4,10,20,400,'d')",
            "INSERT INTO confirmed_owner VALUES (1,10,20,101,'a')",
            "INSERT INTO confirmed_owner VALUES (3,10,20,300,'c')",
            "INSERT INTO direct_result VALUES (2,1,100,'a')",
            "INSERT INTO direct_result VALUES (2,1,200,'a')",
            "INSERT INTO direct_result VALUES (1,3,100,'a')",
            "INSERT INTO direct_result VALUES (3,1,100,'a')",
            "UPDATE confirmed_owner SET revision=12 WHERE run=1",
            "UPDATE confirmed_owner SET document=21 WHERE run=1",
            "UPDATE confirmed_owner SET digest='changed' WHERE run=1",
        ):
            with pytest.raises(IntegrityError), conn.begin_nested():
                conn.exec_driver_sql(statement)
        assert conn.exec_driver_sql("SELECT count(*) FROM direct_result").scalar_one() == 2


def test_edited_prediction_provenance_is_copied_and_legacy_accept_cannot_overwrite(ctx):
    from test_classification_api import _add_run, _complete_processing

    project, revision = ctx["project_id"], ctx["revision_id"]
    row = upload(project, revision).json()
    document = row["document"]["id"]
    processing_id = _complete_processing(document)
    prediction = _add_run(document, processing_id)["prediction_id"]
    url = f"{docs_url(project, revision)}/{row['id']}"
    accepted = client.patch(
        url,
        json={
            "classification_decision": {
                "expected_decision_revision": 0,
                "decision": decision(),
                "source_prediction_id": prediction,
            }
        },
    )
    assert accepted.status_code == 200, accepted.text
    saved = accepted.json()
    assert saved["classification_source_prediction_id"] == prediction
    assert set(saved["classification_edited_fields"]) == {
        "document_type",
        "equipment",
        "equipment_scope",
        "equipment_tag",
    }
    assert not saved["classification"]["suggestion"]["accepted"]
    assert client.post(f"{url}/classification/predictions/{prediction}/accept").status_code == 404

    child = make_revision(
        project, "child", based_on_revision_id=revision, carry_forward_documents=True
    )
    assert child.status_code == 201, child.text
    inherited = client.get(docs_url(project, child.json()["id"])).json()["items"][0]
    assert inherited["classification_source_prediction_id"] == prediction
    assert inherited["classification_edited_fields"] == saved["classification_edited_fields"]

    target = make_revision(project, "clear-on-reuse", carry_forward_documents=False).json()
    cleared = client.post(
        f"{docs_url(project, target['id'])}/reuse",
        json={
            "source_revision_document_id": row["id"],
            "classification_decision": {
                "expected_decision_revision": 1,
                "decision": decision(
                    document_type="UNKNOWN",
                    equipment={"general": "UNKNOWN"},
                    equipment_scope="UNKNOWN",
                    equipment_tag=None,
                ),
            },
        },
    )
    assert cleared.status_code == 201, cleared.text
    assert cleared.json()["classification_source_prediction_id"] is None
    assert cleared.json()["classification_edited_fields"] is None
    assert client.get(url).json()["classification_source_prediction_id"] == prediction


def test_filter_uses_display_types_and_preserves_historical_keys(ctx):
    mappings = {
        "TRANSFORMER_SHOP_DRAWING": "SHOP_DRAWING",
        "SWITCHGEAR_SHOP_DRAWING": "SHOP_DRAWING",
        "EQUIPMENT_PHOTO": "EQUIPMENT_PHOTOGRAPH",
        "NAMEPLATE_PHOTO": "NAMEPLATE",
        "STUDY_DOCUMENT": "STUDY_REPORT",
    }
    project, revision = ctx["project_id"], ctx["revision_id"]
    url = docs_url(project, revision)
    for index, key in enumerate([*mappings, *sorted(set(mappings.values())), "FAULT_DATA"]):
        response = upload(project, revision, filename=f"type-{index}.pdf")
        assert response.status_code == 201, response.text
        set_historical_type(response.json()["id"], key)

    for current in set(mappings.values()):
        result = client.get(url, params={"document_type": current})
        assert result.status_code == 200, result.text
        rows = result.json()["items"]
        assert {row["document_type"] for row in rows} == {
            current,
            *(raw for raw, display in mappings.items() if display == current),
        }
        assert {row["display_document_type"] for row in rows} == {current}

    for raw in mappings:
        rows = client.get(url, params={"document_type": raw}).json()["items"]
        assert [row["document_type"] for row in rows] == [raw]
    assert client.get(url, params={"document_type": "UTILITY_FAULT_DATA"}).json()["items"] == []


def test_postgres_enforces_writable_taxonomy_only_with_equipment_decisions(ctx):
    from powerforge_document_model import DocumentClassification
    from test_classification_api import _add_run, _complete_processing

    project, revision = ctx["project_id"], ctx["revision_id"]
    row = upload(project, revision).json()
    set_historical_type(row["id"], "TRANSFORMER_SHOP_DRAWING")
    row = client.get(f"{docs_url(project, revision)}/{row['id']}").json()
    doc_id = row["document"]["id"]
    prediction = _add_run(
        doc_id,
        _complete_processing(doc_id),
        predicted_type=DocumentClassification.TRANSFORMER_SHOP_DRAWING,
        historical=True,
    )
    targets = (
        (
            "revision_documents",
            "document_type",
            row["id"],
            "ck_revision_documents_writable_taxonomy",
        ),
        (
            "classification_predictions",
            "predicted_type",
            prediction["prediction_id"],
            "ck_classification_predictions_writable_taxonomy",
        ),
    )
    with get_engine().connect() as conn, conn.begin():
        for table, column, row_id, constraint in targets:
            select = f"SELECT {column}::text, equipment_scope FROM {table} WHERE id=%s"
            assert conn.exec_driver_sql(select, (row_id,)).one() == (
                "TRANSFORMER_SHOP_DRAWING",
                None,
            )
            update = (
                f"UPDATE {table} SET {column}=%s, equipment_scope=%s, equipment_choice=%s "
                "WHERE id=%s"
            )
            for key in set(DocumentClassification) - WRITABLE_DOCUMENT_TYPES:
                with pytest.raises(IntegrityError) as error, conn.begin_nested():
                    conn.exec_driver_sql(update, (str(key), "UNKNOWN", "UNKNOWN", row_id))
                assert error.value.orig.diag.constraint_name == constraint
                assert conn.exec_driver_sql(select, (row_id,)).one() == (
                    "TRANSFORMER_SHOP_DRAWING",
                    None,
                )
            for key in WRITABLE_DOCUMENT_TYPES:
                scope = "NOT_APPLICABLE" if key == "SINGLE_LINE_DIAGRAM" else "UNKNOWN"
                savepoint = conn.begin_nested()
                try:
                    conn.exec_driver_sql(update, (key, scope, scope, row_id))
                    assert conn.exec_driver_sql(select, (row_id,)).one() == (key, scope)
                finally:
                    savepoint.rollback()
