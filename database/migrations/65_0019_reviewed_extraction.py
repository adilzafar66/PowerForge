"""Fence extraction plans at review and Direct owners at approved operation admission."""

from alembic import op

revision = "65_0019_reviewed_extraction"
down_revision = "65_0018_direct_extraction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE FUNCTION extraction_reviewed_item_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE a revision_documents; o extraction_operations; reviewed jsonb; decision jsonb;
    BEGIN
        IF TG_OP='DELETE' THEN
            IF OLD.owns_extraction AND EXISTS (
                SELECT 1 FROM extraction_direct_run_owners WHERE run_id=OLD.extraction_run_id
            ) THEN RAISE EXCEPTION 'Direct owner requires its approved operation item'; END IF;
            RETURN OLD;
        END IF;
        IF TG_OP='UPDATE' THEN
            IF (NEW.selection,NEW.operation_id,NEW.revision_document_id,NEW.document_id,
                NEW.processing_run_id) IS DISTINCT FROM
               (OLD.selection,OLD.operation_id,OLD.revision_document_id,OLD.document_id,
                OLD.processing_run_id)
               OR (OLD.extraction_run_id IS NOT NULL AND
                   (NEW.extraction_run_id,NEW.owns_extraction) IS DISTINCT FROM
                   (OLD.extraction_run_id,OLD.owns_extraction))
            THEN RAISE EXCEPTION 'Reviewed extraction scope is immutable'; END IF;
            RETURN NEW;
        END IF;

        SELECT * INTO o FROM extraction_operations WHERE id=NEW.operation_id;
        SELECT * INTO a FROM revision_documents WHERE id=NEW.revision_document_id FOR SHARE;
        reviewed := jsonb_build_object(
            'document_type',a.document_type,'registry_type',a.equipment_type,
            'equipment_choice',a.equipment_choice,'subtype',a.equipment_subtype,
            'scope',a.equipment_scope,'tag',a.equipment_tag,
            'decision_revision',a.decision_revision,
            'source_prediction_id',a.accepted_classification_prediction_id,
            'manually_confirmed',a.classification_review_cutoff IS NOT NULL,
            'edited_fields',a.classification_edited_fields,
            'inherited_from_revision_id',a.inherited_from_revision_id
        );
        IF (a.status='INCLUDED' AND a.project_id=o.project_id AND a.revision_id=o.revision_id
            AND a.document_id=NEW.document_id AND NEW.extraction_run_id IS NULL
            AND NEW.selection->>'document_id'=a.document_id::text
            AND NEW.selection->'selection'->>'revision_document_id'=a.id::text
            AND NEW.selection->'selection'->>'processing_run_id'=NEW.processing_run_id::text
            AND a.document_type<>'SINGLE_LINE_DIAGRAM'
            AND NEW.selection->'reviewed_classification'=reviewed
            AND NEW.selection->'decision_revision'=to_jsonb(a.decision_revision)
        ) IS NOT TRUE THEN
            RAISE EXCEPTION 'Operation requires the exact reviewed classification and source';
        END IF;
        IF a.equipment_scope='SINGLE' AND a.equipment_type IS NOT NULL THEN
            decision := (reviewed - ARRAY['equipment_choice','manually_confirmed','edited_fields',
                'inherited_from_revision_id']) || jsonb_build_object(
                    'revision_document_id',a.id,'revision_id',a.revision_id,
                    'document_id',a.document_id);
            IF (NEW.selection->>'route'='DIRECT'
                AND NEW.selection->'direct_equipment'=decision) IS NOT TRUE
            THEN RAISE EXCEPTION 'Direct route must use the exact confirmed equipment'; END IF;
        ELSIF NEW.selection->>'route' IS DISTINCT FROM 'STANDARD'
            OR NEW.selection ? 'direct_equipment'
        THEN RAISE EXCEPTION 'Unconfirmed or ineligible equipment requires Standard'; END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER extraction_reviewed_item_guard BEFORE INSERT OR UPDATE OR DELETE
        ON extraction_operation_items FOR EACH ROW
        EXECUTE FUNCTION extraction_reviewed_item_guard();

    CREATE OR REPLACE FUNCTION extraction_direct_owner_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
    DECLARE r extraction_runs; a revision_documents; decision jsonb;
    BEGIN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Confirmed equipment is immutable'; END IF;
        SELECT * INTO r FROM extraction_runs WHERE id=NEW.run_id FOR UPDATE;
        SELECT * INTO a FROM revision_documents WHERE id=r.initiated_from_revision_document_id
            FOR SHARE;
        decision := NEW.snapshot->'decision';
        IF (r.execution_purpose='EXTRACTION' AND r.profile_version='phase-65-direct-v1'
            AND r.status='PENDING' AND a.status='INCLUDED'
            AND r.document_id=a.document_id AND r.context_revision_id=a.revision_id
            AND decision->>'revision_document_id'=a.id::text
            AND decision->>'revision_id'=a.revision_id::text
            AND decision->>'document_id'=a.document_id::text
            AND decision->>'scope'='SINGLE' AND jsonb_typeof(decision->'registry_type')='string'
            AND jsonb_typeof(decision->'decision_revision')='number'
            AND (decision->>'decision_revision') ~ '^[0-9]+$'
            AND NEW.snapshot=jsonb_build_object('id',NEW.id,'decision',decision)
            AND NEW.snapshot_hash=encode(digest(convert_to(source_json_canonical(NEW.snapshot),
                'UTF8'),'sha256'),'hex')
            AND r.context_fingerprint=encode(digest(convert_to(source_json_canonical(decision),
                'UTF8'),'sha256'),'hex')
        ) IS NOT TRUE THEN RAISE EXCEPTION 'Direct owner requires the exact pinned decision';
        END IF;
        RETURN NEW;
    END $$;
    CREATE FUNCTION extraction_direct_owner_consent_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM extraction_runs r
            JOIN extraction_operation_items i ON i.extraction_run_id=r.id AND i.owns_extraction
            JOIN extraction_operations o ON o.id=i.operation_id
            JOIN revision_documents a ON a.id=i.revision_document_id
            WHERE r.id=NEW.run_id
              AND i.revision_document_id=r.initiated_from_revision_document_id
              AND i.document_id=r.document_id AND i.processing_run_id=r.processing_run_id
              AND o.revision_id=r.context_revision_id AND o.project_id=a.project_id
              AND o.cancel_requested_at IS NULL AND i.cancel_requested_at IS NULL
              AND i.selection->>'route'='DIRECT'
              AND i.selection->'direct_equipment'=NEW.snapshot->'decision'
              AND i.selection->>'direct_profile_hash'=r.profile_hash
              AND i.selection->'selection'->'pages'=r.selected_pages
              AND EXISTS (
                  SELECT 1 FROM extraction_operation_requests q
                  WHERE q.operation_id=o.id AND q.revision_id=o.revision_id
              )
        ) THEN RAISE EXCEPTION 'Direct owner must come from a consented operation item'; END IF;
        RETURN NEW;
    END $$;
    CREATE CONSTRAINT TRIGGER extraction_direct_owner_consent_guard
        AFTER INSERT ON extraction_direct_run_owners DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION extraction_direct_owner_consent_guard();
    """)


def downgrade() -> None:
    raise RuntimeError("Reviewed extraction history requires forward migrations")
