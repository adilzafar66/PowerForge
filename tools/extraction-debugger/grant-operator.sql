-- Invoke as the schema administrator with psql -v debugger_operator=operator_login.
GRANT CONNECT ON DATABASE :"DBNAME" TO :"debugger_operator";
GRANT USAGE ON SCHEMA public TO :"debugger_operator";
GRANT SELECT ON public.extraction_response_audits TO :"debugger_operator";
GRANT INSERT (work_unit_id) ON public.extraction_response_audit_reads TO :"debugger_operator";
GRANT SELECT (id, original_filename) ON public.documents TO :"debugger_operator";
GRANT SELECT (id, page_number) ON public.document_pages TO :"debugger_operator";
GRANT SELECT (id, document_id, provider, model) ON public.extraction_runs TO :"debugger_operator";
GRANT SELECT (id, run_id, execution_metadata, attempt_number, finished_at, status, stage, performance,
    output_counts, error_code, page_numbers) ON public.extraction_work_units TO :"debugger_operator";
GRANT SELECT (work_unit_id, duration_ms, input_tokens, output_tokens, cached_input_tokens,
    estimated_cost_usd, pricing_basis, schema_version, prompt_version, validation_diagnostics)
    ON public.extraction_ai_calls TO :"debugger_operator";
GRANT SELECT (work_unit_id, request_hash, result_hash, upstream_hash, payload, diagnostics)
    ON public.extraction_stage_results TO :"debugger_operator";
GRANT SELECT (id, ordinal, local_ref, normalization, normalized_type,
    normalized_unit, value_number, value_integer, value_text, value_boolean, work_unit_id, kind,
    proposed_value, proposed_unit, registry_type, tag, attribute_key, attribute_origin,
    owner_mode, disposition, source_support, reconciliation_eligibility)
    ON public.extraction_candidates TO :"debugger_operator";
GRANT SELECT (candidate_id, role, localization, reason_code, ordinal, region, page_basis, input_ordinal) ON public.extraction_evidence
    TO :"debugger_operator";
GRANT SELECT (work_unit_id, provider_request_hash) ON public.extraction_unit_execution TO :"debugger_operator";
GRANT SELECT (candidate_id, equipment_id, ordinal) ON public.extraction_attribute_owners TO :"debugger_operator";
GRANT SELECT (run_id, snapshot) ON public.extraction_direct_run_owners TO :"debugger_operator";
GRANT SELECT (candidate_id, equipment_id) ON public.extraction_direct_attribute_owners TO :"debugger_operator";
GRANT SELECT (work_unit_id, unit_id, request_identity, request_hash, result_identity, status,
    diagnostics, unresolved, ordinals) ON public.extraction_document_results TO :"debugger_operator";
GRANT SELECT (work_unit_id, ordinal, observation) ON public.extraction_document_occurrences TO :"debugger_operator";
GRANT SELECT (work_unit_id, ordinal, proposal) ON public.extraction_document_claims TO :"debugger_operator";
