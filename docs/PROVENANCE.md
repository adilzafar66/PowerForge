# Provenance

Every AI-derived value must be traceable to evidence. The provenance module answers “Where did this come from?” at attribute granularity.

Evidence/ExtractionCandidate persistence is introduced by **Phase 6A**, separately from the frozen Phase 5 model. See [ADR-008](../decisions/ADR-008-evidence-candidate-extraction-architecture.md), the [approved specification](specs/phase-6-evidence-structured-extraction.md), and [PHASE6A_HANDOFF.md](PHASE6A_HANDOFF.md). Phase 5 is evidence-ready only: canonical rows keep separate information state, origin, verification, nullable confidence, audit fields and inheritance pointers, without document/page shortcuts or verification authority. See [ROADMAP.md](ROADMAP.md) for placement and [EXTRACTION.md](EXTRACTION.md) for the extraction pipeline.

## Ownership

The provenance module (`packages/provenance`) provides pure source-location contracts. Phase 6A extraction persistence retains:

- Source document references
- Page references
- Bounding boxes / regions
- Extraction provenance
- Evidence relationships
- Confidence
- Source hierarchy metadata

Original source files are **immutable**. Never overwrite originals. New versions are new objects.

## Document identity (Phase 2)

Phase 2 defines, and implements, what evidence will point at. See [ADR-004](../decisions/ADR-004-document-storage-and-revision-inheritance.md).

- **`Document`** is the immutable artifact: stored object, original filename, size, MIME type, and **SHA-256**. Its `id` is the stable `document_id` that `Evidence` references. Its SHA-256 lets anyone verify that the bytes cited as evidence are the bytes that were uploaded. SHA-256 is not unique: identical bytes uploaded twice are two `Document`s, and provenance records which one was actually used.
- **`RevisionDocument`** is the revision-scoped interpretation: document type, number, description, notes, origin (`UPLOADED` / `INHERITED`), and `INCLUDED` / `REMOVED` status. It answers "which documents were part of revision N's package, and how were they classified at the time?"
- **Inheritance preserves identity.** A document carried from Revision 0 into Revision 1 is the same `Document` (same `document_id`, same SHA-256, same object). Evidence extracted from it is valid in every revision that includes it. `inherited_from_revision_id` records which revision it came from.
- **Replacement is a new `Document`.** A superseding drawing is a new upload with a new `document_id`; the old one is marked `REMOVED` in the new revision and stays `INCLUDED` in the old one.

### Rules for later phases

- Evidence references `document_id`. Where the revision context matters (for example "what did the engineer have in Revision 2 when this value was verified"), also record the `revision_document_id`.
- Inheritance is a **snapshot at revision-creation time**; an ACTIVE revision's package stays editable, so its document set can change after a model was built from it. Anything derived from documents must record the `Document` identity it used rather than assuming the revision's package is fixed.
- Document pages, analysis images, thumbnails, and native PDF text (Phase 3) attach to `Document`, not `RevisionDocument`. OCR text is a later artifact. A processing run's outputs are derived data. They are not a second copy of the evidence.

## Evidence

Each fragment belongs to a candidate, page, attempt and exact run binding. Resolved
text cites an immutable native or OCR artifact using Unicode codepoint offsets.
Precise highlights use source-derived coordinates. Visual regions reported by the
model are approximate, and unresolved fragments retain page context.

Read access requires included revision-document membership. Evidence retrieval
verifies source identity before signing the pinned image or text. Attribute-level
citations preserve distinct source statements. Mapping, source text support and
equipment association remain independently reviewable.

## Phase 0

Phase 0 defined evidence contracts in `packages/provenance`. Full Evidence persistence starts in Phase 6A alongside extraction candidates; Phase 5 stores canonical equipment/attributes without document/page references on those rows.

Phase 2 does not create evidence. It creates the immutable `Document` and revision-scoped `RevisionDocument` records that evidence will reference.

## Page identity (Phase 3)

Specified in `cursor/phase3_specs.txt` and [ADR-005](../decisions/ADR-005-document-processing-and-page-identity.md) (Accepted). Implemented. No evidence rows are created in Phase 3.

- **`DocumentPage` is the stable location inside a `Document`.** Page numbers start at 1. A PDF page, a whole PNG or JPEG, and a TIFF frame each become one page. The page does not change when a later run renders it at a different resolution.
- **Width and height are the upright page** after rotation normalization, in PDF points or image pixels. `rotation_degrees` is the source rotation that was applied (`0`, `90`, `180`, or `270`).
- **Coordinates, when a later phase stores them, are normalized on that upright page.** Origin is the top left. `x`, `y`, `width`, and `height` each run from 0.0 to 1.0. They are not pixels of an analysis PNG and not the unrotated PDF media box.
- **`PageArtifact` is derived.** An analysis image, a thumbnail, or native PDF text helps a viewer and a later extractor. Provenance cites the `DocumentPage`. It must not treat one PNG as the source of truth. Native text is not OCR. A page with no text layer has a zero character count and no text artifact.
- **Several processing attempts may exist.** The completed attempt is the one later phases may assume is complete. Failed attempts are not evidence and are not exposed as pages.

## Classification provenance (historical Phase 4)

Phase 6.5R retired this AI workflow. Current document type and equipment metadata are stored on `RevisionDocument`. Existing accepted values survive cutover; predictions and their acceptance links are removed.

Specified in `cursor/phase4_specs.txt` and [ADR-006](../decisions/ADR-006-ai-document-classification.md) (Accepted). Complete (2026-10-12). No evidence rows are created in Phase 4.

- **Machine classification attaches to `Document`.** A classification run cites one completed processing run. Revisions that share the file share that result.
- **The confirmed type stays on `RevisionDocument`.** `document_type` is what the engineer accepted or typed. `accepted_classification_prediction_id`, when set, records which document-level prediction that type was accepted from.
- **Inheritance and reuse copy that id** together with the type, number, description, and notes. A reuse that supplies its own type clears the id.
- **Submitting a type clears the id**, even when the submitted value equals the stored type. That keeps a manual choice from looking like an AI accept.
- **A failed classification is not the suggestion.** Its predictions may remain stored. They are not evidence and they cannot be accepted.


## AI engineering extraction

Immutable source preparation, AI recognition and attribute extraction share page-scoped
identities. Published observations retain the raw assertion, evidence fragments and
independent mapping and association states. Review runs are separate from the canonical
engineering model. See [Extraction](EXTRACTION.md) and the [approved decision](../decisions/ADR-009-phase-6r-unified-extraction.md).
