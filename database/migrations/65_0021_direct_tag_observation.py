"""Allow evidence-bound equipment tags in immutable Direct Stage 2 results."""

from alembic import op

revision = "65_0021_direct_tag_observation"
down_revision = "65_0020_principal_equipment_tag"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(r"""
    DO $migration$
    DECLARE
        ddl text := pg_get_functiondef('extraction_attribute_result_guard()'::regprocedure);
        field_gate text := $gate$ELSE ARRAY['discrepancies'] END)='{}'::jsonb) IS NOT TRUE$gate$;
        locator_loop text := 'FOR discrepancy IN SELECT value ' ||
            $loop$FROM jsonb_array_elements(NEW.payload->'discrepancies')$loop$;
    BEGIN
        IF strpos(ddl, field_gate)=0 OR strpos(ddl, locator_loop)=0 THEN
            RAISE EXCEPTION 'Unexpected extraction_attribute_result_guard definition';
        END IF;
        ddl := replace(ddl, field_gate, $gate$
            WHEN EXISTS (SELECT 1 FROM extraction_work_units pinned
                WHERE pinned.id=NEW.work_unit_id AND pinned.run_id=NEW.run_id
                  AND pinned.execution_metadata->'stage_identity'->>'prompt_version' =
                      'direct-attribute-engineering-v2')
                THEN ARRAY['discrepancies','equipment_tag','equipment_tag_issue']
            ELSE ARRAY['discrepancies'] END)='{}'::jsonb) IS NOT TRUE$gate$);
        ddl := replace(ddl, locator_loop, $loop$
            IF NEW.payload ? 'equipment_tag' AND (
                ((NEW.payload->'equipment_tag') - ARRAY['tag','evidence']='{}'::jsonb
                 AND jsonb_typeof(NEW.payload->'equipment_tag'->'tag')='string'
                 AND char_length(NEW.payload->'equipment_tag'->>'tag') BETWEEN 1 AND 200
                 AND extraction_recognition_trim(NEW.payload->'equipment_tag'->>'tag') <> ''
                 AND jsonb_typeof(NEW.payload->'equipment_tag'->'evidence')='array'
                 AND jsonb_array_length(NEW.payload->'equipment_tag'->'evidence') BETWEEN 1 AND 4
                 AND NOT (NEW.payload ? 'equipment_tag_issue')) IS NOT TRUE
            ) THEN RAISE EXCEPTION 'Invalid Direct equipment tag observation'; END IF;
            IF NEW.payload ? 'equipment_tag_issue' AND
                NEW.payload->'equipment_tag_issue' IS DISTINCT FROM
                    '{"category":"SCHEMA","error_type":"invalid_equipment_tag",
                      "path":["equipment_tag"]}'::jsonb
            THEN RAISE EXCEPTION 'Invalid Direct equipment tag diagnostic'; END IF;
            FOR discrepancy IN SELECT value FROM jsonb_array_elements(
                NEW.payload->'discrepancies' || CASE WHEN NEW.payload ? 'equipment_tag'
                    THEN jsonb_build_array(jsonb_build_object(
                         'kind','AMBIGUOUS_OWNERSHIP','detail','Equipment tag locator validation',
                         'evidence',NEW.payload->'equipment_tag'->'evidence'))
                    ELSE '[]'::jsonb END)
        $loop$);
        EXECUTE ddl;
    END $migration$;
    """)


def downgrade() -> None:
    raise RuntimeError(
        "Restore a compatible snapshot to roll back Direct equipment tag publication"
    )
