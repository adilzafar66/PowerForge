"""Publish canonical equipment assembly relationships without rewriting existing results."""

from alembic import op

revision = "6r_0014s_assembly"
down_revision = "6r_0014r_document_cancel"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(r"""
    ALTER TABLE extraction_evidence
        DROP CONSTRAINT extraction_evidence_role_check,
        ADD CONSTRAINT extraction_evidence_role_check
            CHECK (role IN ('EQUIPMENT','TAG','PARENT','ATTRIBUTE','CALCULATION_INPUT'));

    CREATE OR REPLACE FUNCTION extraction_recognition_result_guard()
    RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE item jsonb; e jsonb; coord jsonb; tag text; role_name text; locator_kind text;
        occurrence integer := 0; type_count integer; tag_count integer;
        missing_type integer; missing_tag integer; parent_count integer;
        usable_parent_count integer;
        parent_ref text; parent_tag text;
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
                    '{"stage":"EQUIPMENT_RECOGNITION","version":"equipment-recognition-v2",
                      "admission_policy":"recognition-admission-v2",
                      "publication_policy":"recognition-publication-v2",
                      "occurrence_identity_policy":"response-ordinal-v1",
                      "input_version":"recognition-image-v1","request_digest_version":"responses-body-v1"}'
        ) THEN RAISE EXCEPTION 'Recognition requires its canonical pinned dispatch'; END IF;

        IF (NEW.payload->'version'='"equipment-recognition-v2"'::jsonb
            AND NEW.payload->'stage'='"EQUIPMENT_RECOGNITION"'::jsonb
            AND NEW.payload->'page_context_hash'=to_jsonb(NEW.page_context_hash)
            AND jsonb_typeof(NEW.payload->'equipment')='array'
            AND NEW.payload - ARRAY['version','stage','page_context_hash','equipment']='{}'::jsonb
        ) IS NOT TRUE OR jsonb_array_length(NEW.payload->'equipment') > 128
        THEN RAISE EXCEPTION 'Invalid canonical recognition envelope'; END IF;

        FOR item IN SELECT value FROM jsonb_array_elements(NEW.payload->'equipment') LOOP
            occurrence := occurrence + 1;
            tag := item->>'tag';
            parent_ref := item->>'parent_ref';
            parent_tag := item->>'parent_tag';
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
                AND (item->'parent_ref'='null'::jsonb OR (
                    jsonb_typeof(item->'parent_ref')='string'
                    AND parent_ref ~ '^equipment-[1-9][0-9]{0,2}$'
                    AND EXISTS (SELECT 1 FROM jsonb_array_elements(NEW.payload->'equipment') target
                        WHERE target->>'local_ref'=parent_ref)))
                AND (item->'parent_tag'='null'::jsonb OR (
                    jsonb_typeof(item->'parent_tag')='string'
                    AND char_length(parent_tag) BETWEEN 1 AND 128
                    AND parent_tag=extraction_recognition_trim(parent_tag)
                    AND parent_tag !~ U&'[\0001-\001F\007F-\009F]'))
                AND num_nonnulls(parent_ref,parent_tag)<=1
                AND jsonb_typeof(item->'evidence')='array'
                AND item - ARRAY['local_ref','registry_type','tag','evidence',
                                 'parent_ref','parent_tag']='{}'::jsonb
            ) IS NOT TRUE OR jsonb_array_length(item->'evidence') > 13
            THEN RAISE EXCEPTION 'Invalid canonical recognition occurrence'; END IF;

            type_count := 0; tag_count := 0; missing_type := 0; missing_tag := 0;
            parent_count := 0; usable_parent_count := 0;
            FOR e IN SELECT value FROM jsonb_array_elements(item->'evidence') LOOP
                role_name := e->>'role';
                locator_kind := e->>'kind';
                IF (jsonb_typeof(e)='object' AND role_name IN ('EQUIPMENT','TAG','PARENT')
                    AND jsonb_typeof(e->'role')='string') IS NOT TRUE
                THEN RAISE EXCEPTION 'Invalid recognition evidence role'; END IF;
                IF role_name='EQUIPMENT' THEN
                    IF tag_count > 0 OR parent_count > 0 THEN
                        RAISE EXCEPTION 'Invalid recognition evidence order';
                    END IF;
                    type_count := type_count + 1;
                ELSIF role_name='TAG' THEN
                    IF parent_count > 0 THEN
                        RAISE EXCEPTION 'Invalid recognition evidence order';
                    END IF;
                    tag_count := tag_count + 1;
                ELSE
                    parent_count := parent_count + 1;
                    IF locator_kind IN ('REGION','PAGE') THEN
                        usable_parent_count := usable_parent_count + 1;
                    END IF;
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
                                    WHEN 'EQUIPMENT' THEN 'MISSING_TYPE_LOCATION'
                                    ELSE 'INVALID_RECOGNITION_LOCATOR' END)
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
                OR type_count+tag_count+parent_count-missing_type-missing_tag>12
                OR (num_nonnulls(parent_ref,parent_tag)=0 AND parent_count<>0)
                OR (num_nonnulls(parent_ref,parent_tag)=1 AND usable_parent_count=0)
            THEN RAISE EXCEPTION 'Invalid recognition evidence role counts'; END IF;
        END LOOP;
        IF EXISTS (
            WITH RECURSIVE edges(child,parent) AS (
                SELECT occurrence_row.item->>'local_ref',occurrence_row.item->>'parent_ref'
                FROM jsonb_array_elements(NEW.payload->'equipment') occurrence_row(item)
                WHERE occurrence_row.item->>'parent_ref' IS NOT NULL
            ), ancestors(child,parent) AS (
                SELECT child,parent FROM edges
                UNION
                SELECT a.child,e.parent FROM ancestors a JOIN edges e ON a.parent=e.child
            )
            SELECT 1 FROM ancestors WHERE child=parent
        ) THEN RAISE EXCEPTION 'Recognition assembly edges cannot form a cycle'; END IF;
        RETURN NEW;
    END $$;

    DO $$
    DECLARE guard text := pg_get_functiondef('extraction_attribute_result_guard()'::regprocedure);
    BEGIN
        IF strpos(guard, '"input_version":"attribute-page-image-v1"')=0
        THEN RAISE EXCEPTION 'Unexpected Stage 2 input projection guard'; END IF;
        EXECUTE replace(guard, '"input_version":"attribute-page-image-v1"',
            '"input_version":"attribute-page-image-v2"');
    END $$;
    """)


def downgrade() -> None:
    raise RuntimeError("Phase 6R uses backup-based recovery")
