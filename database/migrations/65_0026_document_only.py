"""Retire page extraction and keep document extraction and local source processing."""

import json
import os
from pathlib import Path

from alembic import context, op
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

revision = "65_0026_document_only"
down_revision = "65_0025_parent_batches"
branch_labels = None
depends_on = None


def _record_legacy_settlements(connection, manifest_path, unverified_path, database):
    entries = json.loads(Path(manifest_path).read_text()) if manifest_path else []
    fields = {
        "work_unit_id",
        "run_id",
        "provider_started_at",
        "request_sha256",
        "verified_usd",
        "evidence_sha256",
        "evidence_reference",
    }
    if not isinstance(entries, list) or any(
        not isinstance(entry, dict)
        or set(entry) != fields
        or any(value is not None and not isinstance(value, str) for value in entry.values())
        for entry in entries
    ):
        raise RuntimeError("Invalid legacy cutover settlement manifest")

    op.execute("""
        CREATE TABLE extraction_legacy_cutover_settlements (
            work_unit_id uuid PRIMARY KEY,
            run_id uuid NOT NULL,
            verified_usd numeric NOT NULL CHECK (
                verified_usd >= 0 AND verified_usd::text NOT IN ('NaN','Infinity','-Infinity')
            ),
            evidence_sha256 text NOT NULL CHECK (evidence_sha256 ~ '^[a-f0-9]{64}$'),
            evidence_reference text NOT NULL CHECK (length(btrim(evidence_reference)) > 0),
            original_attempt jsonb NOT NULL,
            recorded_by name NOT NULL DEFAULT session_user,
            recorded_at timestamptz NOT NULL DEFAULT statement_timestamp()
        );
        REVOKE ALL ON extraction_legacy_cutover_settlements FROM PUBLIC;
        CREATE TRIGGER legacy_cutover_settlements_immutable
            BEFORE UPDATE OR DELETE ON extraction_legacy_cutover_settlements
            FOR EACH ROW EXECUTE FUNCTION extraction_response_audit_guard();
        CREATE TRIGGER legacy_cutover_settlements_no_truncate
            BEFORE TRUNCATE ON extraction_legacy_cutover_settlements
            FOR EACH STATEMENT EXECUTE FUNCTION extraction_response_audit_guard();

        CREATE TEMP TABLE legacy_cutover_required ON COMMIT DROP AS
        SELECT w.id AS work_unit_id, r.id AS run_id,
            d.provider_started_at, d.provider_request_hash,
            jsonb_build_object(
                'profile', r.profile_version, 'provider', r.provider, 'model', r.model,
                'stage', w.stage, 'attempt_number', w.attempt_number, 'status', w.status,
                'error_code', w.error_code, 'provider_started_at', d.provider_started_at,
                'request_sha256', d.provider_request_hash,
                'call_records', coalesce((SELECT jsonb_agg(to_jsonb(c) ORDER BY c.id)
                    FROM extraction_ai_calls c WHERE c.work_unit_id=w.id), '[]'::jsonb),
                'response_audit', (SELECT to_jsonb(a) FROM extraction_response_audits a
                    WHERE a.work_unit_id=w.id)
            ) AS original_attempt
        FROM extraction_work_units w
        JOIN extraction_runs r ON r.id=w.run_id
        LEFT JOIN extraction_unit_execution d ON d.work_unit_id=w.id
        WHERE r.execution_purpose='EXTRACTION' AND r.provider='openai'
            AND r.profile_version IN ('phase-6r-profile-v1','phase-65-direct-v1')
            AND w.status NOT IN ('PENDING','RUNNING')
            AND NOT EXISTS (SELECT 1 FROM extraction_document_dispatch l WHERE l.work_unit_id=w.id)
            AND (w.error_code='EXTRACTION_PROVIDER_OUTCOME_UNKNOWN'
                OR (d.provider_started_at IS NOT NULL AND (
                    w.error_code IN ('WORKER_INTERRUPTED','PROVIDER_TIMEOUT','PROVIDER_UNAVAILABLE')
                    OR NOT EXISTS (SELECT 1 FROM extraction_ai_calls c WHERE c.work_unit_id=w.id)
                )));
    """)
    try:
        recorded = (
            connection.execute(
                text("""
            INSERT INTO extraction_legacy_cutover_settlements
                (work_unit_id, run_id, verified_usd, evidence_sha256, evidence_reference,
                 original_attempt)
            SELECT candidate.work_unit_id, candidate.run_id, supplied.verified_usd,
                supplied.evidence_sha256, supplied.evidence_reference, candidate.original_attempt
            FROM jsonb_to_recordset(CAST(:entries AS jsonb)) AS supplied(
                work_unit_id uuid, run_id uuid, provider_started_at timestamptz,
                request_sha256 text, verified_usd numeric, evidence_sha256 text,
                evidence_reference text
            )
            JOIN legacy_cutover_required candidate
                ON candidate.work_unit_id=supplied.work_unit_id AND candidate.run_id=supplied.run_id
                AND candidate.provider_started_at IS NOT DISTINCT FROM supplied.provider_started_at
                AND candidate.provider_request_hash IS NOT DISTINCT FROM supplied.request_sha256
            RETURNING work_unit_id
        """),
                {"entries": json.dumps(entries)},
            )
            .scalars()
            .all()
        )
    except DBAPIError:
        # Alembic must not print private verification references in SQL parameters.
        raise RuntimeError("Invalid or duplicate legacy cutover settlement manifest") from None
    if len(recorded) != len(entries):
        raise RuntimeError("Legacy cutover settlement does not match an unsettled legacy attempt")
    op.execute("""
        CREATE TEMP TABLE legacy_cutover_archived (
            work_unit_id uuid PRIMARY KEY
        ) ON COMMIT DROP;
    """)
    archived = _archive_unverified_legacy_attempts(connection, unverified_path, database)
    if len(recorded) + archived != connection.scalar(
        text("SELECT count(*) FROM legacy_cutover_required")
    ):
        raise RuntimeError("Extraction cutover requires drained and settled legacy provider work")


