"""Add revision-scoped classification decisions while preserving legacy predictions."""

from alembic import op

revision = "65_0015_classification"
down_revision = "6r_0014t_parent_evidence"
branch_labels = None
depends_on = None

NEW_TYPES = (
    "SHOP_DRAWING",
    "TECHNICAL_DATASHEET",
    "PRODUCT_CATALOGUE",
    "NAMEPLATE",
    "EQUIPMENT_PHOTOGRAPH",
    "TEST_REPORT",
    "PROTECTION_SETTINGS",
    "LOAD_SCHEDULE",
    "BILL_OF_MATERIALS",
    "ELECTRICAL_LAYOUT",
    "UTILITY_FAULT_DATA",
    "STUDY_REPORT",
)
REGISTRY_TYPES = (
    "UTILITY_SOURCE",
    "SYNCHRONOUS_GENERATOR",
    "TWO_WINDING_TRANSFORMER",
    "BUS",
    "LV_BREAKER",
    "HV_BREAKER",
    "RECLOSER",
    "OVERCURRENT_RELAY",
    "FUSE",
    "SINGLE_THROW_SWITCH",
    "DOUBLE_THROW_SWITCH",
    "CABLE",
    "CT",
    "INDUCTION_MOTOR",
    "STATIC_LOAD",
    "LUMPED_LOAD",
    "CAPACITOR",
    "REACTOR",
    "VFD",
    "UPS",
)


def add_equipment_fields(table):
    op.execute(f"""
        ALTER TABLE {table}
        ADD COLUMN equipment_type text CHECK (equipment_type IN {REGISTRY_TYPES}),
        ADD COLUMN equipment_choice text CHECK (
            equipment_choice IN ('MIXED_EQUIPMENT','OTHER_EQUIPMENT','UNKNOWN','NOT_APPLICABLE')),
        ADD COLUMN equipment_subtype text CHECK (
            equipment_subtype IN ('SWITCHGEAR','SWITCHBOARD','PANELBOARD','MCC','JUNCTION_BOX')),
        ADD COLUMN equipment_scope text CHECK (
            equipment_scope IN ('SINGLE','MULTIPLE','UNKNOWN','NOT_APPLICABLE')),
        ADD COLUMN equipment_tag text CHECK (
            length(equipment_tag) BETWEEN 1 AND 200 AND equipment_tag ~ '[^[:space:]]'),
        ADD CONSTRAINT ck_{table}_equipment_decision CHECK (
            (equipment_scope IS NULL AND
                num_nonnulls(equipment_type,equipment_choice,equipment_subtype,equipment_tag)=0)
            OR (equipment_scope IS NOT NULL AND
                num_nonnulls(equipment_type,equipment_choice)=1
                AND (equipment_subtype IS NULL OR equipment_type IS NOT DISTINCT FROM 'BUS')
                AND (equipment_tag IS NULL OR equipment_scope='SINGLE')
                AND ((equipment_scope='NOT_APPLICABLE') =
                     (equipment_choice IS NOT DISTINCT FROM 'NOT_APPLICABLE'))
                AND (equipment_choice IS DISTINCT FROM 'MIXED_EQUIPMENT'
                     OR equipment_scope IN ('MULTIPLE','UNKNOWN'))
            )
        )
    """)


def upgrade():
    # New labels are not used until the migration transaction commits.
    for label in NEW_TYPES:
        op.execute(f"ALTER TYPE document_classification ADD VALUE '{label}'")
    add_equipment_fields("revision_documents")
    add_equipment_fields("classification_predictions")
    op.execute("""
        ALTER TABLE document_classification_runs ADD COLUMN inspection_manifest jsonb
            CHECK (jsonb_typeof(inspection_manifest)='object'
                   AND octet_length(inspection_manifest::text)<=32768);
        ALTER TABLE classification_predictions ADD CHECK (
            equipment_scope IS NULL OR scope='DOCUMENT');
        ALTER TABLE revision_documents
            ADD COLUMN decision_revision integer NOT NULL DEFAULT 0 CHECK (decision_revision>=0),
            ADD COLUMN classification_edited_fields jsonb CHECK (
                classification_edited_fields IS NULL OR (
                jsonb_typeof(classification_edited_fields)='array'
                AND jsonb_array_length(classification_edited_fields) BETWEEN 1 AND 4
                AND classification_edited_fields <@
                    '["document_type","equipment","equipment_scope","equipment_tag"]'::jsonb
                AND equipment_scope IS NOT NULL
                AND accepted_classification_prediction_id IS NOT NULL));
        ALTER TABLE revision_documents ADD CHECK (
            equipment_scope IS NULL OR document_type::text <> 'SINGLE_LINE_DIAGRAM'
            OR equipment_scope='NOT_APPLICABLE');
        ALTER TABLE classification_predictions ADD CHECK (
            equipment_scope IS NULL OR predicted_type::text <> 'SINGLE_LINE_DIAGRAM'
            OR equipment_scope='NOT_APPLICABLE');
        CREATE FUNCTION classification_document_provenance_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.accepted_classification_prediction_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM classification_predictions p
                JOIN document_classification_runs r ON r.id=p.classification_run_id
                WHERE p.id=NEW.accepted_classification_prediction_id
                  AND p.document_id=NEW.document_id AND p.scope='DOCUMENT' AND r.status='COMPLETED'
            ) THEN
                RAISE EXCEPTION 'Classification requires a completed document prediction';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER classification_document_provenance_guard
            BEFORE INSERT OR UPDATE OF accepted_classification_prediction_id,document_id
            ON revision_documents FOR EACH ROW
            EXECUTE FUNCTION classification_document_provenance_guard();
    """)


def downgrade():
    raise RuntimeError("Restore a compatible snapshot to roll back Phase 6.5 classification")
