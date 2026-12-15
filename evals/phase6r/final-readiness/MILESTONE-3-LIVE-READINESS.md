# Phase 6R Milestone 3 — Live execution readiness

**Decision gate.** The candidate is qualified runtime `6b94be903753fdcdfa6f5efd53fe97972eacdad7` with the frozen single-attempt profile `878f72c7380eacf8a4672e138d0a3e74ddcd18ded1de460754142f4eb0e63f96`. The seven source pages, 13 possible calls, prompts, schema, evidence measurements and scoring thresholds remain those approved in Milestone 1. The Milestone 3A evidence deferral remains in force. This rehearsal serves operational readiness. Engineering acceptance depends on the separately authorized live run. [Frozen matrix](MILESTONE-1.md) · [Runtime qualification](MILESTONE-2.md) · [Evidence review and deferral](MILESTONE-3A.md)

## Production-path rehearsal

The isolated harness runs the existing Documents upload and processing path, source enrichment, extraction preview and admission, production coordinator, SDK transport boundary, immutable publication and response audit code. The provider uses `httpx2.MockTransport` against `offline.invalid`, with zero SDK retries. Disposable PostgreSQL runs `6r_0014t_parent_evidence`. The source and audit buckets are separate in disposable MinIO. The audit writer can put both stage prefixes and read their retention and bucket versioning configuration. The operator reads the resulting objects byte-for-byte with a separately restricted SQL role and MinIO reader. Reader object writes and writer object reads are denied. An initial disposable writer probe correctly denied access until its bucket-versioning permission was added. [Rehearsal fixture](test_live_rehearsal.py)

The ordered ledger uses the existing reservation and response checks. It adds an order check at insertion and a separate record for an unpaid, published empty-prerequisite skip. A skip proves that recognition settled and published an empty equipment collection, Stage 2 recorded its normal `NO_ELIGIBLE_ATTRIBUTES` outcome for the same prerequisite, and no provider timestamp or response audit exists for that attribute work. Later slots retain their positions and the skipped slot remains unavailable. [Ordered campaign ledger](release_campaign.py)

The eight Stage 1 slots include two independent operations on R01 and the C01 negative control. Each R01 trial cancels its pending Stage 2 after successful recognition. C01 completes its ordinary empty Stage 2 skip locally. None has a Stage 2 slot or budget reservation. Each eligible Stage 2 uses the request built from its own immutable recognition publication. The dispatcher checks the exact PDF and page, provider image digest, canonical serialized body, receipt and prerequisite. Mock response identifiers, audited original bytes, accepted assertions and final settlement are linked to the same attempt. Stage 2 body hashes in the rehearsal are conditional on the mock recognition response. A live Stage 2 body must be pinned against the actual same-page committed recognition result.

### Results

The exact production-path test and budget-boundary test passed in **142.70 s**. Both runs used the same matrix SHA-256 `e32e9c86e51ba2e61fd27902a7b43d02a90c6a7052cdb68b8fbd803a7695a239`. All eight recognition wire bodies in each run matched the frozen pins, including both R01 trials. Each sent Stage 2 request matched its independent canonical serialization, immutable same-page recognition prerequisite, provider receipt and publication digest. Every sent Stage 2 fixture produced one published assertion, owner link and evidence fragment. Restricted readback verified all 25 normally settled original responses. [Machine-readable results](milestone-3-rehearsal-results.json)

| Scenario | Stage 1 / Stage 2 mock calls | Ledger outcome | Reserved |
| --- | ---: | --- | ---: |
| Complete | 8 / 5 | All 13 slots settled in order | US$6.984744 |
| Conditional skip | 8 / 4 | `03R` completed empty. `03A` recorded an unpaid skip. `04R` through `08R` followed the frozen order. | US$6.447456 |
| Audit mismatch probe | 1 / 0 | A deliberately altered readback kept `01R` reserved and blocked the next dispatch. | US$0.537288 in a separate mock ledger |

The rehearsal also blocked out-of-order reservations, reuse of consumed slots and reuse of the skipped slot. A reduced-cap test blocked the next reservation when it would exceed the cap. The existing evaluation ledger and matrix regression suite had **15 passed, 5 opt-in cases skipped**. The 26 mock requests across three separate ledgers are offline coverage. Timing and synthetic usage serve no live performance or engineering score. Only the digests and outcomes are committed, with source files, mock responses and ledger records retained in owner-only local storage.

## Authorization package

Authorize OpenAI processing for these seven exact source pages and the listed Stage 2 contexts. The full source hashes and dispatched image hashes are frozen in the manifest. Upload and preparation of the complete local PDFs are separate from external processing, which transmits the selected page raster only, together with the stage instructions and required request context. Stage 2 context includes the exact admitted page-local equipment occurrences and applicable registry attributes. [Page fingerprints](milestone-1-pins.json)

