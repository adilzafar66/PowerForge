# PowerForge Design Reference v2 — Codex implementation handoff

**Target:** `apps/web/design-reference/v2/`  
**Implementation scope:** Phase 6R Documents workflow refinement and the integration of the approved v2 design reference.  
**Status:** Implementation instructions; this file is not a claim that production changes are complete.

## 1. Objective and authority

Implement the approved Documents register, document inspector and document viewer interactions described in [README.md](README.md) §§8–10, using the accompanying v2 HTML prototypes as the primary visual acceptance reference. Keep the existing shared design system and unaffected workspace designs intact. The v2 package is an application-wide reference; this handoff does **not** authorize a general application redesign or rebuilding previously implemented workspaces.

- Match the prototypes' visual hierarchy, order, dimensions, spacing, controls, states and colors. Do not independently simplify, restyle, move, add or remove approved UI. Preserve the production font family.
- Use the repository at implementation time as the source of truth for actual routing, data, authorization, API contracts and engineering semantics. Reuse its React/Next.js architecture, UI primitives, query infrastructure, jobs and persistence. Choose implementation details freely where visual/interaction intent remains intact.
- Prefer existing capabilities and narrowly scoped changes. If a real functional or accessibility limitation requires a visible deviation, minimize it, document the reason and identify any remaining gap; do not simulate a successful production outcome.
- Do not port vanilla demo scripts, fixture data, localStorage extraction simulations, timers, fake progress, arbitrary example capacities, static drawings or cross-file links into production. Demo controls such as Advance demo, simulated failures and Reset examples have no production equivalent.

The permanent specifications are in README.md. This handoff adds integration decisions, source investigation, required checks and completion criteria. Do not revive legacy release-note instructions that conflict with the approved v2 design.

## 2. Baseline and source audit

