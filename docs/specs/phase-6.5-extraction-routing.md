# PowerForge Phase 6.5
**Document classification and extraction routing**

**Milestone E backend implemented · UI and full acceptance pending**

This document combines the product specification, baseline audit (§6), implementation plan (§7), acceptance scenarios (§8), evaluation proposal (§9) and outstanding decisions (§10). Milestones A–D are approved. The [qualification record](../PHASE65_QUALIFICATION.md) records Milestone E backend verification separately from the pending UI acceptance.

**Baseline** [Phase 6R closure, c2ace73](https://github.com/adilzafar66/PowerForge/commit/c2ace73dca37138a2fc47fd601f335754654e388) · Qualified runtime `b1d089c` · Database head `6r_0014t_parent_evidence`

## 1. Outcome and boundaries

An engineer can upload a document without filling in metadata, review an automatic classification suggestion, and start extraction at any time after processing succeeds. PowerForge uses one document-wide decision to choose the workflow. A confirmed single piece of equipment can receive attributes from multiple pages under one candidate. Other eligible documents keep the Phase 6R recognition workflow.

**Agreed product scope.** Sections 2–5 describe the target workflow. Milestone B implements the classification decision contract and storage. UI copy, integration details and evaluation design for later milestones remain subject to review. This plan authorizes no paid calls, deployment or mutation of a working database.

| Included in 6.5 | Reserved for later |
|---|---|
| Existing PDF, PNG, JPEG and single/multipage TIFF sources | Phase 6.6 adds image formats, including HEIC/HEIF, and native spreadsheet ingestion, extraction and evidence |
| Whole-document classification and routing, existing page selection | Page-range classification, hybrid routing and selective recognition within a single run |
| One user-confirmed owner per direct extraction run, independent page requests | Phase 7 resolves physical identity across sources. Phase 8 handles system topology |
| Grouping equivalent assertions for review | Cross-page inference, precedence and conflict resolution remain deferred. Phase 9 handles reconciliation |

Retain the review-assisted scope of Phase 6R. Neither classification confirmation nor grouping verifies a proposed engineering value or writes it to the authored model.

## 2. Engineer workflow

1. **Upload.** Remove the classification control from the upload popover. Preserve batch upload, format checks, source identity and processing. Each new revision document starts unclassified.
2. **Suggest.** After successful processing, automatically queue classification for every eligible new document under the configured provider controls. Classify the whole file, even when extraction later uses a subset of pages. Reuse an existing valid suggestion for an inherited file with the same processing and classifier identities. Avoid duplicate calls on retries of the same event.
3. **Review.** Show confirmed metadata separately from the latest suggestion in the Documents inspector. Offer **Accept suggestion** and **Edit classification**. Permit manual entry before AI finishes, after a failure or without a suggestion. A later prediction cannot overwrite a manual decision. Keep classification optional.
4. **Extract.** Show the selected pages, workflow, owner if applicable, reason for the route and expected calls in the existing extraction preview. Retain explicit extraction consent. A classification action never starts extraction. Do not ask engineers to choose stage numbers.
5. **Inspect.** Show the route and confirmed inputs used by each run in Run Logs and the Debugger. The equipment viewer presents the owner, assertions, evidence and any discrepancies.
6. **Correct.** Editing metadata affects future runs. Show when an existing result used different inputs. Offer a deliberate new extraction, retaining the original result and evidence. Never rewrite historical ownership.

**Suggested inspector example**

| Field | AI suggestion | Confirmed after review |
|---|---|---|
| Document type | Shop Drawing | Shop Drawing |
| Equipment classification | Transformer | Transformer |
| Equipment scope | Single | Single |
| Equipment tag | TX-1 | TX-1 |

Before acceptance the confirmed state is **Unclassified**. After confirmation the preview can say, “Extract attributes for TX-1 from pages 1–15. All selected pages will be assigned to this transformer.” Show a count of selected pages separately from the document page count. Avoid exposing confidence as proof of completeness.

## 3. Classification contract

### 3.1 Document type

Use the following 19 labels. Group headings organize a searchable control and do not require another user selection.

| Group | Allowed labels |
|---|---|
| Equipment documentation | Shop Drawing, Technical Datasheet, Product Catalogue, Nameplate, Equipment Photograph, Test Report, Protection Settings |
| Schedules and lists | Equipment Schedule, Panel Schedule, Cable Schedule, Load Schedule, Bill of Materials |
| Electrical drawings | Single-Line Diagram, Electrical Layout |
| Engineering data and studies | Utility Fault Data, Study Report |
| General | Mixed Document, Other, Unclassified |

Classify the principal purpose of the uploaded file. A project-specific submittal with an embedded nameplate, bill of materials and diagram remains a Shop Drawing. A separately uploaded plate image is a Nameplate. A standalone table of circuits and loads is a Panel Schedule. A product family with unselected configurations is a Product Catalogue. A model-specific rating sheet is a Technical Datasheet.

Use Mixed Document for substantive independent document types with no dominant purpose. Other means the type is understood but falls outside the list. Unclassified represents the absence of a confirmed type. AI may abstain when uncertain. File format is detected separately.

### 3.2 Equipment classification

Use registry-backed options with stable machine keys. The table maps all 20 current registry types. Display the grouped choices below and keep the registry as the authority for valid types. The assembly labels are subject hints and never establish an extracted bus-type assertion by themselves.

| UI group | Display label → registry key or subtype |
|---|---|
| Sources and power conversion | Utility Source → `UTILITY_SOURCE` · Synchronous Generator → `SYNCHRONOUS_GENERATOR` · Transformer → `TWO_WINDING_TRANSFORMER` · UPS → `UPS` · VFD → `VFD` |
| Distribution equipment | Bus → `BUS`. Also expose Switchgear, Switchboard, Panelboard, Motor Control Centre and Junction Box as `BUS` with respective subtype hints `SWITCHGEAR`, `SWITCHBOARD`, `PANELBOARD`, `MCC`, `JUNCTION_BOX` |
| Protection and switching | LV Circuit Breaker → `LV_BREAKER` · MV/HV Circuit Breaker → `HV_BREAKER` · Recloser → `RECLOSER` · Overcurrent Relay → `OVERCURRENT_RELAY` · Fuse → `FUSE` · Single-Throw Switch → `SINGLE_THROW_SWITCH` · Double-Throw Switch → `DOUBLE_THROW_SWITCH` · Current Transformer → `CT` |
| Conductors | Cable → `CABLE` |
| Motors and loads | Induction Motor → `INDUCTION_MOTOR` · Static Load → `STATIC_LOAD` · Lumped Load → `LUMPED_LOAD` |
| Reactive equipment | Capacitor → `CAPACITOR` · Reactor → `REACTOR` |
| General | Mixed Equipment, Other Equipment, Unknown, Not Applicable. None establishes an exact registry owner |

Show the exact supported type in the confirmation summary wherever the short label is broader. A three-winding transformer must never silently map to a two-winding transformer. A general label cannot authorize direct extraction until the supported type is established.

### 3.3 Equipment scope and tag

| Scope | Meaning across the entire file |
|---|---|
| Single | Exactly one established, independently extractable occurrence, including one utility supply point where applicable |
| Multiple | Two or more independent occurrences, including separately supplied devices within an assembly |
| Unknown | Insufficient evidence to establish multiplicity |
| Not Applicable | No applicable equipment subject for this document workflow |

Classify the equipment and determine its scope independently. An identifiable assembly retains its supported assembly type, even with independently extractable members. Multiple assemblies of the same type retain that classification with Multiple scope. Review all pages for separately supplied equipment. Use Mixed Equipment / Multiple when the source establishes eligible, independently supplied equipment of distinct supported registry types outside a common assembly relationship, regardless of relative frequency, prominence or page position.

Count independently extractable physical occurrences, including eligible members of assemblies. Repeated views of TX-1 describe one occurrence. Five supplied transformers remain Transformer / Multiple. Integral components, generic requirements, blank spaces, future provisions, unselected alternatives and reference-only equipment do not add occurrences. Intentional markings can establish a selected configuration when distinguishable from ordinary formatting. Use Unknown if ambiguities in selection or the available detail prevent a reliable count.

Align classifier scope with the Stage 1 LV breaker catalog restriction. Count eligible three-pole LV breakers and ignore one- and two-pole LV breakers. If indeterminate LV breaker pole counts prevent a reliable decision, use Unknown unless Multiple is already established. The restriction applies only to LV breakers. An assembly with no other eligible occurrences is Single only when supported by the available detail. For example, a lone panel with only one- and two-pole breakers is Single. With an eligible three-pole main or branch breaker it is Multiple. If its breakers cannot be counted reliably because the pole counts are unclear, it is Unknown.

An engineer can enter an optional tag for one unambiguous principal equipment occurrence or assembly. The AI classifier returns document type, equipment and scope. PowerForge supplies a null tag when adapting a new prediction to the internal decision. Manual tags are available for Single, Multiple and Unknown. Independently extractable assembly members do not prevent an assembly tag. Return null for multiple principal occurrences, ambiguous identity, Mixed Equipment and Not Applicable. Preserve meaningful punctuation and case. Never substitute a model number, catalogue number, schedule position or circuit position. Editing scope between Single, Multiple and Unknown preserves the tag. Accepting a tagless suggestion preserves an existing tag when type, general choice and subtype agree. An explicit clear remains available. Clear the active tag when selecting a classification that prohibits it. Prior run snapshots retain their original tag. On Standard extraction the tag is review metadata only and does not restrict recognition, establish ownership or create assembly relationships.

Mixed Equipment requires Multiple or Unknown. A standalone system-level Single-Line Diagram receives Not Applicable for both equipment fields. Do not infer that a mixed document requires mixed equipment or vice versa.

## 4. Routing contract

Resolve one route per document on the server. **Direct** means one Stage 2 request per selected eligible page before retries. **Standard** means Stage 1 on each selected page, followed by Stage 2 only after eligible recognition. Apply ordinary source, permission, cost and readiness checks to both routes.

| Situation at preview | Required behavior |
|---|---|
| Pending, failed, disabled, unaccepted or unclassified | Standard remains available without waiting for classification |
| Confirmed applicable source, Single and exact supported registry type | Direct, with the confirmed tag or null |
| Confirmed Multiple or Unknown | Standard. Search the full qualified equipment registry, even when the primary subject is known |
| Single with unresolved or unsupported type | No direct route. Offer Standard where applicable or let the engineer correct the classification |
| Confirmed standalone system SLD | Show topology extraction as deferred to Phase 8. Do not start topology work or assign a single equipment owner |
| Mixed equipment and topology | Allow Standard for eligible equipment content. Make the unprocessed topology scope visible |
| Reference material, no equipment subject or uncertain applicability | Never infer supply from a document label. Resolve eligibility against the Phase 6R scope before direct extraction |

A saved engineer decision confirming Single scope and an exact supported registry type is the affirmative applicability signal. The local decision revision controls stale writes. A complete inherited or default-reused decision remains confirmed at local revision zero, with its original confirmation provenance. A document type supplies context and does not act as a Direct allowlist. A product catalogue qualifies when its selection establishes one applicable supplied equipment configuration. Generic alternatives, unknown or unsupported subjects, and AI suggestions alone cannot establish that decision. Standalone system single-line diagrams remain deferred to Phase 8.

The engineer may select pages as today. Selecting page 40 of a Multiple document does not silently convert it to Single. Never switch routes midway, automatically start a second workflow or rerun because AI classification finishes.

## 5. Single-equipment extraction and review

**One owner.** At run creation, establish one immutable equipment candidate using the confirmed type and optional tag. Record that the engineer established its identity, including any accepted suggestion reference. Use a server-issued ID independent of tag and page. Keep the candidate scoped to this extraction run. The same file may be used in another revision with a different decision.

**Independent pages.** Retain preparation, rendering, source hashes, page selection, concurrency, audit, validation and publication controls. Give Stage 2 each selected page image, the appropriate attribute definitions and guidance, and the pinned document type, equipment type, subtype, scope, optional tag and owner reference. Do not pass another page’s AI output into the request. The confirmed metadata guides interpretation. It supplies no independent source evidence for an attribute.

**Evidence and uncertainty.** Preserve each assertion’s page, source digest, evidence fragments, origin, conditions, calculation inputs, disposition and support status. An irrelevant page may complete with zero assertions. Do not treat an empty response as a verified absence of equipment. Keep conflicts, alternatives and provisional values distinct. Do not calculate across pages.

**Source tag observations.** Direct Stage 2 returns a separate nullable `equipment_tag` object with the verbatim identifier and source locators. Report only an explicit tag or designation for the confirmed owner. Keep the source observation on the immutable Stage 2 page result and use its owner, source binding and restricted audit. A tag-only page is a result. Invalid locators remain visible for review. An observation contributes to display identity only if it has an admitted page region. Malformed observation envelopes are recorded as diagnostics and do not block otherwise valid attributes. Standard continues to obtain tags from Stage 1.

**Display identity.** The authorized run `/sources` response includes `direct_identity` for Direct results. It includes the immutable owner ID and equipment type, each exact tag group and every admitted source observation with its page and locator decisions. Display precedence is confirmed tag, one distinct region-backed source tag with `EXTRACTED` status, `MULTIPLE_TAGS` for competing region-backed tags, or `UNTAGGED`. Group by exact string, including case and punctuation. Display does not alter the owner, classification, run or authored model.

**Discrepancies.** Direct Stage 2 can report independently evident secondary equipment, an incompatible equipment type or ambiguous ownership. The confirmed identity remains authoritative. A different source tag alone changes neither admission nor ownership and does not qualify as a discrepancy. Preserve source-reported identifiers when registry-associated. Keep unrelated values off the confirmed owner. Retain the page and up to four reported locator decisions per discrepancy, with at most 16 discrepancies per page. The viewer and Run Logs surface the issue for review. Extraction continues with the pinned route and owner, without automatic rerouting or additional calls.

**Selection markings.** The classifier and Direct Stage 2 consider intentional highlighting, circles, arrows, check marks and handwriting. Ordinary formatting does not establish a selection. Preserve uncertainty, exclude unselected options and respect independently supplied quantities. Use the same existing raster pipeline. Visible supported PDF annotations render into the page image and thumbnail. Thumbnail downsampling and nonprinting or hidden PDF content can limit what the classifier sees.

**Grouping (Milestone E).** Group equivalent assertions for the same owner at read time. Require the same attribute, equivalent canonical value and unit, matching conditions, disposition, origin and compatible supporting provenance. When equivalence is uncertain, retain separate rows. Expand a group to see every original assertion, page and evidence fragment. Never collapse distinct owners, change stored assertions, select a winner by frequency or promote the result to verified.

For example, three equivalent 1,500 kVA ANN observations appear together with three source links. A 2,000 kVA AFN rating remains separate. Two different impedance values under the same stated conditions stay visible for review.

## 6. Milestone A implementation audit and proposed design

**Recommendation.** Extend the existing classifier, reviewed operation and page worker. Make the Stage 2 prerequisite explicit at the few boundaries that require ownership. Keep one source preparation path, one scheduler and one attribute admission and publication pipeline. A confirmed subject is run-scoped. It does not resolve identity across runs. No additional AI pass, generic workflow engine, new queue or authored equipment is needed.

### 6.1 Findings at `c2ace73`

The runtime paths reviewed under `packages`, `services`, `database`, `apps/web/src`, `tools` and Compose have no Git differences from `b1d089c`. This is a source and migration review. The checks in §§7–9 are future acceptance tests. Paths below use package module names, API services under `services/api/src/powerforge_api` and components under `apps/web/src`.

| Boundary | Existing behavior and dependency | Required change or risk |
|---|---|---|
| Upload and review | `document-upload.tsx` and `use-upload-queue.ts` carry one type through the batch. The upload route defaults to `UNKNOWN` but accepts other types. `lib/documents.ts` mirrors 17 enum values. The editor, reuse dialog, register filters, inspector and mixed-page viewer consume them | Removing the dropdown alone leaves a write path. Start new uploads unclassified on both sides. Keep revision inheritance and explicit reuse distinct from upload |
| Prediction lifecycle | `document_worker/celery_app.py` calls `maybe_enqueue_classification` after processing commits. `ClassificationService.ensure_document_classification` reuses by identity, can requeue pending work and leaves failures for explicit retry. A partial unique index and conditional PENDING claim limit duplicates | Preserve this flow. Enqueue can fail after commit and a killed worker can leave RUNNING. Surface stalled attempts, do not infer provider non-delivery or automatically backfill old files |
| Suggestion identity | `identity.py` includes processing run, provider, model, classifier, taxonomy, prompts and sampling. `summaries_for_documents` selects a completed suggestion by processing run. `DocumentService.accept_prediction` checks document, document scope and completion. Neither requires the latest compatible classifier. Retry copies old identity while execution uses current settings | Check full compatibility on reads, acceptance and dispatch. Include reasoning settings and the new output and coverage policy in identity. Fence old queued work and offer explicit reclassification on drift |
| Decision lifetime | `powerforge_document_processing/models.py` stores document predictions and revision-level type plus accepted prediction ID. Metadata edits can clear that ID. `revision_documents.py` copies both on inheritance and `document_service.py` handles reuse overrides | Protect against stale manual and AI writes, retain accepted versus edited inputs and isolate child edits. Keep the immutable file, processing and suggestions shared |
| Consent and reuse | `operation_plan.py` hashes planned documents and one policy. `operations.py` stores an expiring review, recomputes it at submit and persists item selections. `run_planning.py` ensures by document plus profile, pages and prepared/spatial pairs | The current hash cannot distinguish two confirmed owners. One operation can mix routes across documents. Pin each item's effective profile and decision through asynchronous preparation, reuse and live admission |
| Work and transport | `extraction_profile.py` fixes the stage tuple. `profiles.py`, `dependencies.py`, `orchestration.py` and `stage_execution.py` check the profile, page prerequisite, no-call outcome, dispatch and result. `stage_contracts.py` and `attribute_admission.py` require an actual recognition result | Removing a unit alone would break dispatch and validation. Keep Standard's exact wire contract. Direct needs a distinct validated input, response, profile and request digest |
| Publication and reads | `publication_records.py` resolves owners through same-page equipment candidates. `extraction_service.py` and `extraction_register.py` already filter by optional revision context. The register counts page candidates and labels a completed run with none as `recognition_empty`. `extraction_publication.py` groups by owner and paginates assertions. Debugger SQL and column grants read those links | Use the existing revision context for Direct. Count a confirmed owner separately from recognized occurrences and assertion rows. Update all queries and grants together, including successful empty outcomes |

### 6.2 Classification contract and provider boundary

- Keep stable machine keys for unchanged meanings. Extend the PostgreSQL `document_classification` enum and the Python read enum without deleting historical labels. Define the 19 selectable labels separately from enum iteration in `taxonomy.py`. Use `UNKNOWN` for the Unclassified display state and distinguish AI abstention from a confirmed decision. Keep the 20 registry keys authoritative. Represent a general equipment choice separately from an exact key and allow the five §3.2 hints only for BUS. Validate the mapping against the registry and UI in tests.
- Use one typed payload for predictions and edits with document type, equipment selection (exact key and optional subtype, or general choice), scope and nullable tag. Reject inconsistent combinations in §3. Preserve a null tag on Single and clear it on a deliberate scope change. Do not silently coerce an invalid prediction, infer an assembly attribute or assign a default owner.
- Extend existing list, detail, history and accept responses. Show the current confirmation, latest compatible completed suggestion, newest attempt and inspected coverage independently. Use the existing metadata edit and prediction acceptance endpoints with an expected decision revision. Apply the complete decision atomically under existing project/revision write locks. Check the included association, latest compatible prediction ID and expected revision again on write. Return a stale conflict and refresh on mismatch. Unrelated metadata PATCHes leave the decision intact.
- Keep explicit accept, manual and edited-suggestion provenance, including the source prediction and edited fields when applicable. Copy the decision by value on inheritance or unchanged reuse. Revalidate overrides as a whole. Never update a parent revision or create a verified user identity from the act of confirmation. Older labels can be shown with an unambiguous display mapping, e.g. transformer shop drawing → Shop Drawing. Historical type alone establishes neither exact equipment nor Single.
- Milestone C sends all ordered low-detail thumbnails from the current completed processing run in one logical document request. The provider body includes only images as input content. It excludes filenames, native text, OCR text and the original file. The provider-only `classification` object contains document type, equipment and scope. Admission unwraps the three fields and supplies a null tag. The fake and real providers share the internal decision contract. Both require explicit nullable equipment fields in the internal decision. The OpenAI schema omits the tag. The manual API continues to accept omitted optional equipment members. Native text supplementation is a Milestone F evaluation question.
- The strict provider schema admits three branches. A registry selection or a non-mixed applicable general selection permits Single, Multiple or Unknown. Mixed Equipment permits Multiple or Unknown. Not Applicable requires the corresponding equipment choice. Standalone Single-Line Diagram is available only in that branch. Manual tags retain the 1–200 character, non-whitespace and NUL restrictions. Exact registry keys, exclusive general choices and BUS-only subtype hints are preserved. Local validation remains authoritative for every returned decision and provider response. Semantic accuracy and whether a tag is supported by the source remain outside schema validation.
- Check that every thumbnail exists and matches its recorded length and SHA-256. Before dispatch, check image count, base64-expanded serialized payload and estimated context. The limits are 100 images, 16 MiB of serialized JSON and 64,000 estimated tokens, including an allowance of 512 tokens per image, instruction and schema overhead and a 512-token response ceiling. These are local bounds, with broader coverage and latency to be measured in Milestone F. Exceeding a limit or missing a page fails the attempt and leaves manual classification and Standard extraction available. No page batches or partial coverage are used.
- Retain the configured classification model and reasoning. The existing default 60-second invocation timeout is below the task's 600-second soft and 660-second hard limits. The new workflow makes one attempt per claimed run, with explicit Retry and Reclassify. Queue redelivery cannot dispatch the same claimed run again. Different classifier identities, stale processing event IDs and disabled dispatch are fenced. No implicit historical backfill is triggered.
- Persist the ordered inspected page numbers and completed coverage. Only a prediction from the latest completed compatible run is offered as a suggestion. The newest compatible attempt is shown separately. Historical predictions and page classifications remain readable through their existing historical endpoints. Legacy score fields are storage placeholders for new predictions and do not represent model confidence.
- Keep `AI_CLASSIFICATION_ENABLED` and `AI_PROVIDER` independent of extraction consent and `EXTRACTION_EXTERNAL_ENABLED`. Compose retains fake/off defaults. External classification still requires project configuration and permission to process the thumbnails.

**Milestone B wire contract.** The existing metadata PATCH and reuse endpoints accept a `classification_decision` object with `expected_decision_revision`, a complete `decision` and optional `source_prediction_id`. The decision requires `document_type`, `equipment`, `equipment_scope` and `equipment_tag`. Send null for a missing or prohibited tag. Changing among applicable scopes does not require clearing the tag. A deliberate clear uses Unclassified and Unknown with a null tag. For a reuse override, the expected revision belongs to the source association. An inherited or default-reused decision starts a new local revision sequence. The raw stored type remains available alongside its display type. Filtering by a current type includes rows mapped to that display type. Filtering by a historical key remains an exact raw match. PostgreSQL restricts complete decisions and predictions to the 19 writable types. Legacy records without equipment decisions retain their original enum keys.

**Milestone C Documents review.** New uploads start Unclassified. The upload API rejects an explicitly supplied document type other than `UNKNOWN` and directs callers to edit after upload. The metadata PATCH accepts a complete manual decision or a compatible suggestion with its source prediction ID and expected decision revision. The historical type-only accept endpoint is retired. Edits and acceptance never start extraction. Unrelated metadata edits preserve the decision. Reuse copies the source decision and its provenance unless the request supplies a complete override.

**Batch review.** Review Classifications shows all eligible suggestions in the revision, including rows outside register filters. Select All includes every eligible Single suggestion. Manually confirmed documents are protected from bulk replacement. A manual decision marks suggestions from already-requested runs as overridden, even if they finish later. A newer compatible suggestion is available for deliberate review or acceptance from the inspector. The revision-scoped review cutoff is inherited and reused with the decision. Edit any selected or unselected row before confirming. Source previews open in a new tab so the draft stays in place. One confirmation submits the selected snapshots through the ordinary per-document API. Successful rows stay saved when another row fails. Each row retains its own stale-write and provenance check.

### 6.3 Route, identity and execution

1. **Resolve once per document at review.** Apply §4 to the confirmed revision decision after ordinary source and access checks. A pending or failed new attempt does not revoke a valid confirmation. Without confirmation, Standard remains available. Return route or exclusion, reason, confirmed context, selected versus total pages, expected first attempts and maximum reservations in the existing sources/preview dialog. A deferred topology-only document is an exclusion, never a third executable route. Resolve hidden bulk selections too.
2. **Bind approval.** Put the route, effective profile hash, decision revision, provenance and confirmed fields on each `PlannedDocument`. Include these in the existing review hash. Recompute under the submission lock before consuming consent. A changed decision requires review again. Ignore suggestion-only changes. Preserve request-key replay of the same admitted operation. Once submission succeeds, the classification snapshot is immutable for that operation, including during preparation, admission, dispatch and Retry. Later classification edits apply to new reviews. Source availability, authorization and cancellation checks continue independently. Replace the single operation-wide profile comparison in `advance_item` and `live_admission_authorized` with an exact match to the approved item profile for new batches. Preserve validation of prior Standard operations. Recheck access, cancellation, versions, exact source bindings and owning operation at dispatch without consulting mutable classification to reroute.
3. **Separate review identity from execution identity.** Standard retains its existing profile, input hash and document-wide compatible reuse. Store reviewed context and provenance for both routes on the operation item. Run Logs show the classification at submission, the pinned Direct owner when present and the latest scoped review that reused a result. Historical items display only provenance actually recorded. Never attribute a later confirmation to the original call. For Direct, use `context_revision_id` and `context_fingerprint` on the run. Hash the route, revision association, confirmed decision and contract alongside the profile, selected pages and exact binding pairs. Look up compatible work before issuing a new owner UUID. Re-extraction creates a fresh owner on a new run. Retry keeps the original. A tag match never authorizes reuse.
4. **Plan actual work.** For P selected pages Standard attempts P recognition requests plus K attribute requests where 0 ≤ K ≤ P. Keep the existing committed no-eligible-attributes outcome on other successful pages. Direct plans P attribute units and zero recognition units, even when a page may yield nothing. Reserve per document up to `min(max_calls, P × stage_count × max_attempts)`, reject if the first-pass maximum exceeds the run cap, then sum for the operation. Keep separate OCR bounds and existing page, image, token, parallelism and lease limits. Use each item's profile for admission, retries and completion. Show selected page count, route, reason, applicable confirmed type and tag, expected first-pass calls and maximum calls with retries per document. The first-pass estimate is P for new Direct work and P–2P for Standard, with the Standard upper bound contingent on recognition. Reuse can reduce actual calls.
5. **Build Direct only from a checked run owner.** Bind version, page context, owner snapshot digest, one opaque reference, confirmed type, optional subtype, scope, document type and nullable tag. Send the same pinned page rendition and `attribute_catalog_for_types` for the exact type. Treat metadata as data. Attach no synthetic recognition, parent, evidence or prior page outputs. The Standard prompt requires recognized occurrences and an assertions-only response. Use a separately pinned Direct envelope with common attribute rules and a bounded discrepancies list. Preserve Standard prompt bytes, definitions, notes, guidance, model settings, schema, manifest and request digests.
6. **Publish through the existing transaction.** Validate each prerequisite independently, then share the reference-to-type map, claim admission, normalization, support traces, quarantine and evidence logic. Direct permits INDIVIDUAL with its sole reference, UNCERTAIN with that possible reference, or UNASSIGNED with none. Reject SHARED or foreign references without remapping. Keep uncertain and unassigned claims separate from established links. Bind discrepancy kind, reported detail and optional source location to this page and owner. Preserve invalid-locator diagnostics and valid sibling claims. An invalid envelope cannot publish. Recheck exact body, audit binding, lease and prerequisite at settlement. No automatic recovery calls for unknown outcomes.
7. **Read without rewriting.** Present one confirmed candidate even for a successful Direct run with zero assertions. Show zero recognized occurrences, zero recognition calls and actual page completion. Distinguish “no attributes returned” from Standard’s empty recognition. Keep a failed run out of effective-result selection. Expose pinned owner provenance and use the existing explicit Re-extract action. Milestone E adds current-decision comparisons and groups only equivalent assertions under the same run owner after filtering and before pagination. Use exact canonical values and units, matching condition, origin and disposition, and compatible support, uncertainty, rationale and calculation inputs. Keep uncertain comparisons separate. Expose group count and distinct assertion count, stable expansion to each original ID and signed evidence. Do not use rounded display strings, treat group size as confidence or merge Standard occurrences.

**Specification dependency.** The [attribute objective](phase-6r-attribute-extraction-objective.md) and [page contract](phase-6r-page-attribute-extraction.md) currently assume recognition establishes the owner. In D, document the narrow confirmed-owner alternative for Direct here. Keep their engineering scope, conventions and Standard requirements intact. The [Phase 4 classification decision](../../decisions/ADR-006-ai-document-classification.md) remains the basis for separating suggestions from revision decisions. Record the narrower compatible-suggestion rule and changed taxonomy when B is approved. A primary subject hint never constitutes extracted equipment.

### 6.4 Database impact and transition

Use forward migrations from `6r_0014t_parent_evidence`. Names below describe proposed changes. Do not edit historical migrations, rewrite results, reset extraction data or mutate the authored model.

| Slice | Smallest required storage change | Integrity proof |
|---|---|---|
| B · Classification | Extend the enum used by `revision_documents` and `classification_predictions` in 0004/0006. Commit new enum values before using them. Add nullable typed decision fields and revision/provenance on the association, document prediction fields, and a bounded inspection manifest on the classification run. Reuse the accepted prediction FK for acceptance and distinguish an edit's source | Old rows remain readable with no new owner authority. Enforce field combinations, document-only prediction scope and same-document links. Keep completed predictions immutable and the one-live-identity index. Exercise edit, clear, copy and race cases |
| D · Intent and owner | Extend existing operation item JSON and pinned run configuration. Add an explicit route discriminator for extraction runs, preserving historical Standard and local enrichment. Use one immutable run-owner row keyed by run, with unique owner ID, revision/document binding, decision snapshot and digest | Enforce exactly one owner for Direct before work can commit, none on Standard or enrichment. Check initiating association, revision and source together. The new operation item trigger validates the approved classification and makes its scope immutable. The deferred Direct owner guard binds the exact snapshot, selected pages and profile to the original consented operation. Read prior operation payloads using their original pins |
| D · Work and results | Extend `ck_extraction_purpose_metadata` and `extraction_binding_guard` in 0012 for a validated Direct profile with only ATTRIBUTE_EXTRACTION. Update `extraction_stage_guard` and the 0011 result check. Add a run-owner reference and digest alternative to the page-upstream FK | Recognition remains Standard only. Standard Stage 2 still requires a completed same-run, same-page recognition hash. Direct requires its own run-owner composite FK and digest, no upstream unit and no recognition skip. Reject missing or simultaneous prerequisites, wrong stages and invalid retry metadata |
| D–E · Publication and audit | Keep page candidates and fragments. Prefer a small Direct owner association referencing the run owner and exact assertion/run/page/unit over weakening `extraction_attribute_owners`. Store discrepancies in the immutable page result. Adapt 0014o and successor result, owner, support, audit and deferred completeness checks. Extend restricted Debugger projections and grants minimally | Enforce mutually exclusive link paths, cardinality, source, assertion ordinal, trace and request hashes. Preserve lease fencing and atomic response, assertion, owner and evidence publication. Corruption must roll back and settle without partial projections |

**Migration risk.** `stage_execution.require_extraction_schema` accepts only the exact current head. Even B's taxonomy migration would disable Standard with the old binary. Update the expected head and schema fixtures together at each deployable boundary. Test clean creation and populated upgrades on disposable databases, including historical profiles, prediction links, in-flight simulations and original result/audit digests. Verify mismatched versions fail closed. Coordinate API and workers with drained work before any later authorized cutover. Rehearse restoring a compatible snapshot and binary on disposable services. No destructive downgrade or replay of historical work.

## 7. Implementation plan and acceptance gates

Proceed in order. Each milestone depends on review of the preceding one. Keep the specification here and collect verification in one qualification record during implementation.

### A — Architecture audit and implementation plan · complete for review

The baseline, dependency trace, proposed database changes, contracts, test cases, risks and decisions are in this document. The [roadmap](../ROADMAP.md) and [status](../PROJECT_STATUS.md) separate routing from Phase 6.6 format expansion. Exit requires review of the decisions in §10 before the affected implementation. No migrations, provider calls or deployment in A.

### B — Taxonomy and persistence · implemented for review

1. Freeze writable keys, historical read mappings, validity matrix, provenance and revision semantics. Extend shared models, API schemas, filters and UI types without changing extraction behavior.
2. Deliver the classification migration and exact schema gate together. Update metadata, acceptance, inheritance and reuse writers under the existing lock order. Preserve upload classification in B. Coordinate its frontend and API removal in C. Exercise the proposed Direct database invariants on disposable data before locking in the D design.

**Exit.** Test all 19 labels, 20 exact types, five hints, four general choices and four scopes. Cover invalid combinations, false broad mappings, nullable and cleared tags, unknown legacy keys, stale edits, foreign predictions, removal/restore, read-only revisions and independent child overrides (T05, T07, T09, T10, T13). Pass fresh and populated upgrade tests, historical reads and a Standard smoke test. Extend `test_classification_domain`, `test_classification_api`, `test_documents_mutations_api`, `test_revision_documents` and schema tests.

### C — Automatic classification and Documents review · independently approved at `2b4dd53`

1. Version the document classifier, align the fake and external contracts, log inspected coverage and make dispatch and acceptance identity checks consistent. Keep old page predictions readable.
2. Remove upload classification. Reuse inspector, editor, reuse dialog, filters, polling and accessible controls. Add separate suggestion and confirmed summaries, manual entry, explicit acceptance, batch review, failure and retry states. Until D, offer only existing extraction behavior.

**Exit.** T01, T02, T04–T07, T10 and T14 pass for classification. Include duplicate delivery, profile drift, disabled dispatch, delayed results, failed reclassification, dense interior scan pages, manual edits during polling and hidden selections. Confirm zero extraction calls from classification actions. Exercise processing and classification worker, service, API, evaluation, mocked OpenAI adapter and Documents component tests.

### D — Single-equipment extraction · implemented for independent review

1. Implement the server route decision and mixed-document batch preview first. Bind consent, per-item profiles, scope and owner inputs through synchronous submission and asynchronous preparation.
2. Add Direct storage, profile, transport and prerequisite validation together. Include the discrepancy envelope and its integrity checks here so the contract need not change in E. Reuse existing claim validation, page concurrency, settlement and signed evidence. Test every owner boundary with invalid inserts.
3. Expose route, reason, counts, owner provenance and compatible retry controls in the existing launch dialog, Run Logs and authenticated Debugger. Keep this work off a deployment target until review surfaces in E are ready.

**Exit.** T02–T07 and T09–T14 pass for execution. Include mixed batches, duplicate submissions, reuse/detachment, late cancellation, source changes, reordered completion, unknown outcomes, empty/partial results, zero recognition dispatch for Direct and no bypass of consent. Compare Standard wire bytes and identities to `c2ace73`. Run profile, stage-contract, operations, parallel, page-admission, canonical publication, schema and Debugger integration suites.

### E — Grouping, discrepancies and historical review

**Backend scope.** Extend the existing revision-scoped run and publication reads. The Direct review endpoints query the immutable assertion, owner and page result projections. Existing Standard extraction and the candidate, sources and signed-evidence contracts remain available.

| Run resource | Contract |
|---|---|
| `GET /attribute-groups` | Direct only. Apply the existing candidate search and filters to original assertions, then group and paginate. Each group reports a deterministic ID, exact canonical value and unit, assertion context, original assertion count and page numbers. The page reports both group and original assertion totals independently of page size. |
| `GET /attribute-groups/{id}/observations` | Expand matching members using the same filters. Return original assertion IDs, values, source expressions, conditions, page and attempt IDs, evidence IDs, and full assertion and calculation-input locator decisions. The ordinary signed evidence endpoint resolves persisted fragment IDs. |
| `GET /review-issues` | Return paginated Direct Stage 2 reported discrepancies and deterministic potential attribute conflicts as separate categories. Provider-reported issues retain their original detail, page and locator decisions and use the existing signed run-source image endpoint. |
| `GET /review-issues/{id}/observations` | Expand a potential attribute conflict into its paginated original assertions and evidence. Scope cursors to the revision document, run, resource, selection and filters. Direct-only resources require an accessible Direct run. |
| `GET /runs/{run_id}` | Include an additive `classification_review` with original and current classification fields and routes, changed fields, severity and explanation. Preserve the separate original submission and later reuse projections. |

**Pagination during publication.** Attribute group and review issue lists and their observation expansions bind cursors to the run’s published page results. Each response uses the same page result set for totals and items. Once another page publishes, a cursor for the previous set returns HTTP 409 with code `extraction_review_changed`. Restart the affected list without a cursor.

**Grouping policy.** Compare one confirmed owner, the exact attribute, canonical numeric value and unit, condition, origin and disposition. Decimal scale alone does not affect numeric equality. Match source expression kind, support status, review reasons and locator coverage without comparing page coordinates. Preserve all original source expressions and fragments in expansion. Derived assertions require identical rationale. Calculated assertions also require identical ordered engineering inputs and input locator availability. Keep assertions separate when normalized values or individual ownership are missing, inputs are uncertain, or evidence has invalid locators, mismatches, overflow, competing claims or no usable support location. A group does not choose a preferred observation.

**Conflict policy.** Compare exact canonical values for an individually attributed attribute within its value type, unit and technical disposition. Compare Specified and Provisional assertions within their own dispositions. Distinct explicit conditions, alternatives, requested modifications and review comments do not create conflicts merely because values differ. Flag unequal values at the same stated condition. Where a condition is missing, flag the missing-condition observations and other observations with a differing value. Match recorded conditions literally. Conditions with different wording are kept separate, and semantic condition reconciliation remains deferred. Conflict detection is independent of grouping and preserves unresolved engineering choices.

**History policy.** Compare the original confirmed execution context with the current saved revision decision. Ignore suggestion and provenance-only changes. A route, applicability or scope change warrants review, as does changing the exact Direct equipment type or subtype. Clearing a meaningful classification produces a warning even when the route and scope agree. Tag and document type changes are informational while context otherwise agrees. A Standard-to-Standard change of primary type or subtype is informational when scope and applicability agree. Historical Direct owner snapshots provide the original subject when full review provenance is unavailable. Standard reuse in another revision does not supply an original snapshot for that revision. Retry and Resume keep their original approval. Re-extraction requires deliberate review and consent.

**Acceptance.** Qualify backend portions of T03, T06, T08–T10 and T13 using disposable services. The separate UI follow-up owns group and issue presentation, historical comparison views, and desktop, mobile and keyboard checks. Milestone E remains open until those checks pass.

### F — Evaluation and closure

Run all scenarios on disposable services, repeat the publication rollback case under concurrency and qualify packaged API, workers, web and Debugger. Verify provider isolation, migration compatibility, lint, typing, build and browser workflows. Run only separately approved engineering comparisons.

**Exit.** Record T01–T14 results, exact identities, failed checks, costs and unmeasured cases under §9. Require independent disposition of engineering limitations and no unresolved integrity failure. Update project status and confirm the Phase 6.6 handoff. Release and deployment require separate decisions.

## 8. Acceptance scenarios

Run these with deterministic fixtures before considering paid evaluation. Call counts below assume successful first attempts and exclude separate classification calls.

| ID | Scenario | Expected result |
|---|---|---|
| T01 | Upload a batch of existing supported file types | No classification dropdown. Each successful new processing run queues classification once. Failed processing has no classification dispatch |
| T02 | AI suggests Single while an engineer starts Standard extraction | Standard stays available. A late suggestion cannot modify the approved route or an earlier manual edit |
| T03 | Confirm one transformer across 15 eligible pages, including a page with no tag or rating | One owner, zero Stage 1 calls, 15 direct Stage 2 calls. Empty pages add no invented values. A null equipment tag works |
| T04 | Generator on pages 1–39, and a separately supplied eligible breaker on page 40 | Mixed Equipment / Multiple. One classifier request includes all 40 thumbnails in order. With all pages selected for Standard extraction, 40 Stage 1 calls and Stage 2 only for eligible results |
| T05 | Transformer views versus five units, panelboard pole-count cases from §3.3, multiple panelboards, switchboard with eligible breakers, MCC with independently extractable starters, panelboard with separately supplied transformer, and eligible breaker with integral trip unit | Transformer / Single versus Transformer / Multiple. Apply §3.3 to the pole-count cases. Multiple panelboards and assemblies with eligible members retain their type with Multiple scope. Count a starter only where it maps independently to a supported registry type. The separately supplied transformer makes the package Mixed Equipment / Multiple. The integral trip unit leaves Breaker / Single |
| T05 manual tag checks | One LP-1 panel with only 1P/2P breakers, eligible 3P breakers or indeterminate poles. One SWBD-1 or MCC-1 with eligible members. Two panelboards or transformers, panelboard plus separately supplied transformer, standalone SLD | LP-1 with Single, Multiple and Unknown respectively. SWBD-1 and MCC-1 with Multiple. Null for two principal occurrences, Mixed Equipment and Not Applicable. A tagged Multiple or Unknown follows Standard extraction |
| T06 | Scanned package with a secondary device on a dense interior page | Send the full ordered thumbnail set or fail before dispatch. Include in false-Single evaluation. The later Direct workflow must report contradictory pages without rerouting |
| T07 | Standalone SLD, embedded diagram in a transformer submittal, generic catalogue and unsupported transformer type | SLD has both equipment fields N/A. Embedded diagram preserves Shop Drawing. No direct assignment from generic options or an unsupported registry type |
| T08 | Repeated ratings, different cooling conditions, two conflicting impedances and different origins | Group only equivalent assertions. All evidence remains inspectable. No automatic resolution or double counting of original records |
| T09 | Edit confirmed type, tag or scope before submission, during preparation, during execution and after completion | Refresh stale preview. Preserve active and past runs. Reuse only compatible results and explicitly start any new extraction |
| T10 | Reuse a document across revisions with different confirmed subjects | Shared source and valid machine suggestion. Separate decisions and no incompatible owner or result reuse |
| T11 | Fail one page, retry, cancel, resume, redeliver work and simulate an unknown provider outcome | Preserve committed pages and owner IDs. No duplicate publication, unauthorized resend or reconstruction of missing evidence |
| T12 | Attempt cross-run ownership, wrong-page Standard prerequisite, or corrupted evidence publication | Reject and roll back invalid publication. Verify settlement and absence of partial projections, including the historical rollback regression |
| T13 | Open historical and new runs from Documents and authenticated Debugger | Correct route, owner provenance, evidence and audit readback. Legacy identities remain readable. Read-only revisions reject edits |
| T14 | Classification disabled, provider unavailable or malformed suggestion returned | No implicit confirmation. Surface a clear state and permit manual classification and Standard extraction |

## 9. Evaluation and sign-off

**Software gate.** All T01–T14 scenarios must pass. Require zero silent route changes, AI-only confirmations, fabricated recognition results, unauthorized dispatches, wrong-owner database links, partial publications or lost historical evidence. A settlement failure, unexpected resend, attribution across revisions, changed Standard request or bypassed permission stops progression. Preserve first-failure diagnostics. A subsequent passing test alone does not resolve a failed integrity check.

**Engineering corpus proposal.** Use six development documents and six unseen holdouts. Independently label one complete file per row in each split. Avoid repeated pages or revisions of one package across splits. This is a sampling plan, not a claim that holdout files have been obtained or adjudicated.

| Case | Development target | Independent holdout target | Reviewed expectation |
|---|---|---|---|
| 1 | Multipage two-winding transformer submittal | Different supplier, single two-winding transformer | Single. Include one sparse page, cooling conditions and repeated ratings |
| 2 | Tagged induction motor datasheet | Untagged synchronous generator nameplate | Single exact type. Include nullable tag and an unrelated reference tag |
| 3 | Panel schedule with source-reviewed breaker pole counts | Multi-device assembly package | Retain assembly type. Verify 1P/2P exclusion, supported 3P inclusions and appropriate Unknown for unreadable pole counts. Distinguish independently extractable members from integral components |
| 4 | Long scan with a separately supplied eligible breaker | Different package with a separately supplied type on an interior page | Mixed Equipment / Multiple when the distinct device sits outside the assembly. Compare observed coverage with complete-file labels. Test a deliberately wrong Single only in isolation |
| 5 | Repeated identical supplied units | Different repeated equipment type | Multiple even with identical model descriptions |
| 6 | Generic product catalogue | Standalone system SLD | No Direct. Check unselected alternatives and topology deferral separately |

Use existing Phase 6R material only as development data after checking whole-file scope. The four 33-byte files in `evals/classification/fixtures` exercise the fake classifier only. Extend the existing evaluation manifest and reuse extraction fixtures. Before any paid test, independently review and pin file and page digests, inspected pages, expected labels, exact subjects and tags, eligible routes, contradiction pages, registry opportunities, evidence requirements and ambiguous cases. Keep restricted files outside Git. Freeze requested bodies, profiles, prices, retry policy, maximum attempts, budget and stop conditions under separate authorization.

| Measure | Scoring and proposed decision |
|---|---|
| Classification | Report exact type, registry and hint, scope confusion and abstention by split. Count false Single among all suggested Singles and among true Multiples. Report missed true Singles and unavailable suggestions. Require review of every false Single. All-Unknown cannot establish usefulness |
| Direct versus Standard | Pair the same selected pages of the four confirmed Single cases, using Standard before confirmation and Direct after. Include sparse and empty pages and Standard skips. Compare engineering-correct owner-linked recall over all frozen opportunities, accepted assertion correctness, wrong owners, missed secondary equipment and discrepancies over known contradictions. Review every misassignment and material loss. Do not credit a confirmed owner as AI recognition |
| Evidence and usability | Score readable values, contextual sufficiency and occurrence localization independently from engineering accuracy. Trace each grouped member to its original page and source. Verify correction, conflict visibility and access to the prior run |
| Cost and reliability | Separate classification calls and explicit retries from extraction. Report actual admissions, skips, errors, tokens, elapsed time and spend per route. Direct can send pages that Standard skips |

Keep failed cases in denominators, report indeterminate judgments separately and show counts alongside rates. With only six files per split this is a feasibility screen. Approve numerical quality gates and final source identities before any live execution. Without live evidence report software qualification only. Carry forward the [seven accepted Phase 6R exceptions and operational limits](../PHASE6R_ENGINEERING_QUALIFICATION.md#independent-acceptance-decision), including historical Retry restrictions, the unexplained settlement failure and lack of an exact combined live trial. They grant no exceptions to the new route.

## 10. Decisions for independent review

The product requirements in §§2–5 stand. The following implementation defaults remain proposals.

| Decide before | Recommendation | Consequence or alternative |
|---|---|---|
| B · Decision writes | Approved. Require complete atomic classification edits and an expected decision revision. Keep historical labels read-only where ambiguous. Keep upload compatibility through B. Remove upload classification in C | Update API clients and UI together. Do not silently discard supplied metadata. Explicit reuse copies the decision and provenance by default. A full replacement may clear both |
| C · Batch acceptance | Approved. Select All covers every eligible suggestion in the revision, including Single | One explicit confirmation with per-document revisions and individual results |
| C · Inspection coverage | Approved. Send every ordered thumbnail in one bounded call with no document text | Preserve historical page predictions. Evaluate native text supplementation and full-file quality in F |
| D · Applicability | Require an affirmative supported subject within Phase 6R scope. Generic options, unresolved types and mixed topology never qualify by label. For unclear but potentially applicable content offer Standard. Exclude confirmed topology-only or clearly inapplicable material with a reason | Start with §4 and the qualified source scope. Require an exact type and a confirmed Single decision across applicable source types. Never route by filename, confidence or selected page count |
| D · Storage and contract | Use the existing context pair, a run owner and separate Direct links. Use one operation policy with route-specific profile pins on planned items. Validate the two ownership alternatives in PostgreSQL before final DDL | Reject any design that weakens Standard or invents page recognition. Use the bounded discrepancy envelope and a distinct successful empty-attributes outcome |
| F · Engineering sign-off | Freeze independent sources and numerical gates after reviewing actual opportunity counts. Default to deterministic verification until a live comparison has explicit approval | Report untested scope and avoid general accuracy or cost claims from fixture results |

## Repository references

The following links are pinned to the Phase 6R closeout revision. They describe the implementation before Phase 6.5.

- [Roadmap and phase sequencing](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/docs/ROADMAP.md)
- [Run identity and page planning](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/packages/extraction/src/powerforge_extraction/run_planning.py)
- [Preview and provider limits](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/packages/extraction/src/powerforge_extraction/operation_plan.py)
- [Stage 2 prerequisite checks](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/packages/extraction/src/powerforge_extraction/stage_execution.py)
- [Database publication and ownership constraints](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/database/migrations/6r_0014o_attribute_publication.py)
- [Classification sampling defaults](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/packages/document-classification/src/powerforge_document_classification/profile.py)
- [Start Extraction interface](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/apps/web/src/components/start-extraction-dialog.tsx)
- [Equipment types](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/packages/engineering-model/src/powerforge_engineering_model/enums.py)
- [Registry definitions and bus subtypes](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/packages/engineering-model/src/powerforge_engineering_model/registry_v1.py)
- [Document classification acceptance and reuse](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/services/api/src/powerforge_api/services/document_service.py)
- [Local provider settings](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/docker-compose.yml)
- [Phase 6R qualification and exceptions](https://github.com/adilzafar66/PowerForge/blob/c2ace73dca37138a2fc47fd601f335754654e388/docs/PHASE6R_ENGINEERING_QUALIFICATION.md)
