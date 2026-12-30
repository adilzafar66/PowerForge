"""Bounded, read-only projections of existing extraction records."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import text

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


class AttemptDetail(BaseModel):
    attempt: Attempt
    request_sha256: str | None
    result_sha256: str | None
    schema_version: str | None
    prompt_version: str | None
    rejections: list[dict]
    fatal: list[dict]
    validated: dict | None
    requested_reasoning_effort: str | None = None
    configuration_fingerprint: str | None = None


_FIELDS = """
u.id AS attempt_id, u.run_id, u.stage, d.original_filename AS document,
NULL::integer AS page, u.page_numbers AS pages, u.attempt_number, u.finished_at,
u.status::text AS status,
coalesce(a.execution_profile->>'provider',p.profile->>'provider',
         c.provider,r.provider) AS provider,
coalesce(a.execution_profile->>'model',p.profile->>'model',c.model,r.model) AS model, CASE
    WHEN x.status='invalid' THEN 'fatal'
    WHEN x.status='partial' THEN 'partial'
    WHEN x.status IS NOT NULL THEN
        CASE WHEN jsonb_array_length(x.ordinals)=0 THEN 'empty' ELSE 'validated' END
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
jsonb_array_length(x.ordinals) AS published,
u.error_code
"""
_JOINS = """
FROM extraction_work_units u
JOIN extraction_runs r ON r.id=u.run_id
JOIN documents d ON d.id=r.document_id
LEFT JOIN extraction_document_results x ON x.work_unit_id=u.id
LEFT JOIN extraction_response_audits a ON a.work_unit_id=u.id
LEFT JOIN extraction_attempt_profiles p ON p.work_unit_id=u.id
LEFT JOIN extraction_ai_calls c ON c.work_unit_id=u.id
"""


def list_attempts(engine, *, identity, validation, status, retention, cursor, limit, stage=None):
    # UUID ordering is stable across inserts and independent of mutable run state.
    query = f"""
    SELECT * FROM (SELECT {_FIELDS} {_JOINS}
      WHERE u.stage IN ('ATTRIBUTE_EXTRACTION', 'EQUIPMENT_RECOGNITION')
        AND r.execution_purpose='EXTRACTION'
        AND (CAST(:stage AS text) IS NULL OR u.stage=:stage)
        AND (a.work_unit_id IS NOT NULL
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
    coalesce(a.request_hash,x.request_hash,e.provider_request_hash) AS request_sha256,
    x.result_identity AS result_sha256,
    c.schema_version, c.prompt_version,
    CASE WHEN x.work_unit_id IS NOT NULL THEN jsonb_build_object(
        'admission', x.status, 'unit_id', x.unit_id, 'diagnostics', x.diagnostics,
        'unresolved', x.unresolved, 'request_identity', x.request_identity,
        'inventory', coalesce((SELECT jsonb_agg(o.observation ORDER BY o.ordinal)
          FROM extraction_document_occurrences o WHERE o.work_unit_id=u.id), '[]'::jsonb),
        'assertions', coalesce((SELECT jsonb_agg(
          (k.proposal - 'needed_evidence') || jsonb_build_object(
            'ordinal', k.ordinal, 'unit_id', k.unit_id, 'canonical_value', k.canonical_value,
            'canonical_unit', k.canonical_unit
          ) ORDER BY k.ordinal)
          FROM extraction_document_claims k WHERE k.work_unit_id=u.id), '[]'::jsonb),
        'owners', coalesce((SELECT jsonb_agg(jsonb_build_object(
          'unit_id', o.unit_id, 'status', o.status, 'response_ordinal', o.response_ordinal,
          'ordinals', o.ordinals, 'diagnostics', o.diagnostics
        ) ORDER BY o.response_ordinal, o.unit_id) FROM extraction_document_batch_owners o
          WHERE o.work_unit_id=u.id), '[]'::jsonb)
    ) END AS validated,
    coalesce(a.execution_profile->>'reasoning_effort',p.profile->>'reasoning_effort',
      a.attribute_reasoning_effort,
      CASE WHEN r.profile_version='unified-terra-low-v1' AND a.execution_profile IS NULL
           THEN 'low' END) AS requested_reasoning_effort,
    coalesce(a.execution_profile->>'fingerprint',
             p.profile->>'fingerprint') AS configuration_fingerprint,
    coalesce(a.rejections,'[]'::jsonb) AS rejections,
    coalesce(a.fatal_diagnostics,c.validation_diagnostics,'[]'::jsonb) AS fatal
    {_JOINS}
    LEFT JOIN extraction_unit_execution e ON e.work_unit_id=u.id
    WHERE u.id=:id AND u.stage IN ('ATTRIBUTE_EXTRACTION', 'EQUIPMENT_RECOGNITION')
      AND r.execution_purpose='EXTRACTION'
    LIMIT 1
    """
    with engine.connect() as conn:
        row = conn.execute(text(query), {"id": attempt_id}).mappings().one_or_none()
        if row is None:
            return None
    return AttemptDetail(
        attempt=Attempt.model_validate(row),
        requested_reasoning_effort=row["requested_reasoning_effort"],
        configuration_fingerprint=row.get("configuration_fingerprint"),
        request_sha256=row["request_sha256"],
        result_sha256=row["result_sha256"],
        schema_version=row["schema_version"],
        prompt_version=row["prompt_version"],
        fatal=row["fatal"],
        rejections=[
            {k: item[k] for k in ("collection", "index", "issues")} for item in row["rejections"]
        ],
        validated=row["validated"],
    )
