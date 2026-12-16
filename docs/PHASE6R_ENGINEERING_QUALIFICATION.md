# Phase 6R engineering evaluation and release qualification

The consolidated candidate at `ad4821ea59eec028a5fd0d138621a76357a4c616` retains the Stage 1 tag refinement and restores qualified Stage 2 guidance. Milestone 3D approved the candidate for progression. Engineering acceptance and any bounded exceptions remain 3F decisions.

## Refined Stage 2 evaluation

E3-R passed all eight refined holdout gates. The original E3 scores are a separate historical result.

| Gate | Threshold | E3-R refined holdout |
| --- | ---: | ---: |
| Attribute completeness | ≥85% | 62/66 |
| Engineering-correct end-to-end recall | ≥75% | Frozen 53/66 plus two unresolved. Reviewed 60/66. |
| Strict engineering correctness | ≥90% | 77/84 confirmed, three unresolved |
| Unsupported assertions | ≤5% | 0/84 confirmed, four unresolved |
| Assigned owner links | ≥95% | 86/86 |
| Collective evidence sufficiency | ≥80% | 66/76 |
| Eligible occurrence localization | ≥80% | 79/81 confirmed, one unresolved |
| Mechanical integrity violations | 0 | 0 observed |

On 88 in-scope historical opportunities, reviewed recall was 87/88 baseline versus 86/88 refined. Sufficiency was 146/168 plus three unresolved versus 112/164 plus one unresolved. Localization was 181/188 versus 117/166. Baseline versus refined frozen holdout recall was 30/66 plus one unresolved versus 53/66 plus two unresolved. The matched holdout subset had 42 opportunities and overlapping strict-correctness bounds. The Eaton baseline response recovered offline scored 16/24 under the reviewed reference versus 24/24 live refined. Its original live attempt remains consumed and unsettled. See `97953cba91851b103a16e41c207ccde09168d513:evals/phase6r/stage2-e1/E3-R-ENGINEERING-REVIEW.md` and the frozen and re-adjudicated results alongside it.

## Milestone 3 findings and gates

The frozen results remain in `44056d3:evals/phase6r/final-readiness/MILESTONE-3-ADJUDICATION.md` and the frozen criteria in `2f8e41504ff4cb2d034762cb1d52a24665ceea13:evals/phase6r/final-readiness/MILESTONE-1.md`. 3B revised strict Stage 2 correctness to 141/152 (92.8%) against 90%, with original bound 133–148/152 preserved. Recognition precision, recall and registry type, breaker multiplicity, extracted value recall, unsupported-assertion bounds and ownership passed their applicable frozen gates. The following remain open.

| Gate | Threshold | Frozen measured outcome and practical implication |
| --- | --- | --- |
| Exact matched tags | ≥95% pooled and fresh | 34/37 pooled, 6/9 fresh. Review exact identifiers before lookup. |
| Local membership recall | ≥85% | 16/23 pooled, 5/5 fresh. Seven omissions trace to one missed R01 panel. Precision passed at 16/16 against ≥90%. Local coverage remains incomplete. |
| Exact-field identifier recall | ≥90%, at least 13/14 | 12/14, with separate semantic sensitivity 13/14. Review identifier roles and transcriptions. |
| Collective extracted-claim evidence sufficiency | ≥80% pooled and fresh | 83–93/127 pooled and 39–43/54 fresh. Regions can omit relevant label or rating context. |
| Occurrence-specific localization | ≥80% pooled and fresh | 106–107/152 pooled and 42/62 fresh. Adjacent readable values can belong to a different device. |
| Dense source target | ≥80% | 98–99/144. Check applicability in the full schedule. |
| Dense engineering recall with sufficient cited support | ≥65%, at least 43/65 | 40/65. Candidate correctness and source sufficiency need separate verification. |

