# Phase 6R Milestone 3C — Targeted live regression

**The tag refinement passed this targeted check. The breaker guidance did not meet the full targeted acceptance criteria.** All seven authorized calls settled, with zero retries. Phase 6R engineering acceptance remains open. [Predeclared cases and criteria](MILESTONE-3C-PROPOSAL.md) · [Non-sensitive results and request fingerprints](milestone-3c-live-results.json)

| Target | Archived control | 3C candidate |
| --- | --- | --- |
| N02 Siemens p. 344 exact tags | 0/3 | **3/3**, with surrounding brackets removed and meaningful punctuation retained |
| Recognition across all four pages | 22/22 occurrences and types, 19/22 exact tags | **22/22 occurrences, types and exact tags** |
| R02 Siemens p. 1 branch frame and trip ratings | Three frame proposals, one correct value with incorrect origin, and no trip values | **0/6**. All six were omitted on the same three recognized branch owners. |
| R02 main WL equal-value control | Correct separate 4,000 A frame and plug | Both retained, EXTRACTED |
| R03 UPS1 p. 5 four T3N225TW thermal trip ratings | 4/4 values, 0/4 correct origins | **4/4 values, 0/4 correct origins**. The proposals remain EXTRACTED where the verified trip role requires model-specific inference. |
| N01 Eaton p. 14 explicit frame and trip ratings | 10/10 values and origins | **10/10 values and origins** for the five breakers |

The candidate preserved all nine frozen local links across the Siemens lineup and Eaton panel. Eaton retained the 3+1+1 branch grouping and excluded the prepared spaces. The UPS page preserved all eight valid unresolved parent references, which remain outside the frozen membership denominator. No incorrect owner link was found in the targeted engineering review. The publication replay verified all **122** persisted assertion-owner links against the admitted occurrences.

## Document findings

- **N02 · 101334 Siemens, p. 344.** All three switches kept their exact identifier text without the surrounding brackets. The auxiliary contact, neutral kit and specification references remained excluded. The downstream Stage 2 unit was fenced before claim, with no paid Stage 2 slot for this case.
- **R02 · Siemens panel drawing, p. 1.** The CMD6, CJD6 and CND6 model and pole-count assertions survived. The candidate stopped promoting their printed 600 A and 1,000 A branch currents into frame ratings, but also omitted the 800/400/1,200 A frames and 600/400/1,000 A nominal trip roles. The main WL frame evidence now reaches the actual device row. The two known identifier errors recurred in #15 and #18. The proposed `ETU745 LSIG` conflates model with protection functions and the proposed `I3F340ZGXXXXXXN` transcribes the leading L as I. Both citations reach the appropriate printed lines.
- **R03 · UPS1, p. 5.** The candidate added six defensible inferred frame values, separating both 160 A XT1 frames from their 70 A trips and identifying the four 225 A T3 frames independently of their equal trip values. The four T3 nominal trips #29/#36/#43/#50 remained EXTRACTED. The two XT1 thermal-magnetic type assertions still used INFERRED despite the source's TMF notation. All six full product strings moved into their frozen `model` fields. No proposal was quarantined. The three prior compound-voltage failures now retain the **208/120 V** literal and publish **208 V AC** as `rated_voltage` (#31/#38/#45). Each rationale explicitly identifies the connected system voltage. These claims receive no credit as independent breaker operating-voltage ratings. The static-bypass 225 A citation still reaches the maintenance-bypass row, and the maintenance-bypass citation clips its own rating line. The output-isolation and battery-breaker regions reach their intended lines. [ABB XT1 frame documentation](https://cataloghi.it.abb.com/view/560274957/126-127/) · [ABB T3 configuration](https://library.e.abb.com/public/bf70727b33a54bb99f9062ca9cb64bba/1SXP210001C0201.pdf#page=300)
- **N01 · 101946 Eaton, p. 14.** All five AF/AT pairs are correct, including 100/60 A and 225/200 A. All ten rating assertions again cite a common schedule rectangle that contains the table values but does not select the applicable row or connect a nonuniform rating to its layout block. The five full breaker identifiers appear under `model`. None appears in the frozen `catalog_number` field, compared with four exact-field matches in the archived run. The panel retains its model and additionally misclassifies its title-block designation as a second model (#13). The designation belongs in the equipment tag.

## Comparison and evidence limits

The direct frozen owner/key/value screen on the three Stage 2 pages was **58/65 versus 56/65** in the archived comparison (R02 **12/14 versus 12/14**, R03 **22/22 versus 16/22**, N01 **24/29 versus 28/29**). It counts normalized value matches without scoring origin, condition, or evidence. The new breaker targets are separate. Stage 2 publication counts were **32/52/38** versus **41/49/54** on those pages. The baseline had three quarantines and the candidate had zero. All three live Stage 2 body digests differ from candidate bodies reconstructed from the archived recognition prerequisite. The inventories and owners match, but recognition locator inputs changed. A single trial with those context differences cannot isolate the guidance's causal effect or establish repeatability.

The 122 published assertions carried **127** evidence fragments and **zero** mechanically corroborated assertions. The checks above use the original rectangles on the exact dispatched rasters. This was a targeted evidence spot check under the existing rubric. The unchanged, full Milestone 3 evidence results and the deferral remain the record for acceptance. The tag improvement and correct explicit frame/trip controls warrant retaining those findings. The missed branch values and unchanged trip-origin errors leave the targeted breaker regression open for review. [Frozen adjudication](MILESTONE-3-ADJUDICATION.md) · [3B engineering decisions](MILESTONE-3B.md)

## Rehearsal, settlement and cost

The Linux runtime at `fe745a0` reproduced all four source rasters and candidate Stage 1 bodies. The full rehearsal settled four Stage 1 and three Stage 2 mock requests, reproducing all three candidate Stage 2 reference bodies using retained recognition outputs. The conditional rehearsal settled six mock requests and recorded an unpaid `03A` skip before proceeding in order. Both rehearsals exercised the ordered ledger, reservation limit, blocked reuse and restricted audit readback. They ran on an internal Docker network. The live run used a fresh ledger under the same effective profile and isolated database and storage. Scoped SQL reconciliation confirmed seven provider starts, call rows, stage results, immutable audits and restricted audit reads, plus zero retries. The temporary provider credential file was removed.

| Cost and latency item | Result |
| --- | ---: |
| Paid calls | 7 of 7, all settled |
| Reserved against the US$3.80 cap | US$3.789688 |
| Estimated usage cost | US$0.01727–US$0.02168 |
| Provider median, Stage 1 / Stage 2 | 12.46 s / 33.82 s |
| Provider median / max, all calls | 15.60 s / 43.76 s |
| Input / output tokens | 47,185 / 25,480 |
| Reasoning tokens included in output | 8,344 |
| Cache reads / writes | 11,899 / 35,265 |

OpenAI's current pricing page lists up to **US$1.00/M** long-context output for Standard. The reservation kept the proposal's **US$0.50/M** conservative input rate and covered the higher output rate for every slot. All calls actually fell below the short-context threshold. The cost range reflects the unknown cache-write retention duration. Both cache and model variation limit interpretation of timing differences. The archived same-page requests used 47,041 input and 30,135 output tokens. [OpenAI Standard rates](https://developers.openai.com/api/docs/pricing)

The working PowerForge environment was left unchanged. Original provider responses, exact source images, audit receipts and evidence crops remain in restricted local storage.
