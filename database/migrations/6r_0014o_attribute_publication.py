"""Replace the old attribute projections with canonical page assertions."""

from alembic import op

revision = "6r_0014o_attribute_publication"
down_revision = "6r_0014n_recognition_persistence"


def upgrade() -> None:
    op.execute(r"""
    LOCK TABLE extraction_runs, extraction_operations, extraction_operation_previews
        IN ACCESS EXCLUSIVE MODE;
    DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM extraction_runs WHERE execution_purpose='EXTRACTION')
           OR EXISTS (SELECT 1 FROM extraction_operations)
           OR EXISTS (SELECT 1 FROM extraction_operation_previews)
        THEN RAISE EXCEPTION 'Drain and clear incompatible extraction history before upgrade';
        END IF;
    END $$;

    ALTER TABLE extraction_candidates
        DROP COLUMN mapping_status, DROP COLUMN reason_code, DROP COLUMN conflict,
        DROP COLUMN equipment_id, DROP COLUMN equipment_work_unit_id, DROP COLUMN owner_kind,
        DROP COLUMN association, DROP COLUMN claimed_owner_ref, DROP COLUMN raw_unmapped,
        DROP COLUMN raw_label, DROP COLUMN raw_value, DROP COLUMN raw_unit,
        DROP COLUMN qualifiers, DROP COLUMN value_form, DROP COLUMN proposed_enum_value,
        DROP COLUMN alternate_representations, DROP COLUMN inference_explanation,
        DROP COLUMN inference_basis,
        ADD COLUMN normalization text, ADD COLUMN owner_mode text, ADD COLUMN disposition text,
        ADD COLUMN reconciliation_eligibility text;
    ALTER TABLE extraction_candidates RENAME COLUMN proposed_attribute_key TO attribute_key;
    ALTER TABLE extraction_candidates RENAME COLUMN value_source_support TO source_support;
    DROP FUNCTION extraction_alternate_representations_valid(jsonb);
    ALTER TABLE extraction_candidates ADD CONSTRAINT ck_extraction_candidate_shape CHECK ((
        (kind='EQUIPMENT' AND registry_type IS NOT NULL AND
            num_nonnulls(attribute_key,attribute_origin,normalization,owner_mode,disposition,
                reconciliation_eligibility,source_support,proposed_value,proposed_unit)=0)
        OR (kind='ATTRIBUTE' AND registry_type IS NULL AND tag IS NULL
            AND attribute_key IS NOT NULL
            AND attribute_origin IN ('EXTRACTED','CALCULATED','INFERRED')
            AND owner_mode IN ('INDIVIDUAL','SHARED','UNCERTAIN','UNASSIGNED')
            AND source_support IN ('TEXT_MATCH','TEXT_MISMATCH','UNVERIFIED')
            AND (attribute_origin='EXTRACTED' OR source_support='UNVERIFIED')
            AND disposition IN ('SPECIFIED','PROVISIONAL','ALTERNATIVE',
                                'REQUESTED_MODIFICATION','REVIEW_COMMENT')
            AND reconciliation_eligibility = CASE WHEN disposition IN ('SPECIFIED','PROVISIONAL')
                THEN 'RECONCILIATION_ELIGIBLE' ELSE 'REVIEW_ONLY' END
            AND normalization IN ('NORMALIZED','UNRESOLVED'))
    ) IS TRUE AND (
        (normalization IS DISTINCT FROM 'NORMALIZED' AND num_nonnulls(normalized_type,
            normalized_unit,value_number,value_integer,value_text,value_boolean)=0)
        OR (normalization='NORMALIZED' AND num_nonnulls(
            value_number,value_integer,value_text,value_boolean)=1
            AND CASE normalized_type
                WHEN 'NUMBER' THEN value_number IS NOT NULL AND abs(value_number)<1e270::numeric
                WHEN 'INTEGER' THEN value_integer IS NOT NULL
                WHEN 'TEXT' THEN value_text IS NOT NULL AND normalized_unit IS NULL
                WHEN 'ENUM' THEN value_text IS NOT NULL AND normalized_unit IS NULL
                WHEN 'BOOLEAN' THEN value_boolean IS NOT NULL AND normalized_unit IS NULL
                ELSE false END)
    ) IS TRUE);

    CREATE TABLE extraction_attribute_owners (
        candidate_id uuid NOT NULL,
        equipment_id uuid NOT NULL,
        run_id uuid NOT NULL,
        document_page_id uuid NOT NULL,
        work_unit_id uuid NOT NULL,
        equipment_work_unit_id uuid NOT NULL,
        ordinal integer NOT NULL CHECK (ordinal BETWEEN 0 AND 15),
        attribute_kind text GENERATED ALWAYS AS ('ATTRIBUTE') STORED,
        equipment_kind text GENERATED ALWAYS AS ('EQUIPMENT') STORED,
        PRIMARY KEY (candidate_id, ordinal),
        UNIQUE (candidate_id, equipment_id),
        FOREIGN KEY (candidate_id,run_id,document_page_id,work_unit_id,attribute_kind)
            REFERENCES extraction_candidates(id,run_id,document_page_id,work_unit_id,kind),
        FOREIGN KEY (equipment_id,run_id,document_page_id,equipment_work_unit_id,equipment_kind)
            REFERENCES extraction_candidates(id,run_id,document_page_id,work_unit_id,kind)
    );
    CREATE INDEX ix_extraction_attribute_owners_equipment
        ON extraction_attribute_owners(equipment_id,candidate_id);

    ALTER TABLE extraction_evidence
        DROP CONSTRAINT extraction_evidence_role_check,
        DROP CONSTRAINT extraction_evidence_localization_check,
        DROP COLUMN modality, DROP COLUMN text_artifact_id, DROP COLUMN start, DROP COLUMN "end",
        DROP COLUMN quote, DROP COLUMN regions, DROP COLUMN source_issues,
        DROP COLUMN reported_text,
        ADD COLUMN input_ordinal integer,
        ADD CONSTRAINT extraction_evidence_role_check
            CHECK (role IN ('EQUIPMENT','TAG','ATTRIBUTE','CALCULATION_INPUT')),
        ADD CONSTRAINT extraction_evidence_localization_check
            CHECK (localization IN ('VISUAL_REPORTED','PAGE_REPORTED','UNRESOLVED')),
        ADD CONSTRAINT ck_extraction_evidence_shape CHECK ((
            (localization='VISUAL_REPORTED' AND extraction_region_valid(region)
                AND page_basis IS NULL AND reason_code IS NULL)
            OR (localization='PAGE_REPORTED' AND region IS NULL AND reason_code IS NULL
                AND char_length(page_basis) BETWEEN 1 AND 512
                AND extraction_recognition_trim(page_basis)<>'')
            OR (localization='UNRESOLVED' AND reason_code IS NOT NULL
                AND region IS NULL AND page_basis IS NULL)
        ) IS TRUE AND ((role='CALCULATION_INPUT' AND input_ordinal BETWEEN 1 AND 8)
            OR (role<>'CALCULATION_INPUT' AND input_ordinal IS NULL)) IS TRUE);

    ALTER TABLE extraction_response_audits DROP COLUMN overflow_indices,
        DROP CONSTRAINT extraction_response_audits_output_version_check,
        ADD CONSTRAINT extraction_response_audits_output_version_check CHECK ((
            (stage='ATTRIBUTE_EXTRACTION' AND output_version='attribute-assertions-v1')
            OR (stage='EQUIPMENT_RECOGNITION' AND output_version IS NULL)
        ) IS TRUE AND
            coalesce(received,0)<=512 AND coalesce(accepted,0)<=512 AND quarantined<=512),
        ADD CONSTRAINT ck_attribute_audit_counts CHECK (
            (received IS NULL AND accepted IS NULL AND quarantined=0)
            OR (received IS NOT NULL AND accepted IS NOT NULL
                AND received=accepted+quarantined)
        );

    CREATE OR REPLACE FUNCTION extraction_response_audit_dispatch_guard()
    RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM extraction_unit_execution d JOIN extraction_work_units u
                ON u.id=d.work_unit_id AND u.run_id=d.run_id
            WHERE d.work_unit_id=NEW.work_unit_id AND d.run_id=NEW.run_id
                AND d.provider_request_hash=NEW.request_hash
                AND NEW.attribute_reasoning_effort IS NOT DISTINCT FROM
                    u.execution_metadata->>'attribute_reasoning_effort'
                AND NEW.output_version IS NOT DISTINCT FROM
                    u.execution_metadata->>'attribute_output_version'
        ) THEN RAISE EXCEPTION 'Response audit differs from its pinned dispatch'; END IF;
        IF EXISTS (
            SELECT 1 FROM jsonb_array_elements(NEW.rejections) r
            WHERE (r->>'collection'='assertions' AND jsonb_typeof(r->'index')='number'
                AND (r->>'index')::int BETWEEN 0 AND NEW.received-1) IS NOT TRUE
        ) OR NEW.quarantined <> (
            SELECT count(DISTINCT r->>'index') FROM jsonb_array_elements(NEW.rejections) r
        ) THEN RAISE EXCEPTION 'Response audit requires exact rejection ordinals'; END IF;
        RETURN NEW;
    END $$;

    CREATE OR REPLACE FUNCTION extraction_candidate_assertion(
        s extraction_stage_results, assertion_index integer)
    RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
        SELECT CASE WHEN s.outcome='RESULT' THEN
            CASE s.stage WHEN 'EQUIPMENT_RECOGNITION' THEN s.payload->'equipment'->assertion_index
                ELSE s.payload->'assertions'->assertion_index END END
    $$;

    CREATE FUNCTION extraction_attribute_locators(a jsonb)
    RETURNS TABLE(decision jsonb, input_ordinal integer, locator_position bigint)
    LANGUAGE sql IMMUTABLE AS $$
        SELECT e.value, NULL::integer, e.ordinality
        FROM jsonb_array_elements(a->'evidence') WITH ORDINALITY e
        UNION ALL
        SELECT e.value, i.ordinality::integer, e.ordinality
        FROM jsonb_array_elements(a->'inputs') WITH ORDINALITY i
        CROSS JOIN LATERAL jsonb_array_elements(i.value->'evidence') WITH ORDINALITY e
    $$;

    CREATE OR REPLACE FUNCTION extraction_candidate_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE s extraction_stage_results; a jsonb; v jsonb;
    BEGIN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Published candidates are immutable'; END IF;
        SELECT * INTO s FROM extraction_stage_results WHERE work_unit_id=NEW.work_unit_id;
        a := extraction_candidate_assertion(s, NEW.ordinal);
        IF a IS NULL OR a->>'local_ref' IS DISTINCT FROM NEW.local_ref
            OR (s.stage='EQUIPMENT_RECOGNITION') IS DISTINCT FROM (NEW.kind='EQUIPMENT')
        THEN RAISE EXCEPTION 'Candidate requires its exact stage assertion'; END IF;
        IF NEW.kind='EQUIPMENT' THEN
            IF (NEW.registry_type,NEW.tag) IS DISTINCT FROM (a->>'registry_type',a->>'tag')
            THEN RAISE EXCEPTION 'Candidate differs from the admitted occurrence'; END IF;
        ELSE
            v := a->'canonical_value';
            IF (NEW.attribute_key,NEW.attribute_origin,NEW.owner_mode,NEW.disposition,
                NEW.normalization,NEW.source_support,NEW.reconciliation_eligibility,
                NEW.proposed_value,NEW.proposed_unit,NEW.normalized_type,NEW.normalized_unit)
                IS DISTINCT FROM (a->>'attribute_key',a->>'origin',a->>'owner_mode',
                    a->>'disposition',a->>'normalization',a->>'source_support',
                    a->>'reconciliation_eligibility',a->'proposal'->'value',
                    a->'proposal'->>'unit',v->>'value_type',v->>'unit')
                OR (CASE v->>'value_type'
                    WHEN 'NUMBER' THEN NEW.value_number IS DISTINCT FROM (v->>'value')::numeric
                    WHEN 'INTEGER' THEN to_jsonb(NEW.value_integer) IS DISTINCT FROM v->'value'
                    WHEN 'BOOLEAN' THEN to_jsonb(NEW.value_boolean) IS DISTINCT FROM v->'value'
                    ELSE NEW.value_text IS DISTINCT FROM v->>'value' END)
            THEN RAISE EXCEPTION 'Candidate differs from the admitted attribute'; END IF;
        END IF;
        RETURN NEW;
    END $$;

    CREATE FUNCTION extraction_attribute_owner_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE s extraction_stage_results; c extraction_candidates; o extraction_candidates;
    BEGIN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Published ownership is immutable'; END IF;
        SELECT * INTO s FROM extraction_stage_results WHERE work_unit_id=NEW.work_unit_id;
        SELECT * INTO c FROM extraction_candidates WHERE id=NEW.candidate_id;
        SELECT * INTO o FROM extraction_candidates WHERE id=NEW.equipment_id;
        IF NEW.equipment_work_unit_id IS DISTINCT FROM s.upstream_work_unit_id
            OR o.local_ref IS DISTINCT FROM
                extraction_candidate_assertion(s,c.ordinal)->'owner_refs'->>NEW.ordinal
        THEN RAISE EXCEPTION 'Owner differs from the exact recognition prerequisite'; END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER extraction_attribute_owner_guard BEFORE INSERT OR UPDATE OR DELETE
        ON extraction_attribute_owners FOR EACH ROW
        EXECUTE FUNCTION extraction_attribute_owner_guard();
    CREATE TRIGGER extraction_fence_guard BEFORE INSERT ON extraction_attribute_owners
        FOR EACH ROW EXECUTE FUNCTION extraction_fence_guard();

    CREATE OR REPLACE FUNCTION extraction_evidence_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE c extraction_candidates; s extraction_stage_results; a jsonb;
        locator jsonb; decision jsonb; input_index integer; role_name text;
        expected text; basis text; region_value jsonb; reason text;
    BEGIN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Published evidence is immutable'; END IF;
        IF NOT EXISTS (
            SELECT 1 FROM run_source_enrichment_bindings b
            JOIN source_enrichment_page_results p ON p.id=b.prepared_result_id
            CROSS JOIN LATERAL jsonb_array_elements(p.manifest->'base_artifacts') d
            WHERE b.run_id=NEW.run_id AND b.document_page_id=NEW.document_page_id
                AND d->>'role'='ANALYSIS_IMAGE' AND d->>'id'=NEW.page_image_id::text
        ) THEN RAISE EXCEPTION 'Evidence requires the pinned analysis image'; END IF;
        SELECT * INTO c FROM extraction_candidates WHERE id=NEW.candidate_id;
        SELECT * INTO s FROM extraction_stage_results WHERE work_unit_id=NEW.work_unit_id;
        a := extraction_candidate_assertion(s,c.ordinal);
        IF c.kind='EQUIPMENT' THEN
            locator := a->'evidence'->NEW.ordinal;
            role_name := locator->>'role';
            expected := CASE locator->>'kind' WHEN 'REGION' THEN 'VISUAL_REPORTED'
                WHEN 'PAGE' THEN 'PAGE_REPORTED' ELSE 'UNRESOLVED' END;
            basis := locator->>'basis';
            reason := locator->>'reason_code';
        ELSE
            SELECT l.decision,l.input_ordinal INTO decision,input_index
            FROM extraction_attribute_locators(a) l
            ORDER BY l.input_ordinal NULLS FIRST,l.locator_position
            OFFSET NEW.ordinal LIMIT 1;
            locator := decision->'locator';
            role_name := CASE WHEN input_index IS NULL THEN 'ATTRIBUTE'
                ELSE 'CALCULATION_INPUT' END;
            basis := locator->>'whole_page_basis';
            expected := CASE WHEN locator->'region'<>'null'::jsonb THEN 'VISUAL_REPORTED'
                WHEN basis IS NOT NULL THEN 'PAGE_REPORTED' ELSE 'UNRESOLVED' END;
            reason := decision->'issue'->>'error_type';
        END IF;
        region_value := NULLIF(locator->'region','null'::jsonb);
        IF coalesce(locator,decision) IS NULL
            OR (NEW.role,NEW.localization,NEW.region,NEW.page_basis,
                NEW.reason_code,NEW.input_ordinal)
                IS DISTINCT FROM (role_name,expected,region_value,basis,reason,input_index)
        THEN RAISE EXCEPTION 'Evidence differs from the admitted locator decision'; END IF;
        RETURN NEW;
    END $$;

    CREATE OR REPLACE FUNCTION extraction_publication_complete() RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE expected integer;
    BEGIN
        expected := CASE WHEN NEW.outcome<>'RESULT' THEN 0
            WHEN NEW.stage='EQUIPMENT_RECOGNITION' THEN jsonb_array_length(NEW.payload->'equipment')
            ELSE jsonb_array_length(NEW.payload->'assertions') END;
        IF expected IS DISTINCT FROM (
            SELECT count(*) FROM extraction_candidates WHERE work_unit_id=NEW.work_unit_id
        ) OR EXISTS (
            SELECT 1 FROM extraction_candidates c WHERE c.work_unit_id=NEW.work_unit_id
                AND CASE WHEN c.kind='EQUIPMENT' THEN
                    jsonb_array_length(extraction_candidate_assertion(NEW,c.ordinal)->'evidence')
                    ELSE (SELECT count(*) FROM
                        extraction_attribute_locators(extraction_candidate_assertion(NEW,c.ordinal)))
                    END <> (SELECT count(*) FROM extraction_evidence e WHERE e.candidate_id=c.id)
        ) OR EXISTS (
            SELECT 1 FROM extraction_candidates c WHERE c.work_unit_id=NEW.work_unit_id
                AND c.kind='ATTRIBUTE'
                AND jsonb_array_length(extraction_candidate_assertion(NEW,c.ordinal)->'owner_refs')
                    <> (SELECT count(*) FROM extraction_attribute_owners o
                        WHERE o.candidate_id=c.id)
        ) THEN
            RAISE EXCEPTION
                'Stage result requires atomic candidate, owner and evidence publication';
        END IF;
        RETURN NEW;
    END $$;

    CREATE OR REPLACE FUNCTION extraction_stage_response_audit_required() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF NEW.stage='ATTRIBUTE_EXTRACTION' AND NEW.outcome='RESULT'
           AND EXISTS (SELECT 1 FROM extraction_runs WHERE id=NEW.run_id AND provider='openai')
           AND NOT EXISTS (
            SELECT 1 FROM extraction_response_audits a WHERE a.work_unit_id=NEW.work_unit_id
                AND a.stage=NEW.stage AND a.run_id=NEW.run_id
                AND a.document_page_id=NEW.document_page_id AND a.request_hash=NEW.request_hash
                AND a.fatal_diagnostics='[]'::jsonb
                AND a.accepted=jsonb_array_length(NEW.payload->'assertions')
                AND NOT EXISTS (
                    SELECT 1 FROM generate_series(1,a.received) n
                    WHERE 1 <> (
                        SELECT count(*) FROM (
                            SELECT (item->>'ordinal')::int AS ordinal
                                FROM jsonb_array_elements(NEW.payload->'assertions') item
                            UNION ALL SELECT (item->>'index')::int + 1
                                FROM jsonb_array_elements(a.rejections) item
                                WHERE item->>'collection'='assertions'
                        ) positions WHERE positions.ordinal=n
                    )
                )
        ) THEN RAISE EXCEPTION
            'Stage 2 publication requires its exact retained response audit'; END IF;
        RETURN NEW;
    END $$;
    """)
    _assertion_guard()


