# Mixed drawings source eligibility comparison

The evaluation used the 16 pages of one mixed manufacturer package and compared the installed source-eligibility prompts at `65fe53f` against the admitted results and exact original audit outputs of historical run `0721023a-bccc-430a-81eb-27c8e53534d3`. [Frozen review cases](mixed-drawings-review.json) · [Page and historical request pins](mixed-drawings-pins.json)

The candidate passed all six targeted exclusion checks, up from two in the baseline. It preserved both winding exceptions but missed a confirmed, registry-supported transformer model and proposed three CT occurrences from mounting provisions. The result demonstrates better exclusion of graphical information on this package and fails the full targeted engineering screen.

## Dispatch and audit verification

The source PDF hash matched the historical upload. All 16 analysis PNG hashes matched the historical images, and all 16 historical Stage 1 request bodies were reproduced. The historical work-unit and audit request hashes also agreed for every dispatched Stage 2 call. Available positioned-reading counts agreed on all 16 pages, with no OCR selected in either arm. The restricted debugger principal retrieved and verified all 27 historical audit responses. Its normal read journal recorded that access.

The candidate ran against disposable PostgreSQL at `6r_0014r_document_cancel` and isolated MinIO with 30-day expiry and separate writer and operator principals. Both-stage write/read and denied cross-role probes passed. The working database was used only to read the prior run and journal the audit retrievals. The application and prior extraction results were unchanged.

The rehearsal completed 17 mock settlements across all 16 source images, rejected Stage 2 before its recognition prerequisite and rejected a consumed slot. It exercised 15 ordinary no-call skips and a nonempty canonical Stage 2 publication. The offline and live matrix digest was `0aed080a28d7b8be86e04a9b7102f87f0c17e0dda96cce0af3369930ac3ab2db`. The scoring file digest was `7d7f1b5f8dcb2f271438a5b4c54ed83f77362ad6e4d570006a7c9e217a4c31ab`.

The mock rehearsal passed in 43.58 seconds and the authorized integration run passed in 280.08 seconds, including preparation and isolated setup checks. Twelve shared ledger and response-diagnostic tests passed. Five historical integration cases were outside that focused selection. Ruff lint and format checks passed. Post-run verification independently matched all 25 request and response digests and all nine Stage 2 prerequisite hashes.

Model access was verified with a metadata GET. The published GPT-6 Luna rates included long-context and cache-write pricing. Even a 10% regional surcharge on the published upper Standard rates would fit the more conservative reservation of US$0.537288 per slot. The 32-slot maximum reserved US$17.193216 against the authorized US$17.20 limit. [OpenAI model pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)

## Runtime results

- **Stage 1.** Both arms admitted 16 of 16 pages. The baseline produced 32 observations and the candidate produced 23. Candidate recognition used 64,157 input and 9,457 output tokens. Median provider time was 3.68 seconds, down from 5.83 seconds.
- **Stage 2.** The candidate made nine calls and completed seven clean no-call skips. One of the nine completed calls returned an empty assertion collection. The candidate received 103 assertions, admitted 102, normalized 99, and quarantined one. The baseline made 11 calls, received 166 assertions, admitted 165, normalized 158, and quarantined one. Median provider time was 17.73 seconds, down from 18.42 seconds. The candidate used 80,068 input and 29,615 output tokens.
- **Budget and reliability.** All 25 candidate calls returned HTTP 200 and settled with verified exact response audits. There were zero retries, timeouts, or throttled calls. The conservative reservation was US$13.4322. Reported tokens imply **US$0.03199** at published Standard rates. The historical estimate is US$0.04144, excluding unavailable historical cache-write charges. Provider billing totals were unavailable. [Per-page measurements and request pins](mixed-drawings-results.json)

## Engineering findings

The historical and candidate arms scored 4/4 and 3/4 on registry-applicable textual nameplate anchors, respectively. Both scored 1/1 for recognizing the nameplate-backed transformer with a null equipment tag and 2/2 for its graphical winding exceptions. The wrongly transcribed breaker identifier on page 15 is a supplemental finding outside these frozen counts. [Per-anchor adjudication](mixed-drawings-adjudication.json)

### Preserved and lost eligible information