3C passed targeted tag coverage with 22/22 exact tags and expected occurrences across four pages, including N02 improving from 0/3 to 3/3. Trial Stage 2 guidance missed Siemens branch result and UPS trip-origin targets at 0/6 and 0/4. UPS trip magnitudes were 4/4 correct, while three 208 V scalar proposals had unsupported rating attribution. Eaton retained 10/10 direct frame and trip controls. Recognition prerequisites differed between arms and one trial per page leaves model variability unmeasured. The final combined configuration has no direct matched live Stage 2 validation. Evidence regression is genuine, with localization limitations in both configurations. Tested rendering transforms and publication behaved as intended. Optimization is deferred. Full exception proposals remain in the 3D original and require 3F disposition. [Completion plan](PHASE6R_COMPLETION_PLAN.md)

## Qualification and reproducibility

The 3D offline package and render replay reproduced seven source/raster/Stage 1 identities and all five archived Stage 2 bodies with their original prerequisites. Three further final Stage 2 digests bind to retained 3C recognition and are offline references. The original combined profile, catalog, request and tooling pins remain in `ad4821ea59eec028a5fd0d138621a76357a4c616:evals/phase6r/final-readiness/final-candidate-pins.json`. Original package, renderer, local provider, migration and operating environment details are in the same revision's `FINAL-CANDIDATE.md` and `MILESTONE-2.md`. Read alongside the [historical record](PHASE6R_EXPERIMENTS.md).

The final disposable checks reported 333 contract, 1,084 backend/migration, 194 source/spatial and 10 worker passes, plus 122 initial operations/publication/Debugger passes and five focused rerun passes. The two prior-head N migration arms passed. Separate previously approved evidence covers prior-head preview, earlier-head cutover and production UI. The repaired spatial fixture distinguished an ineligible early layout claim from publication failure. It did not establish the exact failure timestamp retrospectively. Scope and optional exclusions stay in the original report. Requalify the affected paths after 3E and before 3F.

## Milestone 3E checkout cleanup and requalification

The approved input was `782b7d31d32983976e6c8a40ea70abb11eb5e648` with **1,235 tracked files and 30,757,647 Git blob bytes**. After cleanup, the tracked tree contains **785 files and 18,457,100 Git blob bytes**. The exact removed and retained paths are reproducible from that revision's `evals/phase6r/final-readiness/milestone-3e-path-plan.tsv` and the Git diff. All 449 planned removals, retirement of the temporary path plan, 27 consolidations and explicit retentions matched the approved inventory. The consolidated reports and current request pins remain. The old extraction and table corpora, intermediate outputs, campaign runners and historical reports remain retrievable in Git. The authored PDF, native text and gold remain available to the active source regressions. The generic ignore rule for code-coverage outputs needed a narrow exception for the moved source-coverage fixtures.

The runtime wheel no longer packages the evaluation-only spatial CLI. Its supported checkout invocation and controls are in [Extraction operations](EXTRACTION.md). Root runtime build contexts exclude the entire evaluation tree. A synthetic Docker test successfully copied the public control and rejected the private sentinel. Four offline-built runtime wheels excluded evaluation modules and files. The archived request verifier run against the current implementation reproduced the retained final-candidate JSON byte for byte, including the default and one-attempt profile hashes and seven page pins. The assertion contract and profile discriminator now each use their existing constant. The unused historical attribute-description counter was removed. The original 3E cleanup retained the three catalog counters pending approval to fence historical Retry. The final follow-up below records their authorized removal. No compatibility layer or stored identity rewrite was added.

**Design Reference v1 disposition.** Keep all 64 files (5,574,677 Git blob bytes). V2 supersedes the Documents and evidence designs in this scope. The approved v2 handoff still cites v1 as a baseline, and the design-system, topology and unrelated workspace prompts still name v1 as design authority. Removing that directory requires separate design dependency work and approval.