def _archive_unverified_legacy_attempts(connection, manifest_path, database):
    if not manifest_path:
        return 0
    if os.environ.get("POWERFORGE_DEV_CUTOVER_DATABASE") != database:
        raise RuntimeError("Explicit local development database authorization required")
    manifest = json.loads(Path(manifest_path).read_text())
    fields = {"work_unit_id", "run_id", "provider_started_at", "request_sha256"}
    if (
        not isinstance(manifest, dict)
        or set(manifest) != {"development_database", "attempts"}
        or manifest["development_database"] != database
        or not isinstance(manifest["attempts"], list)
        or not manifest["attempts"]
        or any(
            not isinstance(entry, dict)
            or set(entry) != fields
            or any(value is not None and not isinstance(value, str) for value in entry.values())
            for entry in manifest["attempts"]
        )
    ):
        raise RuntimeError("Invalid development legacy attempt manifest")

    op.execute("""
        CREATE TABLE extraction_legacy_cutover_unknown (
            work_unit_id uuid PRIMARY KEY,
            run_id uuid NOT NULL,
            provider_started_at timestamptz,
            request_sha256 text,
            original_attempt jsonb NOT NULL,
            billing_status text NOT NULL DEFAULT 'UNKNOWN' CHECK (billing_status='UNKNOWN'),
            archived_by name NOT NULL DEFAULT session_user,
            archived_at timestamptz NOT NULL DEFAULT statement_timestamp()
        );
        REVOKE ALL ON extraction_legacy_cutover_unknown FROM PUBLIC;
        CREATE TRIGGER legacy_cutover_unknown_immutable
            BEFORE UPDATE OR DELETE ON extraction_legacy_cutover_unknown
            FOR EACH ROW EXECUTE FUNCTION extraction_response_audit_guard();
        CREATE TRIGGER legacy_cutover_unknown_no_truncate
            BEFORE TRUNCATE ON extraction_legacy_cutover_unknown
            FOR EACH STATEMENT EXECUTE FUNCTION extraction_response_audit_guard();
    """)
    try:
        archived = (
            connection.execute(
                text("""
                WITH archived AS (
                    INSERT INTO extraction_legacy_cutover_unknown
                        (work_unit_id, run_id, provider_started_at, request_sha256,
                         original_attempt)
                    SELECT c.work_unit_id, c.run_id, c.provider_started_at,
                           c.provider_request_hash, c.original_attempt
                    FROM jsonb_to_recordset(CAST(:entries AS jsonb)) AS approved(
                        work_unit_id uuid, run_id uuid, provider_started_at timestamptz,
                        request_sha256 text
                    )
                    JOIN legacy_cutover_required c
                        ON c.work_unit_id=approved.work_unit_id AND c.run_id=approved.run_id
                        AND c.provider_started_at IS NOT DISTINCT FROM approved.provider_started_at
                        AND c.provider_request_hash IS NOT DISTINCT FROM approved.request_sha256
                    JOIN extraction_work_units w ON w.id=c.work_unit_id
                    LEFT JOIN extraction_unit_execution d ON d.work_unit_id=c.work_unit_id
                    WHERE (w.lease_expires_at IS NULL OR w.lease_expires_at <= now())
                      AND (d.hard_deadline_at IS NULL OR d.hard_deadline_at <= now())
                      AND NOT EXISTS (
                        SELECT 1 FROM extraction_legacy_cutover_settlements s
                        WHERE s.work_unit_id=c.work_unit_id
                    )
                    RETURNING work_unit_id
                )
                INSERT INTO legacy_cutover_archived SELECT work_unit_id FROM archived
                RETURNING work_unit_id
            """),
                {"entries": json.dumps(manifest["attempts"])},
            )
            .scalars()
            .all()
        )
    except DBAPIError:
        raise RuntimeError("Invalid or duplicate development legacy attempt manifest") from None
    if len(archived) != len(manifest["attempts"]):
        raise RuntimeError("Development manifest does not match an unsettled legacy attempt")
    return len(archived)


