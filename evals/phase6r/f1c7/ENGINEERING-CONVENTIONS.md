# F1-C7 engineering convention decisions for approval

This decision list completes the engineering registry review. The implementation applies the approved numerical bounds and explicit scale handling. The decisions below remain proposed. Registry keys, engineering notes, and eligibility rules for these semantic distinctions are unchanged.

## Breaking capacity

**Proposed decision.** Use an explicit service-breaking capacity key for an applicable breaker only if a downstream study or equipment selection needs Ics independently. Keep the existing interrupting rating for an explicitly applicable breaking/interrupting duty, with the voltage, AC/DC, standard and rating role. Prevent an Ics assertion from substituting for an ultimate or UL rating. Determine the exact Icu and UL representation before defining a separate Ics key. If Ics needs no new key, clarify the existing key's exclusions and retain nonapplicable source values in the audit.

**Evidence and consequence.** The JGL36250 sheet labels the UL and IEC service ratings separately. Several magnitudes coincide, but the voltage and test contexts differ. The current note already calls for separating ultimate and service capacities. The generic key does not say whether these may both appear as conditioned values. Acceptance needs distinct conditional observations, equal-number counterexamples, and a check that operating voltage, withstand voltage and current pickup are not substituted for breaking capacity.

## Transformer sequence and measured versus estimated data

**Proposed decision.** Reserve positive- and zero-sequence roles for identified sequence quantities. If engineering accepts a documented standard winding-test basis as enough to infer positive sequence, define the applicable winding/configuration, base, temperature, test relationship and conditions before allowing that inference. Treat an explicit sequence statement as EXTRACTED and any approved convention-based classification as INFERRED when sequence itself is not printed. Retain estimated drawing values separately from final measured nameplate values. Use the same convention review for X/R.

**Evidence and consequence.** The candidate Delta and holdout transformer sheets do not explicitly identify sequence. The existing two-winding impedance note is ambiguous. No generic impedance or X/R field is proposed without an engineering consumer. Test that incomplete test basis remains unresolved and that neither a positive-sequence nor a zero-sequence value is manufactured from generic printed impedance.

## Reference bases and equipment ratings

**Proposed decision.** Keep per-unit reference power and voltage separate from offered capacity and rated terminal voltage. Establish the applicable connection, frequency, base and saturation state before treating reactance claims as comparable. A table column can carry several explicitly different connections. One selected voltage is valid only in the context that identifies its connection. Apply the same distinction to frame, sensor, plug, pickup, duty, operating limits and prospective fault current rather than treating like units as interchangeable.

**Evidence and consequence.** Stamford lists 43.8 kVA as reactance base data on the evaluated page. It does not establish equipment rated power there. ABB's nameplate and typical-load currents have different bases. Siemens and Schneider distinguish trip-role currents, schedule currents, assembly currents and upstream protected ratings. Test unchanged base values across several explicit columns, mismatched base or saturation, and independent rated claims with a positive role discriminator.

## Equipment identifiers and tag roles

**Proposed decision.** Keep equipment tags, model or series identifiers, ordering/catalog codes, frame identifiers and accessory identifiers in their stated roles. Preserve case, punctuation and meaningful suffixes. A printed designation can be assigned across multiple instances only when the source gives that designation as the tag of each instance. A schedule item number or position alone is not a tag. If the registry lacks a dedicated identifier role, preserve the observation for review or in the audit rather than promoting it to the model key.

**Evidence and consequence.** The ASCO schedule establishes two occurrences but its item index is not two equipment tags. The complete generator winding identifier and Siemens catalog model examples demonstrate why literal precision matters. Test actual shared designations, indices masquerading as tags, full model suffixes, and assembly versus subordinate identifiers. No deterministic deduplication or tag matcher is proposed.

## Conditions and precedence

**Proposed decision.** Retain voltage, frequency, connection, named standard, duty, load, environmental basis, and supplied/provisional scope as applicable. A qualified and an unqualified claim are not automatically comparable. Keep distinct values and unresolved condition conflicts available for review. Leave condition equivalence and established-value precedence to the separately approved autonomous reconciliation work.

**Evidence and consequence.** The holdouts distinguish UL AC and DC ratings, IEC service capacity, nameplate and typical-load currents, saturated and unsaturated reactance and reference-only assemblies. Test repeated magnitudes with different conditions, source omissions, and explicit conditional conflicts. Do not derive condition equivalence from exact numeric equality or evidence geometry.

## Supported derivations and sign

**Proposed decision.** Permit a model-proposed derivation when its named inputs, formula, applicability and uncertainty are traceable. Treat synchronous speed from compatible frequency and pole count as a positive probe, and keep rated shaft speed, synchronous speed, and variable-frequency context distinct. Review the scope of the existing rated-speed key before treating synchronous speed as its value where the equipment or duty is unclear. Use a model-specific evidence basis for inference and retain explicit-value precedence. No new runtime calculations are needed for this review.

The numerical correction uses the physical magnitude envelope from -1 to 1 without choosing a leading/lagging sign convention. Engineering should decide whether signed and unsigned power-factor fields require different semantics, how sign conveys direction, and whether direction should be represented explicitly. In the interim no source wording, sign, unitless magnitude or percentage-style printing triggers an assumed sign or scale.
