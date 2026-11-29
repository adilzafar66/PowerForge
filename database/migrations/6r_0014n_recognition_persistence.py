"""Publish canonical equipment occurrences and their exact evidence decisions."""

from alembic import op

revision = "6r_0014n_recognition_persistence"
down_revision = "6r_0014m_recognition_audit"


def upgrade() -> None:
    op.execute(r"""
    -- The reviewed administrative cleanup is separate from this migration.
    LOCK TABLE extraction_runs, extraction_operations, extraction_operation_previews
        IN ACCESS EXCLUSIVE MODE;
    DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM extraction_runs WHERE execution_purpose='EXTRACTION')
           OR EXISTS (SELECT 1 FROM extraction_operations)
           OR EXISTS (SELECT 1 FROM extraction_operation_previews)
        THEN RAISE EXCEPTION 'Drain and clear incompatible extraction history before upgrade';
        END IF;
    END $$;

    ALTER TABLE extraction_candidates DROP CONSTRAINT ck_extraction_candidate_shape,
        DROP COLUMN source_description, DROP COLUMN tag_state,
        DROP COLUMN qualification, DROP COLUMN raw_qualification;

    -- Match the explicit whitespace set used by Python str.strip().
    CREATE FUNCTION extraction_recognition_trim(v text) RETURNS text
    LANGUAGE sql IMMUTABLE STRICT AS $$
        SELECT btrim(v, U&'\0009\000A\000B\000C\000D\001C\001D\001E\001F \0085\00A0\1680' ||
            U&'\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200A\2028\2029' ||
            U&'\202F\205F\3000')
    $$;

    ALTER TABLE extraction_evidence
        DROP CONSTRAINT extraction_evidence_check,
        DROP CONSTRAINT extraction_evidence_localization_check,
        DROP CONSTRAINT extraction_evidence_ordinal_check,
        ADD COLUMN page_basis text,
        ADD CONSTRAINT extraction_evidence_localization_check
            CHECK (localization IN ('RESOLVED','VISUAL_REPORTED','PAGE_REPORTED','UNRESOLVED')),
        ADD CONSTRAINT extraction_evidence_ordinal_check CHECK (ordinal BETWEEN 0 AND 12);
    ALTER TABLE extraction_evidence
        ADD CONSTRAINT ck_extraction_evidence_shape CHECK (
            (localization='RESOLVED'
                AND num_nonnulls(modality,text_artifact_id,start,"end",quote,
                    regions,source_issues)=7
                AND start>=0 AND "end">start AND "end"-start=char_length(quote)
                AND jsonb_typeof(regions)='array' AND jsonb_array_length(regions)<=32
                AND jsonb_typeof(source_issues)='array' AND jsonb_array_length(source_issues)<=7
                AND num_nonnulls(region,reported_text,reason_code,page_basis)=0)
            OR (localization='VISUAL_REPORTED' AND extraction_region_valid(region)
                AND num_nonnulls(modality,text_artifact_id,start,"end",quote,regions,source_issues,
                    reason_code,page_basis)=0)
            OR (localization='UNRESOLVED' AND reason_code IS NOT NULL
                AND num_nonnulls(modality,text_artifact_id,start,"end",quote,regions,source_issues,
                    region,reported_text,page_basis)=0)
            OR (localization='PAGE_REPORTED' AND role IN ('EQUIPMENT','TAG')
                AND page_basis IS NOT NULL AND char_length(page_basis) BETWEEN 1 AND 512
                AND NOT extraction_recognition_trim(page_basis)=''
                AND num_nonnulls(modality,text_artifact_id,start,"end",quote,regions,source_issues,
                    region,reported_text,reason_code)=0)
        );
    ALTER TABLE extraction_candidates ADD CONSTRAINT ck_extraction_candidate_shape
        CHECK (
            (kind='EQUIPMENT' AND registry_type IS NOT NULL AND mapping_status='MAPPED'
                AND value_source_support IS NULL
                AND equipment_id IS NULL AND num_nonnulls(association,claimed_owner_ref,
                    raw_unmapped,raw_label,raw_value,raw_unit,qualifiers,value_form,
                    proposed_attribute_key,proposed_enum_value,attribute_origin,proposed_value,proposed_unit,
                    alternate_representations,
                    inference_explanation,inference_basis)=0)
            OR
            (kind='ATTRIBUTE' AND num_nonnulls(registry_type,tag)=0
                AND association IS NOT NULL AND (association='UNASSIGNED')=(equipment_id IS NULL)
                AND raw_unmapped IS NOT NULL
                AND (raw_unmapped OR proposed_attribute_key IS NOT NULL)
                AND (NOT raw_unmapped OR (raw_label IS NOT NULL AND proposed_attribute_key IS NULL
                    AND num_nonnulls(proposed_enum_value, proposed_value, proposed_unit,
                        alternate_representations)=0
                    AND mapping_status='UNMAPPED'))
                AND (
                    (COALESCE(attribute_origin,'EXTRACTED')='EXTRACTED'
                        AND raw_value IS NOT NULL AND qualifiers IS NOT NULL
                        AND jsonb_typeof(qualifiers)='array'
                        AND jsonb_array_length(qualifiers)<=8 AND value_form IS NOT NULL
                        AND num_nonnulls(inference_explanation,inference_basis)=0
                        AND (alternate_representations IS NOT NULL OR proposed_value IS NULL)
                        AND (proposed_enum_value IS NULL OR alternate_representations IS NULL)
                        AND (value_form='EQUIVALENT_UNITS') = COALESCE(
                            jsonb_array_length(alternate_representations)>0, false))
                    OR
                    (attribute_origin IS NOT DISTINCT FROM 'INFERRED'
                        AND NOT raw_unmapped AND proposed_value IS NOT NULL
                        AND inference_explanation IS NOT NULL
                        AND char_length(btrim(inference_explanation)) BETWEEN 1 AND 512
                        AND (inference_basis IS NULL OR inference_basis IN
                            ('DOCUMENT_CONTEXT','EQUIPMENT_CHARACTERISTICS','ENGINEERING_KNOWLEDGE'))
                        AND num_nonnulls(raw_label,raw_value,raw_unit,qualifiers,
                            value_form,proposed_enum_value,alternate_representations)=0
                        AND value_source_support IS NOT DISTINCT FROM 'UNVERIFIED')
                ))
        );

    CREATE FUNCTION extraction_recognition_result_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE item jsonb; e jsonb; coord jsonb; tag text; role_name text; locator_kind text;
        occurrence integer := 0; type_count integer; tag_count integer;
        missing_type integer; missing_tag integer;
    BEGIN
        IF NEW.stage <> 'EQUIPMENT_RECOGNITION' THEN RETURN NEW; END IF;
        IF NEW.outcome <> 'RESULT' OR NOT EXISTS (
            SELECT 1 FROM extraction_unit_execution d
            JOIN extraction_work_units u ON u.id=d.work_unit_id AND u.run_id=d.run_id
            JOIN extraction_run_execution r ON r.run_id=u.run_id
            WHERE d.work_unit_id=NEW.work_unit_id AND d.run_id=NEW.run_id
                AND d.provider_request_hash=NEW.request_hash AND d.provider_started_at IS NOT NULL
                AND u.execution_metadata->'stage_identity'=r.configuration->'manifest'->'stages'->0
                AND u.execution_metadata->'stage_identity' @>
                    '{"stage":"EQUIPMENT_RECOGNITION","version":"equipment-recognition-v1",
                      "admission_policy":"recognition-admission-v1",
                      "publication_policy":"recognition-publication-v1",
                      "occurrence_identity_policy":"response-ordinal-v1",
                      "input_version":"recognition-image-v1","request_digest_version":"responses-body-v1"}'
        ) THEN RAISE EXCEPTION 'Recognition requires its canonical pinned dispatch'; END IF;

        IF (NEW.payload->'version'='"equipment-recognition-v1"'::jsonb
            AND NEW.payload->'stage'='"EQUIPMENT_RECOGNITION"'::jsonb
            AND NEW.payload->'page_context_hash'=to_jsonb(NEW.page_context_hash)
            AND jsonb_typeof(NEW.payload->'equipment')='array'
            AND NEW.payload - ARRAY['version','stage','page_context_hash','equipment']='{}'::jsonb
        ) IS NOT TRUE OR jsonb_array_length(NEW.payload->'equipment') > 128
        THEN RAISE EXCEPTION 'Invalid canonical recognition envelope'; END IF;

        FOR item IN SELECT value FROM jsonb_array_elements(NEW.payload->'equipment') LOOP
            occurrence := occurrence + 1;
            tag := item->>'tag';
            IF (jsonb_typeof(item)='object'
                AND item->'local_ref'=to_jsonb('equipment-'||occurrence::text)
                AND jsonb_typeof(item->'registry_type')='string'
                AND item->>'registry_type' IN (
                    'UTILITY_SOURCE','SYNCHRONOUS_GENERATOR','TWO_WINDING_TRANSFORMER','BUS',
                    'LV_BREAKER','HV_BREAKER','RECLOSER','OVERCURRENT_RELAY','FUSE',
                    'SINGLE_THROW_SWITCH','DOUBLE_THROW_SWITCH','CABLE','CT','INDUCTION_MOTOR',
                    'STATIC_LOAD','LUMPED_LOAD','CAPACITOR','REACTOR','VFD','UPS')
                AND (item->'tag'='null'::jsonb OR (
                    jsonb_typeof(item->'tag')='string' AND char_length(tag) BETWEEN 1 AND 128
                    AND tag=extraction_recognition_trim(tag) AND tag !~ U&'[\0001-\001F\007F-\009F]'
                ))
                AND jsonb_typeof(item->'evidence')='array'
                AND item - ARRAY['local_ref','registry_type','tag','evidence']='{}'::jsonb
            ) IS NOT TRUE OR jsonb_array_length(item->'evidence') > 13
            THEN RAISE EXCEPTION 'Invalid canonical recognition occurrence'; END IF;

            type_count := 0; tag_count := 0; missing_type := 0; missing_tag := 0;
            FOR e IN SELECT value FROM jsonb_array_elements(item->'evidence') LOOP
                role_name := e->>'role';
                locator_kind := e->>'kind';
                IF (jsonb_typeof(e)='object' AND role_name IN ('EQUIPMENT','TAG')
                    AND jsonb_typeof(e->'role')='string') IS NOT TRUE
                THEN RAISE EXCEPTION 'Invalid recognition evidence role'; END IF;
                IF role_name='EQUIPMENT' THEN
                    IF tag_count > 0 THEN
                        RAISE EXCEPTION 'Invalid recognition evidence order';
                    END IF;
                    type_count := type_count + 1;
                ELSE
                    tag_count := tag_count + 1;
                END IF;
                CASE locator_kind
                    WHEN 'REGION' THEN
                        IF (e - ARRAY['kind','role','region']='{}'::jsonb
                            AND extraction_region_valid(e->'region')) IS NOT TRUE
                        THEN RAISE EXCEPTION 'Invalid recognition region'; END IF;
                        FOR coord IN SELECT value FROM jsonb_each(e->'region') LOOP
                            IF jsonb_typeof(coord)<>'string'
                                OR (coord #>> '{}') !~ '^(0|1)(\.[0-9]{1,16})?$'
                            THEN RAISE EXCEPTION 'Invalid recognition coordinate format'; END IF;
                        END LOOP;
                    WHEN 'PAGE' THEN
                        IF (e - ARRAY['kind','role','basis']='{}'::jsonb
                            AND jsonb_typeof(e->'basis')='string'
                            AND char_length(e->>'basis') BETWEEN 1 AND 512
                            AND extraction_recognition_trim(e->>'basis')<>'') IS NOT TRUE
                        THEN RAISE EXCEPTION 'Invalid recognition page basis'; END IF;
                    WHEN 'UNRESOLVED' THEN
                        IF (e - ARRAY['kind','role','reason_code']='{}'::jsonb
                            AND jsonb_typeof(e->'reason_code')='string'
                            AND e->>'reason_code' IN ('INVALID_RECOGNITION_LOCATOR',
                                CASE role_name WHEN 'TAG' THEN 'MISSING_TAG_LOCATION'
                                               ELSE 'MISSING_TYPE_LOCATION' END)
                        ) IS NOT TRUE
                        THEN RAISE EXCEPTION 'Invalid recognition placeholder'; END IF;
                        missing_type := missing_type
                            + (e->>'reason_code'='MISSING_TYPE_LOCATION')::int;
                        missing_tag := missing_tag
                            + (e->>'reason_code'='MISSING_TAG_LOCATION')::int;
                    ELSE RAISE EXCEPTION 'Invalid recognition evidence kind';
                END CASE;
            END LOOP;
            IF type_count=0 OR (tag_count=0)<>(tag IS NULL)
                OR (missing_type>0 AND type_count<>1) OR (missing_tag>0 AND tag_count<>1)
                OR type_count+tag_count-missing_type-missing_tag>12
            THEN RAISE EXCEPTION 'Invalid recognition evidence role counts'; END IF;
        END LOOP;
        RETURN NEW;
    END $$;

    CREATE TRIGGER extraction_recognition_result_guard BEFORE INSERT ON extraction_stage_results
        FOR EACH ROW EXECUTE FUNCTION extraction_recognition_result_guard();

    CREATE OR REPLACE FUNCTION extraction_candidate_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE s extraction_stage_results; o extraction_candidates; assertion jsonb;
    BEGIN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Published candidates are immutable'; END IF;
        SELECT * INTO s FROM extraction_stage_results WHERE work_unit_id=NEW.work_unit_id;
        assertion := extraction_candidate_assertion(s, NEW.ordinal);
        IF assertion IS NULL OR assertion->>'local_ref' IS DISTINCT FROM NEW.local_ref
            OR (s.stage='EQUIPMENT_RECOGNITION') IS DISTINCT FROM (NEW.kind='EQUIPMENT')
        THEN RAISE EXCEPTION 'Candidate requires its exact stage assertion'; END IF;
        IF NEW.kind='EQUIPMENT' THEN
            IF (NEW.registry_type,NEW.tag) IS DISTINCT FROM
                (assertion->>'registry_type',assertion->>'tag')
            THEN RAISE EXCEPTION 'Candidate differs from the admitted occurrence'; END IF;
        ELSE
            IF s.payload->>'version' IS DISTINCT FROM 'phase-6r-attributes-v7'
                OR NEW.proposed_enum_value IS NOT NULL
                OR assertion ? 'proposed_enum_value'
                OR (assertion ? 'attribute_key') IS DISTINCT FROM (assertion ? 'proposed_value')
                OR (assertion ? 'alternate_representations') IS DISTINCT FROM
                    (assertion ? 'attribute_key' AND assertion->>'origin'='EXTRACTED')
                OR (jsonb_typeof(assertion->'proposed_value')='number'
                    AND assertion->>'proposed_value' !~ '^-?[0-9]+$')
                OR (assertion ? 'alternate_representations'
                    AND jsonb_typeof(assertion->'alternate_representations') <> 'array')
            THEN RAISE EXCEPTION 'Stage 2 assertion violates the typed proposal contract'; END IF;
            IF (NEW.raw_label,NEW.raw_value,NEW.raw_unit,NEW.qualifiers,NEW.value_form,
                NEW.proposed_attribute_key,NEW.claimed_owner_ref,
                NEW.raw_unmapped) IS DISTINCT FROM
                (assertion->>'raw_label',assertion->>'raw_value',assertion->>'raw_unit',
                 assertion->'qualifiers',assertion->>'value_form',assertion->>'attribute_key',
                 assertion->>'equipment_ref',
                 NOT assertion ? 'attribute_key')
            THEN RAISE EXCEPTION 'Candidate must preserve the raw attribute assertion'; END IF;
            IF (NEW.attribute_origin,NEW.proposed_value,NEW.proposed_unit,
                NEW.inference_explanation,NEW.inference_basis,NEW.alternate_representations)
                IS DISTINCT FROM
                (CASE WHEN assertion ? 'attribute_key' THEN assertion->>'origin'
                      ELSE 'EXTRACTED' END,
                 NULLIF(assertion->'proposed_value', 'null'::jsonb),
                 assertion->>'proposed_unit',assertion->>'inference_explanation',
                 assertion->>'inference_basis',
                 assertion->'alternate_representations')
                OR NEW.attribute_origin IS NULL
                OR (assertion ? 'attribute_key' AND NOT assertion ? 'proposed_unit')
            THEN RAISE EXCEPTION 'Candidate must preserve the attribute origin and proposal';
            END IF;
            SELECT * INTO o FROM extraction_candidates WHERE id=NEW.equipment_id;
            IF NEW.equipment_id IS NOT NULL AND (
                NEW.equipment_work_unit_id IS DISTINCT FROM s.upstream_work_unit_id
                OR o.local_ref IS DISTINCT FROM NEW.claimed_owner_ref OR o.registry_type IS NULL
                OR assertion->>'association' IS DISTINCT FROM NEW.association)
            THEN RAISE EXCEPTION 'Attribute owner requires its exact eligible recognition result';
            END IF;
        END IF;
        RETURN NEW;
    END $$;
    CREATE OR REPLACE FUNCTION extraction_evidence_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE src source_enrichment_page_results; c extraction_candidates;
            s extraction_stage_results; citation jsonb; a source_enrichment_artifacts;
    BEGIN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Published evidence is immutable'; END IF;
        SELECT p.* INTO src FROM run_source_enrichment_bindings b
            JOIN source_enrichment_page_results p ON p.id=b.prepared_result_id
            WHERE b.run_id=NEW.run_id AND b.document_page_id=NEW.document_page_id;
        IF NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(src.manifest->'base_artifacts') d
            WHERE d->>'role'='ANALYSIS_IMAGE' AND d->>'id'=NEW.page_image_id::text
        ) THEN RAISE EXCEPTION 'Evidence requires the pinned analysis image'; END IF;
        SELECT * INTO c FROM extraction_candidates WHERE id=NEW.candidate_id;
        SELECT * INTO s FROM extraction_stage_results WHERE work_unit_id=NEW.work_unit_id;
        citation := extraction_candidate_assertion(s, c.ordinal)->'evidence'->NEW.ordinal;
        IF c.kind='EQUIPMENT' THEN
            IF citation IS NULL OR (NEW.role,NEW.localization,NEW.region,NEW.page_basis,
                NEW.reason_code,NEW.reported_text) IS DISTINCT FROM
                (citation->>'role',
                 CASE citation->>'kind' WHEN 'REGION' THEN 'VISUAL_REPORTED'
                    WHEN 'PAGE' THEN 'PAGE_REPORTED' ELSE 'UNRESOLVED' END,
                 citation->'region',citation->>'basis',citation->>'reason_code',NULL::text)
            THEN RAISE EXCEPTION 'Evidence requires its exact recognition decision'; END IF;
            RETURN NEW;
        END IF;
        IF NEW.localization='PAGE_REPORTED' OR NEW.ordinal>11
        THEN RAISE EXCEPTION 'Attribute evidence cannot use recognition-only shapes'; END IF;
        IF c.attribute_origin='INFERRED' AND (
            citation IS NULL OR NEW.role='VALUE' AND (
                NEW.localization<>'UNRESOLVED'
                OR NEW.reason_code IS DISTINCT FROM 'INFERRED_VALUE_CITATION'))
            OR citation IS NULL AND (
                NEW.ordinal<>0 OR NEW.reason_code IS DISTINCT FROM 'NO_CITATION'
            OR NEW.role IS DISTINCT FROM (CASE c.kind
                WHEN 'EQUIPMENT' THEN 'EQUIPMENT' ELSE 'VALUE' END)
            OR jsonb_array_length(extraction_candidate_assertion(s, c.ordinal)->'evidence')<>0)
            OR citation IS NOT NULL AND (citation->>'role' IS DISTINCT FROM NEW.role
                OR NEW.reason_code IS NOT DISTINCT FROM 'NO_CITATION'
                OR NEW.localization='VISUAL_REPORTED' AND citation->>'kind'<>'VISUAL'
                OR NEW.localization='RESOLVED' AND citation->>'kind' NOT IN ('READING','QUOTE'))
            OR NEW.localization='RESOLVED' AND citation->>'kind'='QUOTE'
                AND NEW.quote IS DISTINCT FROM citation->>'quote'
            OR NEW.localization='VISUAL_REPORTED' AND (
                NEW.region IS DISTINCT FROM citation->'region'
                OR NEW.reported_text IS DISTINCT FROM citation->>'reported_text')
        THEN RAISE EXCEPTION 'Evidence must preserve the supplied fragment and its role'; END IF;
        IF NEW.localization='RESOLVED' THEN
            SELECT * INTO a FROM source_enrichment_artifacts WHERE id=NEW.text_artifact_id;
            IF a.result_id IS DISTINCT FROM src.id OR a.role IS DISTINCT FROM (
                CASE NEW.modality
                    WHEN 'NATIVE_PDF' THEN 'NATIVE_POSITIONED_TEXT' ELSE 'OCR_TEXT' END)
                OR NEW."end">a.size_bytes OR NOT EXISTS (
                    SELECT 1 FROM jsonb_array_elements(src.manifest->'representations') r
                    WHERE r->'text_artifact'->>'id'=NEW.text_artifact_id::text
                      AND r->'text_artifact'->>'sha256'=a.sha256
                )
                OR EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.regions) g
                    WHERE NOT extraction_region_valid(g))
            THEN RAISE EXCEPTION 'Resolved evidence requires the exact owned text representation';
            END IF;
        END IF;
        RETURN NEW;
    END $$;

    CREATE OR REPLACE FUNCTION extraction_publication_complete() RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE expected integer;
    BEGIN
        expected := CASE WHEN NEW.outcome<>'RESULT' THEN 0
            WHEN NEW.stage='EQUIPMENT_RECOGNITION' THEN jsonb_array_length(NEW.payload->'equipment')
            ELSE jsonb_array_length(NEW.payload->'attributes')
                + jsonb_array_length(NEW.payload->'raw_unmapped') END;
        IF expected IS DISTINCT FROM (
            SELECT count(*) FROM extraction_candidates WHERE work_unit_id=NEW.work_unit_id
        ) OR EXISTS (
            SELECT 1 FROM extraction_candidates c WHERE c.work_unit_id=NEW.work_unit_id
            AND greatest(
                CASE WHEN c.kind='EQUIPMENT' OR c.attribute_origin='INFERRED' THEN 0 ELSE 1 END,
                jsonb_array_length(extraction_candidate_assertion(NEW,c.ordinal)->'evidence'))
                <> (SELECT count(*) FROM extraction_evidence e WHERE e.candidate_id=c.id)
        ) THEN
            RAISE EXCEPTION 'Stage result requires atomic candidate and evidence publication';
        END IF;
        RETURN NEW;
    END $$;

    """)


def downgrade() -> None:
    raise RuntimeError("Phase 6R uses backup-based recovery")
