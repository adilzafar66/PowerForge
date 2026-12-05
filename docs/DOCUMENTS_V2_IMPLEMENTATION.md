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

## Production correction review

The correction separates three server-owned facts in the revision document status projection: active execution IDs, the latest attempt by creation order, and the effective result. Run Logs excludes active IDs from finished history and loads an older active run even when it is off the current history page. A successful empty run is selectable and has its own pinned sources. It can be the effective result after a later failure. The most recent populated result is linked separately when an empty result is effective.

Equipment search selects matching observations within the run and page scope. Attribute filters determine which assertions are shown inside those observations. The distinct assertion total uses the same scope and includes matching claims in the virtual unassigned group. Shared claims count once globally and remain visible under each applicable observation. These counts are computed before pagination.

The existing document cancellation endpoint can detach a reused active run from the observing operation. The batch endpoint also detaches its reused active items. Detachment frees the observing operation's slot, leaves the owner and published results intact, and prevents later shared progress from changing the cancelled item or making it retryable. The shared run remains subject to its owning execution and global limits.

Bulk launch refreshes the status of every checked document, including hidden ones. An unavailable or ineligible status is an exclusion with a reason. The source picker, server preview and its consent binding receive only the remaining IDs. The inspector distinguishes requested-page and document-page coverage. The viewer shows previous-result context and places assertion provenance, finished-stage counters and technical diagnostics under their respective disclosures.

This correction is additive to the existing status API and uses the already migrated per-document cancellation field. It requires coordinated API, extraction worker and web updates, with no new database revision. The recent operation window remains bounded. The Run Logs fallback for an older active run uses its existing authenticated run-detail endpoint. Direct links to pinned evidence remain available independently of the transient search view.

The correction passed the seven backend suites listed above on a disposable head PostgreSQL database (310 passed). Three prior-head cutover tests were skipped because this correction does not change the schema and the tests require a separately migrated database. The web suite passed all 369 tests across 29 files. Ruff, ESLint, TypeScript and the production build passed. The unmodified prototype QA passed all 25 tests. The production browser harness used the built Next.js app and isolated synthetic API fixtures and passed all 16 captures at 1440 and 390 pixels. The browser exercised register-to-viewer navigation, scope and pagination, evidence selection and reloading, query context across tabs, stage counter disclosure and read-only behavior. Representative production captures are under `apps/web/.visual-artifacts/documents-v2-corrected/baseline/`.

## Documents v2 visual refinement

- **Equipment sidebar and details.** The viewer uses the shared segmented control for both tab navigation and page scope. The equipment heading and scoped totals remain above the scrollable detail area. Observation details pair the Back and Locate actions, show compact divided attribute rows, and expand selected assertions in place. Region navigation, exact source expressions, evidence context, corroboration, calculations, conditions and proposed ownership remain tied to the selected assertion. The existing sidebar collapse control and row navigation chevrons keep their production appearance.
- **Start extraction.** Increased spacing, refined the review summary, and clarified automatic preparation, conditional attribute extraction, usage-dependent cost, and consent for page images and engineering context. Kept the existing overlay, close button, radios and focus treatment, page input typography, document metadata, and authorization box and checkbox. Preview, admission limits, consent binding and submission behavior are the existing implementations.
- **Run Logs and inspector.** Both use the same extraction status chip, date/time convention and progress data. Logs show failed-page notices, elapsed time from the recorded run start and finish, and the existing aggregate USD cost estimate when available. Validation counts combine recorded Stage 2 responses, including attempts that were retried. Counts are labelled as recorded-only when some attempts lack them. Identifiers wrap and remain selectable in Technical details. The standalone debugger and diagnostic APIs retain per-attempt information. The sole backend addition projects the owning operation ID through the existing scoped run-detail API.
- **Shared UI.** Consolidated segmented controls, sidebar headings, disclosure styling and key-value rows. Shared consumers include the Projects and Revisions filters, Engineering Model lifecycle controls, and the document metadata and classification sections. The separate revisions pill presentation and the left-aligned inspector metadata layout remain supported. The production font and approved reference files were preserved.

Production and reference screens were captured at 1440 and 390 pixels and compared at equivalent workflows. The fixture data, production font, application shell and additional recorded engineering data account for remaining visual differences. The production inspector keeps its existing overlay and extra document actions. Run details can be longer than the prototype when aggregate metrics are available. Browser verification used the built application and synthetic HTTP fixtures. The backend suite separately exercised real API responses against disposable PostgreSQL.

Verification reused the commands in section F. The backend reported 310 passed and three prior-head cutover skips. The frontend reported 369 passed across 29 files. Ruff, ESLint, TypeScript and the production build passed. All 25 approved prototype QA tests and 28 Documents production browser captures passed. A second browser suite passed 125 captures covering the shared consumers, including Projects, Revisions and Engineering Model. Labeled comparisons are in `apps/web/.visual-artifacts/documents-v2-refinement-verified/comparisons/`.

## Attribute presentation refinement

The Documents viewer now displays the recorded normalized value and unit first, followed by the proposed value and then the source expression. The expanded row preserves the original expression. Single rows reveal the condition under Attribute details. Groups name the attribute once and show each assertion's value, condition, and qualifiers in a separate selectable row. Grouping uses the assertions in the current evidence view and preserves its pagination.

Evidence navigation and classification data retain their existing bindings. The expanded view shows the evidence context, the verification disclaimer, and an amber warning for a recorded source-value mismatch. Attribute details retain engineering information such as disposition, condition, ownership, calculation inputs, and competing claims. Diagnostic metadata remains available through the existing API and Extraction Debugger.

The production browser fixture exercises distinct assertions with identical values, a long unresolved value, conditional and derived attributes, independent region selection, source mismatch, and unassigned ownership at 1440 and 390 pixels. Captures are in `apps/web/.visual-artifacts/attribute-refinement-final/baseline/`.
