# AI engineering extraction

Users start extraction in Documents. The wizard selects processed pages, reviews
source preparation and provider limits, and collects explicit consent. The server
revalidates the expiring review before accepting the operation. Each document has
one extraction run and may share exact, verified source-preparation results.

## Execution

1. Prepare the page locally from the immutable original and analysis image. Keep
   native readings, request OCR when needed or forced, and derive bounded layout
   observations. Unresolved layout retains page context and source readings.
2. Recognize supplied equipment occurrences from one pinned high-detail page
   image. The registry catalog is part of the instructions. Prepared readings
   and layout stay internal to Stage 1. PowerForge assigns page-local occurrence
   IDs and admits approximate region, reported whole-page and unresolved evidence.
3. Extract attributes from the same pinned page using the exact committed
   recognition result. Stage 2 receives the occurrence IDs, supported registry
   types, tags and usable reported locations. A successfully admitted empty
   recognition result records a zero-call Stage 2 skip.
4. Localize Stage 2 citations against the pinned page. Validate applicable
   registry proposals and normalize supported values. Commit stage results,
   candidates and evidence under the worker's lease in one transaction.

The source-processing and provider queues support retry and cancellation through
the original operation. A provider call whose outcome is unknown requires explicit
acknowledgement before retry. Completed recognition stays available when
attribute extraction fails. Publication and retry keep their pinned profile,
source and prerequisite identities.


### Equipment assembly relationships

Stage 1 may report one immediate parent per occurrence. A same-page parent uses a server-resolved occurrence reference. An explicitly reported parent tag with no local reference remains unresolved. Both forms can be published without association evidence. The viewer shows the parent and offers association evidence controls only when usable locations are available. Stage 2 receives the admitted relationship as equipment context while preserving ordinary attribute ownership and evidence rules. The Documents viewer links to the resolved parent and locates membership evidence separately. This relationship describes assembly membership. Phase 8 handles electrical connectivity. Cross-page and cross-document identity and relationship resolution belong to reconciliation.

