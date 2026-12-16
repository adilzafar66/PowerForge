# Phase 6R — Final candidate engineering and operational review

**Decision requested.** The consolidated candidate is ready for independent review. Phase 6R engineering acceptance remains open. This report proposes bounded release exceptions for the documented engineering gaps. It grants no exceptions and does not authorize Milestone 4.

## Candidate decision and evidence

Retain the approved Stage 1 tag sentence. In 3C, the three N02 switches moved from **0/3 to 3/3** exact tags, and meaningful punctuation and scope were preserved across the four pages (**22/22** exact tags and expected occurrences). The Stage 1 assembled prompt and all four tested Stage 1 request bodies match 3C.

Restore the original LV breaker guidance from `6b94be9`, including `equipment-extraction-guidance-v3` and its full catalog identity. The 3C guidance missed the six Siemens branch AF/AT targets and all four UPS trip-origin targets. Eaton retained all ten direct frame and trip results. These outcomes justify dropping the trial refinement under its predeclared criteria. In each paired page, the Stage 2 prerequisite and locator context differed from the archived control. One trial per page also leaves model variability unmeasured. The comparisons do not establish which changes were caused by the LV guidance. No other instruction, registry note, contract, admission policy, source representation, concurrency or runtime path changed. [3B review](MILESTONE-3B.md) · [3C live report](MILESTONE-3C-LIVE.md)

There is live evidence for both constituents at their exact stage identities. The frozen 13-slot run used this Stage 2 guidance with the earlier Stage 1 tag sentence. The seven-slot 3C run used this Stage 1 sentence with the trial Stage 2 guidance. No live Stage 2 call paired the final catalog with a recognition result generated under the final Stage 1 instructions. Offline replay proves the wire and publication paths. It does not supply new engineering observations or resolve that combined-configuration coverage limit. Frozen annotations, responses and all 3B and 3C results remain intact. [Frozen live results](MILESTONE-3-LIVE-EXECUTION.md) · [Request replay and resource identities](final-candidate-pins.json)

| Candidate identity | Value |
| --- | --- |
| Stage 1 assembled instructions | `c3d2673fd13e7dd20ef91f1d09638c6c8b430caae658f5b6ab4a4ef7de40f00a` |
| Stage 2 general instructions / notes | `attribute-engineering-v5` / `registry-attribute-notes-v4` |
| Stage 2 guidance / catalog SHA-256 | `equipment-extraction-guidance-v3` / `54e47650d30ed856ae40306d20283ab5cfa196bfd9a45a3e291714409aa213ca` |
| Repository-default profile | `1357caa9ecd52ceaf0da186030c6fe47dde0eceb78f351588fdd4bef646689f9` |
| Isolated single-attempt profile | `eeb94bf870f437fae4097f64a52bb96a5bc286de404b58fa5d26d6a9cdf1071b` |
| Schema head | `6r_0014t_parent_evidence` |
| Installed extraction wheel SHA-256 | `d30c4e18be7c1b5f011dc3579519a9afe2c2d42922749f8e736f00e0cd1c40ef` |
| Installed engineering-model wheel SHA-256 | `ed36a2b057ab5128d695b2766c06712e35215a648152dff70994d6fbcc95d0cf` |

