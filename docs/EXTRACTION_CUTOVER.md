# Canonical Stage 2 working-environment cutover

This procedure requires final approval for the target, exact inventory, backup and maintenance window. The cleanup accepts two explicitly reviewed starting heads: `6r_0014l_server_owned_output` and `6r_0014n_recognition_persistence`. Supply the exact starting revision with `source_head`. For the working environment observed at `6r_0014l_server_owned_output`, clean up before upgrading through `6r_0014m_recognition_audit`, `6r_0014n_recognition_persistence` and `6r_0014o_attribute_publication`. The API image automatically runs Alembic at startup. Keep it stopped until the controlled migration step. [Earlier-head rehearsal](https://github.com/adilzafar66/PowerForge/blob/782b7d31d32983976e6c8a40ea70abb11eb5e648/evals/phase6r/f1c5/EARLIER-HEAD-REHEARSAL.md)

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

4. Take an encrypted, access-controlled PostgreSQL backup under the maintenance write lockout using a consistent custom-format `pg_dump`. Save PostgreSQL roles and grants via the approved infrastructure mechanism or a restricted globals backup. For the unversioned source bucket, take a separate encrypted copy of every reference in the protected object manifest and verify size and SHA-256 after restore. Keep decryption material separate and record archive checksums, location, retention and the restore-test identifier. Restore into an isolated empty database and verify the prior head, extraction counts, unknown-outcome records, and protected source/model checksums. Keep the working audit objects in their private bucket under the existing lifecycle. Never place credential values or raw response bytes in the rollout log.

## Cleanup and migration

Within the approved maintenance window, an authorized schema owner runs the dedicated SQL on the explicitly verified target. Use a libpq service or protected credential configuration for `POWERFORGE_ADMIN_DATABASE_URL`. Avoid a fallback connection to a default database.

```sh
psql -X --no-password -v ON_ERROR_STOP=1 -d "$POWERFORGE_ADMIN_DATABASE_URL" \
  -v target_db="$REVIEWED_DATABASE" \
  -v target_system_identifier="$REVIEWED_CLUSTER_ID" \
  -v source_head="$REVIEWED_SOURCE_HEAD" \
  -v run_ids="$REVIEWED_EXTRACTION_RUN_IDS" \
  -v operation_ids="$REVIEWED_OPERATION_IDS" \
  -v preview_ids="$REVIEWED_PREVIEW_IDS" \
  -f database/maintenance/page_attribute_cutover.sql
```

The SQL locks the prior schema and verifies the reviewed roots and incoming foreign-key inventory. It disables only named application immutability guards for the transaction, retains database referential checks, applies leaf-first deletes and re-enables the named guards. An exception or lock timeout aborts the transaction. Keep maintenance restrictions active and investigate before retrying.

After successful cleanup, verify zero retired extraction and operation rows, preserved source-enrichment counts and object digests, and protected unrelated row digests. With an explicit `DATABASE_URL` that resolves to the same approved database, run the successor's `alembic -c database/alembic.ini upgrade REVISION` once per remaining revision in the order above. Check `alembic_version` after each upgrade. Reapply individual read-only debugger grants from `tools/extraction-debugger/grant-operator.sql`. Verify the canonical head, table/trigger inventory, multi-owner constraints, restricted read access and write denial. Preserve the backup until the verification and retention owners close the rollout.

## Coordinated restart and verification

Start the matching successor API, web, extraction worker, source-enrichment worker, scheduler, control worker and debugger while ingress is restricted. Recheck worker queue routing, control-worker credential isolation and unified reconciliation. Remove stale Stage 2 selector variables from the deployment configuration. Keep the approved concurrency, provider timeouts and retry settings.

Run the nonempty deterministic smoke on an isolated clone using the existing loopback provider fixture and a prepared validation page. The fixture enables the OpenAI-shaped transport with a dummy credential and accepts only the test server's exact loopback URL. The clone network has no provider egress. The fixture returns one recognized occurrence and a canonical Stage 2 voltage assertion with an owner and whole-page evidence. Verify both admitted results, preserved source bindings, obsolete run and attempt rejection, Stage 2-only assertion counts, normalized search, signed evidence, debugger comparison and exact response export. Keep the ordinary fake-provider behavior and working external processing controls intact. Verify matching service builds, queue routing, unrelated document/model access and protected digests on the working target before opening ingress. Preserve the shared broker queues, including source and classification work.

For the working debugger, use the existing `audit_adil` PostgreSQL role and `audit-adil` MinIO reader principal if their credentials remain available. Before activation, verify the operator's secret-store entries for `EXTRACTION_RESPONSE_AUDIT_DATABASE_URL`, `EXTRACTION_RESPONSE_AUDIT_READ_ACCESS_KEY`, `EXTRACTION_RESPONSE_AUDIT_READ_SECRET_KEY` and `EXTRACTION_DEBUGGER_SECRET` in a dedicated operator shell. Keep credentials out of worker and API environments. The clone uses separate test credentials.

Reopen traffic only after all gates pass and an operator signs off. Any live OpenAI use requires a separate approval covering sources, budgets and engineering-quality evaluation.

## Failure and recovery

For the L-head environment, pin rollback application commit `81c381c`, verified against a restored copy of the actual working database. Prepare matched rollback service images and configuration before working cleanup. Before cleanup commits, verify the transaction rolled back before returning service. If any gate fails after cleanup commits, keep admission and workers stopped. Restore the verified prior backup to a fresh isolated target, validate object access and the prior schema, then repoint the prior components together after operator approval. The successor migration uses backup-based recovery. Never apply the earlier recognition cleanup script, run a broad database reset, or flush a shared broker. A restore can discard writes made after the backup. Keep the write freeze until sign-off or separately preserve and reconcile any such writes before recovery. Preserve the unknown-outcome records in the restricted archive and require explicit acknowledgement before any authorized reprocessing.
