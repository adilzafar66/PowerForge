# F1-C4-G2 · Recognition evaluation

The [authorization package](G2-AUTHORIZATION.md) froze four PDFs and 25 Stage 1 slots. Both arms used GPT-6 Luna Standard with explicit medium reasoning, high-detail ordered page images, a 16,384 output-token cap, a 180-second diagnostic timeout, and zero retries. The PowerForge project and sharing rights for the exact pages were confirmed before dispatch. The reservation covers the higher long-context and longest published cache-write rates. The cost figures below use reported token categories and public rates, separate from the conservative reservation and from the project invoice. [GPT-6 Luna limits and pricing](https://developers.openai.com/api/docs/models/gpt-6-luna) · [OpenAI pricing](https://developers.openai.com/api/docs/pricing)

The execution adapter uses the existing one-shot SQLite reservation and response verification. It checks the exact request presented to transport against the frozen manifest and request body, binds the response to that request and client correlation, and retains the bounded decoded envelope and original output bytes in the restricted local archive. It verifies model, tier, unique response identities and reported usage, reads back audit bytes, and records admission before marking the attempt settled. A known model-output failure remains an evaluated result. Unknown outcomes and integrity failures stop dispatch with the slot consumed. No recovery path is present. The matrix now declares the previously implicit 1,050,000 input-token reservation field without changing any wire body.

Offline verification passed 31 tests, including exact frozen source and body reconstruction, one-shot ordering and budget, unknown outcome fencing, foreign associations, null-tag locator diagnostics, over-reservation, refusal and incomplete output. The mock transport used no network. No production changes or Stage 2 calls were made.

## Development cohort

Both arms recovered **15/15 physical subjects**, **16/16 target page edges**, and the **2/2 required tags**. All 15 matched subjects had the correct registry type. For the page control, the two Simson observations were joined only by the evaluator. The global arm returned one generator with both pages already associated. Neither arm showed a confirmed false merge. Both returned two Schneider prepared-space breakers, for a physical precision of **15/17 (88.2%)** and a failed 90% precision gate. The page control emitted 18 observations across the four pages before the evaluator's Simson join.

Siemens' five subjects survived in both arms, including the three distinct branch rows. Both captured recognition regions for each row. Simson’s broad regions establish the one generator in context with limited pinpoint localization. Schneider circuit numbers served as occurrence anchors rather than authoritative equipment tags. The page control used row-wide breaker locations, while the global single-page trial used tighter strips around the breaker type columns.

## Full Schneider package · global arm

The global request admitted **11 subjects**. Six matched the 17 frozen targets. The other five were the distinct named panels on pages 12–16. The reviewed recall was **6/17**. All six matched types and **5/5 required tags** were correct. No physical-subject merge was confirmed. The observed pattern was omission: no supplied breaker from the 800a MDB schedule, the second Gen MDB breaker was absent, and neither sampled Panel A breaker was returned.

There were **11/25** correct target edges, with 14 missed and 27 incorrect target edges. Target association precision was **11/38 (28.9%)**, excluding the preregistered ambiguous M1 elevation edge. All five main switchboard sheets were associated, along with the M1 one-line and schedule. The model also assigned transmittal or unrelated sheets to multiple subjects. It recognized 800a MDB but omitted its actual page 8 from the association list, so both page-8 locators became ineligible. Panel A was associated with its two correct sheets plus three irrelevant pages, but the omitted breakers could not receive their shared continuation context under strict routing.

The 11 subjects contained ten usable type reports and ten usable tag reports after filtering. All ten surviving reports were whole-page evidence. There were **zero usable occurrence-specific type or tag rectangles**. The 800a MDB type and tag each had one out-of-association locator and one unresolved role, giving four diagnostics. Valid page-level evidence can aid review and still fail occurrence-specific localization. This distinction matters for later ownership on dense pages.

## Full Schneider package · matched page controls

The page controls recovered **15/17 target subjects** and **21/25 target edges** after the evaluator joined occurrences across pages. All 15 matched subjects had the correct registry type. Each of the five required tags had an exact report on at least one page. The same Main switchboard was reported as `8000a Main` on page 5 and with altered capitalization on page 7. That illustrates why the evaluator join cannot be replaced by string equality. No incorrect edges were credited for matched control targets. This edge result uses the evaluator's join rather than a document-level identity supplied by the page model.

On page 10, the control returned 52 untagged breakers with the **same broad type locator**. The quantity is consistent with the physical rows after accounting for multipole spans and excluding prepared spaces. The response gives no trustworthy way to distinguish the two sampled breakers individually. Neither breaker received a match or either relevance edge. Page 11 returned the panel only, so the control joined the two panel sheets without inventing breaker identities from the summation. The page 8 control repeated the known false positives on prepared spaces 7 and 10. Page 6 also proposed two cable observations whose supplied scope was not established by the annotated one-line connections.

The [target adjudications](g2_adjudication.json) record source-supported ordinal matches, missed and incorrect edges, tag discrepancies, and whether each matched result supplied a region. Region presence is a mechanical measurement. The examples above distinguish region presence from correct occurrence-specific localization.

## Decision

**The global inventory does not pass G2. Do not start G3.** It clears admission and the scoped type and exact-tag checks, but the complete package misses the target recall and association gates by wide margins. The successful Simson join demonstrates the intended handoff on a simple continuation. On the dense package, the model omitted individual breakers and over-associated unrelated pages. Strict Stage 2 routing would make the missed edges unavailable to their correct owners. There is no measured Stage 2 outcome in this experiment.

The global response used only 2,797 of the 16,384 output tokens and returned 11 subjects. That observation does not support attributing the omissions to output exhaustion. Raising the output cap would be an untested intervention. The comparison supports retaining page-level production recognition while the benchmark is reviewed. It gives no basis for changing the frozen architecture or adding another request.

## Operational results

All **25/25** slots settled and admitted. No refusals, timeouts, retry, throttling, unbound identities or capacity failures were observed. The admission rate includes authorized empty responses. The largest call took **33.20 s** and median call time was **9.72 s**. All timings include request and response transport; the benchmark ran serially. Page-control times are sums over sequential calls and do not estimate wall time under production concurrency.

| Cohort | Arm | Calls | Transport seconds | Input tokens | Output tokens | Reasoning tokens | Estimated USD |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Development | Global | 3 | 32.23 | 14,376 | 3,898 | 2,183 | 0.003746 |
| Development | Page | 4 | 34.35 | 14,900 | 4,626 | 2,841 | 0.004175 |
| Full Schneider package | Global | 1 | 24.57 | 50,677 | 2,797 | 1,756 | 0.007733 |
| Full Schneider package | Page | 17 | 244.11 | 63,046 | 34,142 | 19,344 | 0.024950 |

Total estimated spend was **US$0.0406045** against **US$13.4322** reserved and the approved **US$13.75** cap. The larger package ran faster and used fewer tokens in the global arm while returning far fewer usable identities and page associations. The speed comparison does not describe equivalent engineering output.

All eleven global package observations match reviewed supplied physical subjects, including the five named distribution panels outside the target set. The page controls emitted 201 package observations. Of those, 21 matched target subject/page pairs, five additional named panels were confirmed, and two prepared spaces were confirmed false positives. The remaining 173 observations are outside the completed identity adjudication or lack independently identifiable locators. Counting only explicitly confirmed occurrences gives a conservative 26/201 lower bound on control observation precision. It is not a full-package precision estimate and is not directly comparable to 11/11 global physical precision. The frozen targets are the fair basis for comparing recall across these arms.

[Sanitized results](g2_results.json) include each slot's verification digests, admission, token usage, timing and billed-rate estimate. Exact PDF images and original responses remain in the restricted archive. The ledger and audits can be replayed offline with `g2_results.py <restricted-audit-directory>`.
