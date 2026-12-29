# Unified extraction cutover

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

The migration rejects an active or unsettled extraction attempt before cleanup.
An exception rolls back the transaction, including any temporary changes to
immutability triggers. A completed cutover cannot recover deleted records by
downgrading. Restore the pre-cutover snapshot with its matching release after
stopping writes and reconciling any subsequent provider charges.
