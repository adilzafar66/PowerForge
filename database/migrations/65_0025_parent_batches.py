"""Authorize parent-aware batches while preserving sealed Strategy B requests."""

from alembic import op

revision = "65_0025_parent_batches"
down_revision = "65_0024_attribute_batches"
branch_labels = None
depends_on = None

OLD_VERSION = "stage2-page-overlap-v1"
NEW_VERSION = "stage2-parent-overlap-v2"
OLD_GATE = "AND pair.overlap*2 < pair.total"
NEW_GATE = "AND pair.overlap=0"


def _patch(*, reverse=False):
    old_version, new_version = (NEW_VERSION, OLD_VERSION) if reverse else (OLD_VERSION, NEW_VERSION)
    old_gate, new_gate = (NEW_GATE, OLD_GATE) if reverse else (OLD_GATE, NEW_GATE)
    op.execute(f"""
    DO $$
    DECLARE ddl text := pg_get_functiondef('extraction_document_batch_guard()'::regprocedure);
    BEGIN
      IF strpos(ddl,'{old_version}')=0 OR strpos(ddl,'{old_gate}')=0 THEN
        RAISE EXCEPTION 'Unexpected document batch guard definition';
      END IF;
      EXECUTE replace(replace(ddl,'{old_version}','{new_version}'),'{old_gate}','{new_gate}');
    END $$;
    """)


def upgrade():
    _patch()


def downgrade():
    op.execute("""
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM extraction_operations
          WHERE policy->>'attribute_batching'='stage2-parent-overlap-v2') THEN
        RAISE EXCEPTION 'Cannot downgrade while parent-aware operation history exists';
      END IF;
    END $$;
    """)
    _patch(reverse=True)
