# Investigation D1 · Reasoning control preflight

Use Schneider PDF page 1 and the frozen C2 request. Keep the C2 prompt, registry catalog, output schema, analysis image, image-only representation, Standard tier, 100-second timeout and 16,384-token output limit fixed. The default request is byte-identical to C2. The explicit-medium request adds only the reasoning effort field. [Request and source fingerprints](d1-preflight.json)

OpenAI lists medium as GPT-6 Luna's default. The initial comparison tests whether explicitly setting the documented default changes observed behavior. Neither arm is a nominal increase in reasoning effort. Differences in reasoning tokens, cache state or output quality across two trials per arm cannot establish that an override changed the effective effort. [Official GPT-6 Luna documentation](https://developers.openai.com/api/docs/models/gpt-6-luna)

- **Initial matrix** · Four fresh calls ordered default, medium, medium, default. The two historical C2 outcomes are secondary controls. One historical trial excluded both prepared spaces and the other included both.
- **Gate** · Compare all nine supplied occurrences, circuits 7 and 10, exact registry classifications and tag value and ownership. Report any extra observations. Record reasoning tokens, input and output tokens, cache, latency and usage-based cost. Keep failed attempts in the denominator.
- **Conditional confirmation** · If both medium trials recover all supplied equipment and exclude both provisions with correct types and tag ownership, propose two additional matched pairs with reversed order. Compare them with the fresh default trials before selecting a configuration for C-B. If default and medium both pass, this comparison provides no evidence that the explicit override is necessary.
- **Escalation** · If scope errors persist, consider a separately approved matched default-versus-high experiment. High would be the first actual increase in requested reasoning. Require an observed need for the comparison and review its latency and cost before changing the C-B benchmark configuration.

