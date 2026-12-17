# Phase 6.5 qualification

[Specification and delivery plan](specs/phase-6.5-extraction-routing.md)

## Milestone B — Taxonomy and persistence

**Status** — Implemented for independent review. The Phase 6R baseline is `c2ace73`. The current database head is `65_0016_writable_taxonomy`.

- Added 12 document type enum values. The complete-decision API offers 19 current labels, backed by the 20 registry equipment keys and five BUS subtype hints. Legacy display mappings preserve raw stored keys. The Phase 4 classifier still emits its original 17 document types and retains its request and response contract.
- The metadata PATCH writes all four fields together under the existing project and revision locks and compares the submitted decision revision. Explicit reuse copies the full decision and provenance by default. An override compares the source decision revision. Inheritance copies fields by value and starts a new revision sequence. An unrelated metadata edit leaves the decision intact.
- The migration adds nullable fields for decisions, inspection metadata and new document predictions. PostgreSQL checks equipment selection, scope, tags, and completed same-document prediction references. Existing classification, extraction, evidence and audit rows need no conversion. Phase 4 type-only controls remain for legacy associations until C. They advance the decision revision and are unavailable once a complete decision exists.
- Standard extraction uses the existing profile, prompts, source contracts, provider dispatch, validation and publication. Its schema check now expects the new head. Future rollout requires coordinated API and worker versions. Recovery from a deployed schema change uses a compatible database snapshot and application revision.
- The Direct ownership experiment used temporary PostgreSQL tables. It exercised one owner spanning two bound pages and rejected missing, duplicate, cross-run, wrong-revision, wrong-document and wrong-digest owners, unbound pages and Direct results on Standard plans. The prototype did not exercise the future Direct result trigger, audit or page publication path. Those remain Milestone D gates.

### Disposable verification

PostgreSQL 16.15 ran in an isolated cluster on port 55465. Test files, object storage fixtures and provider responses were synthetic or in memory. The prior-head fixture used the exact `d40b289` checkout. Phase 6R's earlier destructive-transition rehearsals remain tied to their historical runtime and schema.

| Check | Result |
|---|---|
| Fresh migration to `65_0015_classification` | Passed |
| Populated `6r_0014t_parent_evidence` upgrade | Passed. Thirty-five table fingerprints matched over all preexisting columns, including 26 revision associations, 19 predictions, four extraction runs, 27 evidence rows and two response audit rows |
| Backend classification, Documents, inheritance, profile, schema, contract and Standard operations | 399 passed in the main shard. Includes exact request and profile regressions, extraction retry, evidence publication and cancellation |
| Populated upgrade classification and schema follow-up | 29 passed, including Direct temporary schema exercise |
| Debugger exact audit export after upgrade | 2 passed with offline response audits |
| Final decision and parallel test selection | 13 passed, 10 skipped. The additional parallel cases require disposable object storage or explicit benchmark flags. The main shard covered concurrent decision writes, concurrent extraction admission and duplicate delivery |
| Documents frontend | TypeScript and lint passed. 161 tests passed across five files |

The Stage 2 contract and provider request code are identical to the Phase 6R baseline. The new schema is required by the Phase 6.5 runtime. Milestone C owns the classifier output expansion and the atomic classification editor. Live engineering quality remains outside this milestone.

### Milestone B corrective pass

- The Documents register and list API match the raw key or the server-projected display type. Current filters include all five historical aliases. Explicit historical filters match the raw key. Ambiguous historical labels remain separate.
- Forward migration `65_0016_writable_taxonomy` validates the 19 approved keys for complete decisions and predictions. Both tables retain the wider enum for records without equipment decisions. An incompatible complete row would block the migration without rewriting its classification. The Standard extraction schema gate expects the new head.
- Fresh install and populated upgrade passed on disposable PostgreSQL. All 35 historical table fingerprints matched across the upgrade, and both exact Debugger audit export tests passed afterward. The regression uses direct SQL to exercise every writable and historical-only enum key against both constraints, and verifies legacy records remain readable. API and frontend tests cover all five aliases and distinguish a current filter from an explicit historical filter.
- 278 backend tests passed across classification, extraction, schema and Debugger checks. All 154 selected frontend tests passed, along with TypeScript, lint, Ruff and whitespace checks.
