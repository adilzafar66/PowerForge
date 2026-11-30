# F1-C4-P2-R · Admission sensitivity

The alternative policy changes the architectural shortlist. **Keep A as the P3 control and advance D as the primary challenger for independent evaluation.** D rises from 10 to 14 correct attribute probes out of 22 and uses one request per workload. Its supplied recall is still only 16/24. It missed all eight Schneider breakers and localized the two UPS transformers with the same broad box. B is a useful one-page diagnostic, especially where complete occurrence recall matters. It matches A’s recognition counts under the alternative policy but covers 12/22 attribute probes versus A’s 18/22 and had a slightly higher estimated cost in P2. C remains useful for isolating document scope when that question needs a separate test. This screen is too small to select a production architecture or establish the evidence threshold.

## Replay policy and boundaries

The isolated [replay](replay_admission.py) first verifies the original source, request, envelope, output, recognition prerequisite and settlement hashes against the frozen results. It uses the exact audited responses, including the two recovered slots. Every Stage 2 response keeps its actual historical prerequisite. A hypothetical alternative recognition result is never used to reinterpret what the model was sent. The same policy applies to all slots.

- Validate the equipment identities and their locator collections separately. Missing or invalid locators produce ordinal diagnostics, and valid peers survive. Foreign, out-of-bounds and malformed locators cannot contribute to source support. The exact original locator is still available in the private audit at the recorded path. No clipping, relocation or implied precise grounding.
- For a registry NUMBER, adapt an actual JSON integer to its exact base-10 representation for validation only. Retain the original integer proposal in the result. Booleans, floating-point numbers and compound strings do not use this path. Registry constraints, supported units, exact conversions and owner eligibility still apply.
- Equipment identity and capacity validation remain gates. Duplicate identities are fatal. Invalid owner references, registry-inapplicable attributes and unsupported proposals remain quarantined. Retaining a claim with an evidence warning does not verify it. This is a sensitivity test of those admission rules. It does not replace the full F1-B4 or F1-C3-E contract with the experimental schema.

## Counts and engineering scores

Counts below are equipment observations and assertions, in that order. They include model proposals that never passed registry or evidence validation.

| Arm | Original output | Frozen admission | Alternative admission | Assertions still quarantined |
| --- | ---: | ---: | ---: | ---: |
| A · page, separate | 28 / 133 | 28 / 131 | 28 / 131 | 2 |
| B · page, combined | 28 / 135 | 17 / 60 | 28 / 128 | 7 |
| C · document, separate | 23 / 116 | 23 / 116 | 23 / 116 | 0 |
| D · document, combined | 17 / 99 | 16 / 67 | 17 / 89 | 10 |

| Arm | Frozen supplied precision | Replay supplied precision | Frozen supplied recall | Replay supplied recall | Correct positive attribute probes, frozen → replay |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 25/28 | 25/28 | 25/25 | 25/25 | 18 → 18 /22 |
| B | 16/17 | 25/28 | 16/25 | 25/25 | 8 → 12 /22 |
| C | 20/23 | 20/23 | 20/24 | 20/24 | 12 → 12 /22 |
| D | 15/16 | 16/17 | 15/24 | 16/24 | 10 → 14 /22 |

A and B count the Simson generator once per page. C and D each return one generator for the document. All adjudicated matches had the correct registry type. Exact required tags on replay are A 11/11, B 10/11, C 10/11 and D 10/11. All arms abstained on the separate UPS main-input pole-count probe.

The [per-opportunity adjudications](p2-r-adjudication.json) pin provider ordinals to frozen subjects and attribute probes. The [replay results](p2-r-results.json) reproduce the scoring against both admission results. A probe can earn value/owner/condition/origin credit and still lack sufficient visual evidence. Claims outside the 22 positive probes and one abstention were not exhaustively adjudicated.

## What changed

- **Schneider B.** The retained response actually proposed the panel and ten breakers. Two were prepared spaces 7 and 10. The replay admits all eleven observations and 35 of 36 assertions, including the correct panel voltage and circuit 9 sensor and trip ratings. It still omits the two benchmark branch pole counts. Two recognition and four attribute locators stay invalid. The recovered circuit 9 values also point to the wrong part of the sheet through *in-bounds* boxes. Bounds checks alone cannot establish localization.
- **Schneider D.** The retained response contained one panel and no breakers. The panel and all eleven assertions survive, including the voltage probe. The panel’s reported type box remains invalid and provides no type evidence. Replaying admission therefore recovers one match, while the eight breaker omissions stay model failures.
- **Integer proposals.** Sixty-one claims survive after exact integer handling, 50 in B and 11 in D. This includes the Siemens B 4000 A rating plug and the three UPS D power probes. It also admits Simson B’s reactance proposals of 232 and 338 p.u. even though the literal source gives 2.82 and 3.38. They earn zero engineering credit. The replay neither divides by 100 nor substitutes the literal. UPS D’s 208 V scalar also survives mechanically but fails the frozen probe requiring unresolved literal 120/208 V. The UPS B transformer rating attached to a breaker remains quarantined. The alternative policy does not supply any missing upgrade rating or repair the omitted Siemens C breakers.
- **Evidence review burden.** Three recognition observations lose their only type locator and four attribute locators remain unusable. Across the targeted checks on admitted, engineering-correct probes, A had 2/2 sufficient, B 2/4, C 0/1 and D 1/9. This deliberately selected subset emphasizes changed and previously problematic cases. It cannot establish rates across all output or satisfy the 85% gate. D’s two 55 kVA transformer values, for example, have correct owners by proposal reference and source row name but use identical wide boxes that fail to distinguish the rows visually.

## Corrections to reporting

All frozen requests explicitly set **medium** reasoning. The original report’s reference to provider-default reasoning is incorrect. The original history remains intact.

Processed throughput counts source pages whose requests finished, including failed admissions. Successfully admitted throughput counts pages for which every required response admitted. On Schneider, B processed **1.31 pages/min** and D **2.41 pages/min**. Both had **0 successfully admitted pages/min** in the live screen. Under the replay policy those become 1.31 and 2.41 admitted pages/min at the same historical wall times. These are counterfactual rates with the original timings, not new latency measurements or successful engineering-completeness rates. The interrupted Simson A group still has no comparable complete wall time.

## Verification

Run the existing [offline replay command](P2-RESULTS.md#offline-reproduction) with the same restricted archive and replace `summarize_p2.py` with `replay_admission.py`. No credentials are required. The original results, benchmark, requests and production files were preserved. No provider calls or retries were made.
