"""Fence superseded Stage 2 admission and publication policies."""

from alembic import op

revision = "6r_0014q_numeric_policy"
down_revision = "6r_0014p_attribute_quality"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    DO $$
    DECLARE guard text := pg_get_functiondef('extraction_attribute_result_guard()'::regprocedure);
    DECLARE prior text :=
        '"publication_policy":"attribute-publication-v3","admission_policy":"attribute-admission-v2"';
    BEGIN
        IF strpos(guard, prior) = 0
        THEN RAISE EXCEPTION 'Unexpected Stage 2 publication guard'; END IF;
        EXECUTE replace(guard, prior,
            '"publication_policy":"attribute-publication-v4","admission_policy":"attribute-admission-v3"');
    END $$;
    """)


def downgrade() -> None:
    raise RuntimeError("Phase 6R uses backup-based recovery")
