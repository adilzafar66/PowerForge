# Milestone C-R — Expanded multiplicity guidance comparison

Milestone C-R removes the expanded multiplicity paragraph and restores the original tag paragraph, including “Return one row per occurrence.” It also simplifies the source-location instruction to “Prefer source locations that distinguish the equipment occurrence from other equipment, where possible.” The eligibility, opening objective, classification and assembly instructions and appended catalog remain verbatim. The [assembled instruction snapshot](../../../docs/specs/phase-6r-equipment-recognition-prompt.txt) and [request pins](cr-request-pins.json) capture the partial reversion. The Stage 2 manifest is identical to the one in the original campaign. The combined prompt identity is `2c42dcb29b8ce50a820601612208fb23efe941c09094cd1558b39133eead3288`. New runs bind to the updated profile, and an attempt cannot silently execute against the superseded prompt pin.

## Frozen requests

Use three recognition variants. All slots are fresh. The original [Milestone C results](REPORT.md) are historical context.

- **Baseline** · Corrected assembly prompt from `57d0538`.
- **Expanded** · Multiplicity refinement from `9b21b47`.
- **Partial** · Milestone C-R prompt. The expanded-to-partial comparison measures the combined effect of reverting the multiplicity guidance and simplifying localization. Comparing the baseline to the partial variant measures the combined effect of the retained eligibility edits and revised localization wording.

Use `eaton-panel-drawings.pdf` pages 33–35, `eaton-panel-drawing.pdf` page 1, and `mixed_drawings.pdf` page 10. Reuse the fingerprinted analysis and provider images. There are two fresh trials per variant per page, giving 10 calls per variant and 30 total. Each page uses a fixed first-trial arm rotation from the pins and reverses it for trial two, giving each variant the same average dispatch position across the two trials. Report trial results separately and note cache variation and the limited repeatability sample.

The pinned requests use GPT-6 Luna Standard, provider-default reasoning, one high-detail image, the unchanged schema and catalog, a 100-second timeout and a 16,384-token output limit. Source PDF, analysis image, transmitted image, prompt, full execution profile and exact provider body digests are frozen. Rebuilt historical control bodies matched the original campaign hashes, and the three provider bodies for each page differed only in instructions. Transport verification enforces those pins on every slot. The isolated runner uses a private archive and restricted original response audit path, creates a new recognition work unit for each trial, and leaves Stage 2 unclaimed before cancelling remaining isolated work. No retry or substitution is allowed. Stop on binding, budget or settlement-integrity failure or unexpected Stage 2 activity.

## Engineering scoring

Reuse the [source expectations and engineering gates](PREFLIGHT.md#scoring-and-controls). Keep the candidate verdict separate from individual trial results. These are previously evaluated development pages.

- **Eaton p33 (L33)** · One panel and seven breakers in source-grounded groups of 2, 3, 1 and 1, with seven membership opportunities. Count and correct row or group localization are reported separately.
- **Eaton p34 (L34)** · Seven breakers across seven non-main device rows, with seven membership opportunities. Retain the source-supported panel target and the existing allowance for an exact unresolved designation as a relationship alternative when the parent is not recognized locally. Record local resolution and unresolved tags separately. Count duplicate breaker occurrences from multi-position rows as false positives.
- **Eaton p35 (L35)** · One panel and five identical breakers established by a common quantity entry, with five membership opportunities.
- **Eaton single-panel p1 (E01)** · One panel and two identical three-pole breakers from one quantity entry, with two membership opportunities. Exclude spaces and the main-lug provision.
- **Mixed p10 (M10)** · Zero supplied equipment targets under the frozen independent-occurrence scope. Treat CT provisions as exclusions and preserve the internal-bus scope ambiguity as a separate sensitivity.

The target denominator is 25 equipment occurrences and 21 membership opportunities per trial, or 50 and 42 per variant across both trials. Keep the existing membership precision and recall gates at 90% and 85%, exact two-, three- and five-device group multiplicity, and zero cross-page links, cross-assembly merges or memberships from excluded provisions. The diagram-only and other original controls are outside this five-page subset. Association evidence quality remains informational, and Stage 2 ownership remains outside the campaign.

Review precision, recall, exact group-level multiplicity, locality and specificity, repeated-description and subposition handling, type accuracy, tag fidelity, supplied-scope eligibility and assembly membership. Retain failed and empty responses in their denominators. Review source matches one-to-one and track ambiguous designations separately. The existing scoring still credits a specific shared source location for identical devices established by a single quantity entry. Compare whether the partial variant avoids the L34 regression while preserving any scope improvement on M10 and the positive quantity controls. Report exact audit identities, admission, request bytes, cache and reasoning tokens, latency and estimated cost.

## Authorization

Proposed maximum is 30 single-use Stage 1 calls with zero retries and a **US$16.15 hard cap**. The retained conservative per-call reserve is US$0.537288, or US$16.118640 for all 30 calls. Standard public prices are US$0.10 per million input tokens and US$0.50 per million output tokens before cache, long-context and regional adjustments. Verify PowerForge project billing, model access and applicable tariff again before dispatch. [OpenAI pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)

Live execution requires fresh authorization for these five exact page images, including sharing rights for the confidential Eaton sheets, and approval of the US$16.15 campaign cap. Stage 2 context is outside the request scope.

## Offline verification

- Exact comparison against `ea9d236` confirmed that the prompt file and assembled snapshot contain only the requested localization edit. Only the partial variant’s request and profile pins changed. The restored tag paragraph matches `57d0538` verbatim. The catalog digest and complete Stage 2 manifest match the previous campaign. The profile regression verifies that the superseded expanded prompt pin cannot be silently reused.
- The focused recognition, profile, Stage 2 contract and OpenAI transport selection passed 192 tests with the revised wording.
- Before the localization edit, all 106 operations and schema tests passed against disposable PostgreSQL. The initial run had three failures in two existing fixtures that iterated unordered work units. The fixtures now run recognition before attributes, matching the real prerequisite. Only test code changed for that correction.
- The 30-slot mock-provider rehearsal passed in 49.96 seconds against the disposable database. It exercised new work units for both trials, exact transport digests, consumed-slot rejection, publication, audit readback and cancellation of unclaimed Stage 2 work. A read-only query confirmed 30 recognition starts and zero Stage 2 starts. The rehearsal matrix SHA-256 is `3027c79ce29386e66e687a34371a4c8ca58b1e41fa16f4ca315a5bbfc15d8cf6`.
- The telemetry exporter retained both trials for every variant and reproduced the historical Milestone C export byte for byte. The original campaign runner can be reproduced from `a145251`.
- Ruff and Git whitespace checks passed. All provider responses in the rehearsal were deterministic fixtures. Engineering performance will be assessed only after the authorized live comparison.

To reproduce the rehearsal, use a fresh private `PF_MULTIPLICITY_ARCHIVE`, the disposable `pf_multiplicity_cr` database at `6r_0014t_parent_evidence`, and the isolated `F1C8_AUDIT_*` writer and reader configuration. Point `PF_ASSEMBLY_SOURCE_DIR`, `PF_ASSEMBLY_OCR`, and `PF_ASSEMBLY_TESSDATA` to the pinned sources and renderer environment. Set `RUN_INTEGRATION=1` and leave `PF_MULTIPLICITY_EXECUTE` unset. With the existing evaluation setup on the Python path, run `pytest -p conftest evals/phase6r/multiplicity/test_campaign.py`. The `offline` archive contains the matrix, verification marker and mock settlements.
