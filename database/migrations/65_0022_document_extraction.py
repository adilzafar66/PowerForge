"""Add document-scoped extraction without changing historical page publications."""

from alembic import op

revision = "65_0022_document_extraction"
down_revision = "65_0021_direct_tag_observation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    DO $$
    DECLARE name text; old_check text; new_check text;
    BEGIN
      FOREACH name IN ARRAY ARRAY['ck_extraction_purpose_metadata','ck_extraction_runs_inputs']
      LOOP
        SELECT pg_get_constraintdef(oid) INTO STRICT old_check FROM pg_constraint
          WHERE conrelid='extraction_runs'::regclass AND conname=name;
        new_check := CASE WHEN name='ck_extraction_purpose_metadata' THEN
          $check$execution_purpose='EXTRACTION' AND registry_version IS NOT NULL
            AND model='gpt-6.1-terra' AND prompt_version IS NOT NULL AND prompt_hash IS NOT NULL
            AND context_revision_id IS NOT NULL AND initiated_from_revision_document_id IS NOT NULL
            AND stages='["EQUIPMENT_RECOGNITION","ATTRIBUTE_EXTRACTION"]'::jsonb$check$
          ELSE
            $check$jsonb_typeof(selected_pages)='array' AND jsonb_array_length(selected_pages)>0
              AND jsonb_typeof(stages)='array' AND jsonb_array_length(stages)>0
              AND jsonb_typeof(input_artifact_ids)='array'$check$
          END;
        -- Preserve the exact legacy constraint, applying the extension only to the new profile.
        EXECUTE format('ALTER TABLE extraction_runs DROP CONSTRAINT %I', name);
        EXECUTE format('ALTER TABLE extraction_runs ADD CONSTRAINT %I CHECK (
            CASE WHEN profile_version=%L THEN (%s) IS TRUE ELSE %s END)',
            name, 'unified-terra-low-v1', new_check, substr(old_check, 7));
      END LOOP;
    END $$;

    CREATE TABLE extraction_document_workflows (
      run_id uuid PRIMARY KEY,
      document_id uuid NOT NULL,
      processing_run_id uuid NOT NULL,
      source_identity text NOT NULL CHECK (source_identity ~ '^[0-9a-f]{64}$'),
      manifest_hash text NOT NULL CHECK (manifest_hash ~ '^[0-9a-f]{64}$'),
      manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest)='object'),
      recognition_identity text NOT NULL CHECK (recognition_identity ~ '^[0-9a-f]{64}$'),
      request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
      count_hash text NOT NULL CHECK (count_hash ~ '^[0-9a-f]{64}$'),
      UNIQUE (run_id,document_id),
      FOREIGN KEY (run_id,document_id,processing_run_id)
        REFERENCES extraction_runs(id,document_id,processing_run_id)
    );
    CREATE TABLE extraction_document_pages (
      run_id uuid NOT NULL,
      document_id uuid NOT NULL,
      document_page_id uuid NOT NULL,
      page_number integer NOT NULL CHECK (page_number>0),
      PRIMARY KEY (run_id,page_number),
      UNIQUE (run_id,document_page_id),
      FOREIGN KEY (run_id,document_id)
        REFERENCES extraction_document_workflows(run_id,document_id),
      FOREIGN KEY (document_page_id,document_id) REFERENCES document_pages(id,document_id)
    );
    CREATE INDEX ix_extraction_document_pages_source ON extraction_document_pages(document_page_id);

    CREATE TABLE extraction_document_plans (
      run_id uuid PRIMARY KEY REFERENCES extraction_document_workflows(run_id),
      recognition_work_unit_id uuid NOT NULL,
      recognition_result_identity text NOT NULL,
      plan_hash text NOT NULL CHECK (plan_hash ~ '^[0-9a-f]{64}$'),
      manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest)='object')
    );
    CREATE TABLE extraction_document_units (
      run_id uuid NOT NULL REFERENCES extraction_document_plans(run_id),
      unit_key text NOT NULL,
      unit_id text NOT NULL CHECK (unit_id ~ '^[0-9a-f]{64}$'),
      kind text NOT NULL CHECK (kind IN ('individual','group','common_configuration')),
      quantity numeric NOT NULL CHECK (quantity>=1 AND quantity=trunc(quantity)),
      equipment_type text NOT NULL,
      member_ids jsonb NOT NULL CHECK (jsonb_typeof(member_ids)='array'),
      pages jsonb NOT NULL CHECK (jsonb_typeof(pages)='array' AND jsonb_array_length(pages)>0),
      request_identity text NOT NULL CHECK (request_identity ~ '^[0-9a-f]{64}$'),
      request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
      count_hash text NOT NULL CHECK (count_hash ~ '^[0-9a-f]{64}$'),
      PRIMARY KEY (run_id,unit_id),
      UNIQUE (run_id,unit_key),
      CHECK (jsonb_array_length(member_ids)=CASE WHEN kind='common_configuration'
                 THEN quantity ELSE 1 END
        AND (kind<>'individual' OR quantity=1)
        AND (kind<>'common_configuration' OR quantity>1))
    );
    CREATE TABLE extraction_document_unit_pages (
      run_id uuid NOT NULL,
      unit_id text NOT NULL,
      page_number integer NOT NULL,
      PRIMARY KEY (run_id,unit_id,page_number),
      FOREIGN KEY (run_id,unit_id) REFERENCES extraction_document_units(run_id,unit_id),
      FOREIGN KEY (run_id,page_number) REFERENCES extraction_document_pages(run_id,page_number)
    );

    CREATE TABLE extraction_document_results (
      work_unit_id uuid PRIMARY KEY REFERENCES extraction_response_audits(work_unit_id),
      run_id uuid NOT NULL REFERENCES extraction_document_workflows(run_id),
      unit_key text NOT NULL,
      unit_id text,
      stage text NOT NULL CHECK (stage IN ('EQUIPMENT_RECOGNITION','ATTRIBUTE_EXTRACTION')),
      status text NOT NULL CHECK (status IN ('completed','partial','invalid')),
      request_identity text NOT NULL CHECK (request_identity ~ '^[0-9a-f]{64}$'),
      request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
      result_identity text NOT NULL CHECK (result_identity ~ '^[0-9a-f]{64}$'),
      ordinals jsonb NOT NULL CHECK (jsonb_typeof(ordinals)='array'),
      diagnostics jsonb NOT NULL CHECK (jsonb_typeof(diagnostics)='array'),
      unresolved jsonb NOT NULL CHECK (jsonb_typeof(unresolved)='array'),
      recorded_at timestamptz NOT NULL DEFAULT now(),
      UNIQUE (work_unit_id,run_id),
      UNIQUE (work_unit_id,run_id,result_identity),
      UNIQUE (work_unit_id,run_id,unit_id),
      FOREIGN KEY (work_unit_id,run_id,unit_key)
        REFERENCES extraction_work_units(id,run_id,unit_key),
      FOREIGN KEY (run_id,unit_id) REFERENCES extraction_document_units(run_id,unit_id),
      CHECK ((unit_id IS NULL)=(stage='EQUIPMENT_RECOGNITION')),
      CHECK (status<>'invalid' OR ordinals='[]'::jsonb)
    );
    CREATE UNIQUE INDEX uq_extraction_document_results_success
      ON extraction_document_results(run_id,unit_key) WHERE status<>'invalid';
    ALTER TABLE extraction_document_plans ADD FOREIGN KEY
      (recognition_work_unit_id,run_id,recognition_result_identity) REFERENCES
      extraction_document_results(work_unit_id,run_id,result_identity);

    CREATE TABLE extraction_document_occurrences (
      run_id uuid NOT NULL,
      occurrence_id text NOT NULL CHECK (occurrence_id ~ '^[0-9a-f]{64}$'),
      work_unit_id uuid NOT NULL,
      ordinal integer NOT NULL CHECK (ordinal>0),
      observation jsonb NOT NULL CHECK (jsonb_typeof(observation)='object'),
      PRIMARY KEY (run_id,occurrence_id),
      UNIQUE (work_unit_id,ordinal),
      FOREIGN KEY (work_unit_id,run_id)
        REFERENCES extraction_document_results(work_unit_id,run_id)
    );
    CREATE TABLE extraction_document_members (
      run_id uuid NOT NULL,
      unit_id text NOT NULL,
      occurrence_id text NOT NULL,
      PRIMARY KEY (run_id,unit_id,occurrence_id),
      UNIQUE (run_id,occurrence_id),
      FOREIGN KEY (run_id,unit_id) REFERENCES extraction_document_units(run_id,unit_id),
      FOREIGN KEY (run_id,occurrence_id)
        REFERENCES extraction_document_occurrences(run_id,occurrence_id)
    );

    CREATE TABLE extraction_document_claims (
      work_unit_id uuid NOT NULL,
      run_id uuid NOT NULL,
      unit_id text NOT NULL,
      ordinal integer NOT NULL CHECK (ordinal>0),
      proposal jsonb NOT NULL CHECK (jsonb_typeof(proposal)='object'
        AND jsonb_typeof(proposal->'evidence')='array'
        AND (proposal->>'origin' IN ('EXTRACTED','INFERRED','CALCULATED','UNRESOLVED')) IS TRUE),
      canonical_value jsonb,
      canonical_unit text,
      PRIMARY KEY (work_unit_id,ordinal),
      UNIQUE (work_unit_id,run_id,unit_id,ordinal),
      FOREIGN KEY (work_unit_id,run_id,unit_id)
        REFERENCES extraction_document_results(work_unit_id,run_id,unit_id),
      CHECK ((proposal->>'origin'='UNRESOLVED') = (canonical_value IS NULL))
    );
    CREATE TABLE extraction_document_citations (
      work_unit_id uuid NOT NULL,
      run_id uuid NOT NULL,
      unit_id text NOT NULL,
      assertion_ordinal integer NOT NULL,
      input_ordinal integer NOT NULL CHECK (input_ordinal>=0),
      locator_ordinal integer NOT NULL CHECK (locator_ordinal>0),
      page_number integer NOT NULL,
      anchor text NOT NULL CHECK (length(btrim(anchor))>0),
      PRIMARY KEY (work_unit_id,assertion_ordinal,input_ordinal,locator_ordinal),
      FOREIGN KEY (work_unit_id,run_id,unit_id,assertion_ordinal)
        REFERENCES extraction_document_claims(work_unit_id,run_id,unit_id,ordinal),
      FOREIGN KEY (run_id,unit_id,page_number)
        REFERENCES extraction_document_unit_pages(run_id,unit_id,page_number)
    );
    CREATE INDEX ix_extraction_document_citations_page
      ON extraction_document_citations(run_id,unit_id,page_number);
    CREATE TABLE extraction_document_applicability (
      work_unit_id uuid NOT NULL,
      run_id uuid NOT NULL,
      unit_id text NOT NULL,
      assertion_ordinal integer NOT NULL,
      occurrence_id text NOT NULL,
      disposition text NOT NULL CHECK (disposition IN ('proposed','unresolved')),
      PRIMARY KEY (work_unit_id,assertion_ordinal,occurrence_id),
      UNIQUE (work_unit_id,run_id,unit_id,assertion_ordinal,occurrence_id),
      FOREIGN KEY (work_unit_id,run_id,unit_id,assertion_ordinal)
        REFERENCES extraction_document_claims(work_unit_id,run_id,unit_id,ordinal),
      FOREIGN KEY (run_id,unit_id,occurrence_id)
        REFERENCES extraction_document_members(run_id,unit_id,occurrence_id)
    );
    CREATE INDEX ix_extraction_document_applicability_occurrence
      ON extraction_document_applicability(run_id,occurrence_id);
    """)
    add_guards()
    reuse_attempts_and_audits()


def add_guards() -> None:
    op.execute("""
    CREATE FUNCTION extraction_document_insert_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
      document_row extraction_runs; result_row extraction_document_results;
      unit_row extraction_document_units; item jsonb; observation jsonb;
    BEGIN
      IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Document extraction history is immutable'; END IF;

      CASE TG_TABLE_NAME
      WHEN 'extraction_document_workflows' THEN
        SELECT * INTO document_row FROM extraction_runs WHERE id=NEW.run_id;
        IF NOT EXISTS (
          SELECT 1 FROM revision_documents rd JOIN documents d ON d.id=rd.document_id
          WHERE rd.id=document_row.initiated_from_revision_document_id
            AND rd.revision_id=document_row.context_revision_id AND rd.status='INCLUDED'
            AND rd.document_id=NEW.document_id AND rd.project_id::text=NEW.manifest->>'project_id'
            AND d.sha256=NEW.manifest->>'source_sha256'
            AND rd.id::text=NEW.manifest->>'revision_document_id'
            AND rd.revision_id::text=NEW.manifest->>'revision_id'
        ) OR document_row.profile_version IS DISTINCT FROM 'unified-terra-low-v1'
          OR document_row.profile_hash IS DISTINCT FROM NEW.manifest->>'profile_hash'
          OR NEW.processing_run_id::text IS DISTINCT FROM NEW.manifest->>'processing_run_id'
          OR NEW.source_identity IS DISTINCT FROM NEW.manifest->>'source_identity'
          OR NEW.manifest->'selected_pages' IS DISTINCT FROM document_row.selected_pages
          OR NEW.manifest_hash IS DISTINCT FROM encode(digest(convert_to(
               source_json_canonical(NEW.manifest),'UTF8'),'sha256'),'hex')
          OR NEW.manifest->'page_ids' IS DISTINCT FROM (
             SELECT jsonb_agg(id::text ORDER BY page_number) FROM document_pages
             WHERE document_id=NEW.document_id
          )
          OR NEW.manifest->'page_count' IS DISTINCT FROM to_jsonb(
             (SELECT count(*) FROM document_pages WHERE document_id=NEW.document_id)
          )
        THEN RAISE EXCEPTION 'Workflow differs from the authorized document and source'; END IF;
      WHEN 'extraction_document_pages' THEN
        IF NOT EXISTS (
          SELECT 1 FROM extraction_document_workflows w
          JOIN document_pages p ON p.id=NEW.document_page_id AND p.document_id=w.document_id
          WHERE w.run_id=NEW.run_id AND p.page_number=NEW.page_number
            AND w.manifest->'selected_pages' @> to_jsonb(ARRAY[NEW.page_number])
            AND w.manifest->'page_ids'->>(NEW.page_number-1)=NEW.document_page_id::text
        ) THEN RAISE EXCEPTION 'Page is outside the authorized workflow manifest'; END IF;
      WHEN 'extraction_document_plans' THEN
        SELECT * INTO result_row FROM extraction_document_results
          WHERE work_unit_id=NEW.recognition_work_unit_id AND run_id=NEW.run_id;
        IF result_row.stage IS DISTINCT FROM 'EQUIPMENT_RECOGNITION'
          OR result_row.status NOT IN ('completed','partial')
          OR NOT EXISTS (SELECT 1 FROM extraction_work_units
                         WHERE id=result_row.work_unit_id AND status='COMPLETED')
          OR NEW.recognition_result_identity IS DISTINCT FROM result_row.result_identity
          OR NEW.manifest->>'recognition_result_identity'
                IS DISTINCT FROM result_row.result_identity
          OR NEW.manifest->>'recognition_request_identity'
                IS DISTINCT FROM result_row.request_identity
          OR NOT EXISTS (SELECT 1 FROM extraction_document_workflows w WHERE w.run_id=NEW.run_id
             AND w.source_identity=NEW.manifest->>'source_identity'
             AND w.manifest->>'profile_hash'=NEW.manifest->>'profile_fingerprint'
             AND w.manifest->'selected_pages'=NEW.manifest->'recognition_pages')
          OR jsonb_typeof(NEW.manifest->'units') IS DISTINCT FROM 'array'
          OR NEW.plan_hash IS DISTINCT FROM encode(digest(convert_to(
             source_json_canonical(NEW.manifest),'UTF8'),'sha256'),'hex')
        THEN RAISE EXCEPTION 'Plan requires its committed recognition and source'; END IF;
      WHEN 'extraction_document_units' THEN
        SELECT e.value INTO item FROM extraction_document_plans p
          CROSS JOIN LATERAL jsonb_array_elements(p.manifest->'units') e
          WHERE p.run_id=NEW.run_id AND e.value->'unit'->>'unit_id'=NEW.unit_id;
        IF item IS NULL OR NEW.kind IS DISTINCT FROM item->'unit'->>'kind'
          OR to_jsonb(NEW.quantity) IS DISTINCT FROM item->'unit'->'quantity'
          OR NEW.equipment_type IS DISTINCT FROM item->'unit'->>'equipment_type'
          OR NEW.member_ids IS DISTINCT FROM item->'unit'->'member_ids'
          OR NEW.pages IS DISTINCT FROM item->'pages'
          OR NEW.request_identity IS DISTINCT FROM item->>'request_identity'
          OR NEW.request_hash IS DISTINCT FROM item->>'body_sha256'
          OR NEW.count_hash IS DISTINCT FROM item->>'count_sha256'
          OR NEW.unit_key IS DISTINCT FROM 'ATTRIBUTE_EXTRACTION:' || NEW.request_identity
        THEN RAISE EXCEPTION 'Extraction unit differs from its sealed plan'; END IF;
      WHEN 'extraction_document_unit_pages' THEN
        IF NOT EXISTS (
          SELECT 1 FROM extraction_document_units u JOIN extraction_document_members m
            USING (run_id,unit_id)
          JOIN extraction_document_occurrences o USING (run_id,occurrence_id)
          WHERE u.run_id=NEW.run_id AND u.unit_id=NEW.unit_id
            AND u.pages @> to_jsonb(ARRAY[NEW.page_number])
            AND o.observation->'sources' @> jsonb_build_array(
              jsonb_build_object('page',NEW.page_number))
        ) THEN RAISE EXCEPTION 'Unit page requires a member recognition association'; END IF;
      WHEN 'extraction_document_members' THEN
        SELECT * INTO unit_row FROM extraction_document_units
          WHERE run_id=NEW.run_id AND unit_id=NEW.unit_id;
        SELECT o.observation INTO observation FROM extraction_document_occurrences o
          JOIN extraction_document_plans p ON p.run_id=o.run_id
            AND p.recognition_work_unit_id=o.work_unit_id
          WHERE o.run_id=NEW.run_id AND o.occurrence_id=NEW.occurrence_id;
        IF observation IS NULL OR NOT unit_row.member_ids ? NEW.occurrence_id
          OR observation->>'scope' IS DISTINCT FROM 'supplied'
          OR observation->>'equipment_type' IS DISTINCT FROM unit_row.equipment_type
          OR observation->>'equipment_type'='OTHER'
          OR observation->>'kind' IS DISTINCT FROM
             (CASE WHEN unit_row.kind='group' THEN 'group' ELSE 'individual' END)
          OR (unit_row.kind='group' AND
              observation->'quantity' IS DISTINCT FROM to_jsonb(unit_row.quantity))
          OR jsonb_array_length(observation->'sources')=0
        THEN RAISE EXCEPTION 'Unit membership is outside the sealed eligible configuration'; END IF;
      WHEN 'extraction_document_results' THEN
        IF NOT EXISTS (
          SELECT 1 FROM extraction_work_units w JOIN extraction_response_audits a
             ON a.work_unit_id=w.id AND a.run_id=w.run_id AND a.stage=w.stage
          JOIN extraction_document_workflows f ON f.run_id=w.run_id
          LEFT JOIN extraction_document_units u ON u.run_id=w.run_id AND u.unit_key=w.unit_key
          WHERE w.id=NEW.work_unit_id AND w.run_id=NEW.run_id AND w.stage=NEW.stage
            AND w.unit_key=NEW.unit_key AND a.document_page_id IS NULL
            AND a.request_hash=NEW.request_hash
            AND (NEW.status='invalid' OR a.fatal_diagnostics='[]'::jsonb)
            AND (
              (u.unit_id=NEW.unit_id AND u.request_identity=NEW.request_identity
                AND u.request_hash=NEW.request_hash)
              OR (NEW.unit_id IS NULL AND w.unit_key='EQUIPMENT_RECOGNITION:document'
                AND f.request_hash=NEW.request_hash
                AND f.recognition_identity=NEW.request_identity)
            )
        ) THEN RAISE EXCEPTION 'Result requires its audited attempt and request'; END IF;
      WHEN 'extraction_document_occurrences' THEN
        SELECT * INTO result_row FROM extraction_document_results
          WHERE work_unit_id=NEW.work_unit_id AND run_id=NEW.run_id;
        IF result_row.stage IS DISTINCT FROM 'EQUIPMENT_RECOGNITION'
          OR NOT result_row.ordinals @> to_jsonb(ARRAY[NEW.ordinal])
          OR NEW.observation->'ordinal' IS DISTINCT FROM to_jsonb(NEW.ordinal)
          OR NEW.observation->>'occurrence_id' IS DISTINCT FROM NEW.occurrence_id
          OR NEW.occurrence_id IS DISTINCT FROM encode(digest(convert_to(source_json_canonical(
               jsonb_build_array(result_row.result_identity,NEW.ordinal)),'UTF8'),'sha256'),'hex')
          OR jsonb_typeof(NEW.observation->'sources') IS DISTINCT FROM 'array'
          OR EXISTS (
            SELECT 1 FROM jsonb_array_elements(NEW.observation->'sources') loc
            WHERE NOT EXISTS (SELECT 1 FROM extraction_document_pages p
              WHERE p.run_id=NEW.run_id AND to_jsonb(p.page_number)=loc->'page')
          )
        THEN RAISE EXCEPTION 'Occurrence or source differs from its admitted recognition'; END IF;
      WHEN 'extraction_document_claims' THEN
        IF NOT EXISTS (SELECT 1 FROM extraction_document_results r
              WHERE r.work_unit_id=NEW.work_unit_id AND r.run_id=NEW.run_id
                AND r.unit_id=NEW.unit_id AND r.status<>'invalid'
                AND r.ordinals @> to_jsonb(ARRAY[NEW.ordinal]))
        THEN RAISE EXCEPTION 'Claim is outside its admitted attribute result'; END IF;
      WHEN 'extraction_document_citations' THEN
        SELECT (CASE WHEN NEW.input_ordinal=0 THEN c.proposal->'evidence'
                ELSE c.proposal->'inputs'->(NEW.input_ordinal-1)->'evidence' END)
            ->(NEW.locator_ordinal-1) INTO item
          FROM extraction_document_claims c WHERE c.work_unit_id=NEW.work_unit_id
            AND c.ordinal=NEW.assertion_ordinal;
        IF item->'page' IS DISTINCT FROM to_jsonb(NEW.page_number)
          OR item->>'anchor' IS DISTINCT FROM NEW.anchor
        THEN RAISE EXCEPTION 'Citation differs from its assertion or calculation input'; END IF;
      WHEN 'extraction_document_applicability' THEN
        IF NOT EXISTS (SELECT 1 FROM extraction_document_claims c
            WHERE c.work_unit_id=NEW.work_unit_id AND c.ordinal=NEW.assertion_ordinal
              AND NEW.disposition=CASE WHEN c.proposal->>'origin'='UNRESOLVED' THEN 'unresolved'
                                      ELSE 'proposed' END)
        THEN RAISE EXCEPTION 'Admission cannot grant engineering verification'; END IF;
      ELSE RAISE EXCEPTION 'Unexpected document extraction table';
      END CASE;
      RETURN NEW;
    END $$;

    CREATE FUNCTION extraction_document_complete_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE expected integer;
    BEGIN
      CASE TG_TABLE_NAME
      WHEN 'extraction_document_workflows' THEN
        IF jsonb_array_length(NEW.manifest->'selected_pages') IS DISTINCT FROM
            (SELECT count(*)::int FROM extraction_document_pages WHERE run_id=NEW.run_id)
        THEN RAISE EXCEPTION 'Workflow page manifest is incomplete'; END IF;
      WHEN 'extraction_document_plans' THEN
        IF jsonb_array_length(NEW.manifest->'units') IS DISTINCT FROM
            (SELECT count(*)::int FROM extraction_document_units WHERE run_id=NEW.run_id)
        THEN RAISE EXCEPTION 'Sealed routing plan is incomplete'; END IF;
      WHEN 'extraction_document_units' THEN
        IF jsonb_array_length(NEW.member_ids) <>
              (SELECT count(*) FROM extraction_document_members m
                WHERE m.run_id=NEW.run_id AND m.unit_id=NEW.unit_id)
           OR jsonb_array_length(NEW.pages) <>
              (SELECT count(*) FROM extraction_document_unit_pages p
                WHERE p.run_id=NEW.run_id AND p.unit_id=NEW.unit_id)
           OR NEW.pages IS DISTINCT FROM (
              SELECT jsonb_agg(DISTINCT loc->'page' ORDER BY loc->'page')
              FROM extraction_document_members m
              JOIN extraction_document_occurrences o USING (run_id,occurrence_id)
              CROSS JOIN LATERAL jsonb_array_elements(o.observation->'sources') loc
              WHERE m.run_id=NEW.run_id AND m.unit_id=NEW.unit_id
           )
        THEN RAISE EXCEPTION 'Extraction unit requires complete membership and source scope';
        END IF;
      WHEN 'extraction_document_results' THEN
        IF NOT EXISTS (
          SELECT 1 FROM extraction_work_units WHERE id=NEW.work_unit_id
            AND status::text=CASE WHEN NEW.status='invalid' THEN 'FAILED' ELSE 'COMPLETED' END
        ) THEN RAISE EXCEPTION 'Document result requires atomic attempt settlement'; END IF;
        IF NEW.unit_id IS NULL THEN
          SELECT count(*) INTO expected FROM extraction_document_occurrences
            WHERE work_unit_id=NEW.work_unit_id;
        ELSE
          SELECT count(*) INTO expected FROM extraction_document_claims
            WHERE work_unit_id=NEW.work_unit_id;
        END IF;
        IF expected <> jsonb_array_length(NEW.ordinals)
        THEN RAISE EXCEPTION 'Document result is missing admitted ordinals'; END IF;
      WHEN 'extraction_document_claims' THEN
        SELECT jsonb_array_length(NEW.proposal->'evidence')
          + COALESCE((SELECT sum(jsonb_array_length(input->'evidence'))
            FROM jsonb_array_elements(COALESCE(NEW.proposal->'inputs','[]'::jsonb)) input),0)
          INTO expected;
        IF expected <> (SELECT count(*) FROM extraction_document_citations
                WHERE work_unit_id=NEW.work_unit_id AND assertion_ordinal=NEW.ordinal)
          OR (SELECT count(*) FROM extraction_document_applicability
                WHERE work_unit_id=NEW.work_unit_id AND assertion_ordinal=NEW.ordinal) <>
             (SELECT count(*) FROM extraction_document_members
                WHERE run_id=NEW.run_id AND unit_id=NEW.unit_id)
        THEN RAISE EXCEPTION 'Claim requires all citations and member links'; END IF;
      ELSE RAISE EXCEPTION 'Unexpected document extraction table';
      END CASE;
      RETURN NEW;
    END $$;

    DO $$ DECLARE suffix text; BEGIN
      FOREACH suffix IN ARRAY ARRAY['workflows','pages','plans','units','unit_pages','results',
                                    'occurrences','members','claims','citations','applicability']
      LOOP
        EXECUTE format('CREATE TRIGGER document_insert_guard BEFORE INSERT OR UPDATE OR DELETE
          ON %I FOR EACH ROW EXECUTE FUNCTION extraction_document_insert_guard()',
          'extraction_document_'||suffix);
      END LOOP;
      FOREACH suffix IN ARRAY ARRAY['workflows','plans','units','results','claims'] LOOP
        EXECUTE format('CREATE CONSTRAINT TRIGGER document_complete_guard AFTER INSERT ON %I
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
          EXECUTE FUNCTION extraction_document_complete_guard()', 'extraction_document_'||suffix);
      END LOOP;
    END $$;
    CREATE TRIGGER extraction_fence_guard BEFORE INSERT ON extraction_document_results
      FOR EACH ROW EXECUTE FUNCTION extraction_fence_guard();
    """)


def reuse_attempts_and_audits() -> None:
    op.execute("""
    ALTER TABLE extraction_response_audits ALTER COLUMN document_page_id DROP NOT NULL,
        DROP CONSTRAINT extraction_response_audits_output_version_check,
        ADD CONSTRAINT extraction_response_audits_output_version_check CHECK ((
            (document_page_id IS NULL AND output_version IS NULL
              AND attribute_reasoning_effort IS NULL)
            OR (document_page_id IS NOT NULL AND
                 ((stage='ATTRIBUTE_EXTRACTION' AND output_version='attribute-assertions-v1')
                  OR (stage='EQUIPMENT_RECOGNITION' AND output_version IS NULL)))
        ) IS TRUE AND
            coalesce(received,0)<=512 AND coalesce(accepted,0)<=512 AND quarantined<=512);

    CREATE FUNCTION extraction_document_attempt_guard(u extraction_work_units, inserting boolean)
    RETURNS void LANGUAGE plpgsql AS $$
    DECLARE expected_pages jsonb; expected_identity text;
    BEGIN
      IF u.stage='EQUIPMENT_RECOGNITION' AND u.unit_key='EQUIPMENT_RECOGNITION:document' THEN
        SELECT manifest->'selected_pages', recognition_identity
          INTO expected_pages,expected_identity FROM extraction_document_workflows
          WHERE run_id=u.run_id;
      ELSIF u.stage='ATTRIBUTE_EXTRACTION' THEN
        SELECT pages,request_identity INTO expected_pages,expected_identity
          FROM extraction_document_units WHERE run_id=u.run_id AND unit_key=u.unit_key;
      END IF;
      IF expected_identity IS NULL OR u.page_numbers IS DISTINCT FROM expected_pages
        OR u.execution_metadata IS DISTINCT FROM jsonb_build_object(
              'document_request_identity',expected_identity)
        OR (u.retry_of_work_unit_id IS NOT NULL AND NOT EXISTS (
              SELECT 1 FROM extraction_work_units p WHERE p.id=u.retry_of_work_unit_id
                AND p.execution_metadata=u.execution_metadata))
        OR (NOT inserting AND u.status='COMPLETED' AND NOT EXISTS (
              SELECT 1 FROM extraction_document_results r
              WHERE r.work_unit_id=u.id AND r.status<>'invalid'))
      THEN RAISE EXCEPTION 'Document attempt requires its pinned plan and admitted result'; END IF;
    END $$;

    CREATE FUNCTION extraction_document_workflow_required() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.profile_version='unified-terra-low-v1' AND NOT EXISTS (
          SELECT 1 FROM extraction_document_workflows WHERE run_id=NEW.id
      ) THEN RAISE EXCEPTION 'Document run requires an immutable workflow manifest'; END IF;
      RETURN NEW;
    END $$;
    CREATE CONSTRAINT TRIGGER document_workflow_required AFTER INSERT ON extraction_runs
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
      EXECUTE FUNCTION extraction_document_workflow_required();

    CREATE FUNCTION extraction_document_run_completion_guard() RETURNS trigger
      LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.profile_version='unified-terra-low-v1' AND NEW.status='COMPLETED'
        AND (NOT EXISTS (SELECT 1 FROM extraction_document_plans WHERE run_id=NEW.id)
          OR EXISTS (SELECT 1 FROM extraction_document_units u WHERE u.run_id=NEW.id
             AND NOT EXISTS (SELECT 1 FROM extraction_work_units w WHERE w.run_id=u.run_id
                      AND w.unit_key=u.unit_key AND w.status='COMPLETED')))
      THEN RAISE EXCEPTION 'Document run requires a sealed and settled extraction plan'; END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER document_run_completion_guard BEFORE UPDATE ON extraction_runs
      FOR EACH ROW EXECUTE FUNCTION extraction_document_run_completion_guard();

    DO $$
    DECLARE
      ddl text := pg_get_functiondef('extraction_stage_guard()'::regprocedure);
      mark text := 'SELECT profile_version=''phase-65-direct-v1'' INTO is_direct';
    BEGIN
      IF strpos(ddl,mark)=0 THEN RAISE EXCEPTION 'Unexpected legacy stage guard'; END IF;
      EXECUTE replace(ddl,mark,$patch$
        IF TG_OP<>'DELETE' AND EXISTS (
              SELECT 1 FROM extraction_runs WHERE id=NEW.run_id
                  AND profile_version='unified-terra-low-v1') THEN
          IF TG_TABLE_NAME<>'extraction_work_units' THEN
            RAISE EXCEPTION 'Document profiles cannot publish a page result';
          END IF;
          PERFORM extraction_document_attempt_guard(NEW,TG_OP='INSERT');
          RETURN NEW;
        END IF;
        SELECT profile_version='phase-65-direct-v1' INTO is_direct
      $patch$);

      ddl := pg_get_functiondef('extraction_response_audit_guard()'::regprocedure);
      mark := 'AND u.execution_metadata->>''source_page_id''=NEW.document_page_id::text';
      IF strpos(ddl,mark)=0 THEN RAISE EXCEPTION 'Unexpected legacy response audit guard'; END IF;
      EXECUTE replace(ddl,mark,$patch$
        AND CASE WHEN EXISTS (
          SELECT 1 FROM extraction_document_workflows WHERE run_id=NEW.run_id
        ) THEN NEW.document_page_id IS NULL
          ELSE u.execution_metadata->>'source_page_id'=NEW.document_page_id::text END
      $patch$);
    END $$;
    """)
    add_review_events()


def add_review_events() -> None:
    op.execute("""
    CREATE TABLE extraction_document_reviews (
      id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      run_id uuid NOT NULL,
      unit_id text NOT NULL,
      work_unit_id uuid NOT NULL,
      assertion_ordinal integer NOT NULL,
      occurrence_id text NOT NULL,
      previous_id bigint UNIQUE REFERENCES extraction_document_reviews(id),
      actor text NOT NULL CHECK (length(btrim(actor))>0),
      disposition text NOT NULL CHECK (disposition IN ('supported','withheld','unresolved')),
      rationale text NOT NULL CHECK (length(btrim(rationale))>0),
      evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence)='array'),
      prerequisites jsonb NOT NULL CHECK (jsonb_typeof(prerequisites)='array'),
      correction jsonb CHECK (correction IS NULL OR (
          disposition<>'supported' AND jsonb_typeof(correction)='object'
          AND correction ?& ARRAY['value','unit','conditions']
          AND correction - ARRAY['value','unit','conditions']='{}'::jsonb
          AND jsonb_typeof(correction->'value') IN ('string','number','boolean','null')
          AND jsonb_typeof(correction->'unit') IN ('string','null')
          AND jsonb_typeof(correction->'conditions') IN ('string','null')
      ) IS TRUE),
      recorded_at timestamptz NOT NULL DEFAULT now(),
      FOREIGN KEY (work_unit_id,run_id,unit_id,assertion_ordinal,occurrence_id)
        REFERENCES extraction_document_applicability
          (work_unit_id,run_id,unit_id,assertion_ordinal,occurrence_id)
    );
    CREATE UNIQUE INDEX uq_extraction_document_review_initial ON extraction_document_reviews
      (work_unit_id,assertion_ordinal,occurrence_id) WHERE previous_id IS NULL;
    CREATE INDEX ix_extraction_document_reviews_owner ON extraction_document_reviews
      (work_unit_id,assertion_ordinal,occurrence_id,id DESC);

    CREATE FUNCTION extraction_document_review_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE previous bigint; original text;
    BEGIN
      IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Engineering reviews are append-only'; END IF;
      SELECT disposition INTO original FROM extraction_document_applicability
        WHERE work_unit_id=NEW.work_unit_id AND assertion_ordinal=NEW.assertion_ordinal
          AND occurrence_id=NEW.occurrence_id FOR UPDATE;
      SELECT id INTO previous FROM extraction_document_reviews
        WHERE work_unit_id=NEW.work_unit_id AND assertion_ordinal=NEW.assertion_ordinal
          AND occurrence_id=NEW.occurrence_id ORDER BY id DESC LIMIT 1;
      IF previous IS DISTINCT FROM NEW.previous_id OR (previous IS NOT NULL AND previous>=NEW.id)
      THEN RAISE EXCEPTION 'Stale engineering review'; END IF;
      IF EXISTS (SELECT 1 FROM jsonb_array_elements(NEW.evidence) loc
             WHERE jsonb_typeof(loc->'anchor') IS DISTINCT FROM 'string'
               OR length(btrim(loc->>'anchor'))=0
               OR NOT EXISTS (SELECT 1 FROM extraction_document_unit_pages p
                 WHERE p.run_id=NEW.run_id AND p.unit_id=NEW.unit_id
                   AND to_jsonb(p.page_number)=loc->'page'))
      THEN RAISE EXCEPTION 'Review evidence is outside its extraction unit'; END IF;
      IF (NEW.disposition='supported' AND
            (original IS DISTINCT FROM 'proposed' OR jsonb_array_length(NEW.evidence)=0))
        OR (NEW.disposition<>'supported' AND NEW.prerequisites<>'[]'::jsonb)
        OR EXISTS (
          SELECT 1 FROM jsonb_array_elements(NEW.prerequisites) dependency
          WHERE NOT EXISTS (SELECT 1 FROM extraction_document_reviews r
            WHERE to_jsonb(r.id)=dependency AND r.id<NEW.id
              AND r.run_id=NEW.run_id AND r.unit_id=NEW.unit_id
              AND r.occurrence_id=NEW.occurrence_id
              AND r.assertion_ordinal<>NEW.assertion_ordinal AND r.disposition='supported'
              AND NOT EXISTS (SELECT 1 FROM extraction_document_reviews replacement
                             WHERE replacement.previous_id=r.id))
        )
      THEN RAISE EXCEPTION 'Review requires separate evidence and current owner-bound basis';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER document_review_guard BEFORE INSERT OR UPDATE OR DELETE
      ON extraction_document_reviews FOR EACH ROW
      EXECUTE FUNCTION extraction_document_review_guard();

    -- Compute effective support from current review events without modifying the event history.
    CREATE VIEW extraction_document_current_reviews AS
      WITH RECURSIVE current_events AS (
        SELECT r.* FROM extraction_document_reviews r WHERE NOT EXISTS (
          SELECT 1 FROM extraction_document_reviews later WHERE later.previous_id=r.id
        )
      ), chain(event_id, dependency) AS (
        SELECT r.id, d FROM current_events r
           CROSS JOIN LATERAL jsonb_array_elements(r.prerequisites) d
        UNION
        SELECT c.event_id, d FROM chain c JOIN extraction_document_reviews parent
          ON to_jsonb(parent.id)=c.dependency
          CROSS JOIN LATERAL jsonb_array_elements(parent.prerequisites) d
      )
      SELECT r.*, CASE WHEN r.disposition='supported' AND EXISTS (
           SELECT 1 FROM chain c WHERE c.event_id=r.id AND NOT EXISTS (
             SELECT 1 FROM current_events parent WHERE to_jsonb(parent.id)=c.dependency
               AND parent.disposition='supported'
           )
        ) THEN 'withheld' ELSE r.disposition END AS effective_disposition
      FROM current_events r;
    """)


def downgrade() -> None:
    raise RuntimeError("Restore a compatible snapshot to roll back document extraction")
