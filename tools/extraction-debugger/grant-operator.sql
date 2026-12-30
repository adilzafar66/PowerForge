-- Invoke as the schema administrator with psql -v debugger_operator=operator_login.
GRANT CONNECT ON DATABASE :"DBNAME" TO :"debugger_operator";
GRANT USAGE ON SCHEMA public TO :"debugger_operator";
GRANT SELECT ON public.extraction_response_audits, public.extraction_attempt_profiles TO :"debugger_operator";
GRANT INSERT (work_unit_id) ON public.extraction_response_audit_reads TO :"debugger_operator";
GRANT SELECT (id, original_filename) ON public.documents TO :"debugger_operator";
GRANT SELECT (id, document_id, provider, model, profile_version, execution_purpose) ON public.extraction_runs TO :"debugger_operator";
GRANT SELECT (id, run_id, execution_metadata, attempt_number, finished_at, status, stage, error_code, page_numbers) ON public.extraction_work_units TO :"debugger_operator";
GRANT SELECT (work_unit_id, provider, model, duration_ms, input_tokens, output_tokens, cached_input_tokens,
    estimated_cost_usd, pricing_basis, schema_version, prompt_version, validation_diagnostics)
    ON public.extraction_ai_calls TO :"debugger_operator";
GRANT SELECT (work_unit_id, unit_id, request_identity, request_hash, result_identity, status,
    diagnostics, unresolved, ordinals) ON public.extraction_document_results TO :"debugger_operator";
GRANT SELECT (work_unit_id, ordinal, observation) ON public.extraction_document_occurrences TO :"debugger_operator";
GRANT SELECT (work_unit_id, ordinal, proposal, unit_id, canonical_value, canonical_unit) ON public.extraction_document_claims TO :"debugger_operator";
GRANT SELECT (work_unit_id, provider_request_hash) ON public.extraction_unit_execution TO :"debugger_operator";
GRANT SELECT (work_unit_id, unit_id, status, response_ordinal, ordinals, diagnostics) ON public.extraction_document_batch_owners TO :"debugger_operator";
