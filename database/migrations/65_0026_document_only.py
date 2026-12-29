"""Retire page extraction and keep document extraction and local source processing."""

from alembic import context, op
from sqlalchemy import text

revision = "65_0026_document_only"
down_revision = "65_0025_parent_batches"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        LOCK TABLE projects, documents, extraction_runs, extraction_work_units,
            extraction_operation_items, extraction_operations, extraction_unit_execution,
            extraction_document_dispatch, extraction_ai_calls IN ACCESS EXCLUSIVE MODE;
    """)
    connection = op.get_bind()
    database = connection.scalar(text("SELECT current_database()"))
    populated = connection.scalar(
        text("""
        SELECT EXISTS (SELECT 1 FROM projects)
            OR EXISTS (SELECT 1 FROM documents)
            OR EXISTS (SELECT 1 FROM extraction_runs)
            OR EXISTS (SELECT 1 FROM extraction_operations)
            OR EXISTS (SELECT 1 FROM extraction_operation_previews)
    """)
    )
    if (
        populated
        and context.get_x_argument(as_dictionary=True).get("extraction_cutover") != database
    ):
        raise RuntimeError(
            "Explicit cutover authorization required: -x extraction_cutover=<database>"
        )

    op.execute("""
      DO $$
      BEGIN
        IF EXISTS (
          SELECT 1 FROM extraction_runs WHERE execution_purpose='EXTRACTION'
            AND status IN ('PENDING','RUNNING')
        ) OR EXISTS (
          SELECT 1 FROM extraction_work_units w JOIN extraction_runs r ON r.id=w.run_id
          WHERE r.execution_purpose='EXTRACTION' AND (
                 w.status IN ('PENDING','RUNNING')
                 OR w.error_code='EXTRACTION_PROVIDER_OUTCOME_UNKNOWN'
                 AND NOT EXISTS (
                   SELECT 1 FROM extraction_document_dispatch d WHERE d.work_unit_id=w.id
                     AND d.settled_usd IS NOT NULL
                 )
          )
        ) OR EXISTS (
          SELECT 1 FROM extraction_document_dispatch
          WHERE reserved_usd IS NOT NULL AND settled_usd IS NULL
        ) OR EXISTS (
          SELECT 1 FROM extraction_unit_execution d
          JOIN extraction_work_units w ON w.id=d.work_unit_id
          JOIN extraction_runs r ON r.id=w.run_id
          WHERE r.execution_purpose='EXTRACTION' AND d.provider_started_at IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM extraction_ai_calls c WHERE c.work_unit_id=w.id)
            AND NOT EXISTS (SELECT 1 FROM extraction_document_dispatch l
                            WHERE l.work_unit_id=w.id AND l.settled_usd IS NOT NULL)
        ) OR EXISTS (
          SELECT 1 FROM extraction_operations WHERE next_check_at IS NOT NULL
        ) THEN RAISE EXCEPTION 'Extraction cutover requires drained and settled provider work';
        END IF;
      END $$;

      -- This graph is exclusively extraction-owned. TRUNCATE is transactional,
      -- leaves row-level audit protections installed, and rejects unexpected FKs.
      TRUNCATE extraction_document_reviews, extraction_document_applicability,
        extraction_document_citations, extraction_document_claims,
        extraction_document_members, extraction_document_occurrences,
        extraction_document_batch_owners, extraction_document_batches,
        extraction_document_unit_pages, extraction_document_units,
        extraction_document_results, extraction_document_plans,
        extraction_document_pages, extraction_document_workflows,
        extraction_document_dispatch, extraction_operation_requests,
        extraction_operation_items, extraction_operations, extraction_operation_previews,
        extraction_response_audit_reads, extraction_response_audits, extraction_ai_calls;

      DROP TRIGGER extraction_direct_owner_required ON extraction_runs;
      DROP FUNCTION extraction_direct_owner_required();
      DROP FUNCTION extraction_candidate_assertion(extraction_stage_results, integer);
      DROP TABLE extraction_evidence, extraction_direct_attribute_owners,
        extraction_attribute_owners, extraction_candidates, extraction_stage_results,
        extraction_direct_run_owners, run_source_enrichment_bindings;

      DROP FUNCTION extraction_binding_guard(), extraction_candidate_guard(),
        extraction_evidence_guard(), extraction_attribute_owner_guard(),
        extraction_direct_attribute_owner_guard(), extraction_direct_owner_guard(),
        extraction_direct_owner_consent_guard(), extraction_attribute_result_guard(),
        extraction_publication_complete(), extraction_recognition_audit_required(),
        extraction_recognition_result_guard(), extraction_stage_response_audit_required(),
        extraction_stage_terminal_guard();

      -- Clear extraction attempts only. Source preparation and layout share these
      -- tables, so retain foreign keys and restore specific append-only guards.
      ALTER TABLE extraction_unit_execution DISABLE TRIGGER extraction_control_guard;
      ALTER TABLE extraction_run_execution DISABLE TRIGGER extraction_control_guard;
      ALTER TABLE extraction_work_units DISABLE TRIGGER extraction_unit_guard;
      ALTER TABLE extraction_runs DISABLE TRIGGER extraction_run_guard;
      DELETE FROM extraction_unit_execution e USING extraction_runs r
        WHERE e.run_id=r.id AND r.execution_purpose='EXTRACTION';
      DELETE FROM extraction_work_units w USING extraction_runs r
        WHERE w.run_id=r.id AND r.execution_purpose='EXTRACTION';
      DELETE FROM extraction_run_execution e USING extraction_runs r
        WHERE e.run_id=r.id AND r.execution_purpose='EXTRACTION';
      DELETE FROM extraction_runs WHERE execution_purpose='EXTRACTION';
      ALTER TABLE extraction_unit_execution ENABLE TRIGGER extraction_control_guard;
      ALTER TABLE extraction_run_execution ENABLE TRIGGER extraction_control_guard;
      ALTER TABLE extraction_work_units ENABLE TRIGGER extraction_unit_guard;
      ALTER TABLE extraction_runs ENABLE TRIGGER extraction_run_guard;

      ALTER TABLE extraction_runs DROP CONSTRAINT ck_extraction_purpose_metadata;
      ALTER TABLE extraction_runs ADD CONSTRAINT ck_extraction_purpose_metadata CHECK ((
        (execution_purpose='EXTRACTION' AND profile_version='unified-terra-low-v1'
          AND registry_version IS NOT NULL AND model='gpt-6.1-terra'
          AND prompt_version IS NOT NULL AND prompt_hash IS NOT NULL
          AND context_revision_id IS NOT NULL AND initiated_from_revision_document_id IS NOT NULL
          AND stages='["EQUIPMENT_RECOGNITION","ATTRIBUTE_EXTRACTION"]'::jsonb)
        OR (execution_purpose='SOURCE_ENRICHMENT' AND registry_version IS NULL AND model IS NULL
          AND prompt_version IS NULL AND prompt_hash IS NULL AND provider='local'
          AND context_revision_id IS NULL
          AND ((stages='["SOURCE_PREPARE"]'::jsonb AND profile_version<>'source-layout-profile-v1')
            OR (profile_version='source-layout-profile-v1'
              AND stages='["SOURCE_PREPARE","SPATIAL_LAYOUT"]'::jsonb)))
      ) IS TRUE);
      ALTER TABLE extraction_operation_items DROP COLUMN layout_run_id;
      ALTER TABLE extraction_operations ADD CONSTRAINT ck_document_extraction_strategy
        CHECK ((policy->>'workflow'='unified-document-v1'
            AND policy->>'attribute_batching'='stage2-parent-overlap-v2') IS TRUE);

      CREATE OR REPLACE FUNCTION extraction_stage_guard() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        IF EXISTS (
          SELECT 1 FROM extraction_runs WHERE id=NEW.run_id
              AND execution_purpose='EXTRACTION'
        ) THEN
          PERFORM extraction_document_attempt_guard(NEW,TG_OP='INSERT');
        END IF;
        RETURN NEW;
      END $$;

      CREATE OR REPLACE FUNCTION extraction_reviewed_item_guard() RETURNS trigger
      LANGUAGE plpgsql AS $$
      DECLARE a revision_documents; o extraction_operations;
      BEGIN
        IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Authorized document scope is immutable'; END IF;
        IF TG_OP='UPDATE' THEN
          IF (NEW.selection,NEW.operation_id,NEW.revision_document_id,NEW.document_id,
              NEW.processing_run_id,NEW.extraction_run_id,NEW.owns_extraction)
            IS DISTINCT FROM (OLD.selection,OLD.operation_id,OLD.revision_document_id,
              OLD.document_id,OLD.processing_run_id,OLD.extraction_run_id,OLD.owns_extraction)
          THEN RAISE EXCEPTION 'Authorized extraction scope is immutable'; END IF;
          RETURN NEW;
        END IF;
        SELECT * INTO o FROM extraction_operations WHERE id=NEW.operation_id;
        SELECT * INTO a FROM revision_documents WHERE id=NEW.revision_document_id FOR SHARE;
        IF (a.status='INCLUDED' AND a.project_id=o.project_id AND a.revision_id=o.revision_id
            AND a.document_id=NEW.document_id
            AND (
              (NEW.extraction_run_id IS NULL AND NOT NEW.owns_extraction
               AND NEW.blocked_reason=NEW.selection->>'hold_reason'
               AND NEW.selection->>'document_id'=a.document_id::text
               AND NEW.selection->>'revision_document_id'=a.id::text
               AND NEW.selection->>'processing_run_id'=NEW.processing_run_id::text
               AND NEW.blocked_reason IN ('SOURCE_BYTE_CAPACITY','SOURCE_UNAVAILABLE',
                    'image_count_capacity','image_pixel_capacity','encoded_body_capacity'))
              OR (NEW.owns_extraction AND EXISTS (
                SELECT 1 FROM extraction_document_workflows f
                JOIN extraction_runs r ON r.id=f.run_id
                WHERE f.run_id=NEW.extraction_run_id AND r.context_revision_id=o.revision_id
                  AND r.initiated_from_revision_document_id=a.id
                  AND r.document_id=a.document_id AND f.processing_run_id=NEW.processing_run_id
                  AND f.manifest->>'launch_identity'=o.id::text
                  AND f.recognition_identity=NEW.selection->>'request_identity'
                  AND f.manifest->'selected_pages'=NEW.selection->'pages'
              )))) IS NOT TRUE THEN
          RAISE EXCEPTION 'Document extraction requires its exact authorized source and workflow';
        END IF;
        RETURN NEW;
      END $$;
    """)


def downgrade():
    raise RuntimeError("Restore the pre-cutover database snapshot with its matching application")
