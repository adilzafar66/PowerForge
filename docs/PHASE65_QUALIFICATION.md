# Phase 6.5 qualification

[Specification and delivery plan](specs/phase-6.5-extraction-routing.md)

## Milestone B — Taxonomy and persistence

**Status** — Independently approved at `dbc0c59`. The Phase 6R baseline is `c2ace73`. The Milestone B database head was `65_0016_writable_taxonomy`.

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

## Milestone C — Automatic classification and Documents review

**Review baseline** — Milestone B was independently approved at `dbc0c59`. The test database used schema `65_0016_writable_taxonomy`. Phase 6R Standard extraction continues through its existing page recognition and attribute request pipeline.

- Automatic classification reuses the committed processing trigger and claim. The active path checks and sends every thumbnail in order, in one request, with no file text or image sampling. It pins the full prompt and schema hash, coverage policy, processing run, provider, model, reasoning effort and timeout in the existing classifier identity. Only the newest compatible completed suggestion can be accepted. An incompatible attempt cannot be retried through the successor contract.
- The metadata PATCH handles manual saves and acceptance of intact or edited suggestions. The expected revision and suggestion ID stay pinned to the reviewed row. Uploads start Unclassified. Inheritance and reuse preserve the saved decision and provenance. The inspector and batch table use the same save contract. Successful rows remain saved after another row fails. Preview opens the source in a separate tab to preserve selections and draft edits.
- Historical document predictions remain in run history and historical page predictions remain in the page API. Earlier sampling and page adapters are retained for the existing Phase 4 evaluation command only. The active worker has no page-classification branch. New predictions have no confidence estimate. Existing legacy storage columns carry a zero/low placeholder and the API suppresses it.
- No new migration is needed. There is no change to extraction profiles or provider dispatch. Milestone D owns routing. The inherited hard-timeout limitation still requires operational review if a worker disappears mid-request, and the system does not automatically resend an unknown outcome.
- Keep the configured model and 60-second default invocation deadline. The single call and serialization fit inside the existing 600-second soft and 660-second hard task bounds. Actual model compatibility, capacity near the local limits, and acceptable latency remain Milestone F evaluation questions.

### Exact classifier resources

The provider sends the exact instruction file below and the strict Responses JSON Schema named `document_classification`. All four root members are required. The equipment object has three required nullable members. Application validation also enforces exact/general exclusivity, BUS-only subtypes, applicability agreement, mixed equipment scope and tag eligibility. [Exact instruction text](../packages/document-classification/src/powerforge_document_classification/prompts/whole_document.txt) · [Shared decision validation](../packages/document-classification/src/powerforge_document_classification/decision.py)

<details>
<summary>Exact provider JSON Schema</summary>

```json
{
  "$defs": {
    "DocumentClassification": {
      "enum": [
        "BILL_OF_MATERIALS",
        "CABLE_SCHEDULE",
        "ELECTRICAL_LAYOUT",
        "EQUIPMENT_PHOTOGRAPH",
        "EQUIPMENT_SCHEDULE",
        "LOAD_SCHEDULE",
        "MIXED_DOCUMENT",
        "NAMEPLATE",
        "OTHER",
        "PANEL_SCHEDULE",
        "PRODUCT_CATALOGUE",
        "PROTECTION_SETTINGS",
        "SHOP_DRAWING",
        "SINGLE_LINE_DIAGRAM",
        "STUDY_REPORT",
        "TECHNICAL_DATASHEET",
        "TEST_REPORT",
        "UNKNOWN",
        "UTILITY_FAULT_DATA"
      ],
      "title": "DocumentClassification",
      "type": "string"
    },
    "EquipmentSelection": {
      "additionalProperties": false,
      "properties": {
        "registry_type": {
          "anyOf": [
            {
              "$ref": "#/$defs/EquipmentType"
            },
            {
              "type": "null"
            }
          ]
        },
        "general": {
          "anyOf": [
            {
              "enum": [
                "MIXED_EQUIPMENT",
                "OTHER_EQUIPMENT",
                "UNKNOWN",
                "NOT_APPLICABLE"
              ],
              "type": "string"
            },
            {
              "type": "null"
            }
          ],
          "title": "General"
        },
        "subtype": {
          "anyOf": [
            {
              "enum": [
                "SWITCHGEAR",
                "SWITCHBOARD",
                "PANELBOARD",
                "MCC",
                "JUNCTION_BOX"
              ],
              "type": "string"
            },
            {
              "type": "null"
            }
          ],
          "title": "Subtype"
        }
      },
      "title": "EquipmentSelection",
      "type": "object",
      "required": [
        "registry_type",
        "general",
        "subtype"
      ]
    },
    "EquipmentType": {
      "description": "Stable registry-v1 keys; assembly classifications belong to BUS.bus_type.",
      "enum": [
        "UTILITY_SOURCE",
        "SYNCHRONOUS_GENERATOR",
        "TWO_WINDING_TRANSFORMER",
        "BUS",
        "LV_BREAKER",
        "HV_BREAKER",
        "RECLOSER",
        "OVERCURRENT_RELAY",
        "FUSE",
        "SINGLE_THROW_SWITCH",
        "DOUBLE_THROW_SWITCH",
        "CABLE",
        "CT",
        "INDUCTION_MOTOR",
        "STATIC_LOAD",
        "LUMPED_LOAD",
        "CAPACITOR",
        "REACTOR",
        "VFD",
        "UPS"
      ],
      "title": "EquipmentType",
      "type": "string"
    }
  },
  "additionalProperties": false,
  "properties": {
    "document_type": {
      "$ref": "#/$defs/DocumentClassification"
    },
    "equipment": {
      "$ref": "#/$defs/EquipmentSelection"
    },
    "equipment_scope": {
      "enum": [
        "SINGLE",
        "MULTIPLE",
        "UNKNOWN",
        "NOT_APPLICABLE"
      ],
      "title": "Equipment Scope",
      "type": "string"
    },
    "equipment_tag": {
      "anyOf": [
        {
          "maxLength": 200,
          "minLength": 1,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Equipment Tag"
    }
  },
  "required": [
    "document_type",
    "equipment",
    "equipment_scope",
    "equipment_tag"
  ],
  "title": "ClassificationDecision",
  "type": "object"
}
```

