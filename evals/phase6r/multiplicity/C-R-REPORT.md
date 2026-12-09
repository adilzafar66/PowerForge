# Milestone C-R live recognition evaluation

The [frozen preflight](C-R-PREFLIGHT.md) compared the corrected assembly baseline from `57d0538`, the expanded multiplicity prompt from `9b21b47`, and the partial reversion with revised localization from `b9b70d8`. It used two fresh trials per variant on each of five previously evaluated pages. The three variants shared the exact source image, registry catalog, response schema and provider settings. The instructions were the only request-body difference within each page. The partial-to-expanded comparison measures the combined effect of reverting multiplicity guidance and simplifying localization.

The user authorized all five exact page images, including the confidential Eaton sheets, with 30 single-use Stage 1 slots, zero retries and a US$16.15 cap. The configured PowerForge credential had GPT-6 Luna model access. Public Standard pricing fit the conservative US$16.118640 reservation. Stage 2 was outside the campaign. The dispatch matrix matched the mock rehearsal byte for byte. Its SHA-256 was `3027c79ce29386e66e687a34371a4c8ca58b1e41fa16f4ca315a5bbfc15d8cf6`. [OpenAI model pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)

## Decision

The partial prompt did not resolve Eaton page 34. It returned **21 breakers from seven source rows in both fresh trials**. One trial also omitted the panel and all seven parent references. The baseline and expanded controls each returned 21 breakers once and the correct seven once. The repeated error occurs before PowerForge admission and is consistent with treating each circuit position as an independent device. The experiment does not establish a prompt-specific cause. Keep the corrected assembly baseline as the deployment recommendation and carry the continuation-sheet failure as an open reliability issue. This evaluation did not deploy or roll back the branch prompt.

Recognition and membership use one-to-one source matches based on printed supplied scope. Additional proposed copies of a recognized device are false positives and their links count as extra memberships. A true member still contributes to recall if an independently valid match and link exist. Group-level localization requires a region that identifies the right quantity row. A broad schedule reference may support page-level count and local membership while leaving the quantity groups indistinguishable. For single-quantity groups, the same region may support every identical member. Minor clipping is acceptable where the row is still clear.

## Per-page findings

- **Eaton p33 (L33).** All six calls found one panel and seven breakers with all seven correct local memberships. Expanded trial 1 and partial trial 1 distinctly localized the 2/3/1/1 quantity groups. Expanded trial 2 produced separate bands with downshifted regions spanning neighboring lines. Partial trial 2 used one broad schedule region. Baseline trial 1 also used a single schedule region. Baseline trial 2 distinguished some rows, with a misplaced group and two boxes over the header. Page-level counts therefore have better repeatability than exact group attribution.
- **Eaton p34 (L34).** Breaker counts were 21 and 7 for the baseline, 21 and 7 for expanded, and 21 and 21 for partial. All the 21-breaker responses repeated the three-position rows. Three of those responses attached duplicates to the local panel. Partial trial 2 returned no panel, local parent or unresolved parent tag. The prior Milestone C response showed the same triplication and parent omission in the expanded arm. The corrected baseline counted seven in that earlier trial.
- **Eaton p35 (L35).** All six calls found the panel and exactly five breakers from one quantity row. All five correct links were local. The shared location supported the five distinct identical devices.
- **Eaton single-panel p1 (E01).** All six calls found one panel and two identical three-pole breakers. The two local links and common quantity location correctly identified the supplied group. No arm independently recognized the spaces or main-lug provision.
- **Mixed p10 (M10).** The baseline returned three unsupported CTs in both trials and two internal buses in trial 1. Expanded returned an empty result in trial 1 and two internal buses in trial 2. Partial returned an empty result in trial 1 and three unsupported CTs in trial 2. The source mentions internal buses in a compartment note. The original independent-equipment scope excludes them from the strict numerator. Counting both such buses as valid wherever reported would raise baseline and expanded precision to 52/72 and 52/66 under that alternative scope. It would leave the observed duplicate and relationship findings unchanged.

## Engineering results

The two trials per variant contained **50 equipment targets and 42 assembly-membership opportunities**. Occurrence or group specificity is measured among matched observations. Exact localized groups include the seven distinct one-device rows on the continuation sheet, plus the printed quantity groups on the other Eaton pages.

