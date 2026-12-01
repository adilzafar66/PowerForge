# F1-C7 engineering reliability implementation

## Numerical policy

The registry can declare exact canonical minimum and maximum values and explicit scaled representations for a dimensionless attribute. The five power-factor definitions use the physical interval `[-1, 1]` and accept the percentage scale. PowerForge multiplies the original magnitude by the exact decimal factor `0.01`. For example, a proposal of `90` with a source-supported `%` yields `0.90`. A bare `90` exceeds the canonical bounds and a proposed percentage scale without a literal or bound source witness stays unresolved. A clear contradiction, range, or scaled compound cannot authorize choosing one scalar. Original source expressions, proposals, and evidence remain available. Other registry quantities continue using the decimal-safe unit system.

An offline admission replay of the retained F1-C6 ABB motor result (F01) received 25 assertions, admitted 24, and quarantined one. Seven power-factor assertions at provider positions 12, 20, 21, 22, 23, 24 and 25 remained admitted without canonical values and carried `NUMERIC_OUT_OF_BOUNDS`. This is a diagnostic replay, with the original engineering scores and thresholds preserved. [Replay and artifact access](REPRODUCE.md)

## Presentation and structured output

The Documents attribute summary prefers a reported numeric printing or the original proposal when canonical conversion would obscure its precision. The expanded details still show the complete normalized, proposed, and source values. The display applies no global decimal-place cap, and the API and database retain the full numerical values.

Stage 2 sends closed, origin- and owner-specific branches in the provider schema. These distinguish nullable extracted proposals from required derived proposals, reflect owner/input count rules, and express existing nonblank constraints. Local admission still validates registry types, exact prerequisite and ownership, locators, cross-field constraints and per-assertion quarantine. The schema uses the documented strict-mode subset. Compatibility with the configured live model was exercised only through offline request assembly and fixtures. [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs#supported-schemas)

The pinned admission and publication policies advance to `attribute-admission-v3` and `attribute-publication-v4`. The catalog and provider schema hashes change with the new definitions and wire schema. `6r_0014q_numeric_policy` is an additive guard migration. Apply it with the updated extraction services in a coordinated release. Existing published records stay immutable. No working database was migrated, no service was deployed, and no paid provider calls were made. Recognition and evidence localization are unchanged. [Approved engineering conventions](ENGINEERING-CONVENTIONS.md) · [Evidence evaluation verification](EVIDENCE-EVALUATION-VERIFICATION.md)

## Approved engineering conventions

The approved conventions are expressed in the applicable registry notes and Stage 2 instructions. The existing profile pins the resulting prompt and catalog hashes. The rules for numerical admission, source corroboration, and persistence remain as verified below. [Approved conventions](ENGINEERING-CONVENTIONS.md)

## Offline verification

- Focused Python registry, API, admission, profile, stage contract, OpenAI adapter, notation and recognition suites — **334 passed**.
- Empty disposable PostgreSQL upgraded through `6r_0014q_numeric_policy`. Schema, canonical publication, operations and cutover test selection — **104 passed, 4 skipped**. The restricted storage test could not reach the object-storage endpoint. Three legacy cutover rehearsal arms require separately selected prior-head fixtures.
- Documents viewer and numerical display — **25 tests passed**. TypeScript, Ruff, and `git diff --check` passed.
