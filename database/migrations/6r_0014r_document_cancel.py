"""Persist document-scoped cancellation within an extraction operation."""

import sqlalchemy as sa
from alembic import op

revision = "6r_0014r_document_cancel"
down_revision = "6r_0014q_numeric_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "extraction_operation_items",
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("extraction_operation_items", "cancel_requested_at")