| Case | Exact source page | Authorized payload to request |
| --- | --- | --- |
| R01 | `eaton-panel-drawings.pdf` p34 | One pinned raster, sent in two Stage 1 trials |
| R02 | `siemens-panel-drawing.pdf` p1 | Pinned raster for both stages and derived Stage 2 context |
| R03 | `UPS1.pdf` p5 | Pinned raster for both stages and derived Stage 2 context |
| N01 | `101946_Eaton.PDF` p14 | Pinned raster for both stages and derived Stage 2 context |
| N02 | `101334_Siemens.pdf` p344 | Pinned raster for both stages and derived Stage 2 context |
| N03 | `611-SD 26 01 00 - Distribution - REVIEWED 2026-09-29.pdf` p56 | Pinned raster for both stages and derived Stage 2 context |
| C01 | `johnston-sec6-proposed.pdf` p2 | Pinned raster for Stage 1 only |

The campaign needs explicit rights-holder authorization for these exact pages, including the confidential Eaton sheets and any restricted manufacturer or project material, and for the five derived contexts. Earlier campaign approvals do not carry forward. Retain N02. The frozen live assembly cases still have one local parent per assembly-positive page, so independent live multi-parent coverage remains unmeasured.

### Model and cost verification

On December 15, 2026 the configured OpenAI credential returned HTTP 200 on the read-only `GET /v1/models/gpt-6-luna` request, confirming that the credential can retrieve the model. The endpoint received no document data and ran no inference. The provider lists GPT-6 Luna for Responses with image input and structured outputs. The model window is 1,050,000 tokens. The campaign uses default service tier (Standard), provider-default Stage 1 reasoning, medium Stage 2 reasoning and the frozen 16,384 output-token cap. A metadata lookup verifies model visibility. It does not report remaining project balance or actual response admission. [OpenAI model metadata API](https://developers.openai.com/api/reference/resources/models/methods/retrieve) · [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)

Published Standard pricing per million tokens is **US$0.10 input and US$0.50 output** through 272,000 input tokens. Above that threshold the long-context rates are **US$0.20 input and US$0.75 output**. Published Standard cache writes are US$0.125/M for 30-minute retention and US$0.25/M for 12-hour retention at short context, doubled at long context. The frozen conservative reservation already allows **US$0.50/M input and US$0.75/M output**, or **US$0.537288 per slot**, and takes no cache-read discounts. Thirteen slots reserve **US$6.984744** against the proposed **US$7.00 hard cap**. Twelve slots would reserve **US$6.447456**. A regional surcharge or other applicable tariff outside the frozen assumption returns to review before dispatch. [OpenAI Standard pricing](https://developers.openai.com/api/docs/pricing) · [Luna context and surcharge rules](https://developers.openai.com/api/docs/models/gpt-6-luna#pricing)

Before live dispatch, obtain the exact campaign source authorization and confirm that PowerForge has US$7.00 available at the verified Standard rates with no regional surcharge. Verify the planned live audit reader and writer permissions on the authorized target and recheck the seven source/request fingerprints and fresh ledger. Preserve the 13-call ceiling, no retries, skips without reallocation, and the Milestone 1 stop conditions. Preserve engineering and evidence scoring independently. An unmet or unevaluable evidence gate requires explicit review. No paid provider calls, extraction refinements, working database changes or live dispatch occurred.

### Reproduction

Use the qualified runtime checkout with this evaluation harness, Milestone 1 pins and the private annotations mounted separately. Initialize a disposable database named `pf_6r_m3_live_rehearsal` with the candidate's migration head and apply `tools/extraction-debugger/grant-operator.sql` for the disposable `m3_campaign_reader`. Use a private output directory as `PF_M3_REHEARSAL`, seven original local PDFs under `PF_M3_SOURCES`, and separate test source and audit buckets. Provide the test `PF_M3_AUDIT_` reader and writer variables consumed by `verify_audits`. The audit bucket must be unversioned with 30-day expiration for both stage prefixes. Use an internal network, `RUN_INTEGRATION=1`, no configured OpenAI key and external extraction disabled in the service environment. The fixture admits work only through its in-process mock provider. Include `tests`, `evals/phase6r/f1a`, `f1b`, `f1b3`, `f1b5`, `f1c5` and `final-readiness` on the test import path together with the candidate packages and services. Run `pytest -q -p conftest -p no:cacheprovider evals/phase6r/final-readiness/test_live_rehearsal.py`.
