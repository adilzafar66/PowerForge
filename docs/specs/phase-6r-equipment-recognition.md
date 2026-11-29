# PowerForge · F1-B4 equipment recognition redesign

**Status** · Architecture and implementation decisions approved after review of `375b474`. This is the single target specification for redesigned Stage 1 once approved. The branch is at the Milestone B review gate. Canonical image-only dispatch is tested offline. The extraction worker blocks Stage 1 calls until the coordinated admission and publication cutover. [Implementation and F1-B5 validation plan](phase-6r-equipment-recognition-plan.md)

## 1. Recognition objective

Stage 1 identifies each individual occurrence of equipment supplied within the scope represented by one pinned document page. For each occurrence, return a supported registry type, a nullable equipment tag transcribed exactly when identifiable, and source locations for type and tag identification. The AI may infer the registry type using engineering knowledge when the page supports the inference. PowerForge owns the registry, execution identities and validation. A tag is a reported identifier, not a global identity key. Case, punctuation and meaningful formatting are preserved.

Exclude empty provisions, unselected alternatives, generic legend symbols, externally referenced equipment, out-of-scope or unclassifiable equipment, and subordinate accessories that have no independent supplied-equipment role. A breaker independently supplied inside an assembly is eligible. A trip unit described as part of that breaker ordinarily stays in the breaker's context. Type inference and scope decisions belong to the AI. Runtime code does not add engineering, manufacturer or drawing-specific rules. Candidate publication is review only and does not alter the canonical equipment or topology.

Equipment lifecycle qualification, raw qualification, tag-state labels, source-description fields and AI-generated local IDs are removed. The output represents occurrences, including repeated devices with identical type and tag. Stage 1 does not predict final uniqueness or build groups. [F1-B2 decisions](../../evals/phase6r/f1b3/DECISIONS.md)

## 2. Source preparation and provider input

| Capability | PowerForge preparation and retention | Stage 1 provider exposure |
| --- | --- | --- |
| Analysis PNG | Existing upright renderer, verified page number, dimensions, transform, digest, ownership and processing identity. Preserve renderer limits and degraded capability reporting. | One complete pinned page image at `detail=high`. |
| Native text | Retain original literals, provenance, geometry and offsets for supported evidence and Stage 2. | None. |
| OCR | Keep existing conditional, authorized enrichment and independent OCR provenance, alternate readings and conflict diagnostics. The offline 300 DPI directional line-removal recipe is experimental. | None. |
| Positioned readings and layout | Retain prepared and spatial manifests, readings and text witnesses, their order and coordinates, and optional deterministic layout and table reconstruction where currently produced. | None. |

Do not change existing preparation selection, OCR eligibility, capacity limits or layout dependencies during this cutover. The internal page binding still covers the prepared snapshot for Stage 2 and review. Stage 1 does not serialize preparation metadata into the provider request. Removing text from Stage 1 is independent of proposals to simplify preparation later. Report unreadable or capacity-limited source accurately. No new region processing, table-removal policy or adaptive OCR selection is specified. [F1-A report](../../evals/phase6r/f1a/REPORT.md) · [F1-A2](../../evals/phase6r/f1a/F1_A2_REPORT.md) · [Table ablation](../../evals/phase6r/f1a/TABLE_ABLATION_REPORT.md)

The Responses API body contains `instructions` with the canonical recognition guidance plus the sorted equipment catalog, and a user message containing one `input_image`. No user text item, page or processing ID, hashes, OCR, layout, table, attribute catalog or preparation metadata is sent. Stage 1 never uses C4 automatically. C4 remains an offline or separately approved experimental comparison outside production.

The frozen C3 configuration used `gpt-6-luna`, Standard (`service_tier=default`), no reasoning override, high image detail, `store=false`, a 100-second provider timeout and 16,384 maximum output tokens. Image bytes were pinned per page from the existing renderer. Use C3's request semantics and the existing configurable model, timeout and output budgets. Confirm the actual pinned configuration and image identities before comparing against C3 in F1-B5. Do not add a separate reasoning knob or change timeout, concurrency, budgets or renderer defaults. Keep the established client request/response correlation header as transport metadata, outside AI-visible content. [Frozen C3 requests and configuration](../../evals/phase6r/f1b3/c-c-preflight.json)

