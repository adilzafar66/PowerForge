# F1-B5 live recognition and ownership evaluation

The funded campaign used the frozen [preflight](PREFLIGHT.md) and [30-slot matrix](live-matrix.json). The source approvals covered the seven development pages, eight holdout pages, and the seven selected Stage 2 text-and-image requests. PowerForge used GPT-6 Luna Standard at the confirmed public tariff without regional surcharge, the pinned Linux renderer and production recognition profile. There were no automatic retries or reallocated slots. The working database was left untouched.

## Pre-dispatch verification

The isolated PostgreSQL database at the canonical schema head and production source preparation matched all 15 frozen page images. The holdout-only regression verified H01–H08 in 48.35 seconds without provider transport. The audit MinIO bucket had the existing 30-day Stage 2 lifecycle rule and stage-specific reader and writer policies. The setup added the matching 30-day Stage 1 rule and only the equivalent object grants for that prefix. Both stages passed production lifecycle checks plus synthetic writes and exact restricted readback. A disposable database operator recorded two journaled reads against committed synthetic Stage 1 and Stage 2 attempts. One later mock test in that first real-storage batch was interrupted by a host wall-clock jump during local preparation. Its body-pin negative case had already passed in the separate offline mock suite.

The ledger records canonical request and exact wire digests and reserves the entire worst-case amount before transport. Every completed send is verified against the production audit and read back using the restricted operator. Private original and published records support engineering review. Only non-source metrics and adjudication summaries belong in the repository.

## Evidence and scoring rules

The fixed recognition denominators are 21 supplied occurrences and three printed tag expectations on development, and 17 occurrences and 12 printed tag expectations per holdout trial. Both holdout trials reuse the same eight pages. An extra claim is scored as unsupported even when it has a valid registry key. Recognition uses the supplied equipment scope and independently reviewed source positions. A correct string is independent of whether the tag locator covers the complete printed identifier. A type region has to distinguish an occurrence to receive the type-specific localization credit. Combined identification can use type plus a separate occurrence-specific tag locator. Shared type evidence can be sufficient for the supported type without localizing either distinct item. Repeated claims supported by a true quantity receive separate occurrence credit only up to that quantity.

The Stage 2 review counts owner-and-source matches over all 30 preregistered opportunities. It treats source attribution, transcription and deterministic mapping as separate outcomes. Locators supplied by Stage 1 do not prove Stage 2 source values. Refusals, unexecuted children, unsupported ownership and omissions stay visible in the fixed denominators.

## Recognition results

All 23 recognition attempts were admitted and published. The development set matched C3 on supplied precision and recall. The independent holdout failed its precision and repeatability gates. [Per-page adjudication and accounting](live-results.json)

| Metric | Development | Holdout A | Holdout B |
| --- | ---: | ---: | ---: |
| Recognition admission | 7/7 | 8/8 | 8/8 |
| Supplied precision | 20/21 | 17/25 | 9/25 |
| Supplied recall | 20/21 | 17/17 | 9/17 |
| Exact registry classification among supplied matches | 20/20 | 17/17 | 9/9 |
| Exact printed required tag | 3/3 | 11/12 | 4/12 |
| Collectively sufficient type evidence | 20/21 | 17/17 | 9/17 |
| Collectively sufficient tag evidence | 1/3 | 5/12 | 3/12 |
| Occurrence-specific type evidence over all expected | 17/21 | 12/17 | 4/17 |
| Combined occurrence-specific identification over all expected | 17/21 | 12/17 | 4/17 |
| Combined localization over predefined locatable occurrences | 17/19 | 12/14 | 4/14 |

For descriptive context, 95% Wilson intervals for supplied precision and recall respectively were 77.3–99.2% and 77.3–99.2% on development, 48.4–82.8% and 81.6–100.0% on holdout A, and 20.2–55.5% and 31.0–73.8% on holdout B. These intervals treat occurrences as trials. The four holdout packages contain clustered pages and repeated equipment, so the intervals do not quantify independent-corpus generalization.

- **Development.** Delta’s tag text was correct but the locator clipped it. Eaton reproduced the assembly-designation interpretation and retained both branch occurrences. REX cited the transformer title. Schneider returned all eight supplied breakers with zero prepared-space claims in this trial, while preserving the panel and its title tag. Siemens reproduced one filler-row attribution and left the adjacent CJD6 row unsupported by the recognition result. Its lineup tag string was correct but the locator clipped it. Both Simson pages recognized the generator with context regions and no claimed tag. The C3 comparison was 20/21 supplied precision and recall, 17/21 occurrence-specific type evidence and 1/3 collectively sufficient tag evidence in both evaluations.
- **Holdout H01–H04.** Both trials preserved all five supplied transformer occurrences. The mechanical continuation supplied type context. The explicit tag on H04 was located. On H03 the shared nameplate supports both transformer types and the common tag region contains both literal tag strings. The model supplied identical boxes for the two occurrences, so neither earned occurrence-specific type or combined localization credit on that page.
- **Holdout H05–H06.** Both H05 trials correctly identified the UPS and promoted the continuation marker to a switch. H05-A used a heading designation for the tag. H05-B returned the explicit ID with an incomplete tag region. H06-A found all eight named devices and promoted their bypass assembly to a BUS. H06-B returned only that assembly claim and missed all eight supplied devices. H06-A located all eight type rows; six breaker tag regions clipped or omitted part of the printed IDs. The two complete transformer tag regions earned tag evidence credit.
- **Holdout H07–H08.** Both H07 trials preserved the two indistinguishable supplied drivers and separately described jockey motor. The second trial additionally promoted two controller-internal switch claims. On H08 the independent strict gold has zero supplied registry occurrences. Both trials promoted upstream disconnect requirements, producing six unsupported claims in A and twelve in B. The exact evidence regions differed across trials. H08 earns admission credit and contributes its false positives to precision.
- **Repeatability.** Seven of eight paired pages had the same supplied matches. H06 accounted for all eight supplied-match changes and is materially important. H05 differed in tag selection, H07 in controller scope, and H08 in overcount. Holdout B’s input cache rate was approximately 99.9%. The changed engineering outcomes cannot be attributed to caching from this run design. Trial order and provider sampling also differed.

