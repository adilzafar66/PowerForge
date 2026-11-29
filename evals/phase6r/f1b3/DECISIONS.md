# F1-B2 recognition decisions

[Authoritative specification](../../../docs/specs/phase-6r-equipment-investigation.md#3-binding-f1-b2-architectural-decisions)

The revised objective is to recognize supplied equipment using the registry, retain identifiable equipment tags and supporting source locations, and ultimately publish unique equipment configurations within each document. Investigation A measures page-local recognition before imposing final uniqueness or requiring localization.

- **D01–D03 · Output and supplied scope.** Distinct identical physical devices can contribute to one final configuration. AI interprets which equipment belongs to the supplied scope. Empty spaces, alternatives, generic legends, reference-only equipment, out-of-scope equipment, and unclassifiable equipment do not become entries. Excluded content can still inform extracted attributes. The upstream Eaton breaker is reference-only.
- **D04–D06 · Recognition contract.** The target requires supported registry type, identifiable tag if present, and supporting source locations. Remove lifecycle qualification and evaluate the removal of source description and tag state. Consider server-owned local identifiers. The A1–A3 diagnostic contracts omit localization.
- **D07–D09 · Classification and evidence.** Explicit descriptions and justified engineering inference can establish a type. Omit unsupported or insufficiently classifiable equipment in the target workflow. Prefer specific type and tag sources, with approximate or justified whole-page evidence permitted. Stage 2 evidence requirements remain independent.
- **D10–D12 · Equivalence.** Compare type, tag, and complete established registry-associated attribute sets and values, including established inference and exact normalized equivalence. Mapping status, wording, raw unmapped data, citation counts and internal identifiers do not define identity. Partial, uncertain, invalid or unresolved values cannot prove equivalence. Differing tags or registry attributes keep entries separate. Joining tagged and untagged observations requires source-established identity.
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
