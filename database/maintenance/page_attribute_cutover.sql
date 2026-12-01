-- F1-C5 prior-head extraction cleanup. Follow the separately approved runbook.
-- Required psql variables: target_db, target_system_identifier, source_head, run_ids,
-- operation_ids and preview_ids. Supply empty strings for empty allowlists.
-- No object storage or other external service is changed by this transaction.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL search_path = public, pg_catalog;
SELECT set_config('powerforge.cutover.database', :'target_db', true),
       set_config('powerforge.cutover.system', :'target_system_identifier', true),
       set_config('powerforge.cutover.head', :'source_head', true);
LOCK TABLE alembic_version IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF current_database() <> current_setting('powerforge.cutover.database')
       OR (SELECT system_identifier::text FROM pg_control_system())
          IS DISTINCT FROM current_setting('powerforge.cutover.system')
       OR current_setting('powerforge.cutover.head') NOT IN
          ('6r_0014l_server_owned_output', '6r_0014n_recognition_persistence')
       OR (SELECT array_agg(version_num) FROM alembic_version)
          IS DISTINCT FROM ARRAY[current_setting('powerforge.cutover.head')]::varchar[]
    THEN RAISE EXCEPTION 'Wrong cutover target or Alembic revision'; END IF;
END $$;
CREATE TEMP TABLE cutover_runs ON COMMIT DROP AS
    SELECT unnest(string_to_array(:'run_ids', ','))::uuid AS id;
CREATE TEMP TABLE cutover_operations ON COMMIT DROP AS
    SELECT unnest(string_to_array(:'operation_ids', ','))::uuid AS id;
CREATE TEMP TABLE cutover_previews ON COMMIT DROP AS
    SELECT unnest(string_to_array(:'preview_ids', ',')) AS id;
