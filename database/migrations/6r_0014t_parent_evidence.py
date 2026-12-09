"""Allow canonical recognition parents without association locators."""

from alembic import op

revision = "6r_0014t_parent_evidence"
down_revision = "6r_0014s_assembly"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    DO $$
    DECLARE
        guard text := pg_get_functiondef('extraction_recognition_result_guard()'::regprocedure);
        old_evidence_rule text :=
            'OR (num_nonnulls(parent_ref,parent_tag)=1 AND usable_parent_count=0)';
    BEGIN
        IF strpos(guard, old_evidence_rule)=0
            OR strpos(guard, '"admission_policy":"recognition-admission-v2"')=0
            OR strpos(guard, '"publication_policy":"recognition-publication-v2"')=0
        THEN RAISE EXCEPTION 'Unexpected recognition assembly guard'; END IF;

        guard := replace(guard, old_evidence_rule,
            'OR (parent_count>0 AND usable_parent_count=0)');
        guard := replace(guard, '"admission_policy":"recognition-admission-v2"',
            '"admission_policy":"recognition-admission-v3"');
        guard := replace(guard, '"publication_policy":"recognition-publication-v2"',
            '"publication_policy":"recognition-publication-v3"');
        EXECUTE guard;
    END $$;
    """)


def downgrade() -> None:
    raise RuntimeError("Phase 6R uses backup-based recovery")