def downgrade() -> None:
    raise RuntimeError("Phase 6R uses backup-based recovery")


def _assertion_guard() -> None:
    op.execute(r"""
    CREATE FUNCTION extraction_attribute_result_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE a jsonb; tr jsonb; witness jsonb; loc record; expected_peers jsonb;
        readings jsonb; cited_box jsonb; parent jsonb;
        n int; prior int := 0; members int; locators int;
    BEGIN
        IF NEW.stage<>'ATTRIBUTE_EXTRACTION' THEN RETURN NEW; END IF;
        IF NEW.payload->>'version' IS DISTINCT FROM 'attribute-assertions-v1'
            OR NOT EXISTS (
                SELECT 1 FROM extraction_work_units u
                JOIN extraction_run_execution r ON r.run_id=u.run_id
                WHERE u.id=NEW.work_unit_id
                  AND u.execution_metadata->'stage_identity'
                    =r.configuration->'manifest'->'stages'->1
                  AND u.execution_metadata->'stage_identity' @>
                      '{"version":"attribute-assertions-v1","input_version":"attribute-page-image-v1",
                        "publication_policy":"attribute-publication-v2",
                        "source_support_policy":"attribute-source-support-v2",
                        "request_digest_version":"responses-body-v1"}'
            )
        THEN RAISE EXCEPTION 'Attribute result requires its canonical pinned profile'; END IF;

        SELECT p.payload INTO parent FROM extraction_stage_results p
        WHERE p.work_unit_id=NEW.upstream_work_unit_id AND p.run_id=NEW.run_id
          AND p.document_page_id=NEW.document_page_id AND p.result_hash=NEW.upstream_hash
          AND p.page_context_hash=NEW.page_context_hash AND p.stage='EQUIPMENT_RECOGNITION';
        IF parent IS NULL THEN RAISE EXCEPTION 'Attribute requires its exact page prerequisite';
        END IF;
        IF NEW.outcome='NO_ELIGIBLE_ATTRIBUTES' THEN
            IF (NEW.payload->>'outcome'='NO_ELIGIBLE_ATTRIBUTES'
                AND NEW.payload->'provider_calls'='0'::jsonb
                AND NEW.payload - ARRAY['version','stage','page_context_hash','upstream_hash',
                                         'outcome','provider_calls']='{}'::jsonb) IS NOT TRUE
                OR jsonb_array_length(parent->'equipment')<>0
            THEN RAISE EXCEPTION 'Invalid no-call attribute result'; END IF;
            RETURN NEW;
        END IF;
        IF NOT EXISTS (SELECT 1 FROM extraction_unit_execution d
            WHERE d.work_unit_id=NEW.work_unit_id AND d.run_id=NEW.run_id
               AND d.provider_started_at IS NOT NULL AND d.provider_request_hash=NEW.request_hash)
            OR jsonb_array_length(parent->'equipment')=0
            OR (jsonb_typeof(NEW.payload->'assertions')='array'
            AND NEW.payload - ARRAY['version','stage','page_context_hash','upstream_hash',
                                     'assertions']='{}'::jsonb) IS NOT TRUE
            OR jsonb_array_length(NEW.payload->'assertions')>512
        THEN RAISE EXCEPTION 'Invalid canonical attribute envelope or dispatch'; END IF;

        SELECT s.manifest->'readings' INTO readings FROM run_source_enrichment_bindings b
        JOIN source_spatial_results s ON s.id=b.spatial_result_id
        WHERE b.run_id=NEW.run_id AND b.document_page_id=NEW.document_page_id;
        FOR a IN SELECT value FROM jsonb_array_elements(NEW.payload->'assertions') LOOP
            n := (a->>'ordinal')::int;
            IF (jsonb_typeof(a->'ordinal')='number' AND n BETWEEN 1 AND 512 AND n>prior
                AND a->>'local_ref'='attribute-'||n::text
                AND jsonb_typeof(a->'inputs')='array' AND jsonb_array_length(a->'inputs')<=8
                AND jsonb_typeof(a->'evidence')='array'
                AND jsonb_typeof(a->'owner_refs')='array'
                AND jsonb_typeof(a->'definitions')='array'
                AND jsonb_array_length(a->'definitions') BETWEEN 1 AND 20
                AND a->>'definition_compatibility' = CASE
                    WHEN jsonb_array_length(a->'definitions')=1 THEN 'APPLICABLE'
                    ELSE 'UNRESOLVED' END
                AND jsonb_array_length(a->'definitions')=(
                    SELECT count(DISTINCT d->>'equipment_type')
                    FROM jsonb_array_elements(a->'definitions') d
                    WHERE d->>'attribute_key'=a->>'attribute_key'
                      AND EXISTS (SELECT 1 FROM jsonb_array_elements(parent->'equipment') e
                        WHERE e->>'registry_type'=d->>'equipment_type'
                          AND (a->>'owner_mode'='UNASSIGNED'
                            OR a->'owner_refs' ? (e->>'local_ref'))))
                AND (a->>'owner_mode'='UNASSIGNED' OR NOT EXISTS (
                    SELECT 1 FROM jsonb_array_elements(parent->'equipment') e
                    WHERE a->'owner_refs' ? (e->>'local_ref') AND NOT EXISTS (
                        SELECT 1 FROM jsonb_array_elements(a->'definitions') d
                        WHERE d->>'equipment_type'=e->>'registry_type')))
                AND (a->>'normalization'='NORMALIZED')=(a->'canonical_value'<>'null'::jsonb)
                AND (a->'canonical_value'='null'::jsonb OR
                    (a->'proposal'<>'null'::jsonb AND a->>'definition_compatibility'='APPLICABLE'
                    AND CASE a->'canonical_value'->>'value_type'
                        WHEN 'NUMBER' THEN jsonb_typeof(a->'canonical_value'->'value')='string'
                            AND a->'canonical_value'->>'value' ~ '^-?(0|[1-9][0-9]*)(\.[0-9]+)?$'
                        WHEN 'INTEGER' THEN a->'canonical_value'->>'value' ~ '^-?[0-9]+$'
                            AND jsonb_typeof(a->'canonical_value'->'value')='number'
                        WHEN 'BOOLEAN' THEN jsonb_typeof(a->'canonical_value'->'value')='boolean'
                        WHEN 'TEXT' THEN jsonb_typeof(a->'canonical_value'->'value')='string'
                        WHEN 'ENUM' THEN jsonb_typeof(a->'canonical_value'->'value')='string'
                        ELSE false END))
                AND jsonb_typeof(a->'locator_count')='number'
                AND (a->>'locator_count')::int BETWEEN 0 AND 524288
                AND jsonb_typeof(a->'locator_overflow')='boolean'
                AND jsonb_typeof(a->'review_reasons')='array'
                AND jsonb_array_length(a->'review_reasons')<=16
                AND a ?& ARRAY['proposal','canonical_value','support_trace']
                AND (a->'proposal'='null'::jsonb OR
                    (jsonb_typeof(a->'proposal'->'value') IN ('number','boolean','string')
                    AND (jsonb_typeof(a->'proposal'->'value')<>'number'
                        OR a->'proposal'->>'value' ~ '^-?[0-9]+$')))
                AND CASE a->>'origin'
                  WHEN 'EXTRACTED' THEN a->'source' <> 'null'::jsonb
                    AND extraction_recognition_trim(a->'source'->>'expression')<>''
                    AND jsonb_array_length(a->'inputs')=0
                  WHEN 'CALCULATED' THEN a->'proposal'<>'null'::jsonb
                    AND extraction_recognition_trim(a->>'rationale')<>''
                    AND jsonb_array_length(a->'inputs')>0
                  WHEN 'INFERRED' THEN a->'proposal'<>'null'::jsonb
                    AND extraction_recognition_trim(a->>'rationale')<>''
                    AND jsonb_array_length(a->'inputs')=0
                  ELSE false END
            ) IS NOT TRUE THEN RAISE EXCEPTION 'Invalid canonical attribute assertion'; END IF;
            prior := n;
            members := jsonb_array_length(a->'owner_refs');
            IF (CASE a->>'owner_mode'
                WHEN 'INDIVIDUAL' THEN members=1
                WHEN 'SHARED' THEN members BETWEEN 2 AND 16
                WHEN 'UNCERTAIN' THEN members BETWEEN 1 AND 16
                WHEN 'UNASSIGNED' THEN members=0 AND a->'source'<>'null'::jsonb
                ELSE false END) IS NOT TRUE
                OR members<>(SELECT count(DISTINCT value)
                    FROM jsonb_array_elements(a->'owner_refs'))
                OR EXISTS (
                    SELECT 1 FROM jsonb_array_elements_text(a->'owner_refs') o(ref)
                    WHERE NOT EXISTS (SELECT 1 FROM jsonb_array_elements(parent->'equipment') e
                                      WHERE e->>'local_ref'=o.ref))
            THEN RAISE EXCEPTION 'Invalid canonical attribute owner scope'; END IF;

            SELECT count(*) INTO locators FROM extraction_attribute_locators(a);
            IF ((a->>'locator_count')::int > 12) IS DISTINCT FROM (a->>'locator_overflow')::bool
                OR locators <> (CASE WHEN (a->>'locator_overflow')::bool THEN 0
                    ELSE (a->>'locator_count')::int END)
            THEN RAISE EXCEPTION 'Invalid canonical attribute locator capacity'; END IF;
            FOR loc IN
                SELECT l.*
                FROM extraction_attribute_locators(a) l
            LOOP
                IF ((loc.decision->>'ordinal')::int=loc.locator_position AND
                    CASE WHEN loc.decision->'locator'='null'::jsonb THEN
                        jsonb_typeof(loc.decision->'issue'->'error_type')='string'
                    ELSE loc.decision->'issue'='null'::jsonb AND
                        CASE WHEN loc.decision->'locator'->'region'='null'::jsonb THEN
                            char_length(loc.decision->'locator'->>'whole_page_basis')
                                BETWEEN 1 AND 512
                            AND extraction_recognition_trim(
                                loc.decision->'locator'->>'whole_page_basis') <> ''
                        ELSE loc.decision->'locator'->'whole_page_basis'='null'::jsonb
                            AND extraction_region_valid(loc.decision->'locator'->'region')
                            AND NOT EXISTS (
                                SELECT 1 FROM jsonb_each(loc.decision->'locator'->'region') c
                                WHERE jsonb_typeof(c.value)<>'string'
                                    OR (c.value #>> '{}') !~ '^(0|1)(\.[0-9]{1,16})?$'
                            ) END END) IS NOT TRUE
                THEN RAISE EXCEPTION 'Invalid canonical attribute locator decision'; END IF;
            END LOOP;

            tr := a->'support_trace';
            IF tr='null'::jsonb THEN
                IF a->>'source_support' IS DISTINCT FROM 'UNVERIFIED'
                    OR a->'review_reasons' ? 'COMPETING_CLAIM'
                THEN RAISE EXCEPTION 'Corroboration requires its bound trace'; END IF;
                CONTINUE;
            END IF;
            IF (tr->>'binding_sha256'=encode(digest(convert_to(source_json_canonical(
                    jsonb_build_object('page_context_hash',NEW.page_context_hash,
                        'upstream_hash',NEW.upstream_hash,'assertion',a-ARRAY[
                        'normalization','canonical_value','source_support',
                        'reconciliation_eligibility','review_reasons','support_trace'])),
                    'UTF8'),'sha256'),'hex')
                AND jsonb_typeof(tr->'witnesses')='array'
                AND jsonb_array_length(tr->'witnesses') BETWEEN 1 AND 12
                AND jsonb_typeof(tr->'competing_refs')='array'
                AND jsonb_array_length(tr->'competing_refs')<=12
                AND (jsonb_array_length(tr->'competing_refs')>0)
                    = (a->'review_reasons' ? 'COMPETING_CLAIM')
            ) IS NOT TRUE THEN RAISE EXCEPTION 'Invalid attribute support trace binding'; END IF;
            FOR witness IN SELECT value FROM jsonb_array_elements(tr->'witnesses') LOOP
                cited_box := (a->'evidence'->((witness->>'locator_ordinal')::int-1))
                    ->'locator'->'region';
                IF (jsonb_typeof(witness->'reading_refs')='array'
                    AND jsonb_array_length(witness->'reading_refs') BETWEEN 1 AND 24
                    AND (witness->>'locator_ordinal')::int BETWEEN 1 AND 12
                    AND jsonb_typeof(cited_box)='object'
                    AND jsonb_array_length(witness->'reading_refs')=(
                        SELECT count(DISTINCT value)
                        FROM jsonb_array_elements_text(witness->'reading_refs'))
                    AND NOT EXISTS (
                        SELECT 1 FROM jsonb_array_elements_text(witness->'reading_refs') r(ref)
                        WHERE NOT EXISTS (SELECT 1 FROM jsonb_array_elements(readings) p
                                          WHERE p->>'ref'=r.ref
                                            AND coalesce(jsonb_array_length(p->'issues'),0)=0
                                            AND (p->'region'->>'x')::numeric >=
                                                (cited_box->>'x')::numeric
                                            AND (p->'region'->>'y')::numeric >=
                                                (cited_box->>'y')::numeric
                                            AND (p->'region'->>'x')::numeric +
                                                (p->'region'->>'width')::numeric <=
                                                (cited_box->>'x')::numeric +
                                                (cited_box->>'width')::numeric
                                            AND (p->'region'->>'y')::numeric +
                                                (p->'region'->>'height')::numeric <=
                                                (cited_box->>'y')::numeric +
                                                (cited_box->>'height')::numeric))
                ) IS NOT TRUE THEN RAISE EXCEPTION 'Attribute witness requires its pinned source';
                END IF;
            END LOOP;
            SELECT coalesce(jsonb_agg(peers.ref ORDER BY peers.ordinal), '[]'::jsonb)
            INTO expected_peers FROM (
                SELECT peer->>'local_ref' AS ref,(peer->>'ordinal')::int AS ordinal
                FROM jsonb_array_elements(NEW.payload->'assertions') peer
                WHERE peer->>'local_ref'<>a->>'local_ref'
                    AND peer->>'attribute_key'=a->>'attribute_key'
                    AND peer->>'disposition'='SPECIFIED' AND a->>'disposition'='SPECIFIED'
                    AND (peer->>'origin',peer->'proposal') IS DISTINCT FROM
                        (a->>'origin',a->'proposal')
                    AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(a->'owner_refs') o(ref)
                                WHERE peer->'owner_refs' ? o.ref)
                    AND EXISTS (
                        SELECT 1 FROM jsonb_array_elements(tr->'witnesses') w
                        CROSS JOIN jsonb_array_elements(peer->'support_trace'->'witnesses') p
                        WHERE w->'reading_refs'=p->'reading_refs')
                ORDER BY ordinal LIMIT 12
            ) peers;
            IF tr->'competing_refs' IS DISTINCT FROM expected_peers THEN
                RAISE EXCEPTION 'Competing claim differs from its page context';
            END IF;
        END LOOP;
        RETURN NEW;
    END $$;
    CREATE TRIGGER extraction_attribute_result_guard BEFORE INSERT ON extraction_stage_results
        FOR EACH ROW EXECUTE FUNCTION extraction_attribute_result_guard();
    """)
