"""Track which AI suggestions predate a revision's manual decision."""

from alembic import op

revision = "65_0017_classification_review"
down_revision = "65_0016_writable_taxonomy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE revision_documents ADD COLUMN classification_review_cutoff timestamptz;
        UPDATE revision_documents
        SET classification_review_cutoff = statement_timestamp()
        WHERE accepted_classification_prediction_id IS NULL
          AND (equipment_scope IS NOT NULL OR document_type::text <> 'UNKNOWN')
    """)


def downgrade() -> None:
    raise RuntimeError("Restore a compatible snapshot to preserve classification review cutoffs")
