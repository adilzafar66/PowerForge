"""Durable input counts and capped provider exposure for document extraction."""

from alembic import op

revision = "65_0023_unified_execution"
down_revision = "65_0022_document_extraction"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE extraction_document_dispatch (
      work_unit_id uuid PRIMARY KEY REFERENCES extraction_work_units(id),
      operation_id uuid NOT NULL REFERENCES extraction_operations(id),
      count_hash text NOT NULL CHECK (count_hash ~ '^[a-f0-9]{64}$'),
      count_started_at timestamptz NOT NULL,
      count_deadline timestamptz NOT NULL,
      input_tokens integer CHECK (input_tokens > 0),
      reserved_usd numeric CHECK (reserved_usd>=0 AND reserved_usd::text NOT IN
                                  ('NaN','Infinity','-Infinity')),
      settled_usd numeric CHECK (settled_usd BETWEEN 0 AND reserved_usd),
      reconciliation text,
      response_sha256 text CHECK (response_sha256 ~ '^[a-f0-9]{64}$'),
      CHECK (count_deadline > count_started_at),
      CHECK (reserved_usd IS NULL OR input_tokens IS NOT NULL),
      CHECK (settled_usd IS NULL OR reserved_usd IS NOT NULL),
      CHECK (reconciliation IS NULL OR length(btrim(reconciliation)) BETWEEN 1 AND 500),
      CHECK (response_sha256 IS NULL OR settled_usd IS NOT NULL)
    );
    CREATE INDEX ix_extraction_document_dispatch_operation
      ON extraction_document_dispatch(operation_id);
    CREATE INDEX ix_extraction_document_dispatch_count_started
      ON extraction_document_dispatch(count_started_at);
    CREATE FUNCTION extraction_document_dispatch_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE exposure numeric; ceiling numeric;
    BEGIN
      IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Document dispatch history is immutable'; END IF;
      IF TG_OP='UPDATE' AND (
         NEW.work_unit_id<>OLD.work_unit_id OR NEW.operation_id<>OLD.operation_id
         OR NEW.count_hash<>OLD.count_hash OR NEW.count_deadline<>OLD.count_deadline
         OR NEW.count_started_at<>OLD.count_started_at
         OR (OLD.input_tokens IS NOT NULL AND NEW.input_tokens IS DISTINCT FROM OLD.input_tokens)
         OR (OLD.reserved_usd IS NOT NULL AND NEW.reserved_usd IS DISTINCT FROM OLD.reserved_usd)
         OR OLD.settled_usd IS NOT NULL
      ) THEN RAISE EXCEPTION 'Document dispatch history is immutable'; END IF;
      IF NOT EXISTS (
        SELECT 1 FROM extraction_work_units w JOIN extraction_operation_items i
          ON i.extraction_run_id=w.run_id AND i.owns_extraction
        JOIN extraction_document_workflows f ON f.run_id=w.run_id
        LEFT JOIN extraction_document_units u ON u.run_id=w.run_id AND u.unit_key=w.unit_key
        WHERE w.id=NEW.work_unit_id AND i.operation_id=NEW.operation_id
          AND NEW.count_hash=COALESCE(u.count_hash,f.count_hash)
          AND EXISTS (SELECT 1 FROM extraction_operation_requests q
                      WHERE q.operation_id=i.operation_id)
      ) THEN RAISE EXCEPTION 'Document dispatch differs from its authorized work unit'; END IF;
      IF NEW.reserved_usd IS NOT NULL AND
         (TG_OP='INSERT' OR OLD.reserved_usd IS NULL) THEN
        PERFORM pg_advisory_xact_lock(6006001);
        SELECT (policy->>'ceiling_usd')::numeric INTO ceiling FROM extraction_operations
          WHERE id=NEW.operation_id AND policy->>'workflow'='unified-document-v1';
        SELECT COALESCE(sum(COALESCE(settled_usd,reserved_usd)),0) INTO exposure
          FROM extraction_document_dispatch WHERE operation_id=NEW.operation_id;
        IF ceiling IS NULL OR NEW.reserved_usd + exposure > ceiling THEN
          RAISE EXCEPTION 'Document reservation exceeds its authorized spending ceiling';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER document_dispatch_guard BEFORE INSERT OR UPDATE OR DELETE
      ON extraction_document_dispatch FOR EACH ROW
      EXECUTE FUNCTION extraction_document_dispatch_guard();

    DO $$
    DECLARE
      ddl text := pg_get_functiondef('extraction_reviewed_item_guard()'::regprocedure);
      mark text := 'reviewed := jsonb_build_object(';
      deletion text := 'IF OLD.owns_extraction AND EXISTS (';
    BEGIN
      IF strpos(ddl,mark)=0 OR strpos(ddl,deletion)=0 THEN
        RAISE EXCEPTION 'Unexpected legacy operation item guard';
      END IF;
      ddl := replace(ddl,deletion,$patch$
        IF EXISTS (SELECT 1 FROM extraction_operations WHERE id=OLD.operation_id
                   AND policy->>'workflow'='unified-document-v1') THEN
          RAISE EXCEPTION 'Authorized document scope is immutable';
        END IF;
        IF OLD.owns_extraction AND EXISTS (
      $patch$);
      EXECUTE replace(ddl,mark,$patch$
        IF o.policy->>'workflow'='unified-document-v1' THEN
          IF (a.status='INCLUDED' AND a.project_id=o.project_id AND a.revision_id=o.revision_id
              AND a.document_id=NEW.document_id AND NEW.layout_run_id IS NULL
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
            RAISE EXCEPTION 'Unified operation requires its exact authorized source and workflow';
          END IF;
          RETURN NEW;
        END IF;
        reviewed := jsonb_build_object(
      $patch$);
    END $$;

    DO $$
    DECLARE ddl text := pg_get_functiondef('extraction_run_guard()'::regprocedure);
      mark text := 'IF NEW.context_revision_id IS NOT NULL AND NOT EXISTS';
    BEGIN
      IF strpos(ddl,mark)=0 THEN RAISE EXCEPTION 'Unexpected extraction run scope guard'; END IF;
      EXECUTE replace(ddl,mark,$patch$
        IF NEW.context_revision_id IS NOT NULL
        AND NOT (TG_OP='UPDATE' AND NEW.profile_version='unified-terra-low-v1'
                 AND NEW.status='CANCELLED') AND NOT EXISTS
      $patch$);
    END $$;

    CREATE FUNCTION extraction_document_operation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF OLD.policy->>'workflow'='unified-document-v1' AND (
          TG_OP='DELETE' OR (to_jsonb(NEW) - ARRAY['next_check_at','cancel_requested_at'])
           IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['next_check_at','cancel_requested_at'])
          OR (OLD.cancel_requested_at IS NOT NULL AND
              OLD.cancel_requested_at IS DISTINCT FROM NEW.cancel_requested_at)
      ) THEN RAISE EXCEPTION 'Authorized document operation is immutable'; END IF;
      RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
    END $$;
    CREATE TRIGGER document_operation_guard BEFORE UPDATE OR DELETE ON extraction_operations
      FOR EACH ROW EXECUTE FUNCTION extraction_document_operation_guard();

    -- Address a retained response by attempt, so recovery can locate it before audit publication.
    -- Historical content-addressed objects and their checks remain accepted.
    ALTER TABLE extraction_response_audits DROP CONSTRAINT extraction_response_audit_stage_key;
    ALTER TABLE extraction_response_audits
        ADD CONSTRAINT extraction_response_audit_stage_key CHECK (
      (
        (object_key ~ '^(stage1|stage2)/[1-9][0-9]{0,2}d/[a-f0-9-]{36}/[a-f0-9]{64}[.]json$'
         AND object_key LIKE '%/'||work_unit_id::text||'/'||output_sha256||'.json')
        OR (document_page_id IS NULL
            AND object_key ~ '^(stage1|stage2)/[1-9][0-9]{0,2}d/[a-f0-9-]{36}/response[.]json$'
            AND object_key LIKE '%/'||work_unit_id::text||'/response.json')
      ) AND (
        (stage='ATTRIBUTE_EXTRACTION' AND object_key LIKE 'stage2/%')
        OR (stage='EQUIPMENT_RECOGNITION' AND object_key LIKE 'stage1/%' AND received IS NULL
            AND accepted IS NULL AND quarantined=0 AND attribute_reasoning_effort IS NULL
            AND output_version IS NULL)
      )
    );
    """)


def downgrade():
    raise RuntimeError("Restore a compatible snapshot to roll back unified execution")