Both installed wheels were built offline with a pinned build timestamp in the qualified Linux image. The packaged runtime contained two AI prompts and eight local preparation or layout resources. The Linux renderer reproduced all **7/7** source PDF, analysis and provider-image fingerprints and the final Stage 1 requests. All **5/5** original Stage 2 bodies reproduced with the frozen recognition prerequisites. On the three 3C paired pages the replay reproduced the actual 3C Stage 2 body, then computed the final Stage 2 body against that same retained recognition result with the restored catalog. Those three final digests are offline references. Future production requests must bind to the exact same-page prerequisite actually published for the new run. [Replay tool](verify_final_candidate.py) · [Locked baseline identities](MILESTONE-2.md#release-identities-and-isolation)

## Disposable software qualification

Tests used fresh PostgreSQL 16.15 databases on the isolated test network, separate Redis namespaces, disposable MinIO, and the existing in-process or loopback test providers. The test image is the qualified `sha256:844b85dc398d1f3868d38421d8d84b156249fa274170c74473b02c8947c47ab1`. The package and request replay ran with Docker networking disabled. The working environment was untouched.

| Shard | Result and coverage |
| --- | --- |
| Contracts and request handling | **333 passed**. Profile fencing, exact wire bodies, semantic admission, schemas, numeric rules and performance regressions. |
| Backend application and migrations | **1,084 passed**, one dedicated prior-head preview case outside the current-head shard. Its isolated Milestone 2 run passed. This shard includes Documents, historical migrations, storage, authored model and topology behavior. |
| Operations, publication and Debugger | **122 passed** in the first shard. Two Debugger cases lacked Uvicorn in the base test image. After installing the existing offline wheel, a rerun exposed a loopback versus network authentication mismatch for the temporary reader role. Both cases then passed on disposable PostgreSQL loopback, with no application change. **Five passed** in the corrected focused rerun, including those two cases, the two assembly/calculation production-path fixtures, and the restricted MinIO exact-export case that was skipped in the first shard. |
| Source enrichment and spatial | **194 passed**. The exact-run access test now waits for the same database-clock eligibility used by the worker, checks both claims, and requires a completed run before checking scoped access. A separate early-delivery reproduction and the exact-run test both passed (**2/2**). |
| Workers and recovery | **10 passed**. Prefork overlap, global limit, retry and lease fencing, duplicate delivery, process loss, normalization of transport behavior and control restart. Two opt-in performance-only tests were outside this shard. Reuse the prior accepted sustained comparison (**15.31 s** max reconciliation gap against **30 s** required). The optional matched-prefork performance benchmark was not repeated. |
| Prior-head guards | **2/2** isolated N-head arms passed. The repaired negative fixture seeds a schema-compatible obsolete extraction run and verifies refusal at O, unchanged revision and row digests, and preservation of the obsolete row. The positive arm upgrades N to T and verifies source/application preservation. |
| Earlier-head reset, UI and additional sizing | Reuse the approved extraction-only restore and cleanup rehearsal and Milestone 2 browser, Documents and Debugger build evidence. Their production sources and migration implementations are unchanged. The historical before/after request-sizing fixture was not rerun. The final package and exact-body replay cover the applicable request ceilings on the seven pinned release pages. |

The archived intermittent spatial log shows the next request timestamp **63 ms earlier** than the preceding request. The old fixture submitted both units immediately and ignored the worker's return value, then indexed into an empty layout list. The diagnostic placed only the coordinator's test clock just before the layout eligibility timestamp. The worker correctly deferred the claim and the exact same attempt published once eligible. This reproduces the observed empty-result mechanism. The original failing attempt did not record its readiness timestamp, so the specific refusal on that attempt cannot be proven retrospectively. The fixture now distinguishes early delivery from a publication failure. No scheduling, lease, geometry or persistence code changed. [Spatial regression](../../../tests/test_spatial_execution.py) · [Prior-head fixture](../../../tests/test_attribute_schema_cutover.py) · [Archived investigation](MILESTONE-3A.md#remaining-backend-closure-checks)

## Engineering gates requiring disposition

The frozen gates and scores below are unchanged. The separate independently reviewed 3B score of **141/152 (92.8%)** now meets the **90%** strict Stage 2 correctness gate. The original offline bound of **133–148/152** remains historical. Extracted value recall, ownership, unsupported-assertion bounds, recognition precision, recall and registry type, and breaker multiplicity passed the relevant frozen gates. The following exceptions require explicit approval. [Frozen criteria](MILESTONE-1.md#proposed-acceptance-criteria) · [Original adjudication](MILESTONE-3-ADJUDICATION.md) · [3B engineering review](MILESTONE-3B.md)

| Open frozen gate | Original threshold and measured score | Practical implication | Proposed release exception for review |
| --- | --- | --- | --- |
| Exact matched tags | **≥95% pooled and fresh**. **34/37** pooled, **6/9** fresh. Both failed. | Extraneous characters can make an identifier unsuitable for exact lookup. | Accept the targeted mitigation for surrounding notation only. Retain the failed broader gate and qualify any identifier claim to the evaluated rows. Exact IDs remain subject to document verification for downstream use. |
| Local membership recall | **≥85%**. **16/23** pooled, **5/5** fresh. Pooled failed. Precision was **16/16**, above **90%**. | A recognized branch can lack an assembly link if the panel is omitted. The seven R01 misses share one parent omission. | Treat extracted parent links and completeness as review information. Avoid a release claim of reliable automatic assembly coverage, especially on continuation or multi-parent pages. |
| Exact-field identifier recall | **≥90%, at least 13/14**. **12/14** failed. Semantic sensitivity was **13/14**. | A full identifier may survive under another legitimate role. Transcription and model-versus-function errors can also affect equipment matching. | Allow review of exact identifiers and registry roles before downstream matching. Preserve both frozen and semantic results and avoid claiming exact-field coverage. |
| Collective extracted-claim evidence sufficiency | **≥80% pooled and fresh**. **83–93/127** pooled and **39–43/54** fresh. Both failed. | A displayed region can omit material rating context or the label. | Treat highlights as navigation aids and require checking the full page before relying on a claim. Preserve independent engineering and citation judgments. |
| Occurrence-specific localization | **≥80% pooled and fresh**. **106–107/152** pooled and **42/62** fresh. Both failed. | A readable, numerically identical adjacent row can be the wrong equipment. | Retain original regions and the evidence-review deferral. Avoid an assurance of row-level attribution. |
| Dense source target | **≥80%**. **98–99/144** failed. | Whole-table captures and wrong rows make breaker and terminal associations harder to verify. | Use the full schedule to verify applicability and claim ownership. Keep the dense cases visible in engineering review. |
| Dense engineering recall with sufficient cited support | **≥65%, at least 43/65**. **40/65** failed. | Correct proposed engineering values can still require manual source verification. | Allow a bounded release of source-linked candidates while deferring broad evidence quality acceptance. Do not present a candidate as an independently verified engineering value. |

The 3C targeted Stage 2 screen separately missed **0/6** required Siemens branch rating results against **6/6**, and **0/4** required UPS trip origins against **4/4**, despite **4/4** correct magnitudes. Its three 208 V scalar proposals also promoted the connected-system voltage to a breaker rating without independently establishing that role. Eaton's explicit frame/trip control met **10/10**. The Stage 2 trial was reverted. These findings are retained as known risks for the approved architecture and supply no claim that the final combination fixes those cases. The combined candidate has no new frozen full-corpus score.

## Deferred work and decision boundary

Defer extraction instruction optimization, assembly repeatability and independent multi-parent validation, and both evidence-localization strategies already recorded in 3A. Retain the open E3-R findings on defensible omitted inferences, compound voltage applicability, provisional transformer impedance and conditions, VFD duty class, and the recurring Siemens catalog and trip-unit identifier errors. Preserve frozen scores when any of these are later investigated. Phase 7 reconciliation and broader document or registry scope remain separate.

Accepting a bounded release exception would authorize a specific release claim with its stated caveats. It would leave the original gate failed in the historical record. Production activation, deployed identity and grants, target smoke tests and rollback verification remain Milestone 4 decisions. No paid calls, working-database writes, deployment or Milestone 4 activities occurred during consolidation.

To reproduce the request identities, run the following with the private Milestone 3 and 3C archives available locally. Run the backend modules in separate fresh databases under `RUN_INTEGRATION=1`, with the prior-head fixture's two arms selected by their `blocked` and `preserve` guards on N. The Debugger reader tests use the disposable PostgreSQL loopback and the retained offline Uvicorn wheel. [Milestone 2 reproduction instructions](MILESTONE-2.md#reproduction-and-limits)

```sh
.venv/bin/python evals/phase6r/final-readiness/verify_final_candidate.py \
  evals/extraction/private/phase6r-final-readiness
```
