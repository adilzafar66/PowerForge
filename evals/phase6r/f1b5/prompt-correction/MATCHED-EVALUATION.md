# F1-B5-D matched recognition prompt evaluation

## Campaign and operational verification

The comparison used the six frozen regression pages from [the approved preflight](matched-preflight.json). The user confirmed external-processing rights for the exact images, including the confidential elevator sheet, and authorized 24 Stage 1 admissions at GPT-6 Luna Standard rates without a regional surcharge, with a US$13.00 cap and zero retries. The reservation was US$0.537288 per slot, covering up to 1,050,000 input tokens and 16,384 output tokens at US$0.50 and US$0.75 per million. All 24 slots reserve US$12.894912. Pricing on 2026-11-29 was checked using the [GPT-6 Luna model page](https://developers.openai.com/api/docs/models/gpt-6-luna) and [pricing documentation](https://developers.openai.com/api/docs/pricing).

The [execution manifest](matched-execution.json) pins the profiles, prompts, page images and ordered wire digests. Both arms used the same image-only source, unchanged schema and registry catalog, provider-default reasoning, a 100-second timeout and 16,384 maximum output tokens. An isolated one-shot process installed the frozen arm instructions before profile creation and kept them in scope through settlement. The production pipeline checked the profile, exact body, execution fence and publication binding on each attempt. The candidate profile fails validation outside this process. Stage 2 jobs had no consumer, and the driver cancelled the operation's remaining work after each Stage 1 attempt.

The driver retained the production audit's exact output-text bytes and used the restricted operator principal for readback and journaling. It checked the actual returned model and service tier and required unique response IDs. Provider request IDs and client correlation were checked when exposed. A metadata or audit mismatch keeps the dispatch reservation and stops the campaign. Source images, original responses, provider IDs and private holdout annotations stay outside Git.

## Offline verification

The pinned Linux image and disposable PostgreSQL ran the matched runner, ledger and preflight suite. The command inside the container was:

```sh
python -m pytest -q -rs -p no:cacheprovider -p conftest \
  evals/phase6r/f1b5/prompt-correction/test_matched_campaign.py \
  evals/phase6r/f1b5/test_live_driver.py \
  evals/phase6r/f1b5/test_preflight.py
```

23 passed in 81.98 seconds. The opt-in paid entry point was skipped in that invocation. Mock coverage included all 24 exact request fingerprints and corresponding audit, persistence and publication checks, profile isolation, slot order, no-network transport and budget enforcement. The verification cases covered missing or unexpected model and billing tier, reused identity, correlation failure, output-audit mismatch, reported usage over the slot reservation and unknown outcomes. The no-network model-mismatch case also verified that the worker's original audit stayed intact and the slot blocked further dispatch. Before live dispatch, a synthetic audit object verified the bucket lifecycle, the restricted writer and exact restricted-reader retrieval. The operator role on the disposable database was verified to have audit SELECT and column-scoped journal INSERT permissions.

## Adjudication methodology

The independent source annotations used in F1-B5 were held fixed. For each call, the reviewer compared the original page and exact cited regions with the output. Source occurrence matching and registry classification are separate from tag fidelity, citation correctness, collective role sufficiency and occurrence-specific localization. The two anonymous Fire Pump drivers can earn type support from their shared quantity row. They are excluded from the 24-occurrence localization denominator because the page cannot individuate them. All 26 supplied opportunities and 11 required tags per trial remain in the other denominators. The publication check compares each candidate and each ordered evidence record with its canonical occurrence and role. The archived F1-B5 campaign remains the historical reference. Every sheet in this comparison is a regression case.

## Results and decision

**The candidate failed the regression gates. Keep the current production prompt.** Pooled supplied-equipment precision improved from 52/76 (68.4%) to 49/58 (84.5%). Recall fell from 52/52 (100%) to 49/52 (94.2%). Both candidate trials met the 24/26 supplied-count floor, with 25/26 and 24/26. They fell short of the 90% precision gate at 25/29 (86.2%) and 24/29 (82.8%). The candidate lost three supplied occurrences the current prompt found. It reduced unsupported claims from 24 to nine.

Registry classification was exact for all matched occurrences in both arms (52/52 control and 49/49 candidate). Exact tag results were 10/11 in each control trial and 11/11 then 10/11 in the candidate trials. All three exact-tag misses selected a printed project heading designation instead of the explicit UPS equipment ID. There were no missing, fabricated, truncated-response or swapped tags on the matched supplied occurrences. Several locator boxes clipped a correctly reported tag. This is a distinct evidence failure.

Collectively sufficient type evidence over all supplied opportunities was 26/26 and 21/26 for control, and 25/26 and 24/26 for candidate. Collective tag evidence was 2/11 and 3/11 for control, and 1/11 and 10/11 for candidate. Occurrence-specific **type** evidence was 23/24 and 18/24 for control, and 24/24 and 23/24 for candidate. **Combined** occurrence localization was 24/24 and 18/24 for control, and 24/24 and 23/24 for candidate. The candidate passed the 20/24 combined target in both trials. The combined metric can credit sufficient type context paired with an exact localized tag, as on Schneider in control trial 1.

### Page-specific results

Counts below list supplied matches over the frozen opportunities. The two trials per arm remain separate in the [per-call results](matched-results.json) and [digest-bound citation adjudication](matched-adjudication.json).

- **UPS p4.** Both arms found the one UPS in both trials. Control added a continuation-only switch twice. Candidate removed both switch claims and passed the page scope gate. Candidate transcribed the explicit equipment ID in trial 1, but its locator covered only the label, then chose the heading designation in trial 2.
- **UPS p5.** Both arms found all six breakers and both transformers with exact tags in both trials. Candidate passed the page gate. The historical assembly-only failure did not recur in either arm, so this comparison cannot attribute the recovered coverage to the prompt change. Both arms' first-trial tag boxes were clipped. Candidate trial 2 localized all eight. Control trial 2 shifted four pairs of locators onto other equipment and cited only continuation text for another device.
- **Elevator p12.** The correct supplied count was zero. Control proposed 12 and six external disconnects. Candidate omitted those and proposed one transformer inside the elevator controller on each trial. The drawing shows the component, but it remains outside the approved study scope. The candidate failed the zero-claim gate in both trials.
- **Fire Pump p8.** Control recognized all three motors twice and added two unsupported transfer-switch claims in trial 2. Candidate found two of three motors on both trials and added one unsupported transfer-switch claim each time. The two main drivers are established by a shared quantity. The controller feature lacks independent supplied-device scope. The candidate failed this gate in both trials.
- **Schneider p1.** Both arms matched 9/9 in both trials. Control added the two prepared positions in trial 2; candidate added them in both trials. The supplied-count gate passed. Prepared-space false positives remain a known issue.
- **Siemens p1.** Control matched 5/5 twice. Candidate matched 5/5 then 4/5. In candidate trial 2 a branch locator covered the CND6 row and the last locator pointed to a filler, leaving the CJD6 row without a supported observation. The 4/5 floor passed and paired preservation failed. The result reproduces the earlier wrong-row and filler risk with anonymous breakers.

The control kept the same supplied count across both trials on all six pages. The candidate did so on five pages. This measure captures repeatability of coverage, while repeated unsupported claims and changing evidence quality remain visible separately.

### Dispatch, publication and cost

All 24 responses were admitted and settled. The fixture replay and database verification agreed on the exact request receipt, audit and publication bindings. There were 24 unique provider response identities and 24 unique provider request IDs. The provider supplied no echoed client request IDs. There were 134 admitted and published equipment occurrences and 192 visual evidence records. There were zero additional Stage 2 calls, retries, throttles or operational stops. The opt-in live command completed in 322.79 seconds, including local source preparation and pre-dispatch verification.

- **Control.** 46,350 input tokens, 23,157 cache reads, 23,157 cache writes and 16,685 output tokens, including 11,383 reasoning tokens. Provider-call median was 10.38 s and maximum was 16.08 s. Estimated use was US$0.01147–$0.01437.
- **Candidate.** 47,286 input tokens, 28,765 cache reads, 18,485 cache writes and 15,477 output tokens, including 11,488 reasoning tokens. Provider-call median was 10.70 s and maximum was 13.86 s. Estimated use was US$0.01034–$0.01265.
- **Total.** 93,636 input tokens and 32,162 output tokens, with reasoning counted inside output. The estimated total was **US$0.02181–$0.02702**, using captured cache-write counts and the two published short-context write tariffs because the write duration was unavailable. The US$12.894912 ledger reservation bounds spend under the authorized cap. An invoice would establish the exact charge. Repeat calls had much higher cache reads. Interleaving and reversing order reduced exposure to ordering effects, but these matched repeats cannot isolate caching effects on output quality or latency. [Published model and caching rates](https://developers.openai.com/api/docs/models/gpt-6-luna)

Replay the report data with `score_matched.py PRIVATE_LIVE_DIR PRIVATE_HOLDOUT_GOLD matched-adjudication.json OUTPUT_JSON` on the repository evaluation Python path. It checks the immutable audit digest, frozen gold, execution matrix, canonical evidence, and source-reviewed verdicts before writing source-free metrics. The original F1-B5 results remain available in [the historical report](../LIVE_EVALUATION.md).

Stop at F1-B5-D review. The candidate failed the matched gates, so no new prompt iteration or fresh independent validation matrix is proposed. No production prompt activation or F1-C implementation proceeded.