LOCK TABLE extraction_runs, extraction_work_units, extraction_operations,
    extraction_operation_items, extraction_operation_requests, extraction_operation_previews,
    extraction_run_execution, extraction_unit_execution, extraction_stage_results,
    extraction_ai_calls, extraction_candidates, extraction_evidence,
    extraction_response_audits, extraction_response_audit_reads,
    run_source_enrichment_bindings, source_enrichment_page_results,
    source_preparation_receipts, source_spatial_results IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (
        (SELECT id FROM extraction_runs WHERE execution_purpose='EXTRACTION'
         EXCEPT SELECT id FROM cutover_runs)
        UNION ALL
        (SELECT id FROM cutover_runs EXCEPT
         SELECT id FROM extraction_runs WHERE execution_purpose='EXTRACTION')
        UNION ALL
        (SELECT id FROM extraction_operations EXCEPT SELECT id FROM cutover_operations)
        UNION ALL
        (SELECT id FROM cutover_operations EXCEPT SELECT id FROM extraction_operations)
    ) OR EXISTS (
        (SELECT id FROM extraction_operation_previews EXCEPT SELECT id FROM cutover_previews)
        UNION ALL
        (SELECT id FROM cutover_previews EXCEPT SELECT id FROM extraction_operation_previews)
    ) THEN RAISE EXCEPTION 'Cutover allowlists differ from the reviewed closure'; END IF;

    IF EXISTS (SELECT 1 FROM extraction_runs WHERE id IN (SELECT id FROM cutover_runs)
        AND status IN ('PENDING','RUNNING'))
      OR EXISTS (SELECT 1 FROM extraction_work_units WHERE run_id IN (SELECT id FROM cutover_runs)
        AND status IN ('PENDING','RUNNING'))
      OR EXISTS (SELECT 1 FROM extraction_operations WHERE next_check_at IS NOT NULL)
    THEN RAISE EXCEPTION 'Drain active extraction attempts and operations before cutover'; END IF;

    -- Compare the complete incoming FK inventory. Internal PostgreSQL triggers
    -- remain enabled, including all references from preserved source rows.
    IF EXISTS (
        WITH expected(owner, name, target) AS (VALUES
            ('extraction_ai_calls','fk_extraction_ai_calls_unit','extraction_work_units'),
            ('extraction_candidates','extraction_candidates_equipment_id_run_id_document_page_id_fkey','extraction_candidates'),
            ('extraction_candidates','extraction_candidates_run_id_document_page_id_fkey','run_source_enrichment_bindings'),
            ('extraction_candidates','extraction_candidates_work_unit_id_run_id_document_page_id_fkey','extraction_stage_results'),
            ('extraction_evidence','extraction_evidence_candidate_id_run_id_document_page_id_w_fkey','extraction_candidates'),
            ('extraction_operation_items','extraction_operation_items_extraction_run_id_document_id_p_fkey','extraction_runs'),
            ('extraction_operation_items','extraction_operation_items_layout_run_id_document_id_proce_fkey','extraction_runs'),
            ('extraction_operation_items','extraction_operation_items_operation_id_fkey','extraction_operations'),
            ('extraction_operation_requests','extraction_operation_requests_operation_id_revision_id_fkey','extraction_operations'),
            ('extraction_response_audit_reads','extraction_response_audit_reads_work_unit_id_fkey','extraction_response_audits'),
            ('extraction_response_audits','extraction_response_audits_run_id_fkey','extraction_runs'),
            ('extraction_response_audits','extraction_response_audits_work_unit_id_fkey','extraction_work_units'),
            ('extraction_run_execution','extraction_run_execution_run_id_fkey','extraction_runs'),
            ('extraction_runs','fk_extraction_runs_reextracts','extraction_runs'),
            ('extraction_stage_results','extraction_stage_results_run_id_document_page_id_fkey','run_source_enrichment_bindings'),
            ('extraction_stage_results','extraction_stage_results_run_id_fkey','extraction_runs'),
            ('extraction_stage_results','extraction_stage_results_upstream_work_unit_id_run_id_docu_fkey','extraction_stage_results'),
            ('extraction_stage_results','extraction_stage_results_work_unit_id_fkey','extraction_work_units'),
            ('extraction_unit_execution','fk_extraction_unit_execution_owner','extraction_work_units'),
            ('extraction_work_units','fk_extraction_work_units_retry','extraction_work_units'),
            ('extraction_work_units','fk_extraction_work_units_run','extraction_runs'),
            ('run_source_enrichment_bindings','run_source_enrichment_binding_run_id_document_id_processin_fkey','extraction_runs'),
            ('source_enrichment_page_results','source_enrichment_page_result_work_unit_id_run_id_document_fkey','extraction_work_units'),
            ('source_preparation_receipts','source_preparation_receipts_work_unit_id_run_id_document_i_fkey','extraction_work_units'),
            ('source_spatial_results','source_spatial_results_work_unit_id_run_id_document_id_pro_fkey','extraction_work_units')
        ), actual(owner, name, target) AS (
            SELECT conrelid::regclass::text, conname::text, confrelid::regclass::text
            FROM pg_constraint WHERE contype='f' AND confrelid IN (
            'extraction_runs'::regclass,'extraction_work_units'::regclass,
            'extraction_operations'::regclass,'extraction_stage_results'::regclass,
            'extraction_candidates'::regclass,'extraction_response_audits'::regclass,
            'extraction_operation_previews'::regclass,
            'extraction_operation_requests'::regclass,'extraction_operation_items'::regclass,
            'extraction_evidence'::regclass,'extraction_ai_calls'::regclass,
            'extraction_run_execution'::regclass,'extraction_unit_execution'::regclass,
            'extraction_response_audit_reads'::regclass,'run_source_enrichment_bindings'::regclass

            ) AND confdeltype='a' AND confupdtype='a'
        )
        (SELECT * FROM actual EXCEPT SELECT * FROM expected)
        UNION ALL
        (SELECT * FROM expected EXCEPT SELECT * FROM actual)
    ) OR EXISTS (
        SELECT 1 FROM pg_constraint WHERE contype='f'
            AND confrelid IN (
            'extraction_runs'::regclass,'extraction_work_units'::regclass,
            'extraction_operations'::regclass,'extraction_stage_results'::regclass,
            'extraction_candidates'::regclass,'extraction_response_audits'::regclass,
            'extraction_operation_previews'::regclass,
            'extraction_operation_requests'::regclass,'extraction_operation_items'::regclass,
            'extraction_evidence'::regclass,'extraction_ai_calls'::regclass,
            'extraction_run_execution'::regclass,'extraction_unit_execution'::regclass,
            'extraction_response_audit_reads'::regclass,'run_source_enrichment_bindings'::regclass

            ) AND (confdeltype<>'a' OR confupdtype<>'a')
    ) THEN RAISE EXCEPTION 'Unexpected cutover foreign-key dependency'; END IF;
END $$;

