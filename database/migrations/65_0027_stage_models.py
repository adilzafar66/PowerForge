"""Bind model provenance to individual stages without rewriting existing Unified results."""

from alembic import op

revision = "65_0027_stage_models"
down_revision = "65_0026_document_only"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
      ALTER TABLE extraction_runs DROP CONSTRAINT ck_extraction_purpose_metadata;
      ALTER TABLE extraction_runs ADD CONSTRAINT ck_extraction_purpose_metadata CHECK ((
        (execution_purpose='EXTRACTION' AND profile_version='unified-terra-low-v1'
          AND registry_version IS NOT NULL AND length(btrim(model))>0
          AND prompt_version IS NOT NULL AND prompt_hash IS NOT NULL
          AND context_revision_id IS NOT NULL AND initiated_from_revision_document_id IS NOT NULL
          AND stages='["EQUIPMENT_RECOGNITION","ATTRIBUTE_EXTRACTION"]'::jsonb)
        OR (execution_purpose='SOURCE_ENRICHMENT' AND registry_version IS NULL AND model IS NULL
          AND prompt_version IS NULL AND prompt_hash IS NULL AND provider='local'
          AND context_revision_id IS NULL
          AND ((stages='["SOURCE_PREPARE"]'::jsonb AND profile_version<>'source-layout-profile-v1')
            OR (profile_version='source-layout-profile-v1'
              AND stages='["SOURCE_PREPARE","SPATIAL_LAYOUT"]'::jsonb)))
      ) IS TRUE);

      ALTER TABLE extraction_response_audits ADD COLUMN execution_profile jsonb;

      CREATE VIEW extraction_attempt_profiles WITH (security_barrier=true) AS
        SELECT u.id AS work_unit_id, jsonb_build_object(
          'provider', CASE WHEN o.policy->>'provider'='fake' THEN 'fake'
                           ELSE s.stage_config->'configuration'->>'provider' END,
          'model', s.stage_config->'configuration'->>'model',
          'reasoning_effort', s.stage_config->'configuration'->>'reasoning_effort',
          'fingerprint', s.stage_config->>'fingerprint'
        ) AS profile
        FROM extraction_work_units u
        JOIN extraction_operation_items i ON i.extraction_run_id=u.run_id AND i.owns_extraction
        JOIN extraction_operations o ON o.id=i.operation_id
        CROSS JOIN LATERAL (SELECT o.policy->'stages'->u.stage AS stage_config) s
        WHERE s.stage_config IS NOT NULL;

      CREATE FUNCTION extraction_audit_stage_model_guard() RETURNS trigger LANGUAGE plpgsql AS $$
      DECLARE expected jsonb;
      BEGIN
        SELECT profile INTO expected FROM extraction_attempt_profiles
          WHERE work_unit_id=NEW.work_unit_id;
        IF expected IS NOT NULL AND NEW.execution_profile IS DISTINCT FROM expected THEN
          RAISE EXCEPTION 'Audit model differs from authorized extraction stage';
        END IF;
        RETURN NEW;
      END $$;
      CREATE TRIGGER extraction_audit_stage_model_guard BEFORE INSERT ON extraction_response_audits
        FOR EACH ROW EXECUTE FUNCTION extraction_audit_stage_model_guard();
    """)


def downgrade():
    raise RuntimeError("Restore a database snapshot with its matching application")
