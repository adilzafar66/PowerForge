"""Bind Stage 2 provider batches to independent document extraction units."""

from alembic import op

revision = "65_0024_attribute_batches"
down_revision = "65_0023_unified_execution"
branch_labels = None
depends_on = None

# Patch only the document-specific branches of the existing guards. Keep historical
# workflow, occurrence, citation, audit, lease and spend checks in place.
PATCHES = (
    (
        "extraction_document_attempt_guard(extraction_work_units,boolean)",
        """FROM extraction_document_units WHERE run_id=u.run_id AND unit_key=u.unit_key;
      END IF;""",
        """FROM extraction_document_units WHERE run_id=u.run_id AND unit_key=u.unit_key;
        IF expected_identity IS NULL THEN
          SELECT pages,batch_id INTO expected_pages,expected_identity
            FROM extraction_document_batches WHERE run_id=u.run_id AND unit_key=u.unit_key;
          IF expected_identity IS NOT NULL AND
             (u.attempt_number<>1 OR u.retry_of_work_unit_id IS NOT NULL)
          THEN RAISE EXCEPTION 'A batch permits only its original attempt'; END IF;
        ELSIF EXISTS (
          SELECT 1 FROM extraction_document_units unit
          JOIN extraction_document_batches b ON b.run_id=unit.run_id AND b.unit_ids ? unit.unit_id
          WHERE unit.run_id=u.run_id AND unit.unit_key=u.unit_key
        ) AND (
          u.attempt_number<>1 OR u.retry_of_work_unit_id IS NOT NULL OR NOT EXISTS (
            SELECT 1 FROM extraction_document_units unit
            JOIN extraction_document_batches b ON b.run_id=unit.run_id AND b.unit_ids ? unit.unit_id
            JOIN extraction_work_units w ON w.run_id=b.run_id AND w.unit_key=b.unit_key
            JOIN extraction_document_dispatch d ON d.work_unit_id=w.id
            JOIN extraction_unit_execution x ON x.work_unit_id=w.id
            WHERE unit.run_id=u.run_id AND unit.unit_key=u.unit_key
              AND w.status='FAILED' AND w.error_code='INPUT_CAPACITY'
              AND d.input_tokens>60000 AND d.reserved_usd IS NULL
              AND x.provider_started_at IS NULL
          )
        ) THEN
          RAISE EXCEPTION 'Individual fallback requires a batch rejected before dispatch';
        END IF;
      END IF;""",
    ),
    (
        "extraction_document_dispatch_guard()",
        "AND NEW.count_hash=COALESCE(u.count_hash,f.count_hash)",
        """AND NEW.count_hash=COALESCE(u.count_hash,(
            SELECT b.count_hash FROM extraction_document_batches b
              WHERE b.run_id=w.run_id AND b.unit_key=w.unit_key),f.count_hash)""",
    ),
    (
        "extraction_document_insert_guard()",
        "OR (NEW.unit_id IS NULL AND w.unit_key='EQUIPMENT_RECOGNITION:document'",
        """OR (NEW.unit_id IS NULL AND NEW.stage='ATTRIBUTE_EXTRACTION' AND EXISTS (
                SELECT 1 FROM extraction_document_batches b
                WHERE b.run_id=w.run_id AND b.unit_key=w.unit_key
                  AND b.batch_id=NEW.request_identity AND b.request_hash=NEW.request_hash))
              OR (NEW.unit_id IS NULL AND w.unit_key='EQUIPMENT_RECOGNITION:document'""",
    ),
    (
        "extraction_document_insert_guard()",
        """AND r.unit_id=NEW.unit_id AND r.status<>'invalid'
                AND r.ordinals @> to_jsonb(ARRAY[NEW.ordinal]))""",
        """AND r.status<>'invalid' AND r.ordinals @> to_jsonb(ARRAY[NEW.ordinal])
                AND (r.unit_id=NEW.unit_id OR (
                  r.unit_id IS NULL AND EXISTS (
                    SELECT 1 FROM extraction_document_batch_owners o
                    WHERE o.work_unit_id=r.work_unit_id AND o.run_id=r.run_id
                      AND o.unit_id=NEW.unit_id AND o.status<>'invalid'
                      AND o.ordinals @> to_jsonb(ARRAY[NEW.ordinal])))))""",
    ),
    (
        "extraction_document_complete_guard()",
        """IF NEW.unit_id IS NULL THEN
          SELECT count(*) INTO expected FROM extraction_document_occurrences""",
        """IF NEW.stage='EQUIPMENT_RECOGNITION' THEN
          SELECT count(*) INTO expected FROM extraction_document_occurrences""",
    ),
    (
        "extraction_document_run_completion_guard()",
        "AND w.unit_key=u.unit_key AND w.status='COMPLETED')))",
        """AND w.unit_key=u.unit_key AND w.status='COMPLETED')
             AND NOT EXISTS (SELECT 1 FROM extraction_document_batch_owners o
                      JOIN extraction_work_units w ON w.id=o.work_unit_id
                      WHERE o.run_id=u.run_id AND o.unit_id=u.unit_id
                        AND o.status<>'invalid' AND w.status='COMPLETED')))""",
    ),
    (
        "extraction_run_guard()",
        "IF NEW.status='COMPLETED' AND (",
        """IF NEW.profile_version='unified-terra-low-v1'
    AND NEW.status IN ('COMPLETED','PARTIALLY_COMPLETED','FAILED')
    AND EXISTS (SELECT 1 FROM extraction_document_batches WHERE run_id=NEW.id) THEN
    PERFORM extraction_document_batch_run_status(NEW.id, NEW.status::text);
    RETURN NEW;
  END IF;
  IF NEW.status='COMPLETED' AND (""",
    ),
)