Deployment requires additive migration `6r_0014t_parent_evidence` after `6r_0014s_assembly` and a coordinated rebuild of the API, extraction worker, and extraction control worker. Rebuild the web application for the parent assembly section and restart the Extraction Debugger after updating its backend and frontend. Let pending runs finish before deploying. Runs pinned to the previous recognition or Stage 2 projection cannot resume with the new resources. Existing published results remain readable. The migration preserves existing records and source artifacts. [Verification report](https://github.com/adilzafar66/PowerForge/blob/782b7d31d32983976e6c8a40ea70abb11eb5e648/evals/phase6r/ASSEMBLY-RELATIONSHIPS-VERIFICATION.md)

## Review

The evidence browser opens one run at a time. Grouping uses equipment observation
IDs and an unassigned bucket, with cursor pagination for groups and members.
If the latest run recognized no equipment, the register marks that outcome and
labels retained candidates with their earlier run.
The run history shows both AI stages, page attempts, pinned source bindings,
diagnostics, and measured usage. Cost requires measured usage and versioned pricing.

The candidate retains raw assertions, proposed keys and enum values, normalized
values where supported, and independent mapping, association and evidence states.
Stage 2 considers required and optional registry attributes for every eligible
equipment occurrence. Extracted attributes retain literal transcription.
Inferred attributes retain a separate value and unit proposal, explanation,
optional basis and optional context citations. They never count as matches to
cited value text. Both origins remain review candidates.
The quality correction also preserves original expressions for derived proposals
and separate presentation labels for raw source facts. Equipment identification
has its own section. Group names follow source order and group summaries count
attributes separately from identification. Likely repeated assertions remain
accessible with their original qualifiers and evidence.
“Matches cited text” describes the cited fragment. Correct row, equipment ownership
and engineering interpretation require independent review.

Exact highlights come from pinned source coordinates. Model-reported regions use
an approximate style. Reported pages and unresolved citations can show the pinned
page without a fabricated highlight. Recognition locations give Stage 2 ownership
context. Stage 2 evidence and source-value support are determined independently.
Artifact URLs are short-lived and scoped to the included revision document.

## Local setup and evaluation

Enable `ENRICHMENT_ENABLED` for local preparation. For development set
`EXTRACTION_USE_FAKE_PROVIDER=true` on the API, extraction worker and scheduler.
Live admission additionally requires `EXTRACTION_EXTERNAL_ENABLED=true`, the
configured model, worker credentials, and consent for the selected sources.
New runs pin the per-request OpenAI timeout from `EXTRACTION_TIMEOUT_SECONDS`,
which defaults to 100 seconds.

Canonical Stage 2 execution requires database revision `6r_0014p_attribute_quality`.
This revision updates the publication guard without rewriting existing records. Coordinate
the API and workers on the same build before admitting new runs. Superseded execution
profiles cannot resume. The earlier [working-environment cutover](EXTRACTION_CUTOVER.md)
documents the one-time cleanup for the architecture transition. Provider and audit-writer
credentials belong on the extraction worker.

From the repository root with the development dependencies installed, run the offline spatial benchmark. The evaluator is outside the extraction-worker package.

```sh
python -m evals.regression.source.spatial_evaluation --corpus evals/regression/source/spatial/corpus.json
```

The dedicated extraction control queue runs reconciliation independently of provider work. Measure readiness-to-claim delay, actual provider overlap, lease renewal and control-queue progress separately from provider latency. See [Phase 6R performance and cost](PHASE6R_PERFORMANCE.md) for the original workloads and thresholds.

- [Canonical recognition specification](specs/phase-6r-equipment-recognition.md)
- [Phase 6R extraction specification and historical Stage 1 design](https://github.com/adilzafar66/PowerForge/blob/782b7d31d32983976e6c8a40ea70abb11eb5e648/docs/specs/phase-6r-extraction-redesign.md)
- [Original Phase 6R publication and API design](https://github.com/adilzafar66/PowerForge/blob/782b7d31d32983976e6c8a40ea70abb11eb5e648/docs/specs/phase-6r-contracts-v1.md)
- [Evaluation protocol](https://github.com/adilzafar66/PowerForge/blob/782b7d31d32983976e6c8a40ea70abb11eb5e648/evals/phase6r/README.md)

### Stage 2 request and result

The single canonical Stage 2 profile sends one high-detail page image plus applicable
registry definitions and the committed Stage 1 occurrence context. Assertions carry
extracted, calculated or inferred provenance and page-local region or whole-page evidence.
Source readings remain internal and can corroborate a claim when available. Review-only
claims retain their original provenance. The three previous input, prompt and output
selectors have been retired. [Stage 2 specification](specs/phase-6r-page-attribute-extraction.md)

## Extraction response audit

Before enabling live extraction, provision a **private, unversioned** audit bucket
with encryption at rest where supported. Use separate worker and operator
credentials. Keep the regular API and document-storage identities scoped away
from the audit bucket. The local Compose stack gives several services MinIO
administrator credentials by default. With those defaults, provision the audit
bucket on a separate S3-compatible endpoint or replace the document-storage
credentials with scoped principals first.

- Set `EXTRACTION_RESPONSE_AUDIT_BUCKET`, `EXTRACTION_RESPONSE_AUDIT_WRITE_ACCESS_KEY`,
  and `EXTRACTION_RESPONSE_AUDIT_WRITE_SECRET_KEY` on the extraction worker.
  Set `EXTRACTION_RESPONSE_AUDIT_ENDPOINT_URL` when the audit bucket uses a
  separate endpoint. The writer needs `s3:GetLifecycleConfiguration`,
  `s3:GetBucketVersioning`, and `s3:PutObject` on the audit prefix. Restrict
  object creation to the worker and operator reads to a separate principal.
- Set `EXTRACTION_RESPONSE_AUDIT_RETENTION_DAYS` consistently on the API and
  workers. It defaults to 30 and is pinned per run. Configure an enabled
  `Expiration.Days` lifecycle rule for each matching `stage1/<days>d/` and `stage2/<days>d/` prefix.
  Keep rules for older prefixes until their objects have expired. The worker
  checks the applicable rule before dispatching either AI stage. An unavailable audit store fails
  the attempt without publishing a result. The same lifecycle expires objects
  left behind by rolled-back or cancelled attempts.
- Grant the operator database role `SELECT` on `extraction_response_audits`
  and `INSERT (work_unit_id)` on `extraction_response_audit_reads`. Give the
  operator storage principal `s3:GetObject` on the audit prefix. Enable
  object-read auditing on the storage service to cover direct operator reads.
  Use individual operator identities so the retrieve journal identifies
  the actor. Keep read credentials out of application containers.

From an operator environment with the extraction worker package installed, set
`EXTRACTION_RESPONSE_AUDIT_DATABASE_URL`, `EXTRACTION_RESPONSE_AUDIT_READ_ACCESS_KEY`
and `EXTRACTION_RESPONSE_AUDIT_READ_SECRET_KEY`, together with the audit bucket
and endpoint. Export an unexpired artifact using the extraction attempt ID:

```bash
python -m extraction_worker.read_response_audit <work-unit-id> <new-private-file>
```

The command verifies length and SHA-256, records the database identity and
timestamp before releasing bytes, and creates the output file with owner-only
permissions. The application enforces expiry at retrieval. Storage lifecycle
deletion follows the provider's schedule. Keep operator exports within the same
confidentiality and retention rules.

Documents shows received, schema-valid and quarantined counts. Quarantined
assertions fail local schema validation and produce no candidates. Valid
assertions can still appear as Unmapped after engineering validation. The API
exposes sanitized details, while the exact provider output text stays in the
audit bucket. Counts and digests remain in immutable history after expiry.

For local operator inspection of retained recognition and attribute responses, see the
[Extraction Debugger](../tools/extraction-debugger/README.md).
