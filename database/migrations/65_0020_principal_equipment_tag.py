"""Allow a principal equipment tag regardless of applicable extraction scope."""

from alembic import op

revision = "65_0020_principal_equipment_tag"
down_revision = "65_0019_reviewed_extraction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("revision_documents", "classification_predictions"):
        constraint = f"ck_{table}_equipment_decision"
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(
            constraint,
            table,
            """
            (equipment_scope IS NULL AND
                num_nonnulls(equipment_type,equipment_choice,equipment_subtype,equipment_tag)=0)
            OR (equipment_scope IS NOT NULL AND
                num_nonnulls(equipment_type,equipment_choice)=1
                AND (equipment_subtype IS NULL OR equipment_type IS NOT DISTINCT FROM 'BUS')
                AND (equipment_tag IS NULL OR (
                    equipment_choice IS DISTINCT FROM 'MIXED_EQUIPMENT'
                    AND equipment_choice IS DISTINCT FROM 'NOT_APPLICABLE'))
                AND ((equipment_scope='NOT_APPLICABLE') =
                     (equipment_choice IS NOT DISTINCT FROM 'NOT_APPLICABLE'))
                AND (equipment_choice IS DISTINCT FROM 'MIXED_EQUIPMENT'
                     OR equipment_scope IN ('MULTIPLE','UNKNOWN')))
            """,
        )


def downgrade() -> None:
    raise RuntimeError(
        "Restore a compatible snapshot to roll back the principal equipment tag policy"
    )
