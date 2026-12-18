"""Catalog checks for the clean Phase 6R Alembic installation."""

import re

import pytest
from sqlalchemy import inspect, text

from powerforge_api.db import get_engine

pytestmark = pytest.mark.integration


def test_phase6r_schema_exposes_only_unified_extraction(require_db):
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all() == [
            "65_0020_principal_equipment_tag"
        ]
        catalog = inspect(conn)
        assert {
            "ck_extraction_candidate_shape",
            "ck_extraction_candidate_proposal",
        } <= {check["name"] for check in catalog.get_check_constraints("extraction_candidates")}
        columns = {c["name"]: str(c["type"]) for c in catalog.get_columns("extraction_candidates")}
        assert {"source_description", "tag_state", "qualification", "raw_qualification"}.isdisjoint(
            columns
        )
        assert "page_basis" in {c["name"] for c in catalog.get_columns("extraction_evidence")}
        assert columns["proposed_value"] == "JSONB"
        assert {
            "alternate_representations",
            "raw_value",
            "equipment_id",
            "mapping_status",
        }.isdisjoint(columns)
        assert {
            "extraction_runs",
            "extraction_work_units",
            "extraction_ai_calls",
            "extraction_run_execution",
            "extraction_unit_execution",
            "extraction_stage_results",
            "extraction_candidates",
            "extraction_attribute_owners",
            "extraction_evidence",
            "run_source_enrichment_bindings",
            "source_enrichment_page_results",
            "source_enrichment_artifacts",
            "source_preparation_receipts",
            "source_spatial_results",
            "extraction_operations",
            "extraction_operation_items",
            "extraction_operation_requests",
            "extraction_operation_previews",
        } <= set(catalog.get_table_names())
        assert not {
            "extracted_tables",
            "candidate_evidence",
            "extraction_source_groups",
        } & set(catalog.get_table_names())
        assert {
            row["name"] for row in catalog.get_enums() if row["name"].startswith("extraction_")
        } == {"extraction_run_status", "extraction_work_unit_status", "extraction_ai_call_outcome"}
        assert not {"engineering_run_id", "tables_run_id"} & {
            column["name"] for column in catalog.get_columns("extraction_operation_items")
        }
        checks = {
            row["name"]: row["sqltext"] for row in catalog.get_check_constraints("extraction_runs")
        }
        purpose = checks["ck_extraction_purpose_metadata"]
        assert all(
            value in purpose
            for value in ("phase-6r-profile-v1", "EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION")
        )
        assert "TABLE_RECONSTRUCTION" not in purpose and "TABLE_INTERPRETATION" not in purpose
        keys = {
            tuple(row["constrained_columns"]): row["referred_table"]
            for row in catalog.get_foreign_keys("extraction_stage_results")
        }
        assert keys["run_id", "document_page_id"] == "run_source_enrichment_bindings"
        assert (
            keys[
                "upstream_work_unit_id",
                "run_id",
                "document_page_id",
                "page_context_hash",
                "upstream_hash",
            ]
            == "extraction_stage_results"
        )
        for table, names in {
            "extraction_work_units": {
                "uq_extraction_work_units_active",
                "uq_extraction_work_units_success",
            },
            "extraction_operation_items": {"uq_extraction_operation_items_extraction_owner"},
            "extraction_operations": {"uq_extraction_operations_active_intent"},
        }.items():
            assert names <= {row["name"] for row in catalog.get_indexes(table) if row["unique"]}
        triggers = {
            (table, name): deferred
            for table, name, deferred in conn.execute(
                text(
                    "SELECT tgrelid::regclass::text, tgname, tginitdeferred "
                    "FROM pg_trigger WHERE NOT tgisinternal AND tgenabled = 'O'"
                )
            )
        }
        assert ("run_source_enrichment_bindings", "extraction_binding_guard") in triggers
        assert ("extraction_stage_results", "extraction_stage_guard") in triggers
        assert ("extraction_stage_results", "extraction_recognition_result_guard") in triggers
        assert ("extraction_stage_results", "extraction_fence_guard") in triggers
        assert triggers["extraction_stage_results", "extraction_stage_terminal_guard"]

        assert triggers["extraction_stage_results", "extraction_publication_complete"]
        for table in (
            "extraction_candidates",
            "extraction_evidence",
            "extraction_attribute_owners",
        ):
            assert (table, "extraction_fence_guard") in triggers
        definitions = conn.scalars(
            text(
                """
                SELECT DISTINCT pg_get_functiondef(t.tgfoid)
                FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                WHERE NOT t.tgisinternal
                  AND (c.relname LIKE 'extraction_%'
                       OR c.relname = 'run_source_enrichment_bindings')
                """
            )
        ).all()
        definitions.extend(
            row["sqltext"]
            for table in (
                "extraction_candidates",
                "extraction_evidence",
                "extraction_stage_results",
            )
            for row in catalog.get_check_constraints(table)
        )
        definitions.extend(
            conn.scalars(
                text("SELECT indexdef FROM pg_indexes WHERE tablename LIKE 'extraction_%'")
            ).all()
        )
        obsolete = re.compile(
            r"\b(source_description|tag_state|raw_qualification|qualification|LEGEND_ONLY)\b"
        )
        assert not [definition for definition in definitions if obsolete.search(definition)]
        owner_fk = next(
            key
            for key in catalog.get_foreign_keys("extraction_attribute_owners")
            if "equipment_id" in key["constrained_columns"]
        )
        assert owner_fk["constrained_columns"] == [
            "equipment_id",
            "run_id",
            "document_page_id",
            "equipment_work_unit_id",
            "equipment_kind",
        ]
        assert owner_fk["referred_table"] == "extraction_candidates"


def test_debugger_column_grants_still_fit_publication_head(require_db):
    from pathlib import Path
    from uuid import uuid4

    role = f"recognition_grant_{uuid4().hex}"
    with get_engine().connect() as conn:
        transaction = conn.begin()
        try:
            conn.exec_driver_sql(f"CREATE ROLE {role}")
            grants = (
                (
                    Path(__file__).resolve().parents[1]
                    / "tools/extraction-debugger/grant-operator.sql"
                )
                .read_text()
                .replace(
                    ':"DBNAME"',
                    conn.dialect.identifier_preparer.quote(
                        conn.scalar(text("SELECT current_database()"))
                    ),
                )
                .replace(':"debugger_operator"', role)
            )
            conn.exec_driver_sql(grants)
            conn.exec_driver_sql(f"SET LOCAL ROLE {role}")
            assert conn.scalar(
                text("""
                SELECT has_column_privilege('extraction_evidence', 'localization', 'SELECT')
                    AND has_column_privilege('extraction_evidence', 'page_basis', 'SELECT')
                    AND has_column_privilege(
                        'extraction_attribute_owners', 'equipment_id', 'SELECT')
                    AND NOT has_column_privilege('extraction_attribute_owners', 'run_id', 'SELECT')
                    AND NOT has_table_privilege('extraction_candidates', 'INSERT')
                    AND has_column_privilege(
                        'extraction_response_audit_reads', 'work_unit_id', 'INSERT')
            """)
            )
        finally:
            transaction.rollback()
