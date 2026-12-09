# Controlled Stage 1 recognition comparison

The [preflight](PREFLIGHT.md) froze 12 development pages from the assembly screen and three page holdouts. The corrected assembly prompt at `57d0538` and the multiplicity prompt at `9b21b47` used identical source images, structured-output schemas, model and provider settings. Within each pair the instruction string was the only provider body difference. The order alternated which prompt went first. Stage 2 remained outside the campaign.

Campaign-specific consent covered the exact 15 images and their applicable sharing rights, including the confidential Eaton and restricted manufacturer sheets. The user approved 30 single-use GPT-6 Luna Standard calls, zero retries and US$16.15. The configured credential's access was verified against model metadata before dispatch. Each slot reserved US$0.537288. The 30-slot maximum was US$16.118640. [OpenAI model pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)

A 30-slot offline rehearsal passed in 78.61 seconds, including production rendering and preparation, prompt-specific profile binding, strict dispatch order and exact transport digests, publication with the canonical worker, exact mock response readback, consumed-slot rejection and cancellation of unused Stage 2 attempts. The database had zero Stage 2 provider starts. Live dispatch required that its isolated matrix match the rehearsal byte for byte. Matrix SHA-256 `28155616011a441639cfe26b8b6e42898251039810bb43df8b104af48bce1b07`.

The source annotations were frozen before dispatch. The per-occurrence review matches original printed scope, rows and tags against admitted observations independently of provider receipt and validation success. For identical members, a shared box may distinguish the group even when it cannot distinguish the individual devices. Uncertain title-block tag interpretations are separate. Counts include excess repeated or excluded observations. Historical assembly results remain unchanged.

## Decision

The refined prompt failed the frozen engineering screen. Retain the corrected assembly baseline for deployment decisions. On the Eaton continuation sheet, the baseline found the panel and seven branch breakers with seven correct local links. The refined prompt returned 21 breakers, three per breaker row, omitted the panel and returned zero links. Fourteen duplicate breaker observations were admitted. The archived response already contained these errors. PowerForge neither created the duplicates nor discarded parent links.

The refinement eliminated three false CT observations from a mounting provision. It also returned two internal buses on that page. The compartment note describes those buses as provided, but the frozen scope supplies no independent equipment target there. The strict score counts both as out-of-scope observations. If the two buses were considered valid independent occurrences, candidate precision would be 47/61 instead of 45/61 and the assembly recall gate would still fail.

## Engineering results

- **Development equipment precision** fell from 46/49 (93.9%) to 45/61 (73.8%). Recall fell from 46/46 (100%) to 45/46 (97.8%).
- **Registry type and exact tag** matched every scored occurrence in both arms. Type accuracy was 46/46 for the baseline and 45/45 for the candidate. Exact tag fidelity, including expected nulls, was 40/40 and 39/39. Six source designations per arm remained disputed and are recorded separately.
- **Occurrence- or quantity-group-specific localization** was 34/46 (73.9%) for the baseline and 32/45 (71.1%) for the candidate, among matched development occurrences. A shared location qualified for identical devices supported by one quantity entry. It had to distinguish that group from neighboring groups.
- **Assembly membership** precision was 35/35 and 28/28, both above 90%. Recall was 35/35 (100%) and 28/35 (80.0%), below the 85% gate for the candidate. All returned links resolved locally. There were zero cross-page links, cross-assembly merges or links attributed to excluded provisions or diagram-only controls. No reported-tag-only links occurred.
- **Group multiplicity** passed the independent two- and five-breaker positive controls. On Eaton page 33 the refined output showed the expected 2/3/1/1 clustering while the baseline showed 2/3/2. Neither arm localized the groups well enough to verify all four independently, including the required three-device group. Equal page totals alone did not establish the group gate.
- **Association evidence** was retained on 35/35 baseline and 28/28 candidate links, totaling 38 and 29 approximate regions. Some covered broad schedule or assembly context. Region presence measures evidence availability. The occurrence-specific review and examples below capture whether the source identifies a device or group. Association evidence remains informational.
- **Holdouts** matched all four supplied occurrences in both arms, with 4/4 type, exact tag and group- or occurrence-specific localization. None had an expected parent. This was one paired trial per page. The three page holdouts were new to assembly prompt development, with some previously seen source packages and equipment families.

### Page findings

