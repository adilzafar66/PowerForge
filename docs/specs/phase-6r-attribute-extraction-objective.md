# PowerForge — Stage 2 Attribute Extraction Objective

## 1. Purpose

The purpose of Stage 2 is to identify and interpret all determinable engineering attributes associated with each equipment occurrence recognized during Stage 1.

The PowerForge equipment registry defines the supported equipment types and attributes.

The extraction process shall maximize the completeness and accuracy of registry-associated engineering information while preserving source traceability, equipment ownership and engineering meaning.

## 2. Attribute extraction scope

Phase 6R equipment extraction applies to equipment shop drawings, manufacturer submittals, model-specific datasheets and equipment nameplates. Both stages use independently presented textual engineering information. Stage 1 excludes diagrams and their associated annotations, dimensions and callouts. Stage 2 excludes the same content, with a narrow exception for equipment-specific winding connection symbols and phasor diagrams of recognized transformers, motors and generators. These may establish registry-applicable winding configurations or phase relationships when the equipment association and meaning are unambiguous. Connection types alone do not establish a phase relationship. The eligibility policy also applies to documentary inputs, ownership, conditions, conflicts and evidence. Standalone consultant single-line diagrams and system-level electrical distribution drawings belong to topology extraction and are outside Phase 6R acceptance.

Stage 1 establishes the supplied equipment scope for Stage 2. Generic requirements, blank schedules, placeholders and external references do not establish a supplied occurrence. A model-specific datasheet may establish its identified product configuration without a project tag. A generic specification may be used as a negative control with no expected equipment or attributes.

Stage 2 shall identify all determinable attributes corresponding to applicable PowerForge registry attributes, regardless of their immediate relevance to a particular power system study.

The AI shall determine semantic correspondence between source information and registry attributes using engineering knowledge.

Exact agreement between source terminology and registry attribute names is not required. The AI shall recognize equivalent terminology, engineering abbreviations, alternative representations and contextual meanings.

Information that cannot be associated with a supported registry attribute shall not be independently extracted.

Raw-unmapped attribute extraction is outside the initial application scope.

## 3. Direct extraction, calculation and engineering inference

The AI shall prioritize information explicitly established by the supplied source document.

Calculation and engineering inference shall supplement missing attribute information rather than generate competing alternatives to explicitly provided applicable values.

Where an applicable attribute value is explicitly established by the source, the AI shall extract that value without independently inferring, calculating or estimating an alternative value.

Where an applicable attribute value is not explicitly established, the AI may determine the value through supported mathematical calculation or engineering inference.

Permitted interpretation, calculation and inference include:

- Interpretation of engineering terminology and notation.
- Mathematical derivation.
- Application of established engineering relationships.
- Manufacturer-specific product knowledge.
- Logical deduction.
- Evidence-supported induction.
- Elimination of incompatible possibilities.

Calculation shall be supported by established input information and applicable mathematical formulas or quantitative engineering relationships.

Inference shall be supported by the available document context, established engineering knowledge or sufficiently specific manufacturer knowledge possessed by the AI.

Typical industry values, speculative estimates, unsupported assumptions and arbitrary defaults shall not be generated as attribute values.

Where the available information does not sufficiently establish a value, the AI shall abstain from proposing it.

## 4. Attribute origin

Every attribute assertion shall identify how its proposed value was established.

The initial application shall support three conceptual attribute origin classifications:

### EXTRACTED

The attribute value is explicitly established by eligible textual information or by a graphic permitted by the Stage 2 exception in Section 2. Use the existing DEPICTED source kind for attributes established by the graphical exception.

Semantic interpretation, engineering notation interpretation and decomposition of explicitly provided compound expressions shall not, by themselves, constitute calculation or inference.

### CALCULATED

The attribute value is not explicitly provided but is determined mathematically from established input information using an applicable mathematical formula or quantitative engineering relationship.

Calculated attributes shall retain a concise calculation rationale identifying the relationship and input values used, together with supporting source evidence where applicable.

The reliability of a calculated attribute depends on the validity of its calculation method and input values. Any reliance on inferred or uncertain input values shall remain traceable.

### INFERRED

The attribute value is not explicitly provided and is established through supported interpretation of document context, engineering knowledge, manufacturer-specific knowledge possessed by the AI, logical deduction, evidence-supported induction or elimination of incompatible possibilities.

Manufacturer-specific information obtained from the AI's existing knowledge shall be classified as inferred unless it is explicitly established by the supplied document.

Inferred attributes shall retain a concise rationale and supporting source context where applicable.

Unsupported assumptions, typical values, speculative estimates and arbitrary defaults shall not be permitted.

### General requirements

Explicitly provided applicable attribute values shall take precedence over calculated and inferred values.

Calculation and inference shall supplement missing attribute information and shall not generate competing alternatives to explicitly established applicable values.

Extracted, calculated and inferred attributes shall be presented together while preserving their respective origins.

Calculated and inferred information shall not be represented as manufacturer-provided information.

Attribute origin shall remain independent of validation status, evidence quality, equipment ownership and engineering correctness.

## 5. External manufacturer information

Active external manufacturer-document retrieval is outside the scope of the initial attribute extraction application.

Stage 2 shall not perform external web searches or retrieve external product documentation.

AI-generated external references shall not be treated as verified supporting evidence.

External manufacturer enrichment may be investigated separately in the future, including its accuracy, applicability, latency, computational cost, source verification and architectural implications.

## 6. Attribute value interpretation