def upgrade():
    op.execute("""
        SET LOCAL lock_timeout = '5s';
        LOCK TABLE projects, documents, extraction_runs, extraction_work_units,
            extraction_operation_items, extraction_operations, extraction_unit_execution,
            extraction_document_dispatch, extraction_ai_calls, extraction_response_audits
            IN ACCESS EXCLUSIVE MODE;
    """)
    connection = op.get_bind()
    database = connection.scalar(text("SELECT current_database()"))
    populated = connection.scalar(
        text("""
        SELECT EXISTS (SELECT 1 FROM projects)
            OR EXISTS (SELECT 1 FROM documents)
            OR EXISTS (SELECT 1 FROM extraction_runs)
            OR EXISTS (SELECT 1 FROM extraction_operations)
            OR EXISTS (SELECT 1 FROM extraction_operation_previews)
    """)
    )
    arguments = context.get_x_argument(as_dictionary=True)
    if populated and arguments.get("extraction_cutover") != database:
        raise RuntimeError(
            "Explicit cutover authorization required: -x extraction_cutover=<database>"
        )

    _record_legacy_settlements(
        connection,
        arguments.get("extraction_legacy_settlements"),
        arguments.get("extraction_dev_unverified_legacy"),
        database,
    )

    op.execute("""
      DO $$
      BEGIN
        IF EXISTS (
          SELECT 1 FROM extraction_runs WHERE execution_purpose='EXTRACTION'
            AND status IN ('PENDING','RUNNING')
        ) OR EXISTS (
          SELECT 1 FROM extraction_work_units w JOIN extraction_runs r ON r.id=w.run_id
          WHERE r.execution_purpose='EXTRACTION' AND (
                 w.status IN ('PENDING','RUNNING')
                 OR r.provider<>'fake' AND w.error_code='EXTRACTION_PROVIDER_OUTCOME_UNKNOWN'
                 AND NOT EXISTS (
                   SELECT 1 FROM extraction_document_dispatch d WHERE d.work_unit_id=w.id
                     AND d.settled_usd IS NOT NULL
                 ) AND NOT EXISTS (SELECT 1 FROM extraction_legacy_cutover_settlements v
                                   WHERE v.work_unit_id=w.id)
                 AND NOT EXISTS (SELECT 1 FROM legacy_cutover_archived a
                                 WHERE a.work_unit_id=w.id)
          )
        ) OR EXISTS (
          SELECT 1 FROM extraction_document_dispatch d
          JOIN extraction_work_units w ON w.id=d.work_unit_id
          JOIN extraction_runs r ON r.id=w.run_id
          WHERE r.provider<>'fake' AND d.reserved_usd IS NOT NULL AND d.settled_usd IS NULL
        ) OR EXISTS (
          SELECT 1 FROM extraction_unit_execution d
          JOIN extraction_work_units w ON w.id=d.work_unit_id
          JOIN extraction_runs r ON r.id=w.run_id
          WHERE r.execution_purpose='EXTRACTION' AND r.provider<>'fake'
            AND d.provider_started_at IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM extraction_ai_calls c WHERE c.work_unit_id=w.id)
            AND NOT EXISTS (SELECT 1 FROM extraction_document_dispatch l
                            WHERE l.work_unit_id=w.id AND l.settled_usd IS NOT NULL)
            AND NOT EXISTS (SELECT 1 FROM extraction_legacy_cutover_settlements v
                            WHERE v.work_unit_id=w.id)
                 AND NOT EXISTS (SELECT 1 FROM legacy_cutover_archived a
                                 WHERE a.work_unit_id=w.id)
        ) OR EXISTS (
          SELECT 1 FROM extraction_operations o WHERE o.next_check_at IS NOT NULL
          AND NOT (
            -- A terminal fake-only operation may remain scheduled solely for its mock bill.
            EXISTS (SELECT 1 FROM extraction_operation_items i
                    JOIN extraction_runs r ON r.id=i.extraction_run_id
                    WHERE i.operation_id=o.id AND r.provider='fake')
            AND NOT EXISTS (
              SELECT 1 FROM extraction_operation_items i
              LEFT JOIN extraction_runs r ON r.id=i.extraction_run_id
              WHERE i.operation_id=o.id AND (
                r.provider<>'fake' OR r.status IN ('PENDING','RUNNING')
                OR (r.id IS NULL AND i.blocked_reason IS NULL AND i.cancel_requested_at IS NULL)
              )
            )
          )
        ) THEN RAISE EXCEPTION 'Extraction cutover requires drained and settled provider work';
        END IF;
      END $$;

      -- This graph is exclusively extraction-owned. TRUNCATE is transactional,
      -- leaves row-level audit protections installed, and rejects unexpected FKs.
      TRUNCATE extraction_document_reviews, extraction_document_applicability,
        extraction_document_citations, extraction_document_claims,
        extraction_document_members, extraction_document_occurrences,
        extraction_document_batch_owners, extraction_document_batches,
        extraction_document_unit_pages, extraction_document_units,
        extraction_document_results, extraction_document_plans,
        extraction_document_pages, extraction_document_workflows,
        extraction_document_dispatch, extraction_operation_requests,
        extraction_operation_items, extraction_operations, extraction_operation_previews,
        extraction_response_audit_reads, extraction_response_audits, extraction_ai_calls;

      DROP TRIGGER extraction_direct_owner_required ON extraction_runs;
      DROP FUNCTION extraction_direct_owner_required();
      DROP FUNCTION extraction_candidate_assertion(extraction_stage_results, integer);
      DROP TABLE extraction_evidence, extraction_direct_attribute_owners,
        extraction_attribute_owners, extraction_candidates, extraction_stage_results,
        extraction_direct_run_owners, run_source_enrichment_bindings;

      DROP FUNCTION extraction_binding_guard(), extraction_candidate_guard(),
        extraction_evidence_guard(), extraction_attribute_owner_guard(),
        extraction_direct_attribute_owner_guard(), extraction_direct_owner_guard(),
        extraction_direct_owner_consent_guard(), extraction_attribute_result_guard(),
        extraction_publication_complete(), extraction_recognition_audit_required(),
        extraction_recognition_result_guard(), extraction_stage_response_audit_required(),
        extraction_stage_terminal_guard();

      -- Clear extraction attempts only. Source preparation and layout share these
      -- tables, so retain foreign keys and restore specific append-only guards.
      ALTER TABLE extraction_unit_execution DISABLE TRIGGER extraction_control_guard;
      ALTER TABLE extraction_run_execution DISABLE TRIGGER extraction_control_guard;
      ALTER TABLE extraction_work_units DISABLE TRIGGER extraction_unit_guard;
      ALTER TABLE extraction_runs DISABLE TRIGGER extraction_run_guard;
      DELETE FROM extraction_unit_execution e USING extraction_runs r
        WHERE e.run_id=r.id AND r.execution_purpose='EXTRACTION';
      DELETE FROM extraction_work_units w USING extraction_runs r
        WHERE w.run_id=r.id AND r.execution_purpose='EXTRACTION';
      DELETE FROM extraction_run_execution e USING extraction_runs r
        WHERE e.run_id=r.id AND r.execution_purpose='EXTRACTION';
      DELETE FROM extraction_runs WHERE execution_purpose='EXTRACTION';
      ALTER TABLE extraction_unit_execution ENABLE TRIGGER extraction_control_guard;
      ALTER TABLE extraction_run_execution ENABLE TRIGGER extraction_control_guard;
      ALTER TABLE extraction_work_units ENABLE TRIGGER extraction_unit_guard;
      ALTER TABLE extraction_runs ENABLE TRIGGER extraction_run_guard;

      ALTER TABLE extraction_runs DROP CONSTRAINT ck_extraction_purpose_metadata;
      ALTER TABLE extraction_runs ADD CONSTRAINT ck_extraction_purpose_metadata CHECK ((
        (execution_purpose='EXTRACTION' AND profile_version='unified-terra-low-v1'
          AND registry_version IS NOT NULL AND model='gpt-6.1-terra'
          AND prompt_version IS NOT NULL AND prompt_hash IS NOT NULL
          AND context_revision_id IS NOT NULL AND initiated_from_revision_document_id IS NOT NULL
          AND stages='["EQUIPMENT_RECOGNITION","ATTRIBUTE_EXTRACTION"]'::jsonb)
        OR (execution_purpose='SOURCE_ENRICHMENT' AND registry_version IS NULL AND model IS NULL
          AND prompt_version IS NULL AND prompt_hash IS NULL AND provider='local'
          AND context_revision_id IS NULL
          AND ((stages='["SOURCE_PREPARE"]'::jsonb AND profile_version<>'source-layout-profile-v1')
            OR (profile_version='source-layout-profile-v1'
              AND stages='["SOURCE_PREPARE","SPATIAL_LAYOUT"]'::jsonb)))
      ) IS TRUE);
      ALTER TABLE extraction_operation_items DROP COLUMN layout_run_id;
      ALTER TABLE extraction_operations ADD CONSTRAINT ck_document_extraction_strategy
        CHECK ((policy->>'workflow'='unified-document-v1'
            AND policy->>'attribute_batching'='stage2-parent-overlap-v2') IS TRUE);

      CREATE OR REPLACE FUNCTION extraction_stage_guard() RETURNS trigger LANGUAGE plpgsql AS $$
      BEGIN
        IF EXISTS (
          SELECT 1 FROM extraction_runs WHERE id=NEW.run_id
              AND execution_purpose='EXTRACTION'
        ) THEN
          PERFORM extraction_document_attempt_guard(NEW,TG_OP='INSERT');
        END IF;
        RETURN NEW;
      END $$;

      CREATE OR REPLACE FUNCTION extraction_reviewed_item_guard() RETURNS trigger
      LANGUAGE plpgsql AS $$
      DECLARE a revision_documents; o extraction_operations;
      BEGIN
        IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Authorized document scope is immutable'; END IF;
        IF TG_OP='UPDATE' THEN
          IF (NEW.selection,NEW.operation_id,NEW.revision_document_id,NEW.document_id,
              NEW.processing_run_id,NEW.extraction_run_id,NEW.owns_extraction)
            IS DISTINCT FROM (OLD.selection,OLD.operation_id,OLD.revision_document_id,
              OLD.document_id,OLD.processing_run_id,OLD.extraction_run_id,OLD.owns_extraction)
          THEN RAISE EXCEPTION 'Authorized extraction scope is immutable'; END IF;
          RETURN NEW;
        END IF;
        SELECT * INTO o FROM extraction_operations WHERE id=NEW.operation_id;
        SELECT * INTO a FROM revision_documents WHERE id=NEW.revision_document_id FOR SHARE;
        IF (a.status='INCLUDED' AND a.project_id=o.project_id AND a.revision_id=o.revision_id
            AND a.document_id=NEW.document_id
            AND (
              (NEW.extraction_run_id IS NULL AND NOT NEW.owns_extraction
               AND NEW.blocked_reason=NEW.selection->>'hold_reason'
               AND NEW.selection->>'document_id'=a.document_id::text
               AND NEW.selection->>'revision_document_id'=a.id::text
               AND NEW.selection->>'processing_run_id'=NEW.processing_run_id::text
               AND NEW.blocked_reason IN ('SOURCE_BYTE_CAPACITY','SOURCE_UNAVAILABLE',
                    'image_count_capacity','image_pixel_capacity','encoded_body_capacity'))
              OR (NEW.owns_extraction AND EXISTS (
                SELECT 1 FROM extraction_document_workflows f
                JOIN extraction_runs r ON r.id=f.run_id
                WHERE f.run_id=NEW.extraction_run_id AND r.context_revision_id=o.revision_id
                  AND r.initiated_from_revision_document_id=a.id
                  AND r.document_id=a.document_id AND f.processing_run_id=NEW.processing_run_id
                  AND f.manifest->>'launch_identity'=o.id::text
                  AND f.recognition_identity=NEW.selection->>'request_identity'
                  AND f.manifest->'selected_pages'=NEW.selection->'pages'
              )))) IS NOT TRUE THEN
          RAISE EXCEPTION 'Document extraction requires its exact authorized source and workflow';
        END IF;
        RETURN NEW;
      END $$;
    """)


def downgrade():
    raise RuntimeError("Restore the pre-cutover database snapshot with its matching application")
