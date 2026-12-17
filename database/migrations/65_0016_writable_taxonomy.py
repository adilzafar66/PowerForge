"""Restrict complete classification decisions to the approved writable taxonomy."""

from alembic import op

revision = "65_0016_writable_taxonomy"
down_revision = "65_0015_classification"
branch_labels = None
depends_on = None

# Snapshot the approved taxonomy in the migration so future changes cannot alter this revision.
WRITABLE_TYPES = (
    "SHOP_DRAWING",
    "TECHNICAL_DATASHEET",
    "PRODUCT_CATALOGUE",
    "NAMEPLATE",
    "EQUIPMENT_PHOTOGRAPH",
    "TEST_REPORT",
    "PROTECTION_SETTINGS",
    "EQUIPMENT_SCHEDULE",
    "PANEL_SCHEDULE",
    "CABLE_SCHEDULE",
    "LOAD_SCHEDULE",
    "BILL_OF_MATERIALS",
    "SINGLE_LINE_DIAGRAM",
    "ELECTRICAL_LAYOUT",
    "UTILITY_FAULT_DATA",
    "STUDY_REPORT",
    "MIXED_DOCUMENT",
    "OTHER",
    "UNKNOWN",
)


def upgrade() -> None:
    op.create_check_constraint(
        "ck_revision_documents_writable_taxonomy",
        "revision_documents",
        f"equipment_scope IS NULL OR document_type::text IN {WRITABLE_TYPES}",
    )
    op.create_check_constraint(
        "ck_classification_predictions_writable_taxonomy",
        "classification_predictions",
        f"equipment_scope IS NULL OR predicted_type::text IN {WRITABLE_TYPES}",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_classification_predictions_writable_taxonomy",
        "classification_predictions",
        type_="check",
    )
    op.drop_constraint(
        "ck_revision_documents_writable_taxonomy",
        "revision_documents",
        type_="check",
    )
