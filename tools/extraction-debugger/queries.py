"""Bounded, read-only projections of existing extraction records."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, StrictBool, StrictInt, StrictStr
from sqlalchemy import text

from powerforge_extraction.performance import AttemptPerformance

Validation = Literal["validated", "partial", "fatal", "all_quarantined", "empty"]


Stage = Literal["EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"]


class Attempt(BaseModel):
    stage: Stage
    attempt_id: UUID
    run_id: UUID
    document: str
    page: int | None = None
    pages: list[int] = Field(default_factory=list)
    attempt_number: int
    finished_at: datetime | None
    status: str
    provider: str
    model: str | None
    validation: Validation | None
    received: int | None
    accepted: int | None
    quarantined: int | None
    output_version: str | None = None
    output_bytes: int | None
    output_sha256: str | None
    expires_at: datetime | None
    retained: bool | None
    duration_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    cached_input_tokens: int | None
    cost: str | None
    pricing_basis: str | None
    published: int | None
    error_code: str | None


class AttemptPage(BaseModel):
    items: list[Attempt]
    next_cursor: UUID | None


class PublishedCandidate(BaseModel):
    ordinal: int
    registry_type: str | None = None
    tag: str | None = None
    parent_ref: str | None = None
    parent_tag: str | None = None
    local_ref: str
    normalization: str | None
    attribute_key: str | None
    attribute_origin: str | None
    owner_mode: str | None
    disposition: str | None
    source_support: str | None
    reconciliation_eligibility: str | None
    proposed_owners: list[dict]
    proposed_value: StrictStr | StrictInt | StrictBool | None
    proposed_unit: str | None
    normalized_type: str | None
    normalized_value: str | None
    normalized_unit: str | None
    evidence: list[dict]


class AttemptDetail(BaseModel):
    attempt: Attempt
    request_sha256: str | None
    result_sha256: str | None
    upstream_sha256: str | None
    confirmed_equipment: dict | None = None
    schema_version: str | None
    prompt_version: str | None
    rejections: list[dict]
    fatal: list[dict]
    recognition_diagnostics: list[dict] = Field(default_factory=list)
    validated: dict | None
    candidates: list[PublishedCandidate]
    performance: AttemptPerformance | None = None
    requested_reasoning_effort: Literal["none", "low", "medium"] | None = None


_FIELDS = """
u.id AS attempt_id, u.run_id, u.stage, d.original_filename AS document,
p.page_number AS page, u.page_numbers AS pages, u.attempt_number, u.finished_at,
u.status::text AS status,
r.provider, r.model, CASE
    WHEN x.status='invalid' THEN 'fatal'
    WHEN x.status='partial' THEN 'partial'
    WHEN x.status IS NOT NULL THEN
        CASE WHEN jsonb_array_length(x.ordinals)=0 THEN 'empty' ELSE 'validated' END
    WHEN u.stage='EQUIPMENT_RECOGNITION' AND u.status='COMPLETED' THEN
        CASE WHEN (u.output_counts->>'candidates')::int = 0 THEN 'empty'
             WHEN COALESCE((u.output_counts->>'recognition_missing_locations')::int,0)
                + COALESCE((u.output_counts->>'recognition_invalid_locations')::int,0)
                + COALESCE((u.output_counts->>'recognition_ineligible_locations')::int,0)
                + COALESCE((u.output_counts->>'recognition_rejected_relationships')::int,0)>0
             THEN 'partial' ELSE 'validated' END
    WHEN u.stage='EQUIPMENT_RECOGNITION' AND u.status='FAILED' THEN 'fatal'
    WHEN a.work_unit_id IS NULL THEN NULL
    WHEN a.received > 0 AND a.received = a.quarantined THEN 'all_quarantined'
    WHEN jsonb_array_length(a.fatal_diagnostics) > 0 THEN 'fatal'
    WHEN a.quarantined > 0 THEN 'partial'
    WHEN a.received = 0 THEN 'empty'
    ELSE 'validated' END AS validation,