**Local disposal remains separate.** The restricted local proposal enumerates 114 orphaned experiment Python cache files (1,821,968 logical bytes) proposed for deletion after approval. It separately records 1,452 private duplicate groups, with 200,561,778 repeated logical bytes across extraction and spatial, held until per-campaign path, provenance, rights and retention checks confirm the surviving canonical copies. No existing environment or stopped experiment Docker container was verified obsolete and safe to remove. The working developer environments and all data volumes, active evaluation services, shared images and mixed audit stores remain protected. The exact manifest is local and access-restricted to avoid exposing private paths in Git. No local disposal ran.

**Verification results.** A fresh PostgreSQL 16 database migrated to `6r_0014t_parent_evidence`. Both isolated N-head guards passed, covering refusal with an obsolete extraction row and preservation during upgrade. The disposable Debugger and extraction-qualification shard passed **14 tests**, with the separately gated earlier-head preview case skipped. This shard exercised restricted export, recognition-only isolation and nonempty Stage 2 calculation provenance. It needed the retained offline Uvicorn wheel and PostgreSQL loopback. The Linux spatial, source coverage and request-contract shard passed **226 tests**, including real Tesseract and the moved scorers. Web lint, TypeScript, production build and **377 tests** passed. The Debugger web build and **15 tests** passed. Prototype QA passed **25 tests** using cached Chromium. Repository lint and historical document links passed.

The first broad backend run reported two Debugger test setup failures and the process was subsequently killed. The Debugger checks passed in the corrected isolated shard. Remaining backend verification was organized into independent shards. The first run had emitted 1,440 passing test markers before termination. A second broad run was also terminated. Independent clean shards completed **158 lifecycle, operations and topology tests** with two opt-in benchmarks skipped, and **290 later-suite backend tests**. These shards overlap with the broad run and their counts are separate. No single uninterrupted full-suite result is claimed.

Phase 6R engineering gates and the original evidence remain in effect. Milestone 3F and target verification remain separate approval gates.

### Milestone 3E OCR follow-up

