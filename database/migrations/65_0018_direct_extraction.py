"""Add immutable Direct extraction ownership and fenced page publication."""

from alembic import op

revision = "65_0018_direct_extraction"
down_revision = "65_0017_classification_review"
branch_labels = None
depends_on = None


def patch_guard(function, *changes):
    # The installed functions also contain the qualified Standard publication checks.
    replacements = "\n".join(
        f"""
        IF strpos(ddl, $before${before}$before$) = 0 THEN
            RAISE EXCEPTION 'Unexpected {function} definition';
        END IF;
        ddl := replace(ddl, $before${before}$before$, $after${after}$after$);
        """
        for before, after in changes
    )
    op.execute(f"""
    DO $migration$
    DECLARE ddl text := pg_get_functiondef('{function}()'::regprocedure);
    BEGIN
        {replacements}
        EXECUTE ddl;
    END $migration$;
    """)


def upgrade() -> None:
    op.execute(r"""
    ALTER TABLE extraction_runs DROP CONSTRAINT ck_extraction_purpose_metadata;
    ALTER TABLE extraction_runs ADD CONSTRAINT ck_extraction_purpose_metadata CHECK (
      (execution_purpose='EXTRACTION' AND registry_version IS NOT NULL AND model IS NOT NULL
       AND prompt_version IS NOT NULL AND prompt_hash IS NOT NULL AND
       ((profile_version='phase-6r-profile-v1'
         AND stages='["EQUIPMENT_RECOGNITION","ATTRIBUTE_EXTRACTION"]'::jsonb)
        OR (profile_version='phase-65-direct-v1' AND stages='["ATTRIBUTE_EXTRACTION"]'::jsonb
         AND schema_version='phase-65-direct-v1' AND context_revision_id IS NOT NULL
         AND initiated_from_revision_document_id IS NOT NULL))) OR
      (execution_purpose='SOURCE_ENRICHMENT' AND registry_version IS NULL AND model IS NULL
       AND prompt_version IS NULL AND prompt_hash IS NULL AND provider='local'
       AND context_revision_id IS NULL AND
         ((stages='["SOURCE_PREPARE"]'::jsonb AND profile_version<>'source-layout-profile-v1') OR
           (profile_version='source-layout-profile-v1'
             AND stages='["SOURCE_PREPARE","SPATIAL_LAYOUT"]'::jsonb))));
    CREATE TABLE extraction_direct_run_owners (
        run_id uuid PRIMARY KEY REFERENCES extraction_runs(id),
        id uuid NOT NULL UNIQUE,
        snapshot jsonb NOT NULL,
        snapshot_hash text NOT NULL,
        UNIQUE (id,run_id),
        UNIQUE (id,run_id,snapshot_hash)
    );
    CREATE FUNCTION extraction_direct_owner_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE r extraction_runs; a revision_documents; decision jsonb;
    BEGIN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Confirmed equipment is immutable'; END IF;
        SELECT * INTO r FROM extraction_runs WHERE id=NEW.run_id FOR UPDATE;
        SELECT * INTO a FROM revision_documents WHERE id=r.initiated_from_revision_document_id
            FOR SHARE;
        decision := jsonb_build_object(
            'revision_document_id',a.id,'revision_id',a.revision_id,'document_id',a.document_id,
            'document_type',a.document_type,'registry_type',a.equipment_type,
            'subtype',a.equipment_subtype,'scope',a.equipment_scope,'tag',a.equipment_tag,
            'decision_revision',a.decision_revision,
            'source_prediction_id',a.accepted_classification_prediction_id
        );
        IF (r.execution_purpose='EXTRACTION' AND r.profile_version='phase-65-direct-v1'
            AND r.status='PENDING' AND a.status='INCLUDED' AND a.equipment_scope='SINGLE'
            AND a.equipment_type IS NOT NULL AND a.decision_revision>0
            AND r.document_id=a.document_id AND r.context_revision_id=a.revision_id
            AND NEW.snapshot=jsonb_build_object('id',NEW.id,'decision',decision)
            AND NEW.snapshot_hash=encode(digest(convert_to(source_json_canonical(NEW.snapshot),
                'UTF8'),'sha256'),'hex')
            AND r.context_fingerprint=encode(digest(convert_to(source_json_canonical(decision),
                'UTF8'),'sha256'),'hex')
        ) IS NOT TRUE THEN RAISE EXCEPTION 'Direct owner requires the exact confirmed decision';
        END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER extraction_direct_owner_guard BEFORE INSERT OR UPDATE OR DELETE
        ON extraction_direct_run_owners FOR EACH ROW
        EXECUTE FUNCTION extraction_direct_owner_guard();
    CREATE FUNCTION extraction_direct_owner_required() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM extraction_direct_run_owners WHERE run_id=NEW.id)
        THEN RAISE EXCEPTION 'Direct run requires one committed owner'; END IF;
        RETURN NEW;
    END $$;
    CREATE CONSTRAINT TRIGGER extraction_direct_owner_required AFTER INSERT ON extraction_runs
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.profile_version='phase-65-direct-v1')
        EXECUTE FUNCTION extraction_direct_owner_required();

    ALTER TABLE extraction_stage_results ADD COLUMN direct_owner_id uuid;
    ALTER TABLE extraction_stage_results ADD FOREIGN KEY(direct_owner_id,run_id,upstream_hash)
        REFERENCES extraction_direct_run_owners(id,run_id,snapshot_hash);
    ALTER TABLE extraction_stage_results DROP CONSTRAINT extraction_stage_results_check;
    ALTER TABLE extraction_stage_results ADD CONSTRAINT ck_extraction_stage_prerequisite CHECK (
        (stage='EQUIPMENT_RECOGNITION' AND outcome='RESULT'
         AND upstream_work_unit_id IS NULL AND direct_owner_id IS NULL AND upstream_hash IS NULL)
        OR (stage='ATTRIBUTE_EXTRACTION' AND upstream_hash IS NOT NULL AND
         ((upstream_work_unit_id IS NOT NULL AND direct_owner_id IS NULL)
          OR (upstream_work_unit_id IS NULL AND direct_owner_id IS NOT NULL AND outcome='RESULT')))
    );

    CREATE TABLE extraction_direct_attribute_owners (
        candidate_id uuid PRIMARY KEY,
        equipment_id uuid NOT NULL,
        run_id uuid NOT NULL,
        document_page_id uuid NOT NULL,
        work_unit_id uuid NOT NULL,
        attribute_kind text GENERATED ALWAYS AS ('ATTRIBUTE') STORED,
        FOREIGN KEY (candidate_id,run_id,document_page_id,work_unit_id,attribute_kind)
            REFERENCES extraction_candidates(id,run_id,document_page_id,work_unit_id,kind),
        FOREIGN KEY (equipment_id,run_id) REFERENCES extraction_direct_run_owners(id,run_id)
    );
    CREATE INDEX ix_extraction_direct_attribute_owners_equipment
        ON extraction_direct_attribute_owners(equipment_id,candidate_id);
    CREATE FUNCTION extraction_direct_attribute_owner_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE s extraction_stage_results; c extraction_candidates;
    BEGIN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Published Direct ownership is immutable'; END IF;
        SELECT * INTO s FROM extraction_stage_results WHERE work_unit_id=NEW.work_unit_id;
        SELECT * INTO c FROM extraction_candidates WHERE id=NEW.candidate_id;
        IF s.direct_owner_id IS DISTINCT FROM NEW.equipment_id OR
            extraction_candidate_assertion(s,c.ordinal)->'owner_refs' IS DISTINCT FROM
                jsonb_build_array(NEW.equipment_id::text)
        THEN RAISE EXCEPTION 'Owner differs from the exact confirmed prerequisite'; END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER extraction_direct_attribute_owner_guard BEFORE INSERT OR UPDATE OR DELETE
        ON extraction_direct_attribute_owners FOR EACH ROW
        EXECUTE FUNCTION extraction_direct_attribute_owner_guard();
    CREATE TRIGGER extraction_fence_guard BEFORE INSERT ON extraction_direct_attribute_owners
        FOR EACH ROW EXECUTE FUNCTION extraction_fence_guard();
    """)
    patch_guard(
        "extraction_binding_guard",
        (
            "r.profile_version IS DISTINCT FROM 'phase-6r-profile-v1'",
            "r.profile_version NOT IN ('phase-6r-profile-v1','phase-65-direct-v1')",
        ),
    )
    patch_guard(
        "extraction_stage_guard",
        (
            "p extraction_stage_results; page integer;",
            """p extraction_stage_results; d extraction_direct_run_owners; is_direct boolean;
            page integer;""",
        ),
        (
            "    IF TG_TABLE_NAME='extraction_work_units' THEN",
            """
        SELECT profile_version='phase-65-direct-v1' INTO is_direct
            FROM extraction_runs WHERE id=NEW.run_id;
        IF is_direct THEN
            SELECT * INTO d FROM extraction_direct_run_owners WHERE run_id=NEW.run_id;
            IF d.id IS NULL OR NEW.stage <> 'ATTRIBUTE_EXTRACTION' THEN
                RAISE EXCEPTION 'Direct permits only Stage 2 with a committed owner';
            END IF;
        END IF;
        IF TG_TABLE_NAME='extraction_work_units' THEN""",
        ),
        (
            "OR NEW.execution_metadata->>'prerequisite_key' IS DISTINCT FROM",
            """OR NEW.execution_metadata->>'direct_owner_hash' IS DISTINCT FROM d.snapshot_hash
                    OR NEW.execution_metadata->>'prerequisite_key' IS DISTINCT FROM""",
        ),
        (
            "CASE WHEN NEW.stage='ATTRIBUTE_EXTRACTION'",
            "CASE WHEN NEW.stage='ATTRIBUTE_EXTRACTION' AND NOT is_direct",
        ),
        (
            "IF NEW.stage='ATTRIBUTE_EXTRACTION' THEN\n            SELECT * INTO p",
            """IF is_direct THEN
            IF NEW.direct_owner_id IS DISTINCT FROM d.id
                OR NEW.upstream_hash IS DISTINCT FROM d.snapshot_hash
                OR NEW.payload->>'upstream_hash' IS DISTINCT FROM NEW.upstream_hash
                OR u.execution_metadata->>'direct_owner_hash' IS DISTINCT FROM d.snapshot_hash
            THEN RAISE EXCEPTION 'Direct attribute result requires its confirmed owner'; END IF;
        ELSIF NEW.direct_owner_id IS NOT NULL THEN
            RAISE EXCEPTION 'Standard cannot publish a Direct result';
        ELSIF NEW.stage='ATTRIBUTE_EXTRACTION' THEN
            SELECT * INTO p""",
        ),
    )
    patch_guard(
        "extraction_attribute_result_guard",
        (
            "readings jsonb; cited_box jsonb; parent jsonb;",
            "readings jsonb; cited_box jsonb; parent jsonb; discrepancy jsonb;",
        ),
        (
            "=r.configuration->'manifest'->'stages'->1",
            """=r.configuration->'manifest'->'stages'->
                        (CASE WHEN NEW.direct_owner_id IS NULL THEN 1 ELSE 0 END)""",
        ),
        (
            """"version":"attribute-assertions-v1","input_version":"attribute-page-image-v2",""",
            """"version":"attribute-assertions-v1",""",
        ),
        (
            """                  AND u.execution_metadata->'stage_identity' @>""",
            """                  AND u.execution_metadata->'stage_identity'->>'input_version' =
                    CASE WHEN NEW.direct_owner_id IS NULL THEN 'attribute-page-image-v2'
                         ELSE 'direct-attribute-page-image-v1' END
                  AND u.execution_metadata->'stage_identity' @>""",
        ),
        (
            "SELECT p.payload INTO parent FROM extraction_stage_results p",
            r"""IF NEW.direct_owner_id IS NOT NULL THEN
            SELECT jsonb_build_object('equipment',jsonb_build_array(jsonb_build_object(
                'local_ref',owner.id::text,
                'registry_type',owner.snapshot->'decision'->>'registry_type'
            ))) INTO parent FROM extraction_direct_run_owners owner
            WHERE owner.id=NEW.direct_owner_id AND owner.run_id=NEW.run_id
              AND owner.snapshot_hash=NEW.upstream_hash;
            IF (jsonb_typeof(NEW.payload->'discrepancies')='array'
                AND jsonb_array_length(NEW.payload->'discrepancies')<=16) IS NOT TRUE
            THEN RAISE EXCEPTION 'Invalid Direct discrepancy envelope'; END IF;
            FOR discrepancy IN SELECT value FROM jsonb_array_elements(NEW.payload->'discrepancies')
            LOOP
                IF (discrepancy - ARRAY['kind','detail','evidence']='{}'::jsonb
                    AND discrepancy->>'kind' IN (
                        'SECONDARY_EQUIPMENT','INCOMPATIBLE_EQUIPMENT_TYPE','AMBIGUOUS_OWNERSHIP')
                    AND jsonb_typeof(discrepancy->'detail')='string'
                    AND char_length(discrepancy->>'detail') BETWEEN 1 AND 512
                    AND extraction_recognition_trim(discrepancy->>'detail')<>''
                    AND jsonb_typeof(discrepancy->'evidence')='array'
                    AND jsonb_array_length(discrepancy->'evidence')<=4
                ) IS NOT TRUE THEN RAISE EXCEPTION 'Invalid Direct discrepancy'; END IF;
                FOR loc IN SELECT value AS decision, ordinality AS locator_position
                    FROM jsonb_array_elements(discrepancy->'evidence') WITH ORDINALITY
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
                    THEN RAISE EXCEPTION 'Invalid Direct discrepancy locator'; END IF;
                END LOOP;
            END LOOP;
        ELSE
            SELECT p.payload INTO parent FROM extraction_stage_results p""",
        ),
        (
            "AND p.page_context_hash=NEW.page_context_hash AND p.stage='EQUIPMENT_RECOGNITION';",
            """AND p.page_context_hash=NEW.page_context_hash AND p.stage='EQUIPMENT_RECOGNITION';
        END IF;""",
        ),
        (
            """'assertions']='{}'::jsonb) IS NOT TRUE""",
            """'assertions'] -
                  (CASE WHEN NEW.direct_owner_id IS NULL THEN ARRAY[]::text[]
                   ELSE ARRAY['discrepancies'] END)='{}'::jsonb) IS NOT TRUE""",
        ),
    )
    patch_guard(
        "extraction_publication_complete",
        (
            """<> (SELECT count(*) FROM extraction_attribute_owners o
                        WHERE o.candidate_id=c.id)""",
            """<> ((SELECT count(*) FROM extraction_attribute_owners o
                        WHERE o.candidate_id=c.id) +
                        (SELECT count(*) FROM extraction_direct_attribute_owners o
                        WHERE o.candidate_id=c.id))""",
        ),
    )


def downgrade() -> None:
    raise RuntimeError("Direct extraction history requires forward migrations")
