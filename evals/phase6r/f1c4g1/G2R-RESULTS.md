# F1-C4-G2-R · Document recognition prompt correction

The [supplied prompt](g2r-prompt.txt) replaced the instructions in the audited original G2 Schneider global request. The [one-slot experiment pin](g2r-preflight.json) locks the original body, exact revised prompt, revised body and source manifest. Offline comparison verified that every other request field was identical, including all 17 ordered high-detail page images, registry catalog, response schema, model, medium reasoning and 16,384 output-token limit. The timeout remained 180 seconds. Both admission and audit used the existing G2 adapter. Mock tests verified original-body tamper rejection, admission, settlement and rejection of a second dispatch. The focused offline suite passed 32 tests with no skips.

Pricing was rechecked for GPT-6 Luna Standard using the PowerForge project and the previously confirmed no-surcharge billing basis. The conservative reservation was US$0.537288 for one call under the US$0.60 cap, with zero retries. [Model and billing](https://developers.openai.com/api/docs/models/gpt-6-luna) · [OpenAI pricing](https://developers.openai.com/api/docs/pricing)

The [G2 report](G2-RESULTS.md), original responses and adjudications remain intact. The frozen challenge uses a source-reviewed subset of 17 physical subjects and 25 relevant associations. Missing targets remain in the denominator. Full-package recall remains unmeasured. Existing controls are historical matched inputs, and a single trial cannot isolate model variability from every observed difference.

## Engineering comparison

| Measure | Original G2 global | Revised G2-R global | G2 page controls |
| --- | ---: | ---: | ---: |
| Target physical recall | 6/17 | 7/17 | 15/17 |
| Correct registry type among matched targets | 6/6 | 7/7 | 15/15 |
| Exact required tags on frozen targets | 5/5 | 5/5 | 5/5 |
| Target page association recall | 11/25 | 13/25 | 21/25 |
| Target page association precision | 11/38 | 13/13 | 21/21 |
| Confirmed supplied physical entries / emitted global entries | 11/11 | 12/19 | — |

The page control scores use the evaluator's cross-page join. Its 201 raw observations include repeated views, unidentified claims and scope errors, so global physical precision is not directly comparable. G2-R confirmed seven target entries and five additional named panel entries. Its other seven entries refer generically to plural branch breaker positions, one per panel schedule. They remain aggregate or unresolved individual identities and receive no credit as physical occurrences. There were no confirmed prepared-space, accessory or reference-only entries in G2-R. The seven aggregate entries collapse distinct breakers into single claims. No false split or false merge between separately identifiable named subjects was confirmed.

The revised prompt associated the 800a MDB with its actual schedule on S08, recovered the second Gen MDB breaker and cleared all 27 incorrect edges from the original global target comparison. The 12 remaining missed edges all came from ten missed or non-individuated targets. Every matched target had all expected edges. Panel A’s two correct panel associations survived, but the generic breaker entry covering S10–S11 did not identify either sampled breaker. The source distinguishes circuits 18 and 20 even though they have equal ratings and share continuation information. The Gen MDB 800 A breaker used the family designation MG as a tag. It matched the physical target and type, while the gold expects a null tag.

All 19 entries used whole-page recognition evidence only. No occurrence-specific type or tag rectangle was available. The zero locator diagnostics reflect permissible whole-page locators, while occurrence-specific localization remains unmet. The [per-opportunity adjudication](g2r-adjudication.json) pins matches and failures to response ordinals.

## Execution and decision

| Measure | Original G2 global | Revised G2-R global | G2 page controls |
| --- | ---: | ---: | ---: |
| Admitted calls | 1/1 | 1/1 | 17/17 |
| Equipment observations | 11 | 19 | 201 |
| Input tokens | 50,677 | 51,357 | 63,046 |
| Output tokens | 2,797 | 4,825 | 34,142 |
| Reasoning tokens within output | 1,756 | 3,503 | 19,344 |
| Transport seconds | 24.57 | 38.74 | 244.11 serial sum |
| Estimated USD | 0.007733 | 0.008832 | 0.024950 |

The sole G2-R slot settled after HTTP 200. There were zero capacity errors and zero retries. The output consumed 4,825 of the 16,384 available output tokens. This does not support attributing the equipment omissions to output exhaustion. [Sanitized audit summary](g2r-results.json)

**Close the global recognition investigation and retain page-level recognition.** The revised candidate passes the 80% association precision gate and improves association quality among recognized subjects. It fails the 16/17 target recall, 24/25 positive edges, 90% conservative supplied physical precision and individual-instance requirements. The Panel A continuation test still fails at breaker level. Do not proceed to G3 or adopt the architecture from this development result.