The remaining experimental recipe module had one caller in the checkout, the test module for coverage scoring. Its two tests exercised only sparse tile selection and directional line removal. The regional OCR module was used only by that recipe module. Both modules and those two tests were removed. The six reviewed source fixtures, ground-truth validation, preferred and alternate reading metrics, ambiguity and geometry tests, and the spatial benchmark using the production source pipeline remain. The numeric OCR fault-injection case remains as a control for the scorer. Original methods, negative outcomes and quantitative findings are preserved in [Experimental history](PHASE6R_EXPERIMENTS.md#ocr-variants-retained-in-git-history) and the pinned F1-A2 Git tree.

The no-network Linux shard passed **103 tests** covering the retained coverage scorer and reviewed fixtures, spatial evaluation, source geometry, production page rendering, Tesseract OCR and OCR contracts. Repository lint and whitespace checks passed. The production packages and approved source fixtures had no diff. The two removed files bring the tracked count from 785 to 783 after the original 3E checkout cleanup.

### Milestone 3E closeout coverage

The approval inventory at `782b7d3:evals/phase6r/final-readiness/milestone-3e-path-plan.tsv` reconciles against all **562** planned dispositions. The two experimental OCR modules that initially moved were subsequently removed in the reviewed OCR follow-up. The retired evaluation trees contain no tracked files. The removed-path reference check found no broken local links in the retained operational documentation. Canonical prompt and registry files, migration revisions and maintenance SQL match the approved cleanup baseline. The 3E closeout at `afde70b` contained **783 files and 18,447,976 Git blob bytes**.

| Cleanup-affected requirement | Successful verification |
| --- | --- |
| Runtime packaging, installed resources and pinned requests | Four offline wheels and installed API/worker smoke checks passed. Two prompt files and eight preparation/layout resources matched the expected inventory. The sandboxed context test rejected the private sentinel. The archived verifier reproduced the full current release request and profile pin JSON. |
| Local source preparation, rendering, OCR, geometry, source identity and scoring | **226** tests in the disposable spatial and request-contract shard. The later no-network OCR cleanup shard passed **103** tests on the retained source tooling and production pipeline. |
| Wire schema, admission, registry, numerical normalization and database contract | The closeout shard on fresh PostgreSQL 16 passed **367** tests, including exact wire capture, recognition and assertion validation, registry and unit rules, current schema and Debugger grants, and the restricted MinIO audit check. |
| Publication integrity, provenance, attribution and audit | Positive publication, signed evidence and negative projection and binding checks ran in the closeout shard. The missing-evidence rollback case initially failed during settlement. It passed on its own in a fresh database and again in a fresh **17-test** publication shard. The failure did not recur and its cause remains unconfirmed. Restricted MinIO exact export and denied write passed with a disposable read-only principal. The separate **14-test** Debugger and release-qualification shard exercised historical reads, recognition-only isolation, and nonempty Stage 2 calculation provenance. |
| Retry, leases, concurrency, cancellation and current API behavior | **158** tests passed in the independent lifecycle, operations and topology shard. The **290-test** later-suite shard covered the modules beyond the earlier broad-run termination. |
| Migrations and prior-head safeguards | Fresh migration to `6r_0014t_parent_evidence` passed. Both isolated N-head guards passed, covering obsolete-row refusal and source/application preservation. The approved earlier-head restore and prior-head preview evidence remains applicable because the migration chain and maintenance procedure did not change. |

The passing shards overlap, so their counts are reported separately. The interrupted broad runs do not establish full-suite success. Opt-in performance benchmarks remain outside this cleanup qualification because execution settings and scheduling behavior did not change. This closes the tracked cleanup and its affected verification at the independent review gate. Local disposal, live validation and final engineering acceptance remain separate.

### Final Milestone 3E catalog identity consolidation

The active manifest drops the separate version fields for equipment descriptions, equipment extraction guidance and attribute notes. The Stage 1 registry digest and assembled-instructions digest still identify the exact recognition catalog. The Stage 2 catalog digest covers the registry notes and equipment guidance. Prompt and registry content, provider schemas, admission and publication policy, and request body serialization remain unchanged.

The manifest field removals change both stage execution digests, the stage-set digest stored as the profile's `schema_hash`, and the default and one-attempt execution profile digests. New run and work-unit bindings derive from those new identities. The profile format, actual provider-schema digests and request body hashes remain unchanged. The [current release pins](phase6r-release-pins.json) record the new values. The prior pins remain accessible at `afde70b:docs/phase6r-release-pins.json`.

The no-network replay rebuilt seven Stage 1 bodies, five Stage 2 bodies with their original Milestone 3 prerequisites, and three Stage 2 projections with retained 3C prerequisites. Every pinned body digest and byte count matched the previous release pins. A field-by-field comparison found only the three removed manifest fields and the derived identity changes. The replay used the original verifier with its profile check adapted in the disposable runner to allow those exact field removals.

The affected Linux regression shard passed **320 tests** on disposable PostgreSQL and MinIO. The previously qualified prior-head preview case remained skipped in the current-head shard. The cutover fixtures confirm that a completed historical run retains its published candidates, evidence and exact audit bytes. The stale in-flight fixture confirms that the installed profile refuses to claim incompatible work, keeps published results and stored profile identities, and disables incompatible Retry in the API. New work can publish and complete a Stage 2 Retry with the original recognition prerequisite. The existing preparation Resume path was also exercised.

The working database was inspected using read-only aggregate queries. Before and after qualification it showed zero pending or running extraction runs, zero pending or running extraction units and zero scheduled operation checks. The working runtime was never restarted or switched. A future authorized activation must recheck activity and let pending work settle on its pinned runtime before switching all components. The change requires no migration or rewrite of stored profiles, results, evidence or audit records. No paid calls or deployment occurred.