Initial authorization request is **four calls, zero retries, US$2.20 hard cap**. Four conservative US$0.5332668 reservations total US$2.1330672 under the same bounded costing used for C-A. Confirmation, if warranted, would require another four calls and a separate proposed US$2.20 cap. No paid calls have run. Production settings are unaffected. [Model rates and context limits](https://developers.openai.com/api/docs/models/gpt-6-luna)

Preflight reproduced the manifest byte-for-byte from the private frozen C2 body. The focused suite passed 41 tests. The exact default and medium request bytes live in the private .f1b3-d1-private directory of the existing Codex visualization workspace.

## Initial results and decision

All four approved calls completed and passed schema admission, with zero retries. Each found all nine supplied items and returned the expected registry classifications and exact panel tag. Both fresh provider-default trials excluded circuits 7 and 10, yielding **18/18 precision**. Both explicit-medium trials reported both prepared spaces as breakers while transcribing their PS markings. Those trials yielded **18/22 precision (81.8%)**. Recall was 100% in both arms. The historical C2 default trials passed once and failed once. Across all four default trials, three excluded both spaces. [Per-attempt results](d1-results.json) · [Digest-bound adjudication](d1-adjudication.json)

- **Provider default** · 516 and 686 reasoning tokens, median 7.47 s, estimated US$0.001348.
- **Explicit medium** · 415 and 473 reasoning tokens, median 6.99 s, estimated US$0.000866.

Both arms used 7,090 input tokens. Only the first call wrote cache tokens. The other three read 3,542 cached tokens each, so the lower medium cost is affected by trial order and cache state. Total estimated cost was **US$0.002215**. The small sample and the same documented nominal effort prevent attributing the outcome difference to the override.

**Stop at review.** Explicit medium failed the confirmation gate, so the confirmation set was not run. The historical default failure also leaves the C2 repeatability gate unresolved. A separately approved comparison with explicit high would test an actual increase in requested reasoning under the current model. C-B, C-C and further reasoning trials remain paused.

Replay with the private audit directory:

    PYTHONPATH=evals/phase6r/f1a:evals/phase6r/f1b .venv/bin/python \
      evals/phase6r/f1b3/summarize_a.py "$F1B3_D1_AUDIT_DIRECTORY" \
      /tmp/f1b3-d1-results.json --campaign d1
    cmp evals/phase6r/f1b3/d1-results.json /tmp/f1b3-d1-results.json

All four receipts verified. The generated results reproduced byte-for-byte. The focused suite passed 42 tests. Production settings and prompts were unchanged.

## Final bounded high-effort comparison

Run three fresh provider-default and three explicit-high trials on Schneider PDF page 1. Use alternating pair order **default/high, high/default, default/high** to reduce position bias. Report cache reads and writes per call because the repeated page and prompt can still affect caching. The default body is byte-for-byte frozen C2. High adds only the reasoning override. The registry catalog, prompt, schema, image, transport and provider settings stay fixed. Historical default and explicit-medium trials remain separate secondary comparisons. [Exact request and source fingerprints](d1-high-preflight.json)

The proposed budget is **six calls maximum, no automatic retries, and a US$3.30 hard cap**. At the prior conservative US$0.5332668 reservation per call, the six-call total is US$3.1996008. All six approved requests were sent with no retries.

Apply the same corrected occurrence, scope, registry and tag scoring. Report input/output and reasoning tokens, latency, cache and usage-based cost. Recommend high for C-B only if **all three** high trials recover all nine supplied equipment occurrences, exclude both prepared spaces and produce no other recognition, registry or tag errors. If high remains inconsistent, end reasoning optimization and keep C-B as a separate diagnostic review. This single-page result cannot establish broader generalization even if all three high trials succeed.

The frozen high manifest reproduced byte-for-byte. All 43 focused tests passed. No production changes were made.

### High-effort results and final decision

All six approved responses passed local schema admission, with no timeouts, refusals, throttling or retries. Each arm recovered **27/27 supplied occurrences**, classified every supplied item correctly, and returned the exact panel tag in **3/3** trials. Both arms also returned both prepared spaces as breakers in every trial, yielding **27/33 precision (81.8%)** and **six prepared-space false positives per arm**. Each high response explicitly included the PS accessory cue. No extra accessories or wrong tag owners were observed. [Per-attempt results](d1-high-results.json) · [Digest-bound adjudication](d1-high-adjudication.json)

- **Provider default** · 543, 433 and 680 reasoning tokens. 10,635 input tokens and 2,698 output tokens total. Median provider latency 9.13 s. Estimated US$0.001456.
- **Explicit high** · 668, 1,034 and 829 reasoning tokens. 10,635 input tokens and 3,599 output tokens total. Median provider latency 9.51 s. Estimated US$0.002314.

The single full cache write was on the first high trial. The other five calls each read 3,542 cached tokens, including the first default call. Cache imbalance and three trials per arm limit latency and cost comparisons. Estimated campaign cost was **US$0.003770**. High used about **53% more reasoning tokens** in aggregate and produced the same recognition outcomes.

The older default C2 responses excluded both spaces in three of four trials. The older explicit-medium responses excluded both in zero of two trials. The final matched comparison excluded both in zero of three trials per arm. The differing historical default results illustrate variation on the same pinned page. Across the final high arm, the failure persisted even when the model transcribed the PS text and used more reasoning tokens. These six calls do not establish what would happen on other drawings.

**End reasoning optimization and keep the provider default for the proposed C-B diagnostic.** High failed the scope gate. C-B can test whether requiring useful occurrence-level evidence changes recognition under the same prompt and image controls. The known prepared-space errors remain in the denominator. C-B has not started, and no C-C conclusion follows from this test.

Replay the final comparison with the private audit directory:

    PYTHONPATH=evals/phase6r/f1a:evals/phase6r/f1b .venv/bin/python \
      evals/phase6r/f1b3/summarize_a.py "$F1B3_D1_HIGH_AUDIT_DIRECTORY" \
      /tmp/f1b3-d1-high-results.json --campaign d1-high
    cmp evals/phase6r/f1b3/d1-high-results.json /tmp/f1b3-d1-high-results.json

Both D1 comparisons reproduced byte-for-byte from the digest-verified audits. The focused suite passed 44 tests. Production settings and extraction code were unchanged.