Use the current Phase 6R working branch, not an assumed version of `main`. The source investigation used `codex/phase-6r-extraction-performance` at commit [`9381a3e`](https://github.com/adilzafar66/PowerForge/tree/9381a3e50a248f9d12b570217f46a7944fb8d67d) (`Record F1-C8 final live extraction validation`). Recheck the actual branch head and working tree before implementation; the following are navigation anchors, not frozen API definitions.

| Area | Starting point |
| --- | --- |
| Existing design references | `apps/web/design-reference/v1/`; approved v2 HTML and README in the new reference directory |
| Shared styling / components | `apps/web/src/components/ui/`, application theme/tokens, existing accessible controls and query provider |
| Document viewer | `apps/web/src/components/document-viewer.tsx` |
| Document extraction summary | `apps/web/src/components/document-extraction-panel.tsx`; trace its parent register, inspector, dialogs and operation controls |
| Evidence browser / history | `apps/web/src/components/extraction-evidence-panel.tsx`, `extraction-run-history.tsx` |
| Operation and source client | `apps/web/src/lib/extraction-operations.ts` |
| Run/evidence client | `apps/web/src/lib/extraction.ts` |
| Backend run detail/actions | `services/api/src/powerforge_api/routers/extraction.py`, `services/api/src/powerforge_api/services/extraction_service.py` |
| Coordinator / operation scheduling | `packages/extraction/src/powerforge_extraction/orchestration.py`, `operations.py`, `operation_models.py`, `operation_plan.py` |
| Existing operation integration tests | `tests/test_extraction_operations.py` |
| Production visual fixtures | `apps/web/visual/` — inspect actual fixtures and update affected scenarios |

Trace the actual document routes, query keys, polling, operation/run relationships, latest-result selection, source artifact URLs and retry/cancel handlers before editing. Inspect current registry and data contracts for ownership, origin, assertion identity, pagination, stage outcomes and source evidence. Do not infer them from old screenshots. Verify all cited paths at the implementation head; the baseline is not an independent audit of every frontend component or runtime behavior.

## 3. Scope and delivery sequence

Perform the work in independently reviewable slices. Keep changes local to the Documents workflow except for necessary shared-component reuse or correctness fixes.

| Slice | Deliverable |
| --- | --- |
| A — Reference integration | Assemble the complete v2 reference, reconcile gallery/preview/QA paths and establish visual targets |
| B — Register and inspector | Extraction coverage, filter, bulk selection, compact AI Extraction state, inline document/batch actions |
| C — Shared start dialog | One single-screen extraction launch from all entry points, including viewer; server preview/consent and mode handling |
| D — Run Logs and operation control | Unified active and historical cards, inline progress/recovery, correctly scoped cancellation, remove operation modal |
| E — Evidence viewer | Toolbar/sidebar hierarchy, scoped search and counts, compact attributes, source navigation and preserved context |
| F — Verification | Functional regressions, visual comparison, accessibility, integration/contract tests and documentation of any necessary deviations |

The slices are an implementation organization, not new product milestones. Preserve existing source upload/reuse, metadata and classification workflows, revision context, document processing and lifecycle actions. Remove obsolete user-facing operation/wizard controls only after the replacement paths are available. Retain internal operation architecture, supported OCR/preparation mechanisms, provider safeguards, diagnostics and debugger. Do not expand into entity resolution, topology inference, reconciliation, engineer approval, spreadsheet ingestion, page-relevance optimization or a new extraction architecture. No registry redesign, prompt/provider changes, database reset, migration of historical extraction data or destructive cleanup is authorized merely by this UI handoff. If a targeted schema/API change is genuinely required, follow the current project migration policy and document its rationale separately.

## 4. Implementation details by area

### 4.1 Register and inspector

Use actual run/source coverage and operation state, not mock counts. Keep completed selected-page runs distinct from partial failures. Where the latest attempted run differs from the latest usable result, identify which run supplies status, coverage and counts. Do not combine unrelated runs into an implied document-wide result. Account for successful no-equipment pages and legitimate stage skips. The register's AI extraction status filter belongs inside existing Filters; update issue handling only to reflect meaningful actual extraction errors.

Bulk selection tracks stable revision-document IDs across filtering. Keep row selection separate from checkbox selection, support visible eligible/mixed state and explicit all-eligible selection. Show hidden and ineligible selections, explain exclusions in the start dialog, and clear incompatible context on revision changes. Revalidate before submission. The server remains authoritative for eligibility and actual scope.

Render a reusable, state-dependent AI Extraction summary. It must cover pre-admission operations and current runs, previous usable results, no runs, queued/preparing, running, complete, partial, failed, cancelled and blocked states. Remove independent Engineering/Tables sections and saved-operation controls from the normal workflow. Link View results to the correct document/run source; Run Logs should open the corresponding viewer tab. Do not replace prior usable results with empty placeholders solely because a new operation starts or fails. In the register show compact summaries for active batches with explicit Cancel batch; do not duplicate every document's technical run details there.

### 4.2 Shared extraction dialog

Create or refactor one reusable dialog/controller that can be opened in the register, inspector and viewer without navigating the viewer away to the Documents register. Re-extract from a historical run supplies its original page selection and required source context. Keep document identities, pinned/compatible processing sources, selected page lists and mode explicit. If a historical source is unavailable or a selection no longer valid, report it rather than silently substituting current artifacts.

Reuse the existing source discovery, preview and start flow in `extraction-operations.ts`. At the inspected baseline the client exposes `getOperationSources` (verify exact exported name), `previewExtractionOperation`, `startExtractionOperation`, `OperationSelection`, and `ExtractionMode` (`ensure` / `reextract`). Selection includes revision-document ID, processing-run ID, pages and internal force-OCR pages; ordinary UI should not offer force OCR. The preview exposes per-document/operation limits, source availability/reuse, planned work and review validity. Use server-provided values. The illustrative 50/150/20 limits in the HTML are not production constants.

Parse/validate page ranges using existing utilities where applicable. An explicit All pages selection that exceeds limits must show validation and require a valid selection, not silently take the first N pages. If defaults are limited, disclose that fact. Refresh preview when selection, source, mode or expiry changes. Guard against stale preview responses and duplicate clicks. Preserve review hash, expiry, request key/idempotency, external processing consent and server-side revalidation. Do not bypass the approved operation launch by calling direct run creation. Report ambiguous submission outcomes safely using the existing request receipt/recovery mechanism.

### 4.3 Run Logs and recovery

Replace normal user-facing operation monitor with a unified Run Logs view and inline inspector progress. Use operation items for pre-admission state, and authoritative child run/work-unit outcomes for stage counters. Correlate by stable IDs. A retrying run must not appear as both an active card and a duplicate previous run. When an operation terminates without a run, represent its real preparation/blocked/cancelled outcome without inventing an extraction ID. Preserve correct historical scope and result selection. Use View results when the result is inspectable, including successful empty outcomes where the API supports them; do not imply unavailable data exists.

Provide a single prominent Retry action for eligible unsuccessful work, with Re-extract under Run details. Re-extract is always an explicit new operation, never an automatic retry fallback. Keep the viewer's Run extraction toolbar label fixed and disable it while the document's operation is active or unavailable. Normal recovery actions do not require the user to select work-unit stages. Use the existing confirmation primitive and surface actual scope and cost/unknown-outcome warnings when required.

### 4.4 Evidence browser and context

Use the actual v2 viewer hierarchy, including toolbar Equipment/Run Logs, one heading with caption and count on its own line, page-scope switch above search and Filters beside search. Remove duplicate Document details view; preserve document metadata in the register inspector. Keep canvas, thumbnails, page jump, zoom/fit, pan, sidebar resize/collapse and keyboard handling.

Implement observation drill-down with compact assertions and progressive disclosure. Group by equipment type and registry attribute identity, not display-string equality or inferred asset identity. Keep multiple conditional/disposition-specific assertions separately selectable. Preserve shared/uncertain/unassigned ownership, exact source expressions, normalization state, inferred/calculated origin, inputs/rationale, and evidence/corroboration information. Never drop unassigned assertions just because the equipment list is grouped. No canonical mutation or verification controls in this view.

Query within the selected run and page scope; use appropriate server-side paging/search/filtering and deterministic stable identities. Calculate the equipment total without counting the unassigned collection, and attribute totals as distinct assertion IDs across matching observations and unassigned claims. Counts must not change merely because another result page is loaded; do not count shared claims twice or conflate matched text with all attributes belonging to a matching observation. Check whether existing queries can return exact filtered totals and distinct counts at scale. If not, investigate an efficient narrow read-side aggregate or report the limitation; do not load an unbounded client-side dataset or display loaded-page counts as global totals.

Preserve selected evidence, search, scope, filters, expanded categories, loaded-page position, list scroll, independent tab scroll, page, zoom and pan across Equipment/Run Logs and back-to-list transitions. Explicit run selection resets incompatible observation state and binds the historical source. Use existing route/deep-link integration; reject stale cross-run IDs. Keep page-only/approximate evidence honest. Transform actual stored region coordinates to the rendered pinned artifact, not to the latest page or mock drawing. Do not change the extraction/evidence resolver merely to make visual highlights look more precise.

## 5. Backend integration — reuse first, verify targeted gaps

The approved UI intentionally hides execution mechanics. The frontend conveys user intent and renders server-authoritative capabilities. It must not become an orchestration engine.

### 5.1 Existing capabilities

The inspected baseline has the following relevant mechanisms. Verify actual request schemas, authorization and eligibility at implementation head.

| Intent | Existing mechanism |
| --- | --- |
| Start / fresh re-extraction | Reviewed operation selection with `ensure` or `reextract` mode, explicit pages, source, consent and request key |
| Active document run cancellation | `POST .../runs/{run_id}/cancel`; run detail advertises `can_cancel` |
| Whole-batch cancellation | `POST .../operations/{operation_id}/cancel`; operation-wide scope |
| Existing extraction run retry | `POST .../runs/{run_id}/retry`; coordinator determines eligible work, dependencies and attempt rules |
| Operation-specific recovery | `POST .../operations/{operation_id}/retry`; revision-document ID, step/expected attempt information or a page/stage retry target |
| Operation state | Detail/recent operation queries; item layout/extraction state, progress, retry targets and availability |

Baseline source links: [run routes](https://github.com/adilzafar66/PowerForge/blob/9381a3e50a248f9d12b570217f46a7944fb8d67d/services/api/src/powerforge_api/routers/extraction.py), [operation client](https://github.com/adilzafar66/PowerForge/blob/9381a3e50a248f9d12b570217f46a7944fb8d67d/apps/web/src/lib/extraction-operations.ts), [coordinator](https://github.com/adilzafar66/PowerForge/blob/9381a3e50a248f9d12b570217f46a7944fb8d67d/packages/extraction/src/powerforge_extraction/orchestration.py), [operation scheduling](https://github.com/adilzafar66/PowerForge/blob/9381a3e50a248f9d12b570217f46a7944fb8d67d/packages/extraction/src/powerforge_extraction/operations.py). The existing backend also distinguishes newly owned child runs from compatible pre-existing runs returned by ensure. Do not assume every operation owns every associated run.

### 5.2 Individual cancellation before admission

The run-level endpoint can cancel a pending/running extraction run after it exists; the operation scheduler currently uses an operation-wide cancellation flag and skips admission when a child extraction run already exists. This alone is not a complete document-scoped cancellation mechanism for queued/preparing items without a run. The approved UI promises cancellation of **only the selected document** at every active stage, including within a batch.

First verify current support, ownership and sharing semantics. If no suitable item-level action exists, add the smallest safe document-scoped capability: record and enforce the cancellation on the operation item; prevent future layout/extraction admission and publication of cancelled extraction work as appropriate; preserve compatible shared source preparation and unrelated/shared runs; handle active owned children through existing coordinator cancellation. An already-dispatched provider call may finish or incur cost; do not promise instantaneous interruption. The operation must continue other documents and settle the cancelled item's status correctly. Handle repeated requests, races with source preparation/admission, stale client state, lock ordering, read-only/source authorization and persisted recovery after process restart. Verify individual cancellation and batch cancellation separately. Do not implement this by cancelling the whole operation or removing a document from the revision.

### 5.3 Unified Retry across preparation and extraction failures

For a failed or partial extraction run, prefer the existing run-level retry where it is compatible with operation ownership, capacity and state; preserve successful recognition and attribute stages, pinned configuration/sources, attempt limits and audit. Source preparation failures may occur before run creation. Inspect the operation-level recovery API for an appropriate document-specific retry/resume path; reuse it if sufficient. Only if required, introduce a minimal server-side intent-level action/eligibility aggregation that selects the appropriate eligible recovery work. A thin client adapter may route a clearly classified server capability to its endpoint, but must not reconstruct the dependency graph, choose failed stages independently, or loop over stale targets in a way that defeats concurrency/attempt guards.

The backend must decide eligibility at action time; a capability flag or preview is not authorization. Respect unknown provider outcomes and acknowledgement requirements; surface rejected retries and current state. Completed/cancelled immutable run history must not be mutated by an unsupported retry. If eligible recovery is exhausted/unavailable, explain and allow the user to explicitly launch a new run. Never silently use `reextract` in place of Retry. Treat the prototype's successful preparation recovery and pre-admission cancellation as intended interaction targets, not evidence that these backend capabilities already exist end-to-end.

## 6. Engineering and security regression boundaries

The shared requirements in README §§6 and 11 remain binding. In particular:

- Preserve Phase 6R page-level recognition/attribute extraction, source preparation/reuse, registry-only mapping, exact audit/pinned source bindings, admission and publication safeguards. Do not weaken evidence or schema checks, retry policy, capacity limits, provider consent or revision/document access to match a fixture.
- Maintain canonical model atomicity, exact decimals, units/enums/information states, managed terminal rules, topology soft-removal/restoration and inheritance. Do not touch unrelated domain services for visual changes.
- Preserve project number immutability, separate project/initial revision creation outcomes, authorized lifecycle transitions and revision activation/carry-forward semantics. Manual system frequency/phase count remain manual-only. Distinguish actual metadata edit policy from model mutability. Check unaffected workspace behavior without rebuilding it.
- Treat all API-derived text, source expressions, filenames and diagnostics as untrusted display data; use safe rendering and existing access controls. Keep technical/audit data within authorized context.

## 7. Verification and acceptance

Use the repository's established test/lint/typecheck/build commands; discover them from project configuration. Add or update focused unit, component, browser and backend integration tests where relevant. Use isolated test data and mocked/fake providers; no paid live extraction, external upload or development DB reset is required or authorized by this UI task.

### Functional test matrix

| Area | Required coverage |
| --- | --- |
| Register | Intentional subset vs partial failure; no results vs failed results; extraction filtering, issue view, classification review; hidden/removed/ineligible selection, mixed checkbox, revision switch |
| Launch | All three entry points; single-page and ranges; all-pages limit error; mode/source binding; stale/expired preview; consent; idempotency and failed/ambiguous submit |
| Active state | Queued/preparing without run; recognition/attribute counters; successful no-equipment and skipped attributes; completion/partial/failed/blocked/cancelled; prior results remain labelled and available |
| Retry | Stage 2 failure preserves Stage 1 and completed attributes; recognition failure recovers dependencies; preparation failure before run; unavailable/exhausted retry; unknown outcome acknowledgement; no new run for ordinary retry |
| Cancellation | Single queued/preparing/admitted item in multi-document operation; other documents continue; shared/reused child ownership; entire batch; duplicate requests, cancellation/admission race, result preservation and read-only rejection |
| Run Logs | One active card, no duplicate retry entry, truthful terminal pre-run failure record; previous/current pinned results; empty success; editable prefilled re-extraction; stable toolbar label and disabled active state |
| Evidence | Exact filtered totals across pagination; shared assertion deduplication; unassigned excluded from equipment count; zero matches; tag/attribute search; conditional values, origin/ownership/normalization and evidence disclosure |
| Navigation | Page jump, zoom/pan/fit, reported region/fragment navigation, page-only evidence, correct historical image; sidebar resizing/collapse; tab switches preserve independent scroll, filters, selection and canvas; explicit new run selection resets incompatible state |
| Async and accessibility | Initial/refetch errors, draft protection, stale responses, pending actions, permissions, keyboard controls, focus trap/return, contrast, responsive layout, reduced motion |
| Regression | Existing document upload/reuse/download, processing/classification retry, metadata, remove/restore, project/revision navigation, canonical Equipment/Topology editing safeguards; debugger remains available and unaffected |

### Visual and reference acceptance

Compare real rendered screens with the final v2 HTML across representative desktop/narrow viewports, including register/inspector, extraction dialog, batch progress, Equipment browser/detail, Run Logs active/partial/complete, errors and read-only states. Use matching fixtures and normalized viewport/zoom. Verify hierarchy, control placement and counts, spacing, color, typography, table density, dropdown option states and sidebar width; the production font family stays unchanged. Do not copy fixture outcomes to make screenshots pass. Test keyboard behavior independently of pixel comparison.

The approved Documents prototypes were previously exercised in isolated Chromium simulations; true local cross-file navigation and shared browser storage were not independently verified. Confirm gallery and linked prototypes on a real common local HTTP origin, and separately exercise production route/query/cache synchronization with actual test APIs. Prototype tests are not evidence that production orchestration or permissions pass.

## 8. Reference package integration and documentation

Keep `apps/web/design-reference/v1/` as a historical baseline. Assemble the new `v2/` directory from the current v1 inventory and the final approved Documents/evidence HTML. Preserve all unaffected prototypes and shared assets unless a verified path/version-label adjustment is needed. Do not blindly copy stale Documents previews, gallery copy, tests or references to retired design-spec/release-note files.

- Include README.md and this CODEX_HANDOFF.md. If maintaining CHANGELOG.md, keep it a concise final v1→v2 design delta, not a sequence of review revisions. Do not repeat the design specification in historical notes.
- Keep the gallery, relative links, `prototypes/`, `design-tokens.css`, `assets/`, `previews/` and `qa/` coherent. Update affected title/version labels to v2, preserve unchanged visual designs and regenerate stale Documents/viewer screenshots. Update existing QA to the approved interaction model rather than forcing obsolete controls to remain. Verify paths and all gallery navigation; remove broken references to superseded Markdown filenames in v2 only.
- Distinguish source-reference assets from application code. Do not embed mock HTML/JS in the production bundle. Preserve old v1 files rather than rewriting history.

## 9. Completion report

When implementing, report the actual branch/commit and changed files; which existing APIs were reused; whether any narrowly scoped backend/read-side enhancement was required and why; test commands and results; visual comparisons; unresolved limitations or approved deviations; and any remaining manual verification. Explicitly distinguish prototype behavior from production verification. Do not claim Phase 6R overall acceptance, evidence-quality closure, or downstream engineering completion based on this UI work. The user reviews the implementation and any scope expansion before final acceptance.
