# Document extraction cutover

Migration `65_0026_document_only` removes retired extraction schema and
discards previous extraction results and plans. It preserves uploads,
projects, revisions, classification, standalone source processing and
unrelated engineering records. It leaves object storage intact.

## Maintenance procedure

1. Confirm the target cluster, database and Alembic revision. Block extraction
   launches, drain or cancel active work, and reconcile unsettled provider
   attempts. Stop API ingress, affected workers, scheduler and debugger before
   schema transition. Coordinate the shared worker's classification interruption.
2. Take a restricted database backup and test restore with the matching
   pre-cutover release. Preserve consent, provider settlement, audit metadata
   and restricted receipts under the applicable retention policy. Inventory
   protected source objects and independently verify the backup and restore.
3. Rehearse on a disposable populated copy. For an explicitly approved populated
   target, run Alembic with `-x extraction_cutover=<verified_database_name>`
   before `upgrade head`, using the verified database connection and schema
   owner. Fresh installation requires no cutover argument. The application
   startup migration cannot authorize deletion on a populated target.
4. Verify the new revision, preservation inventory, guards and least-privilege
   debugger grants. Deploy the API, workers, scheduler, web and debugger together.
   Check that obsolete task payloads and launch contracts cannot dispatch work.
   Keep live routing gated pending qualification.

The migration rejects active extraction work for every provider and unsettled
chargeable attempts before cleanup. Terminal fake-provider dispatches can be
removed when their simulated telemetry or settlement is missing. A scheduled
fake-only operation can be cleaned up after all of its work is terminal.
Check the target inventory, authorization, backup and restore point before
running the cutover. I.7F.3 qualification was performed on disposable services.
An exception rolls back the transaction, including any temporary changes to
immutability triggers. A completed cutover cannot recover deleted records by
downgrading. Restore the pre-cutover snapshot with its matching release after
stopping writes and reconciling any subsequent provider charges.

## Independently verified legacy settlements

Standard and Direct attempts have no document extraction dispatch record. Before
upgrading, review terminal legacy OpenAI attempts marked outcome unknown,
including dispatches with an ambiguous transport error or missing call
telemetry. Match each outcome to provider billing evidence. Leave any
unverified outcome unsettled and stop the cutover. Use the pre-cutover
`extraction_work_units`, `extraction_runs` and `extraction_unit_execution`
records for the attempt UUID, run, dispatch timestamp and request hash.
Consult `extraction_ai_calls` and the retained response audit to reconcile
the exact attempt against the provider's billing evidence.

Store the settlements in a restricted JSON file outside the repository.
Use one object per affected work unit. Each object contains these keys.

| Key | Required value |
| --- | --- |
| `work_unit_id`, `run_id` | Exact UUIDs from the old database |
| `provider_started_at` | Recorded dispatch timestamp with its offset, or JSON null if absent |
| `request_sha256` | Recorded request hash, or JSON null if absent |
| `verified_usd` | Exact decimal string for the independently verified USD charge, including a verified zero |
| `evidence_sha256` | Lowercase SHA-256 of the restricted evidence record |
| `evidence_reference` | Reference to the independently reviewed evidence in restricted storage |

When applicable, pass both Alembic arguments before `upgrade head`.

```sh
alembic -c database/alembic.ini \
  -x extraction_cutover="$VERIFIED_DATABASE" \
  -x extraction_legacy_settlements="$RESTRICTED_SETTLEMENT_FILE" \
  upgrade head
```

Keep the verified evidence and original response objects under their existing
access and retention rules. The migration records the cost, evidence binding,
database operator and original attempt, call and response-audit metadata in
`extraction_legacy_cutover_settlements`. The records are retained independently
of old extraction results. Incomplete, duplicate or mismatched entries abort
the transaction. Active work and unsettled document extraction reservations still block
the migration. Use the extraction reconciliation workflow for document extraction attempts.

An installation already at `65_0026_document_only` skips the cleanup. The
subsequent `65_0027_stage_models` upgrade preserves existing document extraction results.
Reapply the restricted debugger grants after upgrading if the debugger is installed.


## Local development exception for terminal legacy attempts

For a local development database with explicit approval to remove historical
extractions, the operator may archive individually named terminal Standard or
Direct OpenAI attempts whose charges remain unverified. The exception is off
by default. It never applies to document extraction reservations or active work.

Place a restricted JSON manifest outside Git with `development_database` set
to the exact target database and an `attempts` array. Each item contains only
`work_unit_id`, `run_id`, `provider_started_at` and `request_sha256`, using the
same attempt bindings as the settlement manifest. Take and restore-test the
backup before running the cutover. Prefer migrating a restored copy and
retaining the original local database until the replacement is verified.

```sh
POWERFORGE_DEV_CUTOVER_DATABASE="$VERIFIED_DATABASE" \
  alembic -c database/alembic.ini \
  -x extraction_cutover="$VERIFIED_DATABASE" \
  -x extraction_dev_unverified_legacy="$RESTRICTED_UNKNOWN_MANIFEST" \
  upgrade 65_0027_stage_models
```

Approved attempts are archived with status `UNKNOWN` and their available
original metadata in `extraction_legacy_cutover_unknown`. The migration
does not insert settlement rows for these attempts.
The manifest must match the database and each attempt exactly. Unlisted
attempts and active or unsettled current work still block the migration.
The development setting belongs only to the one-time migration invocation.

## Extraction v1 version cutover

For an existing database at `65_0027_stage_models`, finish or cancel active
extraction runs and let recovery settle all outstanding provider exposure
before stopping the existing API and extraction workers. Verify the backup
and rehearse `alembic upgrade 65_0028_extraction_versions` on a restored copy.
The migration refuses active or unsettled extraction work. It retains the
existing runs, receipts, ledger and authorization history. Deploy the matching
API, web and worker images together after the migration. Previously issued
previews need a fresh review before a new launch. Rollback after a completed
migration requires restoring the matching pre-version snapshot.

## AI classification retirement

Before upgrading from `65_0028_extraction_versions` to `65_0029_document_types`,
stop the old API and classification publishers, and confirm any executing
classification calls have drained. A retired queue may contain scheduled or
reserved classifier messages. Discard only the retired `document_classification`
queue deliveries after stopping the old consumers. Preserve other queues and
Redis data.

Back up the database and rehearse the upgrade on a restored copy. This migration
removes AI attempts, predictions and acceptance provenance. It retains the
stored revision document type, equipment metadata, document and processing
records, and extraction results. `decision_revision` is renamed to
`metadata_revision` with its value intact. The migration is transactional.
If the old classifier has pending or running records, verify that its workers
and provider calls have drained, then run the upgrade with
`alembic -x document_type_retirement=<database-name> upgrade 65_0029_document_types`
using the configured database name. Fresh and drained databases need no
argument.

Restoring the pre-cutover database backup is the rollback after a successful
upgrade. The new API requires the new schema. Start the API, web, document
worker and extraction worker services from the same release.
