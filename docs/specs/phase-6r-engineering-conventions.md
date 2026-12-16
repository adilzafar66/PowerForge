# F1-C7 approved engineering conventions

## Breaker interrupting capacity

For a low-voltage breaker, use `interrupting_rating` for the UL interrupting rating and IEC ultimate short-circuit breaking capacity (Icu). Preserve the standard, rating role, voltage and AC/DC conditions as reported. Exclude IEC service breaking capacity (Ics) even when its magnitude equals Icu. Defer a separate Ics attribute until a downstream engineering requirement is established. The JGL36250 sheet illustrates why equal ratings can still represent different test duties.

## Transformer sequence impedance

Conventional two-winding short-circuit impedance and its corresponding X/R can map to positive-sequence attributes when the winding configuration and reported quantity support that interpretation. Use EXTRACTED for the reported value even when the sequence is implicit. Applying established engineering conventions to identify the registry role preserves the origin of the reported value. Preserve the reference base, winding or tap, temperature, and tested or estimated basis where applicable. Keep estimates separate from measured nameplate data. A zero-sequence claim needs its own source basis, which can include an explicit source statement of equivalence.

## Reference bases and equipment ratings

Keep reference power and voltage, equipment ratings, frame and sensor ratings, rating plugs, pickup values and operating limits distinct even when their units or values match. Preserve connection, frequency, loading, saturation and other reported conditions. The Stamford alternator's reactance base alone cannot establish its offered apparent power.

## Equipment identifiers

Keep equipment tags, model and series identifiers, catalog and ordering codes, frame identifiers and accessory identifiers in their reported roles. Preserve meaningful suffixes, case and punctuation. A schedule item number alone does not establish an equipment tag.

## Conditions and precedence

Retain separate conditional claims, including conflicts. Assess equivalence across assertions during Phase 7 reconciliation. Stage 2 still prefers an applicable explicit value to a derived alternative for the same subject and condition when the source establishes that relationship.

## Calculations and inferences

Permit supported calculations and preserve their relationship, named inputs, uncertainty and source provenance. Retain the occurrence-specific basis of inferences. A supported synchronous speed calculation may establish the rated shaft speed of a synchronous machine when the inputs apply to that shaft at the rated operating point. Synchronous speed alone does not establish an induction motor's rated shaft speed. Calculations remain model-proposed and reviewable.

Power-factor values remain bounded from −1 to 1. The interpretation of the sign as leading or lagging remains undecided.
