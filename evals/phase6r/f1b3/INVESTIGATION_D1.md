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
