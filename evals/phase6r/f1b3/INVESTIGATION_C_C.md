# Investigation C-C · Corpus validation

Run one frozen **image-only C3** request per page in the following order:

1. Delta transformer PDF page 1.
2. Eaton panel PDF page 1.
3. REX transformer PDF page 1.
4. Schneider panel PDF page 1.
5. Siemens panel PDF page 1.
6. Simson generator PDF page 1.
7. Simson generator PDF page 2.

Each image matches its verified F1-B1 raster pin. Schneider's complete request is byte-identical to C-B's C3 request. The same C3 prompt, registry catalog, strict evidence schema, GPT-6 Luna Standard, provider-default reasoning, high image detail, 100-second timeout and 16,384 output-token limit apply to every call. No OCR readings are transmitted. [Exact prompts, schemas and request fingerprints](c-c-preflight.json)

**Proposed budget** · **Seven calls, zero retries, US$3.85 hard cap**. Seven conservative US$0.5332668 reservations total US$3.7328676. Request bodies range from 388,283 to 930,907 bytes. Cache and usage will be recorded for each attempt. **The Eaton page carries a confidentiality notice. Approval must explicitly cover sending that page to OpenAI under this protocol.** All seven approved calls completed. [Model pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)

Score supplied occurrences, registry classes, tag fidelity and owner association independently of individual evidence citations, collective sufficiency and occurrence localization. Keep malformed and failed attempts in their original slots. Track Schneider prepared spaces as a known limitation. Apply the revised Eaton scope and tag decisions and score both Simson pages independently, without deduplication. This is development-corpus validation and includes no independent holdout. C4 is outside the seven-call budget and would require separate approval on a specific page after a material C3 gap. Production and Stage 2 remain unchanged.

The frozen manifest reproduced byte-for-byte. All 55 focused tests passed. The C-B replay used retained outputs and sent no new requests.

## Results and review

All seven approved responses completed and passed offline admission, with no retries, refusals, timeouts or rate-limit responses. C3 found **20/21 supplied occurrences** and made 21 claims (**95.2% recall and precision**). All 20 matches used the expected registry key. Three of three expected tags matched exactly. Eaton produced one additional tag proposal under the revised policy. There were no wrong-tag-owner assignments. [Per-attempt results](c-c-results.json) · [Source adjudication](c-c-adjudication.json)

Type evidence was collectively sufficient for **20/21 expected occurrences**, including **17/21** with sufficient occurrence-specific type locations. Three correctly recognized occurrences relied on contextual type support. The three exact tag strings had only **one collectively sufficient tag citation**. Both clipped tag regions were syntactically valid approximate boxes. The tag correctness result and tag evidence result are independent.

- **Delta** · Correct transformer and exact 80T1 tag. The type region captures the nameplate's transformer description. The tag region stops inside the value.
- **Eaton** · Found the panel and both distinct branch breaker locations. The shared branch-device table was contextual; the two individual schedule boxes distinguished the actual breakers. No upstream reference or prepared space was promoted to equipment. The model used the printed designation as a tag despite the strict revised blank-nameplate expectation, and its citation clipped that designation.
- **REX** · Found the single transformer and left the tag empty. The type locator covers the transformer and isolation description.
- **Schneider** · Found the panel and all eight supplied breakers, excluding circuits 7 and 10 in this trial. All nine type locations were individually distinguishable. The exact panel tag was returned, but its visual box clipped the top of the designation. The single clean scope result does not resolve the known repeatability limitation.
- **Siemens** · Found the lineup, WL, CMD6 and CND6. The response did not establish a CJD6 occurrence and one extra breaker claim pointed at the mechanical filler rows. Another generic breaker observation pointed at CND6 and was adjudicated to that source occurrence based on its location. No search for an intended breaker based on output order was used. The lineup type region was broad and its separate tag box was sufficient.
- **Simson** · Correctly identified the generator on both pages and left both tags empty. The whole-page citations provided justified type context from the model heading and specifications. They did not earn occurrence-specific localization credit. Continuation handling was scored per page without deduplication.

Median provider latency was **4.14 s**. The seven calls used **27,552 input and 5,645 output tokens**. Provider usage reported 3,909 cache-read tokens and 23,622 cache-write tokens. Estimated Standard cost was **US$0.00582**.

### Decision

Keep C3 as the corpus baseline. This is one trial per page on development documents. It shows useful occurrence-local evidence on most pages, with a material Siemens association error and incomplete tag grounding on Delta and Schneider. Siemens is the strongest candidate for a separately approved C4 diagnostic if the next milestone needs to distinguish an image localization problem from inadequate recognition. No additional C4 calls were made. Production, Stage 2 and deduplication remain outside this work.

### Verification

Replay the sanitized export using the retained private audit and frozen request bundle.

    PYTHONPATH=evals/phase6r/f1a:evals/phase6r/f1b .venv/bin/python \
      evals/phase6r/f1b3/summarize_a.py "$F1B3_CC_AUDIT" /tmp/f1b3-c-c-results.json \
      --campaign c-c --bundle "$F1B3_CC_REQUEST_BUNDLE"
    cmp evals/phase6r/f1b3/c-c-results.json /tmp/f1b3-c-c-results.json

Both C-B and C-C exports reproduced byte-for-byte. The focused suite passed 56 tests.
