# Investigation C · Prompt comparison and conditional evidence plan

Investigation B found all nine supplied Schneider occurrences but repeatedly counted the two prepared spaces. Supplemental text carried the printed provision cues without changing the outcome. Investigation C first isolates the prompt, then considers whether location references help identify particular occurrences without changing Stage 2.

## Reduced matrix and gates

- **C-A** · Schneider PDF page 1 only. Run fresh image-only C1, C2, C2, C1. C1 is byte-identical to B1. C2 changes only instructions. Compare all nine expected occurrences, the two provision positions, subordinate equipment, registry classification and exact tag ownership. Advance only if both C2 trials recover all supplied occurrences without prepared-space or subordinate false positives and preserve registry classification and tag ownership. Review exact tag fidelity separately. If scope still fails, inspect the outputs and stop. A reasoning change belongs to Investigation D1 and needs its own comparison.
- **C-B, conditional** · Start on the same Schneider page with two trials each of C3 and C4. Both carry the same scope guidance and schema. C4 adds the exact frozen B2 projection. Inspect whether evidence points to the right occurrence, whether it supports type and tag independently, and whether it offers enough location context for later association. Prefer image-only if the supplemental readings provide no meaningful improvement and the visual locations are adequate. This test does not establish Stage 2 association accuracy.
- **C-C, conditional** · Run the preferred configuration once on each of seven PDF pages in the six-document corpus. The second Simson page measures continuation handling, not grouping or cross-page deduplication. Use the earlier B2 inputs where available, and prepare Eaton and Simson locally if the winning arm requires them. Obtain explicit authorization for each outgoing page and for any independent holdout. No independent holdout has yet been identified.

C-A requests authorization for four calls and a **US$2.20 hard cap**, with zero retries. Four US$0.5332668 reservations total US$2.1330672 under the previously reviewed Luna Standard long-context reservation calculation. Conditional C-B would add up to four calls under another US$2.20 cap. Conditional C-C would add up to seven under a US$3.85 cap. The reduced development matrix therefore has a proposed aggregate ceiling of 15 calls and US$8.25, with later exact requests and approval gates outstanding. Only C-A was approved and executed. [Official model pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)

## Exact requests and experimental evidence contract

The [preflight manifest](c-preflight.json) contains the complete instructions including the catalog, strict output formats, PDF and raster digests, source projection digests and exact body digests. The frozen Schneider requests reuse the same analysis image and provider controls as B, including default reasoning, high detail, 16,384 output tokens, 100 seconds, Standard and store=false. Exact full bodies including the raster are in the private local review directory under the Codex visualization workspace at .f1b3-c-private.

C3 and C4 share a proposed equipment object with a supported type, nullable tag, type locations and tag locations. A locator can be an approximate normalized region, a whole-page reference with a concise justification, or a pinned reading reference. The schema is shared to preserve the modality comparison. Local admission must flag reading references in C3 and any unseen reading identifier in C4. Exact decimal strings are used for region coordinates. Local validation should check bounds and positive dimensions independently of provider schema enforcement. A page reference gets credit only for a justified distributed source. Unsupported evidence should remain visible for review and receive no evidence credit. PowerForge assigns internal IDs. No model IDs, quoting, precise offsets or qualification fields are requested.

Scoring will reuse revised supplied scope and digest-bound adjudication. Review each observation's semantic type, exact registry key, tag value and ownership separately from evidence. Grade the two evidence roles independently, distinguishing valid approximate, valid reading, justified page, missing, unsupported and wrong occurrence. Occurrence-specific locations are the measure for handoff usefulness. Cost, latency and cache state are measured per attempt. Recheck the revised gold digest against the manifest at dispatch, scoring and replay. Keep failed attempts in run-level denominators. No production or Stage 2 changes are in scope.

## C-A results and stop decision

All four responses completed and passed schema admission without retries, timeouts, refusals or rate-limit responses. Output receipts verified against the original bytes. Each trial found all nine supplied occurrences and assigned every supplied occurrence its expected registry type. All kept the circuit 9 accessories subordinate. [Per-attempt results](c-results.json) · [Digest-bound adjudication](c-adjudication.json)

- **C1** · 18/18 supplied occurrences found, 18/22 precision (81.8%), four prepared-space false positives. The panel tag matched exactly once, with one case-only difference.
- **C2** · 18/18 supplied occurrences found, 18/20 precision (90%), two prepared-space false positives. Both panel tags matched exactly. The first trial correctly excluded both prepared spaces and the second included both.

The failed C2 trial transcribed the PS accessory on both rows but called the rows breakers. This rules out complete loss of the printed PS cue in that response. It does not establish whether the model recognized the dashed symbols or correctly interpreted the notation. The successful C2 output establishes that the candidate can get this page right. The two trials do not separate prompt effect, provider variation and cache state. The first C2 trial wrote 3,542 cache tokens and used 711 reasoning tokens. The second read 3,542 cache tokens and used 404 reasoning tokens. These observations do not establish that either factor caused the difference.

C1 used 7,004 input and 1,712 output tokens across two calls, with 6.61 s median provider latency and US$0.001329 estimated cost. C2 used 7,090 input and 1,770 output tokens, with 7.56 s median provider latency and US$0.001364 estimated cost. Total usage-based cost was **US$0.002693**. The two observed latencies per arm do not support a speed ranking.

**C2 failed the repeatability gate.** Keep it as a diagnostic candidate. C-B, C-C and Investigation D have not started. The proposed evidence contract and modality choice still need live validation. A small matched D1 comparison holding C2, the schema and the pinned image fixed could test whether explicit higher reasoning improves scope reliability. This would require a separate protocol and approval. The current observation does not justify a production change or a series of prompt expansions.

## Replay and regression checks

    PYTHONPATH=evals/phase6r/f1a:evals/phase6r/f1b .venv/bin/python \
      evals/phase6r/f1b3/summarize_a.py "$F1B3_C_AUDIT_DIRECTORY" \
      /tmp/f1b3-c-results.json --campaign c
    cmp evals/phase6r/f1b3/c-results.json /tmp/f1b3-c-results.json

The replay verifies the gold and request digests, response receipts and observation adjudication. Forty focused tests passed. Ruff and whitespace checks passed. Raw inputs and outputs remain private.