The AI shall interpret engineering source expressions and identify the individual registry attributes represented by them.

Compound expressions may be decomposed into multiple registry-associated values and units.

The AI shall be responsible for semantic interpretation of engineering information. PowerForge shall be responsible for deterministic validation and applicable unit normalization.

The original source expression and supporting source information shall remain available for engineering review.

A valid engineering interpretation shall not be discarded solely because the source expression cannot be interpreted by a deterministic scalar parser.

## 7. Multiple and conditional values

Where a source establishes multiple values for the same attribute under different operating conditions, configurations, qualifications or applicable ratings, all relevant values and their corresponding conditions shall be retained.

The extraction workflow shall not prematurely select a single value where the applicable operating condition or equipment configuration has not been established.

Selection of values applicable to a particular power system study is a separate operation.

## 8. Missing and inapplicable attributes

Only determinable registry-associated attributes shall be returned as normal attribute assertions.

The AI shall not generate empty assertions for unavailable attributes.

Attributes that are not applicable to the identified equipment shall be omitted.

PowerForge may independently identify missing attributes, assess attribute coverage and determine positive inapplicability where sufficient information exists.

Whether explicit applicability information is required for equipment equivalence shall be investigated separately.

## 9. Conflicting information

Where relevant source information explicitly establishes conflicting attribute values, the conflicting values and their supporting evidence shall be preserved.

Actual equipment specifications, alternative configurations, requested modifications and unresolved review comments shall remain distinguishable.

Unresolved source conflicts shall not be silently resolved through unsupported assumptions.

The AI shall not generate a calculated or inferred alternative to an explicitly provided applicable value merely to check or challenge that value.

Engineering consistency checking and manufacturer-design verification are separate from attribute extraction.

## 10. Evidence and traceability

Extracted attributes shall retain sufficient supporting information for engineering review, including:

- Source document and page.
- Original source expression.
- Approximate supporting source location.

Precise character offsets, exact value bounding boxes and separate label locations are not inherently required where broader supporting evidence is sufficient.

Calculated attributes shall retain a concise calculation rationale identifying the mathematical formula or quantitative engineering relationship, the input values used and approximate locations of relevant supporting source information where applicable.

Any reliance on inferred or uncertain input values shall remain traceable.

Inferred attributes shall retain an explanation of the inference and approximate locations of relevant supporting source information where applicable.

Manufacturer-specific inference shall identify the equipment information and product knowledge upon which the inference relies.

Approximate or incomplete evidence localization shall not, by itself, require rejection of an otherwise useful attribute candidate.

Evidence integrity, source support and engineering correctness shall remain distinguishable.

## 11. Equipment ownership

Each attribute assertion shall be associated with its supported equipment occurrence where ownership can be established.

Where ownership is uncertain, the extraction workflow may retain a single attribute assertion associated with one or more plausible equipment owners.

An uncertain assertion shall not establish the attribute as a valid value belonging independently to every possible owner.

Where no plausible individual owner can be identified, a registry-associated assertion may remain unassigned for engineering review only when the source supports the attribute and it plausibly relates to the recognized equipment scope.

The AI shall not be encouraged to search for arbitrary ownerless information.

Shared source information that clearly applies to multiple equipment occurrences shall be distinguished from uncertain ownership.

Uncertain or unassigned assertions shall not establish equipment attribute values for deterministic equipment consolidation.

## 12. Deterministic validation

PowerForge shall perform deterministic checks of:

- Equipment and attribute registry compatibility.
- Supported value types.
- Unit compatibility.
- Applicable numerical constraints and normalization.
- Source and evidence bindings.
- Equipment references and ownership integrity.

Validation shall distinguish structurally invalid assertions from plausible engineering information requiring review.

Information that cannot be fully verified through deterministic mechanisms may be retained as a review candidate with appropriate validation warnings, provided that registry compatibility and mechanical integrity are preserved.

Unverified information shall not be presented as independently verified engineering data.

## 13. Optimization priorities

Stage 2 shall aim to maximize both extraction completeness and engineering correctness.

Where a trade-off is necessary, completeness-oriented extraction is preferred, provided that uncertainty, unsupported information and validation limitations remain visible and appropriately controlled.

Attribute extraction shall remain efficient in terms of token consumption, provider latency, computational cost and architectural complexity.

The extraction output is intended to support engineering review rather than establish unattended engineering approval.

## 14. Equipment consolidation boundary

Stage 2 shall extract attributes independently for individual equipment occurrences recognized during Stage 1.

The final document-level extraction output shall contain unique equipment configurations.

Equipment configuration equivalence shall be determined exclusively using registry equipment type, exact nullable equipment tag and sufficiently established registry-associated attribute values.

Equivalent equipment configurations may be consolidated while preserving original physical occurrences and all associated source evidence.

Complementary cross-page observations of the same physical equipment subject shall be reconciled separately from configuration equivalence.

The detailed equivalence criteria, treatment of calculated and inferred values and cross-page reconciliation mechanisms shall be determined through F1-C investigations.

## 15. Architectural boundary

The detailed AI-facing source representation, provider response schema, prompt structure, evidence representation, attribute origin and association fields, normalization mechanisms, persistence design and consolidation algorithms shall be determined through the F1-C investigations.

The conceptual requirements in this specification do not mandate particular database fields, enum values or provider response structures.

Existing implementation complexity shall not be retained unless it serves an established engineering or operational requirement.

The architecture shall preserve essential request integrity, response auditability, source provenance and equipment ownership safeguards.
