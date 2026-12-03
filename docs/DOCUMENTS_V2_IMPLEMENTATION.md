# Phase 6R Documents v2 implementation

The approved design is in [Design Reference v2](../apps/web/design-reference/v2/README.md). The implementation uses the existing Documents and document viewer routes. It leaves extraction engineering acceptance at its existing review gate.

## A. Architecture and API audit

The Documents register already used revision-scoped list and status queries, the document inspector, and a Radix-based dialog. The viewer already had a dedicated route, canvas, thumbnail rail, zoom/fit, signed evidence, and URL-scoped run and candidate identities. The extraction coordinator already owned page scheduling, preview validation, idempotent admission, lease fencing, retry eligibility, and attempt budgets.

The audit found no persisted cancellation for one item before admission. The operation API exposed preparation retry and individual stage retry, while run retry already selected all eligible units. The register exposed attempt and effective-result identities without requested-page coverage or published counts. The candidate API had keyset pagination and run-bound group identities, but group count included the unassigned collection and could double-count shared assertions if summed client-side. A viewer without a selected evidence fragment had no run-bound signed image endpoint.

## B. Backend integration

- The additive `6r_0014r_document_cancel` migration persists per-item cancellation. The operation item action uses the revision and operation locks, prevents later admission, and calls the coordinator only for an owned active extraction run. A reused active run or shared preparation remains available to its other consumers. The batch endpoint retains its original scope.
- The operation retry endpoint accepts the document-level `auto` intent. It chooses the applicable existing resume, layout retry or extraction retry path. The coordinator still enforces authorization, eligibility, acknowledgement, dependencies, attempt and call budgets, and operation slots. Retry preserves the existing run ID and successful stages.
- The status and run APIs expose run-specific coverage and counts. Preparation outcomes can appear without a fabricated run ID. The sources projection reports page outcomes, including no eligible equipment, and the original forced-OCR policy for a historical selection.
- The existing candidates endpoint adds origin, ownership and review filters. It computes equipment totals separately from groups, counts distinct assertion IDs, and keeps cursor scope bound to the full query. The existing exact-image signing and integrity check also serves selected run pages without a selected fragment.

## C. Documents register, inspector and dialog

The register preserves document actions and classification. Extraction status and run coverage are separate from each other and are included in Filters and Issues. Selection is keyed by revision-document ID and shows hidden or ineligible documents. The shared dialog uses the existing source selection parser, server preview limits, consent, and idempotency key. All pages submits the full selection for validation. Recovering an ambiguous submission resends the same reviewed request key without creating another intent.

## D. Run Logs and lifecycle

The inspector, active batch summaries, and Run Logs share operation detail queries and scoped confirmation controls. Run Logs distinguish current pre-admission work from finished runs and retain prior usable results. Recovery is separate from Re-extract, which opens the same dialog with the selected pages and source pinned. Technical attempts and diagnostics remain available under disclosure. The old operation monitor and wizard steps were removed from the production workflow.

## E. Viewer and evidence

The viewer retains the existing canvas and query routing. The resizable sidebar has separate Equipment and Run Logs panels. The browser groups page-local observations by registry type, uses server-side search and cursor pagination, and keeps uncertain and unassigned assertions accessible. A selected claim exposes the source expression, condition, value, origin, ownership and corroboration with sequential evidence navigation. Only the selected fragment is fetched. Approximate and page-only evidence retain their existing meanings. Selecting a different run clears incompatible context. Tabs preserve the active run, browse controls, canvas and independent panel scroll.

## F. Verification procedure

Use a disposable PostgreSQL database and the normal Alembic chain. The backend integration tests use in-memory object storage and deterministic providers. The browser harness uses the packaged Next.js application and a synthetic HTTP fixture server. Neither setup can dispatch live provider calls.

```sh
.venv/bin/alembic -c database/alembic.ini upgrade head
RUN_INTEGRATION=1 .venv/bin/pytest -q tests/test_extraction_operations.py tests/test_documents_api.py tests/test_documents_mutations_api.py tests/test_documents_download_api.py tests/test_extraction_stage_contracts.py tests/test_extraction_schema.py tests/test_attribute_schema_cutover.py

cd apps/web
npm run lint
npx tsc --noEmit --incremental false
npm test
NEXT_PUBLIC_API_URL=http://127.0.0.1:4311 API_INTERNAL_URL=http://127.0.0.1:4311 npm run build
VISUAL_EXTRACTION=1 VISUAL_EXTRACTION_OPERATIONS=1 VISUAL_PRODUCTION=1 VISUAL_ARTIFACTS=.visual-artifacts/documents-v2 npm run visual:capture

cd design-reference/v2
python -m pytest qa -q -rxX
```

The local run completed with 308 backend tests passed and three prior-head cutover tests skipped because they require a separately migrated disposable database. Web verification reported 366 tests passed, lint and TypeScript passed, and the production Next.js build succeeded. The separate prototype QA suite reported 25 tests passed. Common-origin browser checks opened the gallery links and navigated from the prototype register to its viewer at both widths. The production build captured 16 verification screenshots and passed its navigation, search scope, distinct count, pagination, signed evidence presentation, tab-context and read-only assertions.

The screenshots use matching desktop and narrow viewport widths for the production and v2 reference screens. Different fixture content and the required production font make pixel equality inappropriate. Visual comparison checks control placement, hierarchy, spacing, responsive behavior and state presentation. Prototype QA remains independent of API verification.

## Deployment and scope

Apply the additive migration before starting the updated API and extraction workers. Existing operation and extraction history requires no cleanup or data conversion. Deployment and paid extraction were outside this implementation.

The operation read API shows a bounded recent history for pre-admission activities. Read-only historical result viewing remains available when its pinned artifacts exist. Re-extraction requires the originally selected processing version to remain available through source discovery. Published engineering results remain read-only and unverified in this workflow.