- **Baseline** recognized 50/50 equipment targets, with 50/72 precision (69.4%). It found 42/42 memberships, with 42/56 precision (75.0%). It specifically located 38/50 matched observations and verified 12/26 exact row or quantity-group counts.
- **Expanded** recognized 50/50 targets, with 50/66 precision (75.8%). It found 42/42 memberships, with 42/56 precision (75.0%). It specifically located 43/50 matched observations and verified 15/26 exact row or quantity-group counts.
- **Partial** recognized 49/50 targets (98.0%), with 49/80 precision (61.3%). It found 35/42 memberships (83.3%), with 35/49 precision (71.4%). It specifically located 42/49 matched observations and verified 8/26 exact row or quantity-group counts.

All matched equipment had the correct registry type. Exact tag fidelity, including expected nulls, was 44/44 for baseline and expanded and 43/43 for partial. Six title-block designations per variant stayed in the disputed category. All admitted parent references were local. No cross-page links, cross-assembly merges or links from provision-only equipment were observed.

Every variant failed the frozen 90% assembly precision threshold. Partial also fell below the 85% assembly recall threshold. The two- and five-device controls were exact in both trials for all variants. The three-device row on Eaton p33 was source-verified in one expanded trial and one partial trial, with no variant establishing exact three-device group localization in both trials.

Each reported relationship had association evidence. Baseline, expanded and partial retained 63, 58 and 49 relationship fragments respectively, including broad page or assembly context. Duplicate relationships can carry the same mechanically valid evidence. Association evidence remains informational and does not change membership correctness.

### Trial-level results

- **Baseline trial 1** · 25/44 equipment precision, 25/25 recall. Membership precision 21/35 and recall 21/21.
- **Baseline trial 2** · 25/28 equipment precision, 25/25 recall. Membership precision and recall 21/21.
- **Expanded trial 1** · 25/39 equipment precision, 25/25 recall. Membership precision 21/35 and recall 21/21.
- **Expanded trial 2** · 25/27 equipment precision, 25/25 recall. Membership precision and recall 21/21.
- **Partial trial 1** · 25/39 equipment precision, 25/25 recall. Membership precision 21/35 and recall 21/21.
- **Partial trial 2** · 24/41 equipment precision, 24/25 recall. Membership precision 14/14 and recall 14/21.

The [engineering review](cr-engineering-review.json) preserves the per-slot matches, false-positive categories, disputed tags and localization counts. A zero localized group count means the reviewed regions did not establish that group's count. It does not remove its equipment from the recall denominator. This is a small repeated development screen, so the observed differences do not establish model repeatability or holdout performance.

## Execution and cost

Thirty Stage 1 calls completed in 409.30 seconds of isolated runner wall time. The response digests and transport receipts matched the retained originals, the frozen request bodies and the published result identities. The disposable database confirmed 30 distinct first-attempt recognition starts, one restricted audit read per original response, zero retries and zero Stage 2 starts. The provider and admitted observation counts were equal for every slot. There were no provider errors, recognition admission failures or rejected relationships. The engineering failures were present in the original provider responses. Stage 2 ownership was outside the study.

- **Baseline** used 42,094 input and 19,425 output tokens, including 11,472 reasoning tokens. Median provider latency was 11.932 seconds, with a 15.206-second p90. Estimated cost was US$0.011960.
- **Expanded** used 43,024 input and 18,126 output tokens, including 11,314 reasoning tokens. Median provider latency was 11.630 seconds, with a 14.151-second p90. Estimated cost was US$0.011330.
- **Partial** used 42,214 input and 17,933 output tokens, including 10,430 reasoning tokens. Median provider latency was 10.470 seconds, with a 16.372-second p90. Estimated cost was US$0.011216.

Reported cache reads were 26,208, 27,045 and 26,316 tokens. Cache writes were 15,856, 15,949 and 15,868 tokens. Trial order was balanced, with substantial cache reuse and variation in response length. The observed latency differences do not establish a consistent speedup. Total token-derived cost was **US$0.034506** at Standard rates, with a conservative usage-based upper estimate of US$0.040465 and no invoice reconciliation.

The [dispatch telemetry](cr-live-results.json) contains the exact request and response digests, statuses, request sizes, token counts and latencies. The already-verified offline rehearsal settled the same 30 slots with a mock provider. Original response bodies, source images and geometry overlays remain in the restricted evaluation archive.
