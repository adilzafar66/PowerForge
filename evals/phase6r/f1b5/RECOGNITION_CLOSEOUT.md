# F1-B recognition closeout

**Status · implementation and operational validation complete. Recognition closeout awaits explicit acceptance of the known limitations.**

## What was established

- **Architecture.** F1-B4 delivered one canonical image-only Stage 1 with the existing registry and production prompt, a canonical provider schema, individual occurrences, server-owned ordinal references, approximate evidence, and the canonical Stage 2 prerequisite. Admission, audit, publication, request binding and execution fences remain in place. Recognition evidence supports review and association. It does not certify independent equipment ownership.
- **Operations.** The original F1-B5 campaign admitted all 23 recognition requests and verified the production handoff. The 24-slot F1-B5-D comparison also admitted and settled every recognition request with exact body and audit verification, zero retries, and zero Stage 2 calls. Operational results concern contract and execution integrity.
- **Development parity.** The seven development pages matched archived C3 on the principal supplied-equipment measures. Production had 20/21 supplied precision and recall, 20/20 exact registry classifications on supplied matches and 3/3 exact required tags. Collectively sufficient tag evidence was 1/3. The comparison used previously reviewed pages and had documented wire and schema differences.
- **Independent holdout quality failed.** On eight independent pages with two trials, precision was 17/25 and 9/25, recall was 17/17 and 9/17, and combined locatable evidence was 12/14 and 4/14. Tag evidence sufficiency was 5/12 and 3/12. Repetition exposes instability and does not increase independent page coverage.
- **Candidate acceptance failed.** F1-B5-D improved pooled precision from 52/76 to 49/58 and lowered recall from 52/52 to 49/52. Both candidate trials missed the 90% precision gate. Elevator and Fire Pump failed their page gates, and Siemens failed paired preservation. The six pages were regression cases. The candidate is retired from consideration and fresh independent candidate validation is closed.

[Offline and independent preflight](PREFLIGHT.md) · [Original F1-B5 results](LIVE_EVALUATION.md) · [Matched F1-B5-D report, prompt pins and adjudication](prompt-correction/MATCHED-EVALUATION.md)

## Retention rationale and limitations

Keep the production prompt as the approved operational baseline. The candidate reduced unsupported claims but traded away supplied occurrences and introduced a recurring internal-component scope error. Its gains do not satisfy the preregistered adoption criteria.

- **Scope and granularity.** Schneider prepared spaces can become breaker observations. Elevator external disconnect requirements can become supplied equipment claims. UPS continuations and Fire Pump controller features can become independent devices. Eaton designation ambiguity remains open.
- **Completeness and repeatability.** The original UPS p5 holdout went from eight supplied matches to zero between repeats. The later matched control recovered all eight twice. The source still warrants missing-device review even when a page admits successfully.
- **Quantity.** The shared Fire Pump quantity establishes two motors without individually locating them. Scope requirements and quantity annotations can also multiply unsupported claims. Occurrence counts need engineering review.
- **Localization and ownership.** Siemens locators can point to neighboring rows or fillers. UPS tag boxes can clip complete transcriptions or drift to other rows. Shared evidence can establish type or collective tags while supplying no individual location. Stage 2 has independent evidence and ownership requirements and cannot recover an omitted recognized occurrence by assigning its attributes to another one.

## Production resource verification

Compared the production extraction package and extraction worker against the approved F1-B4 cutover at `129e42e`. The path-scoped Git diff was empty. Replayed the committed F1-B5 profile and matched execution pin tests, including rejection of the experimental profile outside its isolated scope. Historical results, prompt variants, manifests and adjudications remain in the evaluation tree. This closeout changes evaluation documentation only.

## Acceptance decision requested

Approve retaining the canonical recognition implementation and current prompt as the provisional input to F1-C, with the failures listed above recorded as accepted known limitations. This decision authorizes recognition closeout for development and offline planning only. Independent quality acceptance and unattended engineering use remain open. In F1-C, retain end-to-end misses and bad recognition ownership context in scoring, and report attribute performance conditional on correctly recognized owners separately. Keep original source and review provenance available. No recognition fallback, additional calls, grouping, claim filtering, manufacturer-specific rules or redesign is part of the decision.

If the limitations are unacceptable for F1-C, leave recognition closeout open and identify the particular unmet capability that blocks advancing. Any further work would require an explicit scope decision.

[Recognition decision register](../f1b3/DECISIONS.md) · [Proposed F1-C roadmap and decisions](F1-C-ROADMAP.md)