## 3. Prompt and wire contract

Use the [proposed exact prompt and catalog snapshot](phase-6r-equipment-recognition-prompt.txt) and [strict Responses format](phase-6r-equipment-recognition-schema.json). Assemble the sorted registry catalog from the existing versioned definitions and descriptions at runtime, rather than copying the snapshot into runtime code. Preserve C2 scope guidance and C3 evidence wording. The only wording removal is “Use a reading identifier only if supplied in the input.” The matching `READING` locator branch is removed from the image-only provider schema. The production schema name is `equipment_recognition`, the current transport's stage name. The C3 study used an experiment-specific name and advertised a reading branch that its image-only arm could not use. Removing that branch eliminates an impossible citation and a dormant production mode. The changes require a new pin and F1-B5 comparison. No other prompt tuning is proposed.

The root is an object with a required `equipment` array. Each record requires exactly `type` (registry-key enum), `tag` (string or null), `type_locations` and `tag_locations` (arrays, which may be empty). Locator objects are closed unions. `REGION` carries four required decimal strings for `x`, `y`, `width`, and `height`. `PAGE` carries a nonblank `basis`. All coordinates are in the normalized, upright analysis-image frame with top-left origin. Provider output carries no page identifier, version, source description, internal occurrence ID, copy of the registry attributes, type-origin label, quotes, offsets or groups. A region communicates estimated visual support. A page locator communicates support claimed to be distributed across the page.

The portable JSON schema carries exact shape, enum and primitive types. PowerForge locally enforces the proposed bounds of 128 equipment observations, 12 total raw locators per observation across both roles, 128 characters per nonblank tag, and 512 characters per nonblank page basis. Read decimal strings matching `^(?:0|1)(?:\.[0-9]{1,16})?$` and check finite values, nonnegative origin, positive dimensions and containment within the unit square, using exact arithmetic. Tags containing controls, leading or trailing padding, or no non-whitespace content fail validation. Do not trim, uppercase, normalize punctuation or invent a value for null. Preserve existing bounded provider-output, audit, request and image ceilings. The current response audit caps raw output at 512 KiB. Keep the stricter applicable execution/profile limits where they already apply. New validation limits and schema deltas are proposed and must be exercised at their exact boundaries.

### Valid response example

```json
{
  "equipment": [
    {
      "type": "LV_BREAKER",
      "tag": "CB-01a",
      "type_locations": [
        {"kind": "REGION", "region": {"x": "0.12", "y": "0.25", "width": "0.28", "height": "0.04"}}
      ],
      "tag_locations": [
        {"kind": "REGION", "region": {"x": "0.12", "y": "0.25", "width": "0.09", "height": "0.04"}}
      ]
    },
    {
      "type": "BUS", "tag": null,
      "type_locations": [{"kind": "PAGE", "basis": "The one-line bus diagram and assembly rating block identify the panel bus."}],
      "tag_locations": []
    }
  ]
}
```

A record with `type: null`, `type: "UNKNOWN"`, a blank tag, a missing array or a model-provided `local_ref` fails equipment admission. A numeric fractional coordinate, an out-of-bounds region, an empty page basis or a reading locator fails that locator's validation. A nonempty tag citation for a null tag is ineligible. Those evidence defects are handled by the policy below. `{"equipment":[]}` is a legitimate completed result only after all response and binding checks pass.

## 4. Recognition evidence and admission

Evidence has independent dimensions:

- **Wire validity and binding** · Shape, bounds, role and eligibility pass. The work unit resolves to the exact authorized pinned page and image.
- **Localization** · A bounded **approximate** reported box or page context. Mechanical validity does not certify that the region contains the cited content.
- **Semantic support** · The cited page content supports the type directly or supplies cues for an inferred type. Tag evidence supports the exact source identifier on the correct occurrence.
- **Collective sufficiency** · All relevant citations together establish the role for the occurrence. A partial tag fragment may contribute without establishing the whole tag.
- **Occurrence specificity** · A location can distinguish the item from nearby devices. A whole-page reference can support context but receives no occurrence-specific localization credit.

