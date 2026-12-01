# Canonical Stage 2 working-environment cutover

This procedure requires separate approval for the target, exact inventory, backup and maintenance window. It applies to the transition from `6r_0014n_recognition_persistence` to `6r_0014o_attribute_publication`. Earlier heads require a separately reviewed plan. The API image automatically runs Alembic at startup. Keep it stopped until the controlled migration step.

## Approved scope

Root records eligible for deletion are all inspected `extraction_runs` with `execution_purpose = 'EXTRACTION'`, all `extraction_operations`, and all `extraction_operation_previews`. Re-creating a run after cutover produces new identities. This procedure clears recognition and attribute results belonging to the approved retired runs.

The transaction also clears the corresponding operation requests and items, work units and retry chains, run and unit execution records, AI call records, stage results, candidates, evidence, extraction source bindings, raw-response audit database rows, and audit-read journal entries. Audit and read-journal records belong in the restricted backup and retention plan before cleanup.

Preserve all source-enrichment runs and work, source preparation, receipts, spatial results, document processing and page artifacts, documents and revision links, projects, revisions, manually authored equipment, attributes and topology, registry resources and unrelated application rows. The SQL performs no object-storage operations. Preserve source buckets and keep old audit objects under their current access and lifecycle policies. If required retention for audit bytes or journal entries differs from policy, resolve it before approval. Handle any separately authorized physical audit-object cleanup by exact bucket, key and object version.

## Preflight and backup

1. Freeze the old and successor component builds and operating configuration. Inventory the actual cluster, database, Alembic head and schema, source and audit bucket identities, broker namespace and service versions. Verify that no production service observes a mixed schema. Capture protected manifests of unrelated row counts and integrity digests and the durable prepared source object keys, lengths, versions and SHA-256 values.
2. Block admissions, retries and resume at the application boundary. While the old runtime is still available behind the maintenance restriction, let active extraction and source work settle or use the existing cancellation workflow. Preserve unknown-outcome records for incident review. Stop API ingress, the old debugger, scheduler, control worker, extraction worker and source-enrichment worker. Suspend any other process writing this database for the backup-to-go-live window. The Compose extraction worker also serves classification, so account for the interruption to that queue. Keep the database, broker and object storage volumes.
3. Inside the target database, obtain the independent identity and inventory below. Save the full result under restricted access. Approve the exact root IDs before execution. Include sorted IDs in the SQL variables and represent an empty set with an empty string. Record descendant counts grouped by the reviewed run/work-unit IDs. Check there are zero active targeted runs and work units and zero operation checks due. Use the same target identity to validate every tool connection.

   ```sql
   SELECT current_database(), system_identifier FROM pg_control_system();
   SELECT version_num FROM alembic_version;
   SELECT id, status FROM extraction_runs
     WHERE execution_purpose='EXTRACTION' ORDER BY id;
   SELECT id, next_check_at, cancel_requested_at FROM extraction_operations ORDER BY id;
   SELECT id, expires_at FROM extraction_operation_previews ORDER BY id;
   ```

4. Take an encrypted, access-controlled PostgreSQL backup under the maintenance write lockout using a consistent custom-format `pg_dump`. Save PostgreSQL roles and grants via the approved infrastructure mechanism or a restricted globals backup. Record archive checksum, endpoint metadata and retention. Verify `pg_restore --list`, then restore to an isolated empty database and verify the prior head, representative extraction counts and preserved source/model checksums. Record the backup and restore test identifiers. Confirm durable object versions or snapshot availability and credential restoration separately. Never place credential values or raw response bytes in the rollout log.

## Cleanup and migration

Within the approved maintenance window, an authorized schema owner runs the dedicated SQL on the explicitly verified target. Use a libpq service or protected credential configuration for `POWERFORGE_ADMIN_DATABASE_URL`. Avoid a fallback connection to a default database.

```sh
psql -X --no-password -v ON_ERROR_STOP=1 -d "$POWERFORGE_ADMIN_DATABASE_URL" \
  -v target_db="$REVIEWED_DATABASE" \
  -v target_system_identifier="$REVIEWED_CLUSTER_ID" \
  -v run_ids="$REVIEWED_EXTRACTION_RUN_IDS" \
  -v operation_ids="$REVIEWED_OPERATION_IDS" \
  -v preview_ids="$REVIEWED_PREVIEW_IDS" \
  -f database/maintenance/page_attribute_cutover.sql
```

The SQL locks the prior schema and verifies the reviewed roots and incoming foreign-key inventory. It disables only named application immutability guards for the transaction, retains database referential checks, applies leaf-first deletes and re-enables the named guards. An exception or lock timeout aborts the transaction. Keep maintenance restrictions active and investigate before retrying.

After successful cleanup, verify zero retired extraction and operation rows, preserved source-enrichment counts and object digests, and protected unrelated row digests. With an explicit `DATABASE_URL` that resolves to the same approved database, run the successor's `alembic -c database/alembic.ini upgrade 6r_0014o_attribute_publication`. Reapply individual read-only debugger grants from `tools/extraction-debugger/grant-operator.sql`. Verify the canonical head, table/trigger inventory, multi-owner constraints, restricted read access and write denial. Preserve the backup until the verification and retention owners close the rollout.

## Coordinated restart and verification

Start the matching successor API, web, extraction worker, source-enrichment worker, scheduler, control worker and debugger while ingress is restricted. Recheck worker queue routing, control-worker credential isolation and unified reconciliation. Remove stale Stage 2 selector variables from the deployment configuration. Keep the approved concurrency, provider timeouts and retry settings.

Run a controlled deterministic smoke in maintenance or an equivalent isolated clone. Keep external processing disabled, configure the fake provider consistently, and use a known prepared validation page. Verify a new exact Stage 1 and Stage 2 result with reusable source artifacts. Confirm obsolete run URLs fail, stale extraction deliveries generate no provider admission, attribute counts ignore recognition audits, normalized values and units can be found, and Documents and the debugger present the canonical payload. Verify signed evidence, candidate membership and original audit retrieval with an audited operator account in an approved private test setup. Check unrelated document reads, source-enrichment admission, authored model and topology access. Preserve the shared broker queues; stale IDs are rejected at claim and the source and classification queues can contain unrelated work.

Reopen traffic only after all gates pass and an operator signs off. Any live OpenAI use requires a separate approval covering sources, budgets and engineering-quality evaluation.

## Failure and recovery

Before cleanup commits, keep the old images pinned and verify the transaction rolled back before returning service. If any gate fails after cleanup commits, keep admission and workers stopped. Restore the verified prior backup to a fresh isolated target, validate object access and the prior schema, then repoint the prior components together after operator approval. The successor migration uses backup-based recovery. Never apply the earlier recognition cleanup script, run a broad database reset, or flush a shared broker. A restore can discard writes made after the backup. Keep the write freeze until sign-off or separately preserve and reconcile any such writes before recovery. Respect previous provider admissions and acknowledge unknown outcomes before any authorized reprocessing.
