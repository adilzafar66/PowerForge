# F1-C4 · Downstream autonomous reconciliation preflight

**Review gate.** Six exact bodies are frozen for a feasibility screen. No live dispatch is authorized. Keep page-level Stage 1 and Stage 2. The rejection of global Stage 1 remains final. Downstream processing completes using supported decisions and explicit abstentions.

## Evidence and corpus

Both arms receive the same source excerpts, page-local observations, registry-linked claims and declared coverage scope. The deterministic control uses that source text directly and can now match an unchanged designation in paired, explicitly numbered continuation sheets. The AI receives the same evidence and candidate list, with no gold fields or verdicts. Original PDFs and packet bodies are pinned. Native text excerpts are verified against their source pages. Visual transcriptions were reviewed separately and bind to the original PDF and page. No PDF or raster is sent. This screen evaluates interpretation with supplied source evidence; it does not measure automated evidence retrieval or page recognition quality.

- **D1 Simson, pp1–2.** Retained P2 recognition and reactance claims. Same worksheet identity, distinct saturated and unsaturated conditions.
- **D2 Schneider package, pp6–8.** Retained G2 M1 and MDB occurrences. The one-line and schedule support continuity. Neighboring circuit rows supply hard negatives.
- **D3 UPS, p5.** Retained P2 transformer observations with equal 55 kVA ratings and distinct exact tags and schedule rows.
- **H1 Eaton, pp33–34.** Two distinct breakers can be joined to their respective schedule observations by circuit triples, then compared for configuration equivalence. Compare the full printed device designation, supplied trip and class-specific pole/frame/interrupting data. Reviewing terminal and modification columns disclosed no contrasting values for this pair. This is a scoped material-role hypothesis for the exact fixture, not a manufacturer rule or proof of every optional characteristic. Confirm sharing rights for the marked confidential excerpts.
- **H2 Fire Pump, pp13–14.** Common pages describe a construction with quantity two. They do not identify a particular physical motor. The general 3,550 rpm row is pump data and the 3,600 rpm row is motor data. A seeded wrongly associated derivation tests the safeguard against conflating conditions and owners.
- **H3 Maxwell, pp6–7.** Preserve different voltage options. The engine sheet cannot establish that an alternator observation is the same physical subject. A seeded calculated 600 V-context claim with different wording tests explicit precedence over a competing derived value.

Independent here means source-reviewed page cases outside the retained development comparison. H1–H3 are controlled page-local projections from the reviewed sources, with two marked extraction perturbations. They are not fresh production model outputs or proof these projects have never appeared in any other evaluation. [Frozen inputs](packets.json) · [Engineering annotations](gold.json)

## Retrieval, response and reducer

Retrieval exhausts pairs in each capped document packet, blocking physical candidates by registry type and context candidates by registry key and individual ownership. It found **21/21 annotated opportunities** before any semantic evaluation, including both configuration opportunities through the same-type candidate block. This measures retrieval on preselected excerpts and occupants; it does not establish recall for automatic selection over a full document. Bounds are 12 occurrences, 40 claims, 40 witnesses and 96 candidates. [Request builder and response schema](preflight.py)

The [prompt](prompt.txt) allows identity, condition and positive-inapplicability proposals with existing candidate and witness IDs. The [reducer](harness.py) validates packet identity, page binding, registry keys, proposed relationship, witness scope and duplicates. It withholds conflicting proposals and guards group-wide consistency. Conditions can be combined only for the same supported physical owner, key and disposition. Applicable explicit values take precedence, including preserving literal-only conflicts and withholding an effective scalar. An invalid or unavailable response completes with the deterministic result and all original records still available.

Coverage is evaluated against stated packet roles plus other established observed values. Unresolved material roles block equivalence. Supported positive inapplicability can close a role without adding a uniqueness dimension or default. Missing optional keys outside a justified bounded profile need not all be populated. Only H1 has a frozen positive configuration scope. Conditional values are preserved independently and remain outside signature projection in this prototype. Any production policy for choosing material roles still needs evidence and approval.

## Offline comparison and verification

| Task | Development | Independent packets |
| --- | --- | --- |
| Physical identity | Four correct final outcomes, one missed join | Two correct separations, two appropriate abstentions, three missed links |
| Condition comparability | Correctly preserved both Simson conditions | Two correct final separations, one missed comparable context |
| Explicit precedence | No scored probe | Two appropriate abstentions, one missed applicable explicit precedence |
| Configuration equivalence | One correct separation by exact tags | One missed bounded positive |

A safe final separation and an explicit semantic DISTINCT or SEPARATE are recorded separately. Tests exercise a complete hybrid reduction with mock semantics, including Eaton’s two physical links and one equivalent configuration, sourced inapplicability, precedence and explicit conflicts, rejected foreign witnesses, missing or malformed response fallback and resistance to transitive bridges. Mock proposals establish reducer behavior and do not measure model accuracy. The all-slot no-network rehearsal verified exact body reconstruction, one-shot reservations, budget, usage, audit readback, settlement and denial of another dispatch. **16 tests passed** and one optional historical F1-C3 archive test was skipped. [Baseline and per-opportunity outcomes](baseline.json)

## Live execution proposal

Use [the manifest](manifest.json) in order D1, D2, D3, H1, H2, H3. Six calls at most, zero retries, GPT-6 Luna Standard, medium reasoning, provider storage disabled, 16,384 output tokens and 180-second diagnostic timeout. Bodies range from 3,176 to 8,115 bytes, totaling 25,151 bytes. That is roughly 6.3k input tokens at four bytes per token, before actual tokenizer and service accounting. Reserve USD 0.537288 per slot, **USD 3.223728** total, under the proposed **USD 3.35** hard cap. Public model and surcharge terms were rechecked. Confirm current project billing and rights to send the exact source excerpts before dispatch. [GPT-6 Luna model and pricing](https://developers.openai.com/api/docs/models/gpt-6-luna) · [OpenAI rates](https://developers.openai.com/api/docs/pricing)

Use the isolated one-shot ledger, protected exact output retention and audit readback. Before the first live dispatch, verify actual transport binding, correlation, model, service tier, audit destination and source/budget consent. Keep consumed and unsuccessful slots in the denominators. Never substitute cases or retry. Stop on an unknown provider outcome, source or receipt drift, audit mismatch or budget drift. This preflight has no live dispatch entry point.

Apply the [frozen gates](gates.json). Require zero false physical merges, zero false configuration consolidations, zero accepted source or owner binding violations and zero lost conflicts. Review every accepted link and final grouping against source, including any unannotated relationships. Require at least one additional correct independent-packet decision and no regression on resolved deterministic controls. Report task gains separately, alongside misses, safe abstentions and candidate availability. Conflict and positive inapplicability are covered by offline controls here; independent live evidence for those paths remains limited. The screen can reject the hybrid or justify broader evaluation, with production reliability outside its inference.

## Reproduction

Set the Python path to the F1-C3, F1-C4 and F1-B5 evaluation directories. Run the preflight script with the restricted archive root followed by the original PDF directories. It returns the manifest and deterministic baseline. Set F1C_PRIVATE and F1C_SOURCES for the focused pytest suite. No paid requests, production changes, registry changes or migrations were made.