a.received, a.accepted, a.quarantined,
coalesce(a.output_version,u.execution_metadata->>'attribute_output_version') AS output_version,
a.output_bytes, a.output_sha256, a.expires_at,
(a.expires_at > statement_timestamp()) AS retained,
c.duration_ms, c.input_tokens, c.output_tokens, c.cached_input_tokens,
c.estimated_cost_usd::text AS cost, c.pricing_basis,
coalesce(jsonb_array_length(x.ordinals),(u.output_counts->>'candidates')::int) AS published,
u.error_code
"""
_JOINS = """
FROM extraction_work_units u
JOIN extraction_runs r ON r.id=u.run_id
JOIN documents d ON d.id=r.document_id
LEFT JOIN document_pages p ON p.id::text=u.execution_metadata->>'source_page_id'
LEFT JOIN extraction_document_results x ON x.work_unit_id=u.id
LEFT JOIN extraction_response_audits a ON a.work_unit_id=u.id
LEFT JOIN extraction_ai_calls c ON c.work_unit_id=u.id
"""


def list_attempts(engine, *, identity, validation, status, retention, cursor, limit, stage=None):
    # UUID ordering is stable across inserts and independent of mutable run state.
    query = f"""
    SELECT * FROM (SELECT {_FIELDS} {_JOINS}
      WHERE u.stage IN ('ATTRIBUTE_EXTRACTION', 'EQUIPMENT_RECOGNITION')
        AND (p.id IS NOT NULL OR u.execution_metadata ? 'document_request_identity')
        AND (CAST(:stage AS text) IS NULL OR u.stage=:stage)
        AND (a.work_unit_id IS NOT NULL OR u.performance IS NOT NULL
             OR c.work_unit_id IS NOT NULL OR x.work_unit_id IS NOT NULL
             OR u.status IN ('FAILED', 'CANCELLED'))
        AND (CAST(:identity AS uuid) IS NULL
             OR u.id=:identity OR u.run_id=:identity)
        AND (CAST(:cursor AS uuid) IS NULL OR u.id<:cursor)
    ) s WHERE (CAST(:validation AS text) IS NULL OR validation=:validation)
        AND (CAST(:status AS text) IS NULL OR status=:status)
        AND (CAST(:retention AS boolean) IS NULL OR retained=:retention)
    ORDER BY attempt_id DESC LIMIT :limit
    """
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(query),
                dict(
                    identity=identity,
                    stage=stage,
                    validation=validation,
                    status=status,
                    retention=retention,
                    cursor=cursor,
                    limit=limit + 1,
                ),
            )
            .mappings()
            .all()
        )
    items = [Attempt.model_validate(row) for row in rows[:limit]]
    return AttemptPage(items=items, next_cursor=items[-1].attempt_id if len(rows) > limit else None)


def attempt_detail(engine, attempt_id):
    query = f"""
    SELECT {_FIELDS},
    coalesce(a.request_hash,s.request_hash,x.request_hash,e.provider_request_hash)
      AS request_sha256,
    coalesce(x.result_identity,s.result_hash) AS result_sha256, s.upstream_hash AS upstream_sha256,
    c.schema_version, c.prompt_version,
    CASE WHEN x.work_unit_id IS NOT NULL THEN jsonb_build_object(
        'admission', x.status, 'unit_id', x.unit_id, 'diagnostics', x.diagnostics,
        'unresolved', x.unresolved, 'request_identity', x.request_identity,
        'inventory', coalesce((SELECT jsonb_agg(o.observation ORDER BY o.ordinal)
          FROM extraction_document_occurrences o WHERE o.work_unit_id=u.id), '[]'::jsonb),
        'assertions', coalesce((SELECT jsonb_agg(k.proposal ORDER BY k.ordinal)
          FROM extraction_document_claims k WHERE k.work_unit_id=u.id), '[]'::jsonb)
    ) ELSE s.payload END AS validated, u.performance,
    owner.snapshot AS confirmed_equipment,
    CASE WHEN u.stage='EQUIPMENT_RECOGNITION' THEN coalesce(s.diagnostics,'[]'::jsonb)
        ELSE '[]'::jsonb END AS recognition_diagnostics,
    coalesce(a.attribute_reasoning_effort, u.execution_metadata->>'attribute_reasoning_effort')
        AS requested_reasoning_effort,
    coalesce(a.rejections,'[]'::jsonb) AS rejections,
    coalesce(a.fatal_diagnostics,c.validation_diagnostics,'[]'::jsonb) AS fatal
    {_JOINS} LEFT JOIN extraction_stage_results s ON s.work_unit_id=u.id
    LEFT JOIN extraction_unit_execution e ON e.work_unit_id=u.id
    LEFT JOIN extraction_direct_run_owners owner ON owner.run_id=u.run_id
    WHERE u.id=:id AND u.stage IN ('ATTRIBUTE_EXTRACTION', 'EQUIPMENT_RECOGNITION')
      AND (p.id IS NOT NULL OR u.execution_metadata ? 'document_request_identity')
    LIMIT 1
    """
    with engine.connect() as conn:
        row = conn.execute(text(query), {"id": attempt_id}).mappings().one_or_none()
        if row is None:
            return None
        candidates = (
            conn.execute(
                text("""
            SELECT ordinal, local_ref, registry_type, tag, normalization, attribute_key,
              s.payload->'equipment'->c.ordinal->>'parent_ref' AS parent_ref,
              s.payload->'equipment'->c.ordinal->>'parent_tag' AS parent_tag,
              attribute_origin, owner_mode, disposition, source_support, reconciliation_eligibility,
              proposed_value, proposed_unit,
              coalesce((SELECT jsonb_agg(jsonb_build_object(
                  'equipment_id', o.equipment_id, 'local_ref', e.local_ref) ORDER BY o.ordinal)
                FROM extraction_attribute_owners o
                JOIN extraction_candidates e ON e.id=o.equipment_id
                WHERE o.candidate_id=c.id),
                (SELECT jsonb_build_array(jsonb_build_object(
                  'equipment_id', o.equipment_id, 'local_ref', o.equipment_id::text))
                 FROM extraction_direct_attribute_owners o WHERE o.candidate_id=c.id),
                '[]'::jsonb) AS proposed_owners,
              normalized_type, normalized_unit,
              coalesce(value_number::text, value_integer::text, value_text,
                       value_boolean::text) AS normalized_value,
              coalesce((SELECT jsonb_agg(jsonb_build_object(
                'role', e.role, 'localization', e.localization, 'reason_code', e.reason_code,
                'input_ordinal', e.input_ordinal, 'region', e.region, 'page_basis', e.page_basis
              )
              ORDER BY e.ordinal) FROM extraction_evidence e WHERE e.candidate_id=c.id),
                '[]'::jsonb) AS evidence
            FROM extraction_candidates c
            JOIN extraction_stage_results s ON s.work_unit_id=c.work_unit_id
            WHERE c.work_unit_id=:id
            ORDER BY ordinal LIMIT 528
        """),
                {"id": attempt_id},
            )
            .mappings()
            .all()
        )
    return AttemptDetail(
        attempt=Attempt.model_validate(row),
        performance=row["performance"],
        requested_reasoning_effort=row["requested_reasoning_effort"],
        request_sha256=row["request_sha256"],
        result_sha256=row["result_sha256"],
        upstream_sha256=row["upstream_sha256"],
        confirmed_equipment=row["confirmed_equipment"],
        schema_version=row["schema_version"],
        prompt_version=row["prompt_version"],
        fatal=row["fatal"],
        recognition_diagnostics=row["recognition_diagnostics"],
        rejections=[
            {k: item[k] for k in ("collection", "index", "issues")} for item in row["rejections"]
        ],
        validated=row["validated"],
        candidates=[PublishedCandidate.model_validate(c) for c in candidates],
    )
