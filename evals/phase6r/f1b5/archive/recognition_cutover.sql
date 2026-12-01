-- Historical F1-B4 rehearsal only. Use the pinned F1-B4 revision for reproduction.
-- Run with psql after denying admission and draining every extraction service.
-- Supply the reviewed target_db and comma-separated run_ids, operation_ids, preview_ids.
-- Supply an empty string for an empty allowlist. The script performs no storage operations.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL search_path = public, pg_catalog;
SELECT set_config('powerforge.cutover.database', :'target_db', true);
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
    run_source_enrichment_bindings IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF current_database() <> current_setting('powerforge.cutover.database')
       OR (SELECT array_agg(version_num) FROM alembic_version)
          IS DISTINCT FROM ARRAY['6r_0014m_recognition_audit']::varchar[]
    THEN RAISE EXCEPTION 'Wrong cutover target or Alembic revision'; END IF;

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

    -- Leave all referential triggers enabled. Reject unexpected incoming foreign
    -- keys before any data change, including those capable of cascading deletion.
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE contype='f' AND confrelid IN (
            'extraction_runs'::regclass,'extraction_work_units'::regclass,
            'extraction_operations'::regclass,'extraction_stage_results'::regclass,
            'extraction_candidates'::regclass,'extraction_response_audits'::regclass,
            'extraction_operation_previews'::regclass,
            'extraction_operation_requests'::regclass,'extraction_operation_items'::regclass,
            'extraction_evidence'::regclass,'extraction_ai_calls'::regclass,
            'extraction_run_execution'::regclass,'extraction_unit_execution'::regclass,
            'extraction_response_audit_reads'::regclass,'run_source_enrichment_bindings'::regclass
        ) AND (confdeltype NOT IN ('a','r') OR conrelid NOT IN (
            'extraction_runs'::regclass,'extraction_work_units'::regclass,
            'extraction_operation_items'::regclass,'extraction_operation_requests'::regclass,
            'extraction_run_execution'::regclass,'extraction_unit_execution'::regclass,
            'extraction_stage_results'::regclass,'extraction_ai_calls'::regclass,
            'extraction_candidates'::regclass,'extraction_evidence'::regclass,
            'extraction_response_audits'::regclass,'extraction_response_audit_reads'::regclass,
            'run_source_enrichment_bindings'::regclass,'source_enrichment_page_results'::regclass,
            'source_preparation_receipts'::regclass,'source_spatial_results'::regclass
        ))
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