- **M02, mixed p2.** Both found the single untagged nameplate-backed transformer and localized it.
- **M07, mixed p7.** Both found the switchboard and one main breaker, linked them locally, and treated the main-device row and detail as one subject. The assembly tag remains disputed.
- **M10, mixed p10.** Baseline returned three CTs from provisions. Candidate omitted the CTs and returned two internal buses from a compartment note. Neither returned a relationship.
- **M12, mixed p12.** Both published a successful empty result on the diagram-only control.
- **M13, mixed p13.** Both found the panel and four tagged breakers with correct links. The baseline identified their common quantity row. Candidate breaker rectangles clipped or missed the common row.
- **M14, mixed p14.** Both found the assembly and five feeders, preserved the two separately tagged common-row devices and linked all five. Candidate child regions better distinguished the feeder entries. Its assembly identification region pointed into a legend. The printed cell designation remains disputed.
- **M15, mixed p15.** Both found the two table-backed breakers with exact tags and distinct locators. Neither counted graphical repetitions or assigned an unsupported parent.
- **S01, Siemens p1.** Both found the lineup and four breakers, linked the breakers correctly and kept the repeated main-device detail and trip-unit description with the main breaker. Each arm missed the precise source line for a different branch breaker.
- **E01, Eaton p1.** Both found the panel and two independently supplied identical three-pole breakers, with specific common quantity evidence and correct parent links. The panel designation remains disputed.
- **L33, Eaton p33.** Both returned one panel, seven breakers and seven valid panel memberships. The candidate separated the reported counts into 2/3/1/1, but its rectangles fell on later rows or blank space. The baseline grouped locators 2/3/2 and failed to separate the final singleton rows.
- **L34, Eaton p34.** Baseline found one panel and seven distinct breakers with all seven links. Candidate returned three observations per breaker row, an overcount consistent with treating the three positions as separate devices. There was no panel or parent reference. Selecting one of the three observations per row for matching avoids crediting the duplicates.
- **L35, Eaton p35.** Both found the panel and five identical breakers from one quantity entry, with all five parent links and common source evidence. The panel designation remains disputed.
- **H01, transformer holdout.** Both returned two transformers with exact tags. The baseline used a shared tag block. Candidate locators separately identified the two tags.
- **H02, generator holdout.** Both localized one untagged synchronous generator. The repeated designation and regulator alternatives added no occurrences.
- **H03, motor holdout.** Both localized one untagged induction motor. Poles, phase and other printed codes added no occurrences.

The [machine-readable engineering review](engineering-review.json) records matches and disputes by response ordinal. The frozen source expectations and scoring denominators remain in the [preflight](PREFLIGHT.md).

## Operational results

All 30 calls completed and settled in 357.40 seconds of isolated runner wall time. The exact request hashes and unmodified response audit digests matched ledger receipts and database result identities in a read-only check. All 30 audit exports were journaled by the restricted reader. There were zero retries, Stage 2 provider starts, rejected relationships or provider errors. Stage 2 ownership was outside this evaluation.

- Baseline used 63,570 input and 18,462 output tokens, including 12,576 reasoning tokens. Median provider latency was 9.713 seconds.
- Candidate used 64,965 input and 18,419 output tokens, including 12,270 reasoning tokens. Median provider latency was 10.520 seconds. Request bodies were 635 bytes larger per pair.
- Reported cache reads were 18,116 and 19,418 tokens. Reported cache writes were 45,409 and 45,502 tokens. The matched trial order reduced ordering bias. Each paired observation still reflects cache and model variation.
- Estimated charges from reported usage and Standard pricing were US$0.015092785 and US$0.015095930, totaling **US$0.030188715**. The conservative usage-based upper estimate was US$0.04155259. These are token-derived estimates without invoice reconciliation.

[Machine-readable dispatch telemetry](live-results.json) records per-page request and response hashes, usage, cost, latency and admission. The [exporter](summarize.py) regenerates telemetry from the restricted archive without transmitting it. Original response bodies, source images and rendered overlays remain restricted.

Offline verification included 117 focused contract, execution-profile and ledger tests with five integration cases deselected, plus the complete 30-slot no-network rehearsal. The isolated live harness then completed one test. No deployment or production code changes were made during Milestone C. The candidate prompt already exists on the branch from Milestones A–B. This report recommends retaining the baseline and leaves the branch prompt itself for review.
