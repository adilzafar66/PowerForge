# F1-C4-P2 · Matched extraction architecture screen

This is the live continuation of the [frozen P1 preflight](REPORT.md). The [interruption record](P2-INTERRUPTION.md) covers the first two Simson A recognition calls and offline recovery. The benchmark uses six previously reviewed pages across four workloads. It is a retrospective screen with one trial per arm and workload. Production code and settings were outside the experiment.

## Run controls and interpretation

- **A** runs page-level recognition and attributes separately. **B** runs a combined request per page. **C** runs document-level recognition and attributes separately. **D** runs one combined document request. Page arms can overlap up to two calls. Document calls within one arm are serial.
- All arms used the frozen high-detail page images, GPT-6 Luna Standard, provider-default reasoning, a 180-second diagnostic timeout, and the per-page 16,384-token output ceiling. The combined arms exposed the full registry. Attribute calls in A and C exposed only the catalog for the admitted recognition prerequisite.
- Each slot was single-use. The first two consumed slots stayed spent. Their exact retained outputs supplied the corresponding Simson A attribute prerequisites. Missing HTTP correlation headers and transport latency remain unavailable for those two slots. Their retained response envelopes supply usage. Simson A has no comparable complete wall-clock measurement.
- The restricted local archive retains provider envelopes, output text, exact request bodies, and transport receipts where available. The offline exporter verifies the source and request pins, conditional recognition prerequisites, settlement identity, envelope and output digests, and deterministic admission. The repository contains hashes, counts, and scoped engineering observations. The actual request images, full responses, and private tag annex stay in restricted storage.
- Service time is the measured request-to-response duration, including response consumption. End-to-end time is the elapsed time for one workload and arm. Provider overlap is computed from measured transport intervals. The isolated runner uses local threads without a production worker queue. Independent queue wait and production worker utilization are unavailable. Input cache and reasoning volume varied across calls. Arm order follows the frozen rotation. These timings include such observed differences and cannot isolate a causal latency effect or predict production throughput.
- Cost is estimated from returned input, output and cache-write/read token categories and published Standard rates. It is separate from the conservative dispatch reservation and from an invoice. [GPT-6 Luna rates](https://developers.openai.com/api/docs/models/gpt-6-luna) · [Prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching)

## Focused engineering findings

- **Simson:** C and D each returned one generator spanning the two pages. A and B each returned a page occurrence on both pages. That is correct at page scope and requires a later same-subject join to represent a single physical generator. Both separate-stage arms and D retained the two differently qualified direct-axis reactances. On B, the model emitted integer JSON proposals for a decimal-string registry quantity and also misread the saturated value as 232. Admission prevented these from becoming engineering values. C shortened the benchmark model string by dropping the winding suffix. None of the four arms returned the benchmark's calculated rated speed.
- **UPS:** All arms proposed an extra switch or bus at the maintenance-bypass section boundary. The supplied-scope benchmark recognizes the named contained breakers and transformers. Matching capacity cannot establish that adjacent transformer rows are the same subject. B recognized both transformers but sent the main transformer's 55 kVA and related claims to a neighboring breaker's reference. Registry applicability quarantined them. D identified both transformers but used integer JSON proposals for their capacities and the UPS capacity, so those claims did not survive. A's accepted transformer capacities kept separate owners. Returning the UPS 120/208 V literal as a typed scalar was rejected. The frozen rubric requires the compound source expression to remain unresolved where the scalar role is unestablished.

## Engineering review method

Recognition is matched to the frozen subjects by source row, designation and occurrence-specific evidence. For page arms, the denominator includes each page occurrence of the Simson generator, and the separate physical-subject comparison uses the evaluator's page-to-subject join. Document arms must establish that join themselves. Registry classification is scored among matched observations and exact tag fidelity uses the printed tag expectations. A Schneider circuit number can identify the right schedule row even when the benchmark specifies no equipment tag. The numeric label is not credited as a verified equipment tag.

The attribute screen uses the 22 positive value opportunities in the frozen gold plus the distinct UPS main-input pole-count abstention. Estimate ownership and evidence against the scoped opportunities. Full-catalog assertions outside those probes remain unadjudicated. Count an opportunity as covered only for an admitted assertion with the right subject, source-supported value, condition and origin. Matching owner references are necessary but insufficient. Check for unsupported scalarization separately. Counts from deterministic admission measure schema and registry behavior; they do not certify engineering correctness or source evidence. The report names confirmed examples of both types of failure.

## Offline reproduction

From the repository root, run the exporter with the original PDF directories and the same restricted archive used in preflight. The exporter opens the ledger read-only and has no dispatch path. Do not add the private archive to Git.

```sh
PYTHONPATH=evals/phase6r/f1c3:evals/phase6r/f1b5 \
  .venv/bin/python evals/phase6r/f1c4p1/summarize_p2.py \
  "$campaign_ledger_directory" "$private_source_archive" "$c3_request_archive" \
  "$development_pdf_directory" "$holdout_pdf_directory"
```

### Schneider admission failures

Both combined responses completed at OpenAI. D’s first equipment type locator used x = 0.905 and width = 0.31. B used x = 0.768 and width = 0.293 for two equipment type locators. The sums exceed the page boundary. Offline replay reproduced the frozen local admission error, “Evidence outside bound page.” Both responses lost recognition and attributes from the admitted results and remain in the quality denominators. This reflects the frozen P2 validator's treatment of a malformed recognition locator. It does not measure the canonical production Stage 1 recoverable-locator policy. No retry or after-the-fact clipping was applied.

### Siemens occurrence evidence

C recognized the lineup but missed all four supplied breakers, so the dependent request cannot recover them through the recognition references. D returned the main and three branch breakers. Its assertions identified each branch model, but all three type locators and model citations used the same broad box. This is same-page context without occurrence-specific localization. The shared box is insufficient to verify which visual row belongs to each of those claims.

## Interpretation for the next review

A page-level two-stage control remains necessary. Document-level recognition can eliminate the need for a later join on simple continuation sheets, as demonstrated by Simson. The Siemens C result shows why that benefit cannot be generalized to dense pages or attributed to document scope after one call. On one-page workloads, the document arm offers no cross-page context. Different recognition outcomes there demonstrate run-to-run/model or request-shape effects and should not be counted as benefits of cross-page processing.

The combined arms make fewer calls and have lower total encoded body sizes, but the full catalog increases tokens. Schema-invalid numeric proposals and unrelated invalid locators can erase the engineering advantage of an apparently faster run. Separate model-produced claims, admitted values and source-verified values when comparing. A follow-up comparison would need independent samples and explicit handling of fatal identity failures versus recoverable locator failures. That would be a new evaluation decision, outside this frozen pilot.

## Recognition denominators and results

| Arm | Admitted recognition-bearing calls | Supplied precision | Supplied recall | Correct registry type among matched | Exact tag where expected, including misses |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 6/6 | 25/28 | 25/25 | 25/25 | 11/11 |
| B | 5/6 | 16/17 | 16/25 | 16/16 | 9/11 |
| C | 4/4 | 20/23 | 20/24 | 20/20 | 10/11 |
| D | 3/4 | 15/16 | 15/24 | 15/15 | 9/11 |

The per-workload correct/claimed counts in A/B/C/D order are Simson 2/2, 2/2, 1/1, 1/1; UPS 9/10 for each arm; Schneider 9/11, 0/0, 9/11, 0/0; and Siemens 5/5, 5/5, 1/1, 5/5. The evaluator-assisted physical-subject view gives A 24/27 precision and 24/24 recall, and B 15/16 precision and 15/24 recall. Counting the page-level Simson observations separately does not indicate erroneous splitting by those arms. No distinct gold subjects were confirmed merged by C or D on admitted responses. Failed pages and missing subjects still reduce recall.

A and C both recognized Schneider prepared spaces 7 and 10 and attached claims to them. Those claims have references to locally admitted occurrences but fail engineering ownership because the supplied physical devices do not exist. On Siemens the matched identity of the three branch devices in B and D also uses their model assertions. B drew overlapping regions and D reused the same broad region for all three. Registry classification and tags do not establish evidence sufficiency.

## Attribute probes and review burden

| Arm | Simson /6 | UPS /6 | Schneider /5 | Siemens /5 | End-to-end /22 | Conditional on a recognized owner | Accepted assertions | Individually quarantined |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 5 | 3 | 5 | 5 | 18 | 18/22 | 131 | 2 |
| B | 2 | 2 | 0 | 4 | 8 | 8/17 | 60 | 39 |
| C | 4 | 3 | 5 | 0 | 12 | 12/17 | 116 | 0 |
| D | 5 | 0 | 0 | 5 | 10 | 10/17 | 67 | 21 |

These are jointly correct value, owner, condition and origin probes. They do not estimate the precision of all claims. All four arms abstained on the UPS main-input pole count and missed the UPS 70 and 80 kVA upgrade alternatives. None preserved the UPS output voltage as the required unresolved literal-only assertion. C proposed a line-to-line scalar and D also proposed a scalar that failed wire-type validation. In Siemens B, the main breaker rating plug used an integer while the NUMBER registry contract required a decimal string. Each arm had zero admitted assertions explicitly labeled uncertain or unassigned. That count cannot establish confident engineering ownership. In particular the Schneider false positive occurrences demonstrate false certainty.

Representative locator checks found both good and inadequate evidence. Simson A’s citations caught both reactance values with distinct saturated/unsaturated conditions. Simson D covered each value with a multi-row band, retaining context with less precision. UPS B’s wrong transformer references were diagnosable by inspecting the named rows even with identical values. UPS C’s programmed rating citation sits below the applicable line. On Siemens, D’s shared branch region does not distinguish the three model rows and C’s lineup locator points to the cross-bus specification instead of the lineup introduction. These are targeted source checks. A comprehensive blinded sufficiency score across all claims was outside this replay, so the 85% evidence advancement threshold remains unverified. A reached 100% supplied recall and 89.3% supplied precision at page scope, just short of the 90% precision threshold. No architecture qualifies for adoption from this screen.

## Settlement, latency and cost

All 30 allowed slots were used once. The ledger has two recovered and 28 normally settled calls, no unknown outcomes remaining, zero retries, zero skipped prerequisites, and zero observed throttles. All ten conditional attribute requests used their exact audited prerequisite. The two Schneider failures were experimental admission failures after completed provider calls. The largest recorded call was 53.835 seconds and all 28 timed calls finished within 100 seconds. No time was inferred for either recovered call. The resumed block took about 11 minutes across the serial sequence of workload/arm evaluations, with up to two requests overlapping inside a page arm.

| Workload | A wall seconds | B wall seconds | C wall seconds | D wall seconds |
| --- | ---: | ---: | ---: | ---: |
| Simson, two pages | — | 21.334 | 36.927 | 29.621 |
| UPS, two pages | 48.114 | 34.401 | 59.782 | 39.180 |
| Schneider, one page | 59.955 | 45.753 | 52.573 | 24.868 |
| Siemens, one page | 48.381 | 46.275 | 31.065 | 53.857 |

Simson A’s continuation alone took 27.993 seconds. UPS page arms and Simson B observed two-way provider overlap. Document arms and the one-page cases observed one active request at a time. The failed Schneider arms have wall times but zero admitted page throughput. The [machine-readable replay](p2-results.json) records per-slot timings and reservations, cache usage, reasoning and output tokens, request sizes, estimated cost and replay outcomes.

| Arm | Calls | Input tokens | Output tokens | Reasoning tokens within output | Estimated USD |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 12 | 58,983 | 34,994 | 14,315 | 0.024023 |
| B | 6 | 126,210 | 29,299 | 9,120 | 0.025594 |
| C | 8 | 53,328 | 29,034 | 10,279 | 0.021182 |
| D | 4 | 90,040 | 23,820 | 6,430 | 0.023165 |

The total estimated cost was US$0.093964, against a conservative US$16.192368 dispatch reservation and the approved US$17.00 cap. The experiment exercised the pinned evaluator rather than the production persistence and lease lifecycle. Its receipts establish benchmark integrity, while production throughput and publication reliability require separate tests.

**Review gate.** Keep A as the control. Consider C for an independent comparison on real multi-page cases with complementary data and explicit-value precedence. This screen did not justify replacing the existing architecture or advancing either combined arm without a separate reliability decision. P3 and further paid calls remain outside this run.
