# Equipment assembly relationships verification

> The first five sections record the original assembly implementation and evaluation. The [follow-up correction](#follow-up-correction) describes the current behavior: parent relationships can be published without association evidence.

## Implementation checkpoints (historical)

- **A** `434f299` adds the recognition provider fields, canonical relationship validation, the exact new instruction paragraph and admission regressions. See `recognition.py`, `recognition_admission.py`, and the [schema snapshot](../../docs/specs/phase-6r-equipment-recognition-schema.json).
- **B** `19f6d04` integrates the existing recognition publication and audit pipeline, versioned Stage 2 handoff, signed evidence API and Extraction Debugger. Migration `6r_0014s_assembly` extends evidence roles and verifies original bindings, canonical relationships and publication in PostgreSQL.
- **C** `27ad986` adds the parent assembly section, same-run parent navigation and an independent evidence carousel in the existing Documents viewer. The test fixtures exercise tagged parents, unresolved references and missing parent information.
- **D** records the offline regression and browser results, active specifications, screenshots and live evaluation review cases.

## Contracts and persistence (historical)

The Stage 1 response requires `type`, `tag`, `type_locations`, `tag_locations`, `parent_row`, `parent_tag` and `parent_locations` for each observation. The canonical occurrence contains the server-owned `local_ref`, `registry_type`, `tag`, `evidence`, `parent_ref` and `parent_tag`. A child has at most one immediate parent. Recovery clears invalid references or unsupported tags, and clears only the edges within a cycle. It retains the equipment occurrences and the exact original provider output. The original admission policy required structurally usable REGION or PAGE evidence for a relationship. The model still judges its engineering meaning. Parent evidence uses spare capacity within the established 12-locator budget per occurrence. Type/tag decisions keep priority.

The immutable result remains the sole parent relationship record. There is no duplicate persisted parent edge and no new topology field. Publication persists the association's evidence with role `PARENT` against the same page/image binding used for the occurrence. The Documents API resolves a parent candidate through the exact recognition work unit, run and page. Reported parent tags stay unresolved. The original PostgreSQL guard rejected foreign endpoints, cycles and relationships without supporting evidence. The Debugger reads canonical parent refs, reported tags, association evidence and bounded rejection diagnostics.

Stage 2 receives `parent_ref` and `parent_tag` alongside existing equipment context from the exact committed prerequisite. Its instruction bytes and provider response schema remain unchanged. The offline wire-capture test verifies both parent forms and receipt binding, with two requests total.

## Resources and deployment (historical)

Recognition now uses `equipment-recognition-v2`, `recognition-admission-v2` and `recognition-publication-v2`. The recognition image projection and `responses-body-v1` digest stay in use. Stage 2 input is `attribute-page-image-v2`, with the existing `attribute-engineering-v4` and `attribute-assertions-v1`. The combined execution identity changes automatically. A byte comparison against `9c6f254` verified the only Stage 1 wording change was the added paragraph and that the Stage 2 prompt and appended Stage 1 catalog retained their exact bytes.

Apply the additive migration and deploy the API, extraction worker, extraction control worker and web together. Update the standalone Extraction Debugger backend and frontend from the same revision. Finish or explicitly abandon work pinned to superseded resources before deploying. New runs use the new pins. Existing completed results stay readable and have no backfilled relationships. No database reset, storage cleanup, working-environment migration or production deployment was performed.

## Verification (historical)

- Milestone A contract, profile and transport suites passed **147 tests**. Milestone B’s disposable PostgreSQL suite passed **325 tests**. The targeted PostgreSQL migration, signed evidence and publication-guard run passed **30 tests**.
- The final core extraction and native-source selection passed **379 tests** in a fresh database. Four earlier failures occurred while suites shared one disposable database and did not reproduce in the fresh run. The final **149-test** contract and profile rerun covered an additional boundary regression. When both identity roles need placeholders, an over-budget parent proposal is rejected without invalidating the occurrence.
- The Documents viewer suite passed **28 tests**. The full web unit suite passed **373 tests**. Frontend lint, TypeScript and Next.js production build passed. The Extraction Debugger passed **15 tests**, TypeScript and Vite production build.
- The existing browser suite passed **26 captures** at 1440 px and 390 px with synthetic API fixtures. I inspected both the highlighted assembly evidence and the unresolved parent state. [Desktop evidence](assembly-screenshots/equipment-assembly-evidence-1440.png) · [Mobile unresolved parent](assembly-screenshots/equipment-assembly-unresolved-390.png)
- OCR and source enrichment passed **36 tests** on disposable PostgreSQL, Redis and MinIO, using the packaged Tesseract binary in network-disabled containers. The isolated worker suite returned 9 passes, 2 opt-in benchmark skips and one timeout in the global concurrency test. That test passed alone on a fresh database and Redis namespace. No concurrency configuration or logic changed.

## Live review (historical)

The [source-reviewed preflight](ASSEMBLY-RELATIONSHIPS-PREFLIGHT.md) freezes 12 pages and 35 targeted membership opportunities, including identical untagged breakers and a continuation sheet. It records negative controls, missing case coverage, thresholds and a proposed maximum of 24 paid calls. No live calls were made. Offline results establish contract, storage and interaction behavior. They do not establish model accuracy, live provider acceptance or overall Phase 6R engineering acceptance.

The subsequent [authorized live evaluation](assembly/REPORT.md) verified provider integration and fell short on relationship precision, recall, evidence quality and downstream ownership.

Assembly membership is separate from Phase 8 connectivity and does not cause attribute inheritance or cross-page reconciliation.

## Follow-up correction

The recognition prompt explicitly numbers equipment rows from 1, and the provider schema sets `minimum: 1` on the nullable parent row. The existing local integer, range, endpoint, exclusivity and cycle checks remain authoritative. The prompt now permits a relationship based on document structure or engineering context. A missing, malformed or over-budget locator does not invalidate the relationship. Valid locators are retained, and malformed locator submissions remain visible through bounded diagnostics and the original response audit.

Migration `6r_0014t_parent_evidence` updates the recognition publication guard without rewriting rows. The canonical result format stays at v2, with admission and publication policies advanced to v3. A disposable clone of the earlier assembly campaign had identical row checksums before and after the migration for 66 stage results, 324 candidates, 434 evidence fragments and 48 response audits. The Stage 2 stage manifest matched the frozen live campaign exactly. The API continues to return an empty association-evidence list when no locators are available. The viewer keeps the parent visible and hides evidence controls in that case. The Debugger explicitly reports the absence of association evidence.

The completed campaign retains its original thresholds and scores. Follow-up evaluations will report association evidence quality as informational. No paid provider calls were made for this correction.

Offline checks passed 192 contract, profile, transport and publication tests (17 integration selections skipped), 106 disposable PostgreSQL/API tests (three prior-head cutover cases skipped), 375 web tests, and 15 Debugger frontend tests. The Debugger backend passed 10 tests with the optional MinIO fixture skipped. Python lint/format checks, web lint and production build, and Debugger TypeScript and production build passed.
