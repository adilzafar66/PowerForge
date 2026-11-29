# Investigation C-B · Evidence comparison

This diagnostic proceeds with provider-default reasoning. The Schneider prepared-space error remains in the score and does not block C-B or later investigations. There is no additional prompt, model, reasoning or image optimization in scope.

Run two matched pairs on **PDF page 1 of schneider-panel-drawing.pdf**, ordered **C3, C4, C4, C3**. C3 uses the frozen image alone. C4 adds the frozen B2 supplement of 500 positioned-reading entries. Both use the same C2 recognition guidance and the same experimental evidence instructions and schema. Model, raster, registry, reasoning configuration and provider settings are pinned. C3 is 482,722 request bytes and C4 is 525,164. The [exact manifest](c-b-preflight.json) includes both complete prompts, schemas, wire hashes and source digests. The original request files remain in the existing private C review directory.

Compare C3 and C4 directly for the effect of supplementary readings. Use prior frozen C2 provider-default results as historical semantic controls. Relative to C2, the evidence contract also removes the free-text identification field and enforces the registry keys in the schema. Any observed recognition difference is associated with that combined contract and output-instruction change. This single-page diagnostic cannot establish an isolated causal effect of asking for evidence.

Local scoring checks decimal-string region bounds and positive area, C4 reading membership against the exact frozen supplement, and explanation presence for page-level locations. Ineligible citations receive no evidence credit and remain separate from valid semantic observations. A digest-bound reviewer aligns observed equipment to revised ground truth and independently scores each type and tag citation as occurrence-specific, context-only, unsupported or associated with the wrong occurrence. Whole-page or unpositioned references can support context but cannot earn occurrence localization credit. Report absent citations, invalid references and missed occurrences separately. Evidence that lets a reviewer distinguish a breaker from neighboring rows is a proxy for Stage 2 association usefulness. This experiment makes no Stage 2 calls and does not measure Stage 2 association accuracy directly.

Keep supplied-scope errors, registry classification and exact tag fidelity alongside evidence measures. Report whether C4 increases the number of correctly supported, individually identifiable occurrences, in addition to measuring input tokens and cost. A finer locator without an accurate association earns no additional credit. Include failed attempts in the recognition denominators.

The proposed limit is **four GPT-6 Luna calls, zero automatic retries, and US$2.20 total**. The same conservative US$0.5332668 per-call assumption as C-A reserves US$2.1330672 for four calls. Keep incomplete or unknown outcomes in their original slots without redispatch. All four approved calls completed without retries. Stop at the C-B review gate before C-C. [Model pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)

Offline checks reproduced the manifest byte-for-byte. The focused suite passed 51 tests.

## Results

All four calls completed and passed offline admission. All outputs and adjudications were verified against the audit receipts. No request failed, retried, refused or timed out. [Per-attempt results](c-b-results.json) · [Source adjudication](c-b-adjudication.json)

- **C3, image only** · Detected 18/18 supplied occurrences and correctly classified and tagged all matched items. One trial excluded both prepared spaces and the other included both, for **90.0% precision**. All 18 occurrences had valid type support. **16/18** had occurrence-specific type locations. The two panel claims relied on justified whole-page context. Neither of the two reported tag boxes fully covered the printed tag.
- **C4, image and positioned readings** · Detected 18/18 supplied occurrences and correctly classified and tagged all matched items. Both trials included both prepared spaces, for **81.8% precision**. All **18/18** supplied occurrences had valid and occurrence-specific type support. Both tag citations supported the complete printed tag. The first trial used only approximate visual regions. The second used reading references. None of the references failed the wire or frozen-membership checks.

Both configurations isolated **all 16 supplied breaker rows** in their respective trials. C4's two additional occurrence-specific type locations were for the **panel**, so the additional source data did not improve the measured proxy for associating breaker attributes with individual rows. C4 did improve panel tag evidence in this sample. C3's first tag box clipped the right part of the designation and its second started too low. C4's visual box covered the tag, and its reading-based response cited the two tokens making up the tag.

The reading-based C4 response cited seven unsupported fragments on supplied equipment. These included the OCR misread breaker-code tokens `aD` and `UD`, a conflicting trip-rating transcription, and unrelated footnote fragments. Other citations in the same rows still provided occurrence-specific support. The same response demonstrated that accurate source localization and correct supplied scope are separate. It cited the actual PS readings and still classified the prepared spaces as breakers. Neither arm emitted an extra accessory or wrong tag owner.

The archived C2 provider-default trials also found every supplied item, and prepared-space handling varied across those trials. C3 shows the evidence contract can produce occurrence-specific breaker regions directly from the image. The four new trials provide no reliable evidence that asking for locations improved semantic recognition. The C2 comparison is historical and the output contract changed alongside the evidence instructions.

## Token and cost trade-off

- **C3** · 7,824 input tokens, 4,198 output tokens, median 14.22 s, estimated US$0.00263.
- **C4** · 44,386 input tokens, 4,949 output tokens, median 16.04 s, estimated US$0.00547.

C4 used **5.7×** as many input tokens. Total estimated cost was **US$0.00810**. Each arm's first call wrote prompt cache tokens and its second read them. The sample is too small to infer a latency ranking.

## Recommendation and review gate

Use **C3 image-only** as the candidate for C-C, subject to review. It localized every supplied breaker row on this page at substantially lower input cost. Track incomplete panel tag boxes as a distinct evidence-quality limitation and retain C4 as the measured fallback if later documents expose materially worse localization or tag coverage. This sample does not justify making positioned readings mandatory. Prepared-space false positives remain a tracked limitation. No production, Stage 2, or C-C work was started.

## Replay

    PYTHONPATH=evals/phase6r/f1a:evals/phase6r/f1b .venv/bin/python \
      evals/phase6r/f1b3/summarize_a.py "$F1B3_CB_AUDIT_DIRECTORY" \
      /tmp/f1b3-c-b-results.json --campaign c-b --bundle "$F1B3_C_REQUEST_BUNDLE"
    cmp evals/phase6r/f1b3/c-b-results.json /tmp/f1b3-c-b-results.json

The focused suite passed 52 tests. Ruff, whitespace and byte-for-byte replay checks passed. Raw requests and responses remain in restricted local storage.

### Review replay · Collective evidence

The corrected scorer distinguishes individual supporting citations from collective sufficiency for each observation and evidence role. The first C3 tag box covers the start of the correct tag and gets partial citation credit. C3 still has **0/2 collectively sufficient tag citations**, and C4 still has **2/2**. The two readings covering the C4 repeat's printed designation establish the tag as a set. Recognition metrics and occurrence-specific type findings are unchanged. All four retained responses replayed without new calls. A malformed provider response now exports as an admission failure for its own slot and retains its expected denominator. Digest mismatches and adjudication errors still abort export.
