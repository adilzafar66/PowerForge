# F1-B2 recognition decisions

[Authoritative specification](../../../docs/specs/phase-6r-equipment-investigation.md#3-binding-f1-b2-architectural-decisions)

The revised objective is to recognize supplied equipment using the registry, retain identifiable equipment tags and supporting source locations, and ultimately publish unique equipment configurations within each document. Investigation A measures page-local recognition before imposing final uniqueness or requiring localization.

- **D01–D03 · Output and supplied scope.** Distinct identical physical devices can contribute to one final configuration. AI interprets which equipment belongs to the supplied scope. Empty spaces, alternatives, generic legends, reference-only equipment, out-of-scope equipment, and unclassifiable equipment do not become entries. Excluded content can still inform extracted attributes. The upstream Eaton breaker is reference-only.
- **D04–D06 · Recognition contract.** The target requires supported registry type, identifiable tag if present, and supporting source locations. Remove lifecycle qualification and evaluate the removal of source description and tag state. Consider server-owned local identifiers. The A1–A3 diagnostic contracts omit localization.
- **D07–D09 · Classification and evidence.** Explicit descriptions and justified engineering inference can establish a type. Omit unsupported or insufficiently classifiable equipment in the target workflow. Prefer specific type and tag sources, with approximate or justified whole-page evidence permitted. Stage 2 evidence requirements remain independent.
- **D10–D12 · Equivalence.** Compare type, tag, and complete established registry-associated attribute sets and values, including established inference and exact normalized equivalence as originally proposed. See D19–D22 for the governing Stage 2 scope and open sufficiency criteria. Mapping status, wording, raw unmapped data, citation counts and internal identifiers do not define identity. Partial, uncertain, invalid or unresolved values cannot prove equivalence. Differing tags or registry attributes keep entries separate. Joining tagged and untagged observations requires source-established identity.
- **D13–D14 · Scope and provenance.** Keep page-scoped model execution. Deduplicate only inside the same document. Preserve each supporting occurrence and location, including enough information to split a proposed group if Stage 2 reveals a registry-associated difference.

## Existing boundaries

- [Stage contracts](../../../packages/extraction/src/powerforge_extraction/stage_contracts.py) bind provider equipment observations to their exact internal page result. The current local reference identifies the observation for Stage 2 ownership. The schema includes detailed evidence, optional source description, tag state and qualification.
- [Stage assembly and handoff](../../../packages/extraction/src/powerforge_extraction/stage_execution.py) pins the complete prerequisite and projects it into Stage 2. The registry attribute catalog follows recognized types. Server-assigned IDs would need to remain stable through preparation, identity hashing, evidence, and publication.
- [Publication](../../../packages/extraction/src/powerforge_extraction/publication.py) uses recognition fields in display metadata, evidence localization and attribute-owner eligibility. Offline scoring leaves publication behavior intact.
- The [execution profile](../../../packages/extraction/src/powerforge_extraction/extraction_profile.py), [provider body](../../../packages/extraction/src/powerforge_extraction/provider_body.py), [worker audit capture](../../../services/extraction-worker/src/extraction_worker/openai_extraction.py) and [F1-B ledger](../f1b/live_baseline.py) provide patterns for approved dispatch, recovery and exact output custody. A bodies contain no internal stage envelope and stay outside production admission.
- The [layout ablation dependency review](../f1a/TABLE_ABLATION_REPORT.md#dependency-inventory) covers the role of native geometry, positioned readings and table context in both stages. The A arms use the same canonical analysis raster and exclude supplemental source projections.

## F1-B5-E closeout decisions

The boundaries above describe the investigation baseline. The canonical Stage 1 resources and behavior are specified by the [approved recognition architecture](../../../docs/specs/phase-6r-equipment-recognition.md) and the [F1-B5 freeze](../f1b5/PREFLIGHT.md).

- **D15 · Production recognition.** Retain the canonical image-only prompt, registry, provider schema, individual occurrences, server-owned IDs, approximate evidence, lease-fenced admission and publication, existing audit and Stage 2 prerequisite projection.
- **D16 · Candidate disposition.** Reject the F1-B5-D candidate under the frozen gates. Preserve its prompt and comparison artifacts in evaluation. Close the proposed fresh independent candidate validation. No new recognition optimization is authorized.
- **D17 · Quality status.** Architecture and operational validation are complete. Development achieved C3 parity on principal measures. Independent holdout quality failed. Acceptance of the remaining scope, completeness, quantity and localization limitations is pending review.
- **D18 · F1-C boundary.** Retain individual recognition and Stage 2 processing. Document-level equivalent-configuration consolidation and same-subject cross-page reconciliation are separate offline investigations. Preserve provenance. No production mechanism is approved.

[Closeout and acceptance proposal](../f1b5/RECOGNITION_CLOSEOUT.md) · [F1-C investigation roadmap](../f1b5/F1-C-ROADMAP.md)

## Stage 2 decisions governing F1-C

- **D19 · Authority and scope.** The [approved Stage 2 Attribute Extraction Objective](../../../docs/specs/phase-6r-attribute-extraction-objective.md) governs F1-C and subsequent Stage 2 architecture. Extract every determinable applicable registry-associated attribute independently for each recognized occurrence. Raw-unmapped extraction and active external document retrieval are outside initial scope. Investigate removal of the legacy raw-unmapped path while preserving audit and original source evidence.
- **D20 · Establishing values.** Preserve explicitly established values and conditions, including explicit compound components and unresolved conflicts. Use calculated and inferred origins to supplement missing values with traceable rationale. Representations for the three origins, calculation input provenance, abstention and preserving reviewable values despite scalar-parser limits are open C3 work.
- **D21 · Review and ownership.** Approximate evidence may suffice. Investigate which detailed locator and association fields are needed. Preserve explicit sharing, single uncertain claims with plausible owners, and tightly scoped unassigned review as distinct concepts. Keep deterministic integrity checks and uncertainty independently visible.
- **D22 · Configuration equivalence.** Use only registry type, exact nullable tag and sufficiently established registry-associated values. Earlier treatment of established inference and complete sets in D10–D12 is historical. C4 will determine sufficiency and how to handle calculated and inferred values and applicability. Uncertain or unassigned claims cannot establish values for consolidation. Same-subject cross-page reconciliation is separate. [Investigation roadmap](../f1b5/F1-C-ROADMAP.md)

## F1-C3-E Stage 2 contract closeout

- **D23 · Value and disposition.** Use an optional typed scalar plus meaningful registry-associated original expression. Decompose across different attributes. Choose a scalar within one attribute only when semantics and source establish that role. Preserve printed alternates, conditions, provisional or alternative sources, review comments and requests. Use no general equivalence tolerance and no structured compound carrier in the initial design.
- **D24 · Evidence and verification.** Use region-first evidence with specific whole-page context when needed. Preserve original binding and internal source provenance. Manual engineering review establishes correctness. Supplement with inexpensive reliable checks and keep mechanically intact review candidates.
- **D25 · Origins and owners.** Retain EXTRACTED, CALCULATED and INFERRED with explicit-value precedence and independent uncertainty. Keep one assertion for any owner mode. INDIVIDUAL and SHARED require support. UNCERTAIN and UNASSIGNED do not establish owner values. Check definition compatibility separately from numeric equality. Carry document-wide precedence and complementary cross-page source observations into F1-C4.
- **D26 · Evaluation boundary.** Contract direction is closed for investigation. Concrete provider encoding, storage, review surfaces and any paired source experiment remain separate approvals. [Refined Stage 2 proposal](../f1c3/PROPOSAL.md)

## F1-C4-P1 architecture screening

- **D27 · Scope before reconciliation.** Compare page versus document scope and two-stage versus combined execution under the same engineering objective. Retain distinct physical subjects, provenance and source binding in all arms. Configuration equivalence remains downstream.
- **D28 · Review gates.** P1 freezes offline inputs only. P2 paid screening, P3 independent validation and P4 selection each require separate review. No current production decision is reopened until the screen and selection justify it. [Feasibility and authorization proposal](../f1c4p1/REPORT.md)


## F1-C4-G1 architecture direction

- **Global identity.** Keep one recognition request and separate page-level attribute requests in the candidate. Stage 1 interprets the entire admitted document and returns one occurrence per supplied physical subject and a strict list of relevant pages. Preserve distinct subjects with equivalent configurations. This was the candidate under evaluation. The closeout below records the final decision.
- **Handoff and safeguards.** Server-owned ordinal identities are scoped to the committed inventory. A page sees only its associated equipment and local recognition evidence. Invalid locators remain diagnosable and ineligible. Accept exact JSON integers for NUMBER through registry validation without changing the original proposal. Preserve the F1-C3-E review dimensions, claim history, owner checks and explicit-value precedence.
- **Gate.** G1 is offline. G2 measures recognition and page associations before G3 measures page-level attribute ownership and availability. G4 measures independent and larger documents and resilience. Production adoption requires a recorded decision based on both quality and operational gates. [Feasibility report and evaluation proposal](../f1c4g1/REPORT.md)


## F1-C4-G closeout

- **D29 · Architecture retained.** Close F1-C4-G and reject the tested document-wide Stage 1 architecture. Retain page-level recognition followed by separate page-level attribute extraction. G3 and G4 will not run. Defer automatic cross-page physical reconciliation and further architecture experiments.
- **D30 · Engineering basis.** G2-R improved association precision on matched reviewed subjects from 11/38 to 13/13 and positive edges from 11/25 to 13/25. Target subject recall improved only from 6/17 to 7/17. Seven entries grouped distinct breaker positions without individual identity, all locators were whole-page, and all 12 remaining missed edges belonged to omitted or non-individuated targets. Preserve the original results, artifacts and denominators. [G2](../f1c4g1/G2-RESULTS.md) · [G2-R](../f1c4g1/G2R-RESULTS.md)
- **D31 · Stage 2 specification boundary.** Resume the approved F1-C3-E direction. Preserve independent occurrences, immutable attribute assertions and source evidence. Configuration equivalence remains downstream. Review wire and admission, ownership and evidence, execution profile, persistence and cutover, and verification gates before implementation. No paid evaluation or production change is authorized by this closeout. [Stage 2 specification roadmap](../f1b5/F1-C-ROADMAP.md#f1-c5--finalize-the-page-level-stage-2-specification)


## F1-C4 offline reconciliation findings · historical

- **D32 · Physical links for review.** Preserve D29 and D31. The post-extraction investigation evaluated document-local links over existing page occurrences. Recommend affirmative source evidence or reviewer-confirmed links, independently of matching tags or attributes. Insufficient or conflicting identity stays unresolved. Do not union overlapping pairwise matches through a bridge.
- **D33 · Precedence.** Compare claims only once the subject, registry definition, condition and disposition are established. Applicable explicit assertions take precedence over supported derived alternatives. Preserve alternatives, conflicting explicit values, conditions, source evidence and unresolved ownership without overwriting claims.
- **D34 · Configuration review.** Preserve physical members. Compare only registry type, exact nullable tag and sufficiently established exact registry values. Reviewed material coverage gates equivalence. Sparse overlaps, unresolved material claims and unknown applicability cannot establish equivalence. Existing registry requirements do not provide a complete discriminator policy. Initial review needs no new registry metadata or AI calls. Implementation decisions and approval remain open. [Investigation and replay](../f1c4/REPORT.md)

## F1-C4 autonomous architecture correction

- **D35 · Autonomous completion.** Supersede the reviewer prerequisite in D32–D34. Reconcile physical subjects, establish applicable condition comparability and precedence, and consolidate equivalent configurations autonomously when support is sufficient. Explicitly abstain and keep unresolved entities separate where necessary. Review can verify or correct results after extraction completes. Keep D29’s page-level architecture and the approved Stage 2 objective.
- **D36 · Candidate architecture.** Evaluate a deterministic reducer with bounded, source-bound semantic proposals over completed page outputs. Exact tags and required-only attribute sets are unsafe as automatic gates. Preserve group-wide checks, exact values, source bindings, conflicts and original provenance. Preserve the approved uniqueness basis of registry type, exact nullable tag and sufficiently established registry values. No new AI execution path or registry metadata is approved here.
- **D37 · Evidence and gate.** Preserve the historical adjudicated mechanics tests and separately score autonomous decisions. Review the new offline results and bounded downstream evaluation proposal before further work. No paid calls or production changes are authorized. [Autonomous reconciliation investigation](../f1c4/AUTONOMOUS-RECONCILIATION.md)


- **D38 · Downstream evaluation preflight.** The [six-packet preflight](../f1c4/preflight/REPORT.md) evaluates post-extraction decisions over existing page-bound evidence. Global Stage 1 remains rejected. Compare deterministic and hybrid outputs over the same source excerpts, maintain autonomous fallback and score retrieval separately from reduction. The packet role profile is a feasibility probe and does not set registry metadata or production equivalence requirements. No live dispatch is approved.


## F1-C4 feasibility closeout and F1-C5 review gate

- **D39 · Preferred downstream direction.** The [six-call F1-C4 live evaluation](../f1c4/preflight/LIVE-RESULTS.md) met the frozen feasibility gates. It added two independent-packet physical links, one exact configuration grouping, one condition comparison and one explicit-precedence decision. Adopt bounded semantic proposals plus deterministic validation and consolidation as the preferred autonomous downstream direction. It remains subject to independent validation once representative revised Stage 2 outputs exist. Defer further reconciliation tests until then. Global Stage 1 stays rejected and reviewer-dependent completion stays rejected.
- **D40 · Page-level Stage 2 successor.** Submit the [production specification](../../../docs/specs/phase-6r-page-attribute-extraction.md) and [implementation plan](../../../docs/specs/phase-6r-page-attribute-implementation.md) for review. Preserve independent page occurrences, exact source and derivation provenance and immutable claims. No production changes, migrations, reconciliation implementation or paid calls are authorized by this closeout.


## F1-C5 clean-cutover revision

- **D41 · Single successor, extraction-only cleanup.** Reject historical extraction compatibility. The Stage 2 cutover removes superseded runtime contracts, readers, adapters, prompts, configuration, fields, guards and consumer paths. Separately authorize the exact extraction data cleanup after the dependency audit and disposable rehearsal. Preserve unrelated application data, source-processing artifacts and isolated historical evaluation records. Keep the current Stage 1 architecture and parallel page processing.
- **D42 · Automatic eligibility and quality gates.** Canonical assertions carry server-derived reconciliation eligibility and review-only reasons. Eligibility represents supported input to later autonomous processing, with manual review available after extraction. Freeze measurable attribute completeness, engineering correctness, unsupported-assertion and end-to-end recall gates before any live validation. [Revised Stage 2 specification](../../../docs/specs/phase-6r-page-attribute-extraction.md) · [Approved milestone structure and revised plan](../../../docs/specs/phase-6r-page-attribute-implementation.md)

## F1-C6 equipment-document boundary

- **D43 · Acceptance scope.** Phase 6R equipment extraction covers shop drawings, manufacturer submittals, model-specific datasheets and nameplates, including equipment-specific diagrams inside manufacturer shop drawings. Standalone consultant single-line and system distribution drawings belong to topology extraction. Preserve the F1-C5 results, report Branford separately, and retain the Johnston County negative control in the scope-adjusted safety and quality denominators. Acceptance thresholds are unchanged. Targeted production corrections and a live campaign require separate approval. [Engineering objective](../../../docs/specs/phase-6r-attribute-extraction-objective.md#2-attribute-extraction-scope) · [F1-C6 investigation](../f1c6/REPORT.md)
