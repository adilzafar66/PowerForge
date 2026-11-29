# Investigation E · Offline equivalence and staged live approval

## E-A findings

Use registry equipment type, exact nullable tag and established registry-associated values to compare distinct physical occurrences within one document. Use the canonical registry and exact unit factors. Missing units never establish a quantity. Matching model, current rating, partial sets or empty sets leave equivalence unresolved. A comparison also needs independently established coverage for the configuration under review. Equal keys in a sparse model response do not establish coverage. Conflicting established values veto consolidation. A raw unmapped attribute and a mapping-status label cannot serve as an identity key. A registry-associated but unresolved value blocks equivalence rather than disappearing from the comparison. An inferred value can participate after its acceptance as an established registry value. Coverage review is an evaluation input, with no automatic production inference rule.

Keep full original member records and evidence on every result. A proposed group is a reversible hint. Validate member references and retain each occurrence before checking member-specific differences and splitting. The offline E1 comparator and the final E3 comparator apply the same rule, so better end results cannot come merely from adding an early group. E3 must demonstrate a reduction in actual Stage 2 work without losing information. E2's irreversible version is excluded. A reversible E2 proposal with per-member validation and split handling reaches the same decision boundary as E3, so the live matrix needs only an individual comparator and a reversible-group comparator.

The tests cover tagged and untagged identity, differing tags and models with conflicting specification, exact A/kA equivalence, raw unmapped differences, partial and empty sets, invalid and unresolved values, inferred values admitted through existing validation, cross-page references, conflict vetoes, unsafe proposals, pairwise grouping scores and evidence retention. For continuation documents, first establish that the anchors describe the **same subject** using independent source review. Compatible complementary values may then be aggregated with their original member ownership. A continuation join is distinct from merging separate physical occurrences on matching configuration. No values are copied back into member records.

### Corpus replay design

The revised fixture has 21 supplied page occurrences and 19 conservative document configurations after the established Eaton and Simson consolidations. Schneider's two proposed equivalence sets remain unresolved and separate. The C-C recognition replay recovered 20 supplied occurrences. Even if both established groups were perfectly recovered, it could yield at most 18 of the 19 expected configurations. Siemens CJD6 is an upstream miss, and the extra filler-backed breaker claim is a separate upstream error. Neither should be attributed to grouping. Eaton's strict blank tag expectation and Schneider's known prepared-space risk remain recorded. This is a replay of source expectations and recognition outcomes. It does not establish registry-complete equality from prior Stage 2 data.

- **Eaton** · Two distinct GBH3020 locations linked by one two-device specification. Positive control for a source-supported group, with separate locations required.
- **Schneider** · Repeated family/rating combinations leave dimensions of identity unresolved. Use as the unsafe-merge control. Do not treat distinct circuits as equipment tags.
- **Siemens** · Distinct configuration and retained recognition-error control. Replay offline and keep the missing occurrence in the report.
- **Simson** · Continuation control. The same datasheet and configuration identity support a reviewed join of complementary page evidence. Test offline before considering a multi-page Stage 2 experiment.
- **Delta and REX** · Single-occurrence negative controls from the existing fixture. No new calls are needed.

## E-B · Reduced live matrix

**Wave 1, approved and executed.** One grouping-only probe on **PDF page 1 of Eaton** and one on **PDF page 1 of Schneider**. Each uses the exact pinned C3 raster and the original admitted C3 recognition observations with server-assigned occurrence IDs. The request contains no gold verdicts or Stage 2 values. It asks for disjoint proposed groups with a source basis, using a strict schema that can return no groups. All observations and their locations stay with the evaluator whether grouped or not. This is an isolated probe for whether AI can suggest useful groups from the recognition handoff. The extra diagnostic call is not a proposed production stage. [Exact prompt, schema and request fingerprints](e-b-group-preflight.json)

Use GPT-6 Luna Standard, default reasoning, unchanged high-detail raster, 100 seconds, 16,384 output tokens, store=false and zero automatic retries. **Two calls maximum and US$1.10 hard cap**. Two conservative US$0.5332668 reservations total US$1.0665336. The approved Wave 1 calls included the Eaton page with the disclosed confidentiality notice. [Model pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)

**Wave 2, conditional and separately approved.** Compare one member-first Stage 2 request and one reversible-group Stage 2 request on each useful page, up to four calls. Start with Eaton for workload measurement. Use Schneider if Wave 1 supplies a relevant uncertain group or a deliberately seeded negative-control grouping is approved. Freeze the exact source, members, Stage 2 registry guidance, model settings, token limits and evidence contract across each pair. The grouped variant may emit a shared assertion only when explicitly tied to every covered member, and must keep member-specific differences and unresolved fields visible. Review these assertions against the existing Stage 2 typed-value and evidence rules, preserving the original evidence per member. Do not infer completeness or attribute inheritance from fewer assertions. A focused attribute subset may establish a conflict or an efficiency comparison, but cannot prove registry-wide equality. Because the grouping inputs depend on Wave 1 outcomes, the actual paired bodies, schemas if needed, and budget require a separate approval. No paid Stage 2 calls are included in this gate.

E-C will compare occurrence input count, eligible assertion work, input/output tokens, latency, estimated cost, and end-to-end work including the grouping step. Report false merges, unresolved merges, misses, conflict preservation, successful splits and evidence retention separately. The conservative baseline is E1. Recommend extra grouping machinery only if measured benefits outweigh split and provenance complexity.

## Offline verification

The focused F1-B1 and F1-B3 suites passed 75 tests. Both E-B request fingerprints reproduced byte-for-byte from the frozen C-C requests and hash-verified retained responses. Exact payloads stay in the private local .f1b3-e-private directory. No production files or database state were changed.

## Wave 1 results and Stage 2 gate

Both approved calls completed and passed group admission. The responses were verified against their audit receipts. No additional calls or retries were made. [Per-attempt results](e-b-group-results.json)

- **Eaton** · The model proposed the two GBH3020 breakers as one group, citing the matching labels and shared two-device specification. This recovered the one established pair, retained both member locations, and left the panel outside the proposal.
- **Schneider** · The model proposed one pair at circuits 1 and 2 and another at circuits 3 and 5. Both are unresolved under the complete registry-equivalence requirement. The response cited matching family, ratings and absent listed accessories. Those cues identify candidates for review, but cannot establish the other registry attributes or prove that omitted accessories match. Circuit 6, another unresolved candidate, remained separate. Neither proposed pair was merged.

Across the two calls, the model used 7,340 input and 987 output tokens. Provider wall times were 3.25 s and 6.56 s. Total estimated cost was **US$0.001411**. These costs measure proposal overhead. No Stage 2 savings or successful splits were measured live.

**Keep E1 as the baseline.** The proposal can find a genuine consolidation candidate, but it also proposes unresolved equivalence on the same evidence standard. An independently approved matched Stage 2 comparison on Eaton would test the upside. Schneider is a useful negative control for whether member-level verification prevents unsupported inheritance. Any Stage 2 comparison must pin identical per-member inputs across the two arms and report validated coverage and member-level differences alongside token and latency savings. No Wave 2 or F1-B4 work has begun.

The focused suite passed 77 tests. The sanitized Wave 1 export reproduced byte-for-byte using the private bundle and audit with `replay_e.py`.
