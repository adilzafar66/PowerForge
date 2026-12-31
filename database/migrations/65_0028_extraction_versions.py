"""Admit the v1 extraction names after draining the previous contract."""

from alembic import op
from sqlalchemy import text

revision = "65_0028_extraction_versions"
down_revision = "65_0027_stage_models"
branch_labels = None
depends_on = None

OLD_PROFILE, NEW_PROFILE = "unified-terra-low-v1", "extraction-v1"
OLD_WORKFLOW, NEW_WORKFLOW = "unified-document-v1", "document-extraction-v1"
OLD_BATCH, NEW_BATCH = "stage2-parent-overlap-v2", "batching-v1"


def _replace_definition(definition, old, new, name):
    if old not in definition:
        raise RuntimeError(f"Unexpected extraction definition for {name}")
    return definition.replace(old, new)


def upgrade():
    connection = op.get_bind()
    op.execute("""
        LOCK TABLE extraction_operations, extraction_runs, extraction_work_units,
                   extraction_document_dispatch IN SHARE ROW EXCLUSIVE MODE;

        DO $$
        BEGIN
          IF EXISTS (
              SELECT 1 FROM extraction_operations WHERE next_check_at IS NOT NULL
          ) OR EXISTS (
              SELECT 1 FROM extraction_runs
              WHERE execution_purpose='EXTRACTION' AND status IN ('PENDING','RUNNING')
          ) OR EXISTS (
              SELECT 1 FROM extraction_work_units w JOIN extraction_runs r ON r.id=w.run_id
              WHERE r.execution_purpose='EXTRACTION' AND w.status IN ('PENDING','RUNNING')
          ) OR EXISTS (
              SELECT 1 FROM extraction_document_dispatch
              WHERE reserved_usd IS NOT NULL AND settled_usd IS NULL
          ) THEN
            RAISE EXCEPTION 'Extraction must be drained and settled before version cutover';
          END IF;
        END $$;
    """)

    # Broaden the two historical run checks without changing their other conditions.
    old_profile = f"profile_version = '{OLD_PROFILE}'::text"
    new_profile = f"profile_version IN ('{OLD_PROFILE}', '{NEW_PROFILE}')"
    for name in ("ck_extraction_purpose_metadata", "ck_extraction_runs_inputs"):
        definition = connection.execute(
            text("""
                SELECT pg_get_constraintdef(oid) FROM pg_constraint
                WHERE conrelid='extraction_runs'::regclass AND conname=:name
            """),
            {"name": name},
        ).scalar_one()
        updated = _replace_definition(definition, old_profile, new_profile, name)
        connection.exec_driver_sql(f"ALTER TABLE extraction_runs DROP CONSTRAINT {name}")
        connection.exec_driver_sql(f"ALTER TABLE extraction_runs ADD CONSTRAINT {name} {updated}")

    op.execute(f"""
        ALTER TABLE extraction_operations DROP CONSTRAINT ck_document_extraction_strategy;
        ALTER TABLE extraction_operations ADD CONSTRAINT ck_document_extraction_strategy CHECK ((
             (policy->>'workflow'='{OLD_WORKFLOW}' AND policy->>'attribute_batching'='{OLD_BATCH}')
          OR (policy->>'workflow'='{NEW_WORKFLOW}' AND policy->>'attribute_batching'='{NEW_BATCH}')
        ) IS TRUE);

        CREATE FUNCTION extraction_version_insert_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_TABLE_NAME='extraction_operations' THEN
            IF NEW.policy->>'workflow' IS DISTINCT FROM '{NEW_WORKFLOW}' THEN
              RAISE EXCEPTION 'New extraction operations require the current workflow version';
            END IF;
          ELSIF NEW.execution_purpose='EXTRACTION'
            AND NEW.profile_version IS DISTINCT FROM '{NEW_PROFILE}' THEN
              RAISE EXCEPTION 'New extraction runs require the current profile version';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER extraction_version_insert_guard BEFORE INSERT ON extraction_operations
          FOR EACH ROW EXECUTE FUNCTION extraction_version_insert_guard();
        CREATE TRIGGER extraction_version_insert_guard BEFORE INSERT ON extraction_runs
          FOR EACH ROW EXECUTE FUNCTION extraction_version_insert_guard();
    """)

    profile_fragment = f"NEW.profile_version='{OLD_PROFILE}'"
    readable_profiles = f"NEW.profile_version IN ('{OLD_PROFILE}', '{NEW_PROFILE}')"
    replacements = (
        ("extraction_document_insert_guard", f"'{OLD_PROFILE}'", f"'{NEW_PROFILE}'"),
        ("extraction_document_workflow_required", profile_fragment, readable_profiles),
        ("extraction_document_run_completion_guard", profile_fragment, readable_profiles),
        ("extraction_run_guard", profile_fragment, readable_profiles),
        ("extraction_document_batch_guard", f"'{OLD_BATCH}'", f"'{NEW_BATCH}'"),
        ("extraction_document_dispatch_guard", f"'{OLD_WORKFLOW}'", f"'{NEW_WORKFLOW}'"),
        (
            "extraction_document_operation_guard",
            f"OLD.policy->>'workflow'='{OLD_WORKFLOW}'",
            f"OLD.policy->>'workflow' IN ('{OLD_WORKFLOW}', '{NEW_WORKFLOW}')",
        ),
    )
    for name, old, new in replacements:
        definition = connection.execute(
            text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": f"{name}()"}
        ).scalar_one()
        connection.exec_driver_sql(_replace_definition(definition, old, new, name))


def downgrade():
    raise RuntimeError("Restore a pre-version-cutover snapshot with its matching application")