CREATE TEMP TABLE cutover_units ON COMMIT DROP AS
    SELECT id FROM extraction_work_units WHERE run_id IN (SELECT id FROM cutover_runs);
ALTER TABLE extraction_response_audit_reads DISABLE TRIGGER extraction_response_audit_reads_immutable;
ALTER TABLE extraction_response_audits DISABLE TRIGGER extraction_response_audit_guard;
ALTER TABLE extraction_evidence DISABLE TRIGGER extraction_evidence_guard;
ALTER TABLE extraction_candidates DISABLE TRIGGER extraction_candidate_guard;
ALTER TABLE extraction_stage_results DISABLE TRIGGER extraction_stage_guard;
ALTER TABLE run_source_enrichment_bindings DISABLE TRIGGER extraction_binding_guard;
ALTER TABLE extraction_unit_execution DISABLE TRIGGER extraction_control_guard;
ALTER TABLE extraction_ai_calls DISABLE TRIGGER source_enrichment_guard;
ALTER TABLE extraction_run_execution DISABLE TRIGGER extraction_control_guard;
ALTER TABLE extraction_work_units DISABLE TRIGGER extraction_unit_guard;
ALTER TABLE extraction_runs DISABLE TRIGGER extraction_run_guard;

DELETE FROM extraction_operation_previews WHERE id IN (SELECT id FROM cutover_previews);
DELETE FROM extraction_operation_requests WHERE operation_id IN (SELECT id FROM cutover_operations);
DELETE FROM extraction_operation_items WHERE operation_id IN (SELECT id FROM cutover_operations);
DELETE FROM extraction_operations WHERE id IN (SELECT id FROM cutover_operations);
DELETE FROM extraction_response_audit_reads WHERE work_unit_id IN (SELECT id FROM cutover_units);
DELETE FROM extraction_response_audits WHERE work_unit_id IN (SELECT id FROM cutover_units);
DELETE FROM extraction_evidence WHERE work_unit_id IN (SELECT id FROM cutover_units);
DELETE FROM extraction_candidates WHERE work_unit_id IN (SELECT id FROM cutover_units);
DELETE FROM extraction_stage_results WHERE work_unit_id IN (SELECT id FROM cutover_units);
DELETE FROM run_source_enrichment_bindings WHERE run_id IN (SELECT id FROM cutover_runs);
DELETE FROM extraction_ai_calls WHERE work_unit_id IN (SELECT id FROM cutover_units);
DELETE FROM extraction_unit_execution WHERE work_unit_id IN (SELECT id FROM cutover_units);
DELETE FROM extraction_work_units WHERE id IN (SELECT id FROM cutover_units);
DELETE FROM extraction_run_execution WHERE run_id IN (SELECT id FROM cutover_runs);
DELETE FROM extraction_runs WHERE id IN (SELECT id FROM cutover_runs);

-- Flush deferred referential checks before restoring the write guards.
SET CONSTRAINTS ALL IMMEDIATE;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM extraction_runs WHERE execution_purpose='EXTRACTION')
       OR EXISTS (SELECT 1 FROM extraction_operations)
       OR EXISTS (SELECT 1 FROM extraction_operation_previews)
    THEN RAISE EXCEPTION 'Extraction cutover closure is not empty'; END IF;
END $$;

ALTER TABLE extraction_response_audit_reads ENABLE TRIGGER extraction_response_audit_reads_immutable;
ALTER TABLE extraction_response_audits ENABLE TRIGGER extraction_response_audit_guard;
ALTER TABLE extraction_evidence ENABLE TRIGGER extraction_evidence_guard;
ALTER TABLE extraction_candidates ENABLE TRIGGER extraction_candidate_guard;
ALTER TABLE extraction_stage_results ENABLE TRIGGER extraction_stage_guard;
ALTER TABLE run_source_enrichment_bindings ENABLE TRIGGER extraction_binding_guard;
ALTER TABLE extraction_unit_execution ENABLE TRIGGER extraction_control_guard;
ALTER TABLE extraction_ai_calls ENABLE TRIGGER source_enrichment_guard;
ALTER TABLE extraction_run_execution ENABLE TRIGGER extraction_control_guard;
ALTER TABLE extraction_work_units ENABLE TRIGGER extraction_unit_guard;
ALTER TABLE extraction_runs ENABLE TRIGGER extraction_run_guard;
COMMIT;