- **Page 1.** Both arms recognized a transformer and kept the supported ratings and connections from the independent specification table. The candidate preserved the design-impedance range as unresolved and removed a general explanatory note from the condition field.
- **Page 2.** Both arms recognized one transformer with a null project tag, retained 750 kVA and both conditional primary voltages, and returned primary delta and secondary wye from the permitted depictions. The candidate retained the terminal conditions without repeating the rating in the condition. It preserved the full `208Y/120` expression and proposed its line-to-line component separately. Neither arm proposed a clock number or a phase relationship from the connection types.
- **Page 2 eligible omission.** The candidate omitted the printed model identifier DD750, which the historical run had extracted. The printed 60 Hz remains useful source context but is outside the transformer attribute denominator. The pinned two-winding-transformer registry contains no frequency attribute. This is a registry applicability correction to the frozen source anchor; the annotation itself remains unchanged.
- **Page 7.** Both arms recognized the text-backed switchboard and main breaker and admitted the same 14 attribute-and-owner pairs. Both original responses correctly extracted the 2,000 A main-bus rating, but proposed `AMP.` as the registry unit. PowerForge quarantined it in both arms with `registry_proposal_unit`. The new Stage 1 tag repeats a source designation containing two labels. Selection of one equipment tag for this occurrence remains unresolved.

### Exclusions and scope

- **Page 8.** The historical arm returned three observations and seven assertions, including three arrangement-dimension claims. The candidate returned no observations and skipped Stage 2. The separate cell-weight table supplies no independent support for those dimensions.
- **Page 9.** The candidate retained 24 in enclosure depth from the separate printed sheet heading, where it is part of the described switchgear configuration. It omitted the graphical height and conditional copper/aluminum material alternatives that the historical arm used to characterize the observed switchgear. The maximum cross-bus limit remained a literal unresolved assertion with no proposed rating.
- **Page 10.** The candidate returned three CTs from the checked type and mounting-provision note. There is no independently stated supplied quantity for installed CTs. Both shared manufacturer and model assertions inherit that scope error. The cited text can be readable and well localized as a provision while failing to establish ownership by supplied equipment.
- **Page 11.** The candidate returned two untagged bus observations based on a note that states neutral and ground buses are provided. Whether these internal buses qualify as separately scoped study equipment is unresolved. Its paid Stage 2 call returned zero assertions.
- **Page 12.** The historical arm returned one bus and two breakers from single-line content. The candidate returned no equipment and skipped Stage 2. The standalone main-incoming note does not establish those breakers.
- **Pages 13–14.** Both arms preserved the four and five independently tagged feeder breakers, respectively. The candidate's page 13 shared catalog and rating assertions link all four schedule-backed feeder owners. On page 14 the candidate retained the distinct supported 70 A, 200 A, and 90 A trip ratings with matching feeder ownership. The `50X` identifier printed in cell context remains unresolved as a tag for a separately scoped bus observation.
- **Page 15.** The candidate kept both breakers listed in the table and omitted the five additional graph-only occurrences from the baseline. Its Stage 2 sub-main model changed the printed `PDG43M0800FNNX` to `PDF43M0800FNNX`, which was mechanically normalized. The text identifier error is independent of eligibility and publication success.
- **Page 16.** Both arms returned empty recognition and skipped Stage 2 on the intentionally blank content sheet.

### Evidence

The page 2 boxes were reviewed on the hash-verified analysis PNG. Both arms located readable 750 and both winding depictions. The 750 boxes clipped the field label, so they are readable but incomplete. The candidate's primary-voltage regions included the printed voltage and terminal conditions together. The candidate provided no locator for DD750 because the assertion was absent. The candidate retained 122 attribute region locators versus 227 for the baseline. Every admitted attribute in both arms had mechanical source-support status `UNVERIFIED`. The visually usable nameplate regions illustrate why that status, evidence completeness, source eligibility, and engineering correctness must be reported separately.

## Scope of conclusions

This screen scores the frozen positive and exclusion anchors, with supplemental page findings reported separately. This package is one development document with one candidate trial per page. It does not supply a full opportunity census for package-wide engineering recall, an independent holdout, a valid explicit phasor positive, or a motor/generator winding case. The prior arm used Stage 2 `attribute-engineering-v3`. The candidate also adds v4 applicability guidance, and Stage 2 receives the admitted Stage 1 result from its respective arm. Provider latency is comparable descriptively. End-to-end timing, cache effects and prompt causality were not isolated.

Treat diagram exclusion as verified for the targeted cases and retain the scope, identifier, and unit-contract findings as separate engineering reliability issues. No prompt, registry, schema, or production behavior changed in this evaluation.
