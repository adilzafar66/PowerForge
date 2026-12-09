# Equipment assembly relationships verification

## Implementation checkpoints

- **A** `434f299` adds the recognition provider fields, canonical relationship validation, the exact new instruction paragraph and admission regressions. See `recognition.py`, `recognition_admission.py`, and the [schema snapshot](../../docs/specs/phase-6r-equipment-recognition-schema.json).
- **B** `19f6d04` integrates the existing recognition publication and audit pipeline, versioned Stage 2 handoff, signed evidence API and Extraction Debugger. Migration `6r_0014s_assembly` extends evidence roles and verifies original bindings, canonical relationships and publication in PostgreSQL.
- **C** `27ad986` adds the parent assembly section, same-run parent navigation and an independent evidence carousel in the existing Documents viewer. The test fixtures exercise tagged parents, unresolved references and missing parent information.
- **D** records the offline regression and browser results, active specifications, screenshots and live evaluation review cases.

## Contracts and persistence

The Stage 1 response requires `type`, `tag`, `type_locations`, `tag_locations`, `parent_row`, `parent_tag` and `parent_locations` for each observation. The canonical occurrence contains the server-owned `local_ref`, `registry_type`, `tag`, `evidence`, `parent_ref` and `parent_tag`. A child has at most one immediate parent. Recovery clears invalid references or unsupported tags, and clears only the edges within a cycle. It retains the equipment occurrences and the exact original provider output. Structurally usable REGION or PAGE evidence is required for the admitted relationship. The model still judges its engineering meaning. Parent evidence uses spare capacity within the established 12-locator budget per occurrence. Type/tag decisions keep priority.

The immutable result remains the sole parent relationship record. There is no duplicate persisted parent edge and no new topology field. Publication persists the association's evidence with role `PARENT` against the same page/image binding used for the occurrence. The Documents API resolves a parent candidate through the exact recognition work unit, run and page. Reported parent tags stay unresolved. PostgreSQL rejects foreign endpoints, cycles and admitted relationships without supporting evidence. The Debugger reads canonical parent refs, reported tags, association evidence and bounded rejection diagnostics.

Stage 2 receives `parent_ref` and `parent_tag` alongside existing equipment context from the exact committed prerequisite. Its instruction bytes and provider response schema remain unchanged. The offline wire-capture test verifies both parent forms and receipt binding, with two requests total.

## Resources and deployment

Recognition now uses `equipment-recognition-v2`, `recognition-admission-v2` and `recognition-publication-v2`. The recognition image projection and `responses-body-v1` digest stay in use. Stage 2 input is `attribute-page-image-v2`, with the existing `attribute-engineering-v4` and `attribute-assertions-v1`. The combined execution identity changes automatically. A byte comparison against `9c6f254` verified the only Stage 1 wording change was the added paragraph and that the Stage 2 prompt and appended Stage 1 catalog retained their exact bytes.

Apply the additive migration and deploy the API, extraction worker, extraction control worker and web together. Update the standalone Extraction Debugger backend and frontend from the same revision. Finish or explicitly abandon work pinned to superseded resources before deploying. New runs use the new pins. Existing completed results stay readable and have no backfilled relationships. No database reset, storage cleanup, working-environment migration or production deployment was performed.

## Verification

- Milestone A contract, profile and transport suites passed **147 tests**. Milestone B’s disposable PostgreSQL suite passed **325 tests**. The targeted PostgreSQL migration, signed evidence and publication-guard run passed **30 tests**.
- The final core extraction and native-source selection passed **379 tests** in a fresh database. Four earlier failures occurred while suites shared one disposable database and did not reproduce in the fresh run. The final **149-test** contract and profile rerun covered an additional boundary regression. When both identity roles need placeholders, an over-budget parent proposal is rejected without invalidating the occurrence.
- The Documents viewer suite passed **28 tests**. The full web unit suite passed **373 tests**. Frontend lint, TypeScript and Next.js production build passed. The Extraction Debugger passed **15 tests**, TypeScript and Vite production build.
- The existing browser suite passed **26 captures** at 1440 px and 390 px with synthetic API fixtures. I inspected both the highlighted assembly evidence and the unresolved parent state. [Desktop evidence](assembly-screenshots/equipment-assembly-evidence-1440.png) · [Mobile unresolved parent](assembly-screenshots/equipment-assembly-unresolved-390.png)
- OCR and source enrichment passed **36 tests** on disposable PostgreSQL, Redis and MinIO, using the packaged Tesseract binary in network-disabled containers. The isolated worker suite returned 9 passes, 2 opt-in benchmark skips and one timeout in the global concurrency test. That test passed alone on a fresh database and Redis namespace. No concurrency configuration or logic changed.

## Live review

The [source-reviewed preflight](ASSEMBLY-RELATIONSHIPS-PREFLIGHT.md) freezes 12 pages and 35 targeted membership opportunities, including identical untagged breakers and a continuation sheet. It records negative controls, missing case coverage, thresholds and a proposed maximum of 24 paid calls. No live calls were made. Offline results establish contract, storage and interaction behavior. They do not establish model accuracy, live provider acceptance or overall Phase 6R engineering acceptance.

The subsequent [authorized live evaluation](assembly/REPORT.md) verified provider integration and fell short on relationship precision, recall, evidence quality and downstream ownership.

Assembly membership is separate from Phase 8 connectivity and does not cause attribute inheritance or cross-page reconciliation.
