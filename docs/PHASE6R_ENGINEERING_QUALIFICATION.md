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
