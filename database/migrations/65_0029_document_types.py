"""Retire AI classification while retaining revision-scoped document metadata."""

from alembic import context, op

revision = "65_0029_document_types"
down_revision = "65_0028_extraction_versions"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    # Keep the check and removal in the same transaction.
    connection.exec_driver_sql("LOCK TABLE document_classification_runs IN ACCESS EXCLUSIVE MODE")
    unfinished, database = connection.exec_driver_sql("""
        SELECT EXISTS (
            SELECT 1 FROM document_classification_runs WHERE status IN ('PENDING', 'RUNNING')
        ), current_database()
    """).one()
    if (
        unfinished
        and context.get_x_argument(as_dictionary=True).get("document_type_retirement") != database
    ):
        raise RuntimeError(
            "Retired classification work has pending or running records. Stop the old workers, "
            "confirm provider calls have drained, and rerun with "
            "-x document_type_retirement=<database name>."
        )
    op.execute("""
        DROP TRIGGER classification_document_provenance_guard ON revision_documents;
        DROP FUNCTION classification_document_provenance_guard();
        ALTER TABLE revision_documents DROP CONSTRAINT fk_revision_documents_accepted_prediction;
        DROP INDEX ix_revision_documents_accepted_prediction;
        ALTER TABLE revision_documents
            DROP COLUMN accepted_classification_prediction_id,
            DROP COLUMN classification_edited_fields,
            DROP COLUMN classification_review_cutoff,
            DROP CONSTRAINT ck_revision_documents_writable_taxonomy;
        DO $$
        DECLARE type_scope_check name;
        BEGIN
            SELECT conname INTO STRICT type_scope_check FROM pg_constraint
            WHERE conrelid = 'revision_documents'::regclass AND contype = 'c'
                AND pg_get_constraintdef(oid) LIKE '%document_type%SINGLE_LINE_DIAGRAM%';
            EXECUTE format('ALTER TABLE revision_documents DROP CONSTRAINT %I', type_scope_check);
        END $$;
        ALTER TABLE revision_documents RENAME COLUMN decision_revision TO metadata_revision;
        ALTER TABLE revision_documents RENAME CONSTRAINT revision_documents_decision_revision_check
            TO revision_documents_metadata_revision_check;
        ALTER TABLE revision_documents RENAME CONSTRAINT ck_revision_documents_equipment_decision
            TO ck_revision_documents_equipment_metadata;

        DROP TABLE classification_ai_calls;
        DROP TABLE classification_predictions;
        DROP TABLE document_classification_runs;
        DROP TYPE classification_run_status, classification_stage, classification_scope,
            confidence_band, classification_call_kind;
        ALTER TYPE document_classification RENAME TO document_type;
    """)


def downgrade():
    raise RuntimeError("Restore a pre-retirement backup to recover AI classification history")