The last three are engineering review and F1-B5 evaluation dimensions. Runtime does not promote reported locators to verified type, tag, or ownership. Render valid regions as approximate. Render a page locator as page-level context with its model-reported basis and a page link, without a drawn box. A readable tag with a missing or clipped locator is still a reported tag, with evidence review status separate. No spatial snapping or quote matching is performed for Stage 1; deterministic region refinement remains a deferred experiment. Stage 2 still uses its existing distinct citation and grounding rules.

**Approved provisional admission boundary** · Preserve all-or-nothing equipment identity admission. Revisit only if F1-B5 demonstrates a material reliability issue. Parse the bounded JSON envelope with duplicate-key rejection, then validate identity fields and the presence and shape of the two locator arrays while leaving individual locator items untyped. Do not run strict recursive provider-schema validation as a prerequisite for recovery. The strict provider schema describes what to generate. Local admission deliberately checks each locator independently after every equipment identity passes. Invalid or incomplete transport envelope, missing or multiple unexpected output payloads, refusal, truncation, invalid JSON or duplicate JSON keys, invalid equipment item shape, unsupported registry type, invalid tag or exceeded response/collection bounds fails the page. A scope-invalid but structurally valid occurrence remains an engineering quality issue. Do not infer or auto-remove it. A same-tag or same-type repetition is never a duplicate proof. Detect exact repeated syntactically valid rows with identical nonempty locator data for bounded diagnostics only. Preserve the rows and stable IDs. Whole-page overlap, identical weak locators and empty locations are not enough to merge.

After admissible identities are established, validate locators separately. Recover individual invalid locators with bounded role/index/reason diagnostics and an unresolved fragment without coordinates. Missing type evidence or missing evidence for a non-null tag receives an explicit role-specific unresolved fragment. Null tag with empty tag locations needs no placeholder. Retain unusable reported locator data only in the restricted immutable audit. Persist normalized evidence decisions and an evidence-incomplete indicator or counts with the stage result. Attempt success, schema validity, and evidence usefulness remain distinct. Do not copy the Stage 2 assertion quarantine into Stage 1. This gives one publication path, and evidence defects alone cannot reject otherwise admissible occurrences. A hard capacity overflow is a response admission failure with a capacity diagnostic distinct from malformed JSON, invalid identity, transport failure or an individual locator error. When Stage 1 fails, do not manufacture an empty recognition result or dispatch Stage 2.

Bind the bounded original `output_text` to the exact attempt and body digest. Keep existing stage-aware audit retention, failed-attempt diagnostics, operator-only audited retrieval and lease fencing. Application APIs expose sanitized outcome and counts, not raw outputs. Bound and sanitize diagnostic paths and counts, never copying source/tag values into routine diagnostics or logs.

## 5. Canonical result, persistence and handoff

Keep one page-local recognition stage result and one equipment candidate per admitted occurrence in the existing publication tables. Assign `local_ref` from the original admitted response ordinal on the server, for example `equipment-1`. Pin this policy as `response-ordinal-v1` in the recognition stage identity. Its namespace is the successful recognition work unit. Retries and replay preserve the same ordinal for the same accepted output. Reference scope is attempt, page and run, not tag, not bare ordinal and not permanent equipment identity.

Server-owned envelope retains version, stage and page-context hash. Internal `equipment[]` contains `local_ref`, `registry_type`, `tag` and a flattened typed evidence array. Normalize into internal `REGION`, `PAGE` or `UNRESOLVED` entries with roles `EQUIPMENT` or `TAG` in a fixed role/source order. Store placeholders produced by admission in this normalized list so evidence row count, order and content can be checked against the stage result. A recognition occurrence can publish up to 13 fragments when 12 supplied locators are paired with one missing-role placeholder. Attribute fragment limits stay at 12. Retain output identity and diagnostics separately. Do not repeat the provider arrays in storage. Candidate UUID, work-unit ID, run/page IDs, existing owner FKs and stage result hashes maintain the association to immutable published evidence. No recognition-only storage table, group table, canonical model mapping or revision-level equipment identity is needed.