</details>

### Verification and evaluation handoff

Deterministic engineering fixtures exercise coverage and persistence for a generator package with an interior breaker, repeated transformer views, multiple transformers, panel branches and a breaker with an integral trip unit. The fixture provider supplies the reviewed verdicts. These cases verify dispatch, shape and binding through the runtime. Milestone F should independently score these distinctions on real source sets, including an untagged assembly with multiple supplied devices, an embedded diagram versus a standalone system SLD, and a dense interior-page scan. Include Mixed Document / single equipment and one document type / mixed equipment as separate controls. Measure the added value of native text and observe payload, usage and latency near the configured bounds.

The Chromium check used a production build and a disposable loopback fixture API. It exercised unrestricted batch selection, inline editing, opening a preview while preserving the draft, success and stale failure in the same batch, inspector tag clearing and the upload popover. API behavior and database state were verified separately on disposable PostgreSQL with mocked or fake providers.

| Check | Observed result |
|---|---|
| Backend including classification, Documents, revision, Standard extraction, exact wire and Debugger regressions | 526 passed on disposable PostgreSQL |
| Final classifier lifecycle and legacy request assembly cleanup | 117 passed in the targeted rerun |
| Frontend | 381 tests in 29 files passed. ESLint, TypeScript and the production build passed |
| Production bundle browser verification | Chromium passed the Documents review workflow on a fixture API |


### Milestone C corrective pass

- Editing a legacy classification starts with its current display type when that mapping is unambiguous. A historical-only type without a mapping requires an explicit choice before Save. A standalone single-line diagram is prefilled with Not Applicable equipment and scope.
- The register, inspector and batch review use the same suggestion provenance check. A suggestion confirmed with edits counts as reviewed. A new prediction reopens review.
- A queue publish failure records `CLASSIFICATION_ENQUEUE_FAILED` on the existing pending run. The UI exposes Retry, which republishes that run under the current classifier and processing identity checks. The attempt number and run ID stay fixed. A successful publish or worker claim clears the marker. Updates after publish are conditional on the run still being pending, so a late broker error cannot overwrite an already claimed or completed run. Duplicate messages still share the atomic claim. Provider failures retain the existing new-attempt retry behavior.
- On disposable PostgreSQL, 103 backend tests passed, including repeated queue failures, explicit retry, and an acknowledgement timeout both before and after the worker claimed the run. The duplicate-delivery test recorded one provider call. The focused frontend run passed 95 tests, with TypeScript, lint, Ruff and whitespace checks passing. The corrective pass uses the existing schema and fake or mocked providers.

### Final Milestone C corrections

- Manual decisions record a revision-scoped review cutoff. Pending or completed suggestions from runs requested by that cutoff are overridden and cannot replace the manual decision through the suggestion write path. Newer compatible suggestions remain available for deliberate inspector review. The batch protects manually confirmed documents, and Select All still includes every eligible Single suggestion. Inheritance and reuse preserve the cutoff and decision provenance.
- Migration `65_0017_classification_review` adds the cutoff and conservatively initializes it at migration time for existing manual decisions without a reliable decision timestamp. It preserves their classification values, historical predictions and extraction history. The Standard schema guard expects the new head, with existing request and profile code retained.
- The classification display label is **Synchronous Generator**. Upload accepts omitted document type or `UNKNOWN`. An explicit different key is rejected before file storage with instructions to edit after upload.
- Required nullable provider fields must be present explicitly, including all three equipment members and the tag. The strict provider schema, classifier prompt and manual API are unchanged. Queue failures appear under Issues and Failed while the underlying run remains Pending and Retry republishes the same ID.
- Fresh installation and populated upgrade passed on disposable PostgreSQL. All 35 table fingerprints matched across the upgrade when comparing preexisting columns. The selected backend suite passed 496 tests, including Standard operation, provider wire, schema, historical audit and Debugger regressions.
- The focused frontend suite passed 161 tests, including mixed batch eligibility, deliberate single acceptance, the label and queue filters with classification enabled and disabled. TypeScript, lint, Ruff and whitespace checks passed.