def _patch(*, reverse=False):
    patches = reversed(PATCHES) if reverse else PATCHES
    for func, old, new in patches:
        if reverse:
            old, new = new, old
        op.execute(f"""
        DO $$
        DECLARE ddl text := pg_get_functiondef('{func}'::regprocedure); BEGIN
          IF strpos(ddl,$old${old}$old$)=0 THEN
            RAISE EXCEPTION 'Unexpected document guard definition: {func}';
          END IF;
          EXECUTE replace(ddl,$old${old}$old$,$new${new}$new$);
        END $$;
        """)


def upgrade():
    op.execute("""
    CREATE TABLE extraction_document_batches (
      run_id uuid NOT NULL REFERENCES extraction_document_plans(run_id),
      batch_id text NOT NULL CHECK (batch_id ~ '^[a-f0-9]{64}$'),
      unit_key text NOT NULL,
      equipment_type text NOT NULL,
      request_hash text NOT NULL CHECK (request_hash ~ '^[a-f0-9]{64}$'),
      count_hash text NOT NULL CHECK (count_hash ~ '^[a-f0-9]{64}$'),
      pages jsonb NOT NULL CHECK (jsonb_typeof(pages)='array' AND jsonb_array_length(pages)>0),
      unit_ids jsonb NOT NULL CHECK (jsonb_typeof(unit_ids)='array'
                                   AND jsonb_array_length(unit_ids) BETWEEN 2 AND 4),
      PRIMARY KEY (run_id,batch_id),
      UNIQUE (run_id,unit_key),
      CHECK (unit_key='ATTRIBUTE_EXTRACTION:batch:'||batch_id)
    );
    CREATE TABLE extraction_document_batch_owners (
      work_unit_id uuid NOT NULL,
      run_id uuid NOT NULL,
      unit_id text NOT NULL,
      status text NOT NULL CHECK (status IN ('completed','partial','invalid')),
      response_ordinal integer CHECK (response_ordinal>0),
      ordinals jsonb NOT NULL CHECK (jsonb_typeof(ordinals)='array'),
      diagnostics jsonb NOT NULL CHECK (jsonb_typeof(diagnostics)='array'),
      PRIMARY KEY (work_unit_id,unit_id),
      UNIQUE (work_unit_id,response_ordinal),
      FOREIGN KEY (work_unit_id,run_id) REFERENCES extraction_document_results(work_unit_id,run_id),
      FOREIGN KEY (run_id,unit_id) REFERENCES extraction_document_units(run_id,unit_id),
      CHECK (status<>'invalid' OR ordinals='[]'::jsonb),
      CHECK (status='invalid' OR response_ordinal IS NOT NULL)
    );
    CREATE INDEX ix_document_batch_owners_unit ON extraction_document_batch_owners(run_id,unit_id);

    CREATE FUNCTION extraction_document_batch_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE descriptor jsonb; member_slot integer; binding extraction_document_batches;
    BEGIN
      IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Document batch history is immutable'; END IF;
      IF TG_TABLE_NAME='extraction_document_batches' THEN
        SELECT value INTO descriptor FROM extraction_document_plans p
          CROSS JOIN LATERAL jsonb_array_elements(p.manifest->'batches')
          WHERE p.run_id=NEW.run_id AND value->>'batch_id'=NEW.batch_id;
        IF descriptor IS DISTINCT FROM to_jsonb(NEW)-'run_id'
          OR NOT EXISTS (
            SELECT 1 FROM extraction_operation_items i JOIN extraction_operations o
              ON o.id=i.operation_id
            WHERE i.extraction_run_id=NEW.run_id AND i.owns_extraction
              AND o.policy->>'attribute_batching'='stage2-page-overlap-v1'
          )
          OR jsonb_array_length(NEW.unit_ids) <>
            (SELECT count(*) FROM extraction_document_units u WHERE u.run_id=NEW.run_id
              AND NEW.unit_ids ? u.unit_id AND u.kind='individual'
              AND u.equipment_type=NEW.equipment_type)
          OR EXISTS (SELECT 1 FROM extraction_document_batches b
              WHERE b.run_id=NEW.run_id AND b.unit_ids ?| ARRAY(
                SELECT jsonb_array_elements_text(NEW.unit_ids)))
          OR NEW.pages IS DISTINCT FROM (
            SELECT jsonb_agg(DISTINCT p.page_number ORDER BY p.page_number)
            FROM extraction_document_unit_pages p
            WHERE p.run_id=NEW.run_id AND NEW.unit_ids ? p.unit_id)
          OR EXISTS (
            SELECT 1 FROM extraction_document_units a JOIN extraction_document_units b
              ON b.run_id=a.run_id AND a.unit_id<b.unit_id
            CROSS JOIN LATERAL (
              SELECT count(*) FILTER (WHERE a.pages @> jsonb_build_array(page)
                                     AND b.pages @> jsonb_build_array(page)) AS overlap,
                     count(*) AS total
              FROM (SELECT jsonb_array_elements(a.pages) AS page
                    UNION SELECT jsonb_array_elements(b.pages)) unique_pages
            ) pair
            WHERE a.run_id=NEW.run_id AND NEW.unit_ids ? a.unit_id AND NEW.unit_ids ? b.unit_id
              AND pair.overlap*2 < pair.total
          )
        THEN RAISE EXCEPTION 'Batch differs from its authorized routed individuals'; END IF;
      ELSE
        SELECT b.* INTO binding FROM extraction_document_results r
          JOIN extraction_document_batches b ON b.run_id=r.run_id AND b.unit_key=r.unit_key
          WHERE r.work_unit_id=NEW.work_unit_id AND r.run_id=NEW.run_id AND r.unit_id IS NULL;
        SELECT ordinality::int INTO member_slot
          FROM jsonb_array_elements_text(binding.unit_ids) WITH ORDINALITY
          WHERE value=NEW.unit_id;
        IF member_slot IS NULL OR EXISTS (
          SELECT 1 FROM jsonb_array_elements(NEW.ordinals) a
          WHERE jsonb_typeof(a)<>'number'
              OR (a::text)::int NOT BETWEEN ((member_slot-1)*512+1) AND (member_slot*512)
        ) THEN RAISE EXCEPTION 'Result owner differs from its sealed batch member'; END IF;
      END IF;
      RETURN NEW;
    END $$;

    CREATE TRIGGER document_batch_guard BEFORE INSERT OR UPDATE OR DELETE
      ON extraction_document_batches FOR EACH ROW
      EXECUTE FUNCTION extraction_document_batch_guard();
    CREATE TRIGGER document_batch_guard BEFORE INSERT OR UPDATE OR DELETE
      ON extraction_document_batch_owners FOR EACH ROW
      EXECUTE FUNCTION extraction_document_batch_guard();

    CREATE FUNCTION extraction_document_batch_complete_guard() RETURNS trigger
      LANGUAGE plpgsql AS $$
    DECLARE binding extraction_document_batches; owner_count integer; usable_count integer;
      complete_count integer; admitted jsonb;
    BEGIN
      IF TG_TABLE_NAME='extraction_document_plans' THEN
        IF COALESCE(jsonb_array_length(NEW.manifest->'batches'),0) <>
            (SELECT count(*) FROM extraction_document_batches WHERE run_id=NEW.run_id)
        THEN RAISE EXCEPTION 'Sealed batch schedule is incomplete'; END IF;
      ELSIF NEW.stage='ATTRIBUTE_EXTRACTION' AND NEW.unit_id IS NULL THEN
        SELECT * INTO binding FROM extraction_document_batches
          WHERE run_id=NEW.run_id AND unit_key=NEW.unit_key;
        SELECT count(*),count(*) FILTER (WHERE status<>'invalid'),
          count(*) FILTER (WHERE status='completed')
          INTO owner_count,usable_count,complete_count
          FROM extraction_document_batch_owners WHERE work_unit_id=NEW.work_unit_id;
        SELECT COALESCE(jsonb_agg(a ORDER BY a),'[]'::jsonb) INTO admitted
          FROM extraction_document_batch_owners o
          CROSS JOIN LATERAL jsonb_array_elements(o.ordinals) a
          WHERE o.work_unit_id=NEW.work_unit_id;
        IF owner_count IS DISTINCT FROM jsonb_array_length(binding.unit_ids)
          OR (NEW.status='invalid') <> (usable_count=0)
          OR (NEW.status='completed') <>
            (complete_count=owner_count AND NEW.diagnostics='[]'::jsonb)
          OR admitted IS DISTINCT FROM (
            SELECT COALESCE(jsonb_agg(a ORDER BY a),'[]'::jsonb)
            FROM jsonb_array_elements(NEW.ordinals) a)
        THEN RAISE EXCEPTION 'Batch result requires atomic admission of each bound owner'; END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE CONSTRAINT TRIGGER document_batch_complete_guard AFTER INSERT
      ON extraction_document_plans DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
      EXECUTE FUNCTION extraction_document_batch_complete_guard();
    CREATE CONSTRAINT TRIGGER document_batch_complete_guard AFTER INSERT
      ON extraction_document_results DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
      EXECUTE FUNCTION extraction_document_batch_complete_guard();

    CREATE FUNCTION extraction_document_batch_run_status(run_uuid uuid, proposed text)
      RETURNS void LANGUAGE plpgsql AS $$
    DECLARE successes integer; failures integer;
    BEGIN
      SELECT count(*) FILTER (WHERE w.status='COMPLETED'),
             count(*) FILTER (WHERE w.status<>'COMPLETED')
        INTO successes,failures
        FROM extraction_work_units w
        WHERE w.run_id=run_uuid AND w.required AND NOT EXISTS (
          SELECT 1 FROM extraction_document_batches b
          WHERE b.run_id=w.run_id AND b.unit_key=w.unit_key
            AND w.status='FAILED' AND w.error_code='INPUT_CAPACITY'
            AND NOT EXISTS (
              SELECT 1 FROM extraction_document_units u
              WHERE u.run_id=b.run_id AND b.unit_ids ? u.unit_id
                AND NOT EXISTS (SELECT 1 FROM extraction_work_units fallback
                  WHERE fallback.run_id=u.run_id AND fallback.unit_key=u.unit_key))
        );
      IF EXISTS (SELECT 1 FROM extraction_document_batch_owners
           WHERE run_id=run_uuid AND status='invalid') THEN
        failures := failures+1;
      END IF;
      IF EXISTS (SELECT 1 FROM extraction_work_units
          WHERE run_id=run_uuid AND required AND status IN ('PENDING','RUNNING'))
        OR proposed IS DISTINCT FROM (CASE WHEN successes=0 THEN 'FAILED'
          WHEN failures>0 THEN 'PARTIALLY_COMPLETED' ELSE 'COMPLETED' END)
      THEN RAISE EXCEPTION 'Document run status differs from settled batch and owner outcomes';
      END IF;
    END $$;

    ALTER TABLE extraction_document_claims
      DROP CONSTRAINT extraction_document_claims_work_unit_id_run_id_unit_id_fkey,
      ADD CONSTRAINT fk_document_claims_result FOREIGN KEY (work_unit_id,run_id)
      REFERENCES extraction_document_results(work_unit_id,run_id);
    ALTER TABLE extraction_document_results DROP CONSTRAINT extraction_document_results_check,
      ADD CONSTRAINT ck_document_result_scope
        CHECK (stage<>'EQUIPMENT_RECOGNITION' OR unit_id IS NULL);
    """)
    _patch()


def downgrade():
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM extraction_document_batches)
      THEN RAISE EXCEPTION 'Cannot downgrade while document batch history exists'; END IF;
    END $$;
    """)
    _patch(reverse=True)
    op.execute("""
    DROP TRIGGER document_batch_complete_guard ON extraction_document_results;
    DROP TRIGGER document_batch_complete_guard ON extraction_document_plans;
    DROP TABLE extraction_document_batch_owners, extraction_document_batches;
    DROP FUNCTION extraction_document_batch_complete_guard(), extraction_document_batch_guard(),
      extraction_document_batch_run_status(uuid,text);
    ALTER TABLE extraction_document_claims DROP CONSTRAINT fk_document_claims_result,
      ADD FOREIGN KEY (work_unit_id,run_id,unit_id)
        REFERENCES extraction_document_results(work_unit_id,run_id,unit_id);
    ALTER TABLE extraction_document_results DROP CONSTRAINT ck_document_result_scope,
      ADD CHECK ((unit_id IS NULL)=(stage='EQUIPMENT_RECOGNITION'));
    """)
