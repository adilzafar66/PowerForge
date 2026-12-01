"""Require F1-C6 policy pins on new Stage 2 publications."""

from alembic import op

revision = "6r_0014p_attribute_quality"
down_revision = "6r_0014o_attribute_publication"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Update the policy identity gate without replacing the underlying table,
    # rewriting existing publications or loosening source/witness checks.
    op.execute("""
    DO $$
    DECLARE guard text := pg_get_functiondef('extraction_attribute_result_guard()'::regprocedure);
    BEGIN
        IF strpos(guard, '"publication_policy":"attribute-publication-v2"') = 0
            OR strpos(guard, '"source_support_policy":"attribute-source-support-v2"') = 0
        THEN RAISE EXCEPTION 'Unexpected Stage 2 publication guard'; END IF;
        EXECUTE replace(replace(guard,
            '"publication_policy":"attribute-publication-v2"',
            '"publication_policy":"attribute-publication-v3","admission_policy":"attribute-admission-v2"'),
            '"source_support_policy":"attribute-source-support-v2"',
            '"source_support_policy":"attribute-source-support-v3","unit_interpretation_version":"source-unit-interpretation-v4"');
    END $$;
    """)


def downgrade() -> None:
    raise RuntimeError("Phase 6R uses backup-based recovery")