In `extraction_candidates`, keep equipment type and nullable tag and remove `source_description`, `tag_state`, `qualification` and `raw_qualification`. The equipment candidate always has a supported registry type. Keep the shared mapping status required by the candidate browser as mechanically `MAPPED` for admitted equipment, independent of evidence review. Attributes retain their existing mapping statuses and typed fields. Add `PAGE_REPORTED` evidence localization and a nullable `page_basis` in the shared evidence relation. Only recognition-page evidence can populate it. The region and page evidence must preserve the pinned image. Never populate resolved text columns for them. Preserve normalized source location count and role consistency, candidate/publication immutability and the composite ownership constraints. The migration and cutover are proposed in the [impact plan](phase-6r-equipment-recognition-plan.md#database-and-cutover).

Stage 2 starts after the exact successful Stage 1 prerequisite is committed. Its provider handoff projects `local_ref`, `registry_type`, `tag`, and separate usable `type_locations` and `tag_locations` in the unchanged page frame. Send neither failed locator data nor stage metadata/hashes. Internal Stage 2 request construction still binds the complete Stage 1 result hash and the authorized document/page/prepared/layout context. Use existing Stage 2 preparation profile and source projection. Every retained Stage 2 source representation, prompt configuration and output contract, including active options named `legacy` or `legacy-v7`, uses this same canonical handoff. Do not reconstruct superseded Stage 1 fields or payloads for those modes. Supporting recognition locations are context for ownership, not Stage 2 attribute citations and not verification of value or ownership. A recoverable lack of Stage 1 locations does not block attribute extraction for that occurrence.

The Stage 2 catalog comes from all admitted supported equipment types. Remove unknown-type and legend-only eligibility conditions made obsolete by Stage 1 admission. Preserve equipment references, raw/unmapped and inferred assertions, typed normalization, existing output adapters, attribute evidence provenance, per-item quarantine, declared association and publication fences. Minimal prompt changes only explain the handoff fields and the different locator roles when necessary. No semantic guidance, ownership relaxation, evidence format, output schema, OCR/source representation, normalization or budget changes in F1-B4. Preserve explicit `NO_ELIGIBLE_ATTRIBUTES` and zero Stage 2 provider calls after a successfully admitted empty result. Failed or malformed recognition never takes that path.

## 6. Orchestration and operator surfaces

Resolve pinned preparation and image → build and hash the exact image-only request → claim and dispatch under existing consent, concurrency, budget and lease controls → retain output → admit and assign IDs → publish result, candidates and evidence atomically → admit the single Stage 2 work unit or record its zero-call outcome. Keep existing dispatch receipt, heartbeat, recovery, idempotency, retries, timeout and unknown-outcome protection. Publish only under the exact successful attempt and source binding. A Stage 2 retry reuses the exact committed parent, and cannot recompute recognition or change its IDs silently. Construct, validate, dispatch and verify publication from the same provider body assembly and digest. An absent Stage 1 input-text item is part of that exact body. An empty or null text item is a different request and must fail the pin or dispatch receipt check. Pin the new prompt and schema hashes, the image-only source projection and the prerequisite/publication contract identities in the one execution profile. Keep `responses-body-v1`. For recognition, send the canonical UTF-8 JSON bytes used by the existing SHA-256 algorithm directly so the dispatch receipt also identifies the actual wire bytes. Old extraction profiles cannot execute, resume or replay within production. The control worker continues reconciliation with compatible pinned configuration and no provider or audit-writer credentials.

The Documents UI keeps the two-level browser. Existing group IDs here mean review containers for single occurrences, not deduplication groups. Preserve page/filter/search/pagination, evidence ownership, stable row selection and Stage 2 cards. The identification card shows registry display name and exact tag, or a deterministic registry-type label with an occurrence number where no tag was returned. Remove old description and qualification badges/rows. Expose approximate regions, page context and unresolved evidence. Use the existing signed page/artifact access and overlays. Page-only and unresolved items have no synthetic highlight. Retain standalone operator debugger access, raw audit restriction, export and journaling. The debugger shows original provider element positions versus server-owned occurrences and published locators, role/rejection counts and stage-scoped metrics. Run history separates failed recognition, successful empty recognition, completed recognition with incomplete evidence, and Stage 2 validation outcomes. No broad UI redesign.

## 7. Consolidation boundary

Approved end direction is E1. Stage 1 recognizes occurrences and Stage 2 independently extracts for each occurrence. Future deterministic document-level consolidation compares registry type, exact nullable tag and established, validated, normalized registry-associated attribute sets and values. Different tags or conflicting values remain separate. Unknown, invalid or absent attributes do not prove equality, and raw unmapped values, source wording, evidence locations or mapping status do not set identity. Consolidation preserves every member and its original provenance. Separate equipment with equivalent configurations is distinct from complementary page observations about one subject. The latter needs affirmative, source-bound continuity before any conflict-free union. Cross-document reconciliation is outside scope.

A registry-owned, conditional discriminator policy and an automated cross-page same-subject mechanism remain unresolved until F1-C. Do not create discriminator metadata, deduplication tables/jobs, identity heuristics, AI groups, shared assertions or inheritance in F1-B4. The immutable occurrence and source IDs are sufficient to accommodate future reviewed consolidation. [E-A and Wave 1](../../evals/phase6r/f1b3/INVESTIGATION_E.md) · [Wave 2 and E-C](../../evals/phase6r/f1b3/INVESTIGATION_E_WAVE2.md)

## 8. Known limitations and F1-C boundary

- Schneider prepared spaces still appear in some results. Record each as a non-blocking quality limitation and keep it in evaluation denominators. Do not add a circuit or manufacturer rule.
- The Siemens CJD6 row was not established by C3 and one breaker claim pointed to fillers. Recognition versus locator attribution can be hard to disambiguate without a unique source position. Keep this failure explicit rather than repairing it from row order or other trials.
- Correct tags can have incomplete approximate regions. C-C had three correct expected tag strings and only one collectively sufficient tag citation. Do not show the other tags as source-verified.
- Eaton's printed designation can be read as an equipment tag. Retain the strict blank-nameplate gold expectation and report designation interpretation separately. Do not encode a runtime Eaton exception.
- The seven pages are development pages, and independent holdout evidence is limited. C-B measured a proxy for Stage 2 association usefulness. Actual end-to-end association under the redesigned handoff remains unverified.

F1-C owns Stage 2 source representation, prompt and output development, EXTRACTED versus INFERRED provenance, compound and conditional values, evidence and ownership quality, applicable registry coverage, typed validation and normalization changes, performance, and final discriminator and cross-page consolidation design. Wave 2 exposed directly printed values mislabeled as inferred, compound scalars rejected by existing checks, repeated or mismatched quotes, designation-versus-model mapping and values mechanically mapped without verified ownership. Keep those facts as F1-C cases. Do not adapt Stage 2 to conceal them during handoff.

## 9. Architectural decision register

| Status | Decision and rationale |
| --- | --- |
| Approved | Image-only recognition, C2 scope guidance with C3 evidence requirements, provider-default reasoning, one supported observation per physical occurrence and one page-local Stage 2 work unit operating on individual occurrences. Investigations B, C and D1 support the direction with the corpus limits above. |
| Approved | Single canonical production Stage 1 and complete retirement of superseded behavior. Preserve current shared source, security, recovery, audit, publication and Stage 2 functionality. |
| Approved | E1 direction after Stage 2. Defer actual consolidation until coverage and identity decisions can be validated. |
| Approved | Omit the impossible C3 reading branch and its sentence, exact local bounds, fatal identity admission with recoverable evidence, server ordinal IDs, flattened persisted evidence and the page-level evidence representation. |
| Approved strategy, execution unauthorized | Scope-destructive extraction-only cutover with a final-head precheck, retaining unrelated data and usable source-enrichment state. No destructive operation is authorized. Exact target execution and any audit-object cleanup need separate authorization. |
| Deferred | Independent holdout acceptance thresholds, Stage 2 behavior and identity discriminators, automatic continuation, deterministic refinement of reported regions and source-preparation simplification. |
| Rejected for this design | C4 as a routine fallback, extra grouping provider calls, automatic inheritance or lossy grouping, recognition lifecycle classifications, legacy selectors, and heuristic engineering classification. |
| Known limitation | Schneider false positives, incomplete tag localization, Siemens occurrence attribution, Eaton designation semantics and unverified generalization. |