## Stage 2 ownership and validation

| Slot | Correct owner and source / fixed opportunities | Published | Mapped | Unmapped | Invalid |
| --- | ---: | ---: | ---: | ---: | ---: |
| A01 Delta | 2/2 | 23 | 2 | 21 | 0 |
| A02 Eaton | 3/3 | 33 | 18 | 14 | 1 |
| A03 Schneider | 8/8 | 41 | 12 | 12 | 17 |
| A04 Siemens | 2/4 | 32 | 13 | 19 | 0 |
| A05 LVTX | 2/2 | 20 | 6 | 14 | 0 |
| A06 UPS | 8/8 | 42 | 25 | 15 | 2 |
| A07 Fire Pump | 3/3 | 17 | 13 | 4 | 0 |
| **Total** | **28/30** | **208** | **89** | **99** | **20** |

The fixed-probe ownership result was 93.3%, meeting the 27/30 threshold. All 30 opportunities had a corresponding emitted claim, and two were assigned to the wrong Stage 1 occurrence. The independent adjudication covers these 30 probes. The 208 total candidates are the publication denominator, including additional observations outside the fixed ownership sample. None were unassigned or uncertain. Ten were inferred. Zero assertions were quarantined or overflowed.

- Delta attached its standard rating and model claims to the intended transformer. The model transcription dropped part of the identifier and the standard rating remained unmapped as a qualified value. Owner credit does not validate transcription or engineering normalization.
- Eaton separated panel bus and branch-device model claims. Schneider assigned the eight rating expressions to their row owners, but most compound amp/pole proposals were rejected as source-value mismatches. The split frame/trip expression also remained unverified. These are Stage 2 extraction and deterministic validation issues.
- Siemens emitted all four model strings. The WL and CMD6 claims followed the recognized owners. The CJD6 and CND6 strings were attached to observations whose Stage 1 locators pointed to a different model row and a filler. Mapping succeeded mechanically. Those two cases failed the ownership gate for the page.
- LVTX repeated the shared rating for both tagged transformers without establishing a registry-supported source unit. UPS correctly separated the eight targeted owner rows in trial A despite neighboring equal ratings. Both transformer compound voltage expressions remained unmapped or invalid. Fire Pump linked the shared driver voltage to both supplied drivers and the separate voltage to the jockey motor. The source does not individuate the two drivers.

## Accounting and latency

The [F1-B5-C accounting reconciliation](prompt-correction/F1-C-HANDOFF.md#campaign-cost-reconciliation) distinguishes the 30-minute cache-write estimate from the higher-tier sensitivity below. The historical figures are retained.

All 30 paid admissions were sent once and settled as completed with retained audits, with no retries or unknown outcomes. The driver ran eligible Stage 2 calls immediately after their fixed Stage 1 prerequisites so the repeat could use a fresh operation. All calls used the requested GPT-6 Luna Standard profile. Total runner elapsed time was **556.61 seconds**, including preparation, admission, sequential provider calls and readback.

| Cohort | Calls | Input tokens | Cached input | Output tokens | Reasoning tokens included in output | Provider median / max |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Development Stage 1 | 7 | 27,104 | 0 | 5,138 | 3,619 | 4.805 / 14.869 s |
| Holdout A Stage 1 | 8 | 30,871 | 0 | 6,364 | 4,390 | 5.125 / 13.347 s |
| Holdout B Stage 1 | 8 | 30,871 | 30,847 | 7,331 | 5,685 | 5.711 / 15.798 s |
| Stage 2 | 7 | 158,766 | 17,376 | 55,085 | 19,396 | 46.729 / 54.562 s |
| **Total** | **30** | **247,612** | **48,223** | **73,918** | **33,090** | **7.749 / 54.562 s** |

**Estimated billable usage was US$0.05738–US$0.08729.** The lower figure prices uncached input at the Standard input rate. The upper figure prices all non-cache-read input at the higher short-context cache-write rate. Production captured cache reads, but no cache-write split or invoice, so an exact billed value is unavailable. Worst-case reservation remained **US$16.118640** against the approved **US$16.50** cap. The development recognition median was 4.805 s versus 4.14 s in C3. This small comparison combines changed wire serialization and schema with ordinary provider and cache variation. [Published Standard pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)

## Recommendation

Accept the operational integrity result. Keep the live recognition quality gate open. Development matched C3 on the core source-scope measures, but independent holdout precision failed in both trials, recall and combined localization failed in trial B, and tag evidence fell below the target across all three splits. The results do not support generalizing the development pass to deployment. The UPS omissions and elevator interface scope errors are recognition problems. Compound normalization, transcription and row ownership remain separate Stage 2 findings for review. Stop at F1-B5 review before F1-C. No extra investigation calls, production prompt changes, deduplication or Stage 2 redesign were performed.
