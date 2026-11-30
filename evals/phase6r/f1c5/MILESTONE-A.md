# F1-C5 · Milestone A verification

Milestone A adds the canonical Stage 2 assertion contract and offline admission policy. The active extraction profile and its dispatch and persistence paths still use the pre-cutover contract until Milestones B and C replace their consumers. The successor has no legacy parser, selector, translation layer or historical reader. Stage 1 and page execution settings are unchanged.

## Contract and admission

- The provider envelope contains only `assertions`. The projected `attribute-assertions-v1` schema SHA-256 is `48e0c013c1c4f7bc6c8fca0926ff392d5b80b31a982b7efcb06d4c6ff28c7e6c`. Profile pinning and actual Responses-body capture belong to B.
- Admission verifies the canonical Stage 1 prerequisite against independently pinned page and upstream hashes. Assertion IDs follow original one-based positions, including gaps. Each quarantined assertion records its zero-based diagnostic path. Oversized output, duplicate JSON members, invalid envelopes and binding failures are fatal. An empty successful result and an all-quarantined partial result are distinct.
- Exact bounded response bytes remain available for the restricted audit writer. Diagnostics project allowlisted types and paths, with no rejected source strings. Worker wiring and atomic storage association remain at the B and C gates.
- Valid individual locators survive malformed peers. A 12-locator limit covers assertion and input evidence together. Overflow keeps the actual count and supplies no usable subset. Region coordinates retain their original decimal strings through admission. A region is approximate; a whole-page report has no precise geometry.
- Registry validation checks each candidate owner against the exact prerequisite. Multiple equipment types remain unresolved where the registry has no shared definition identity. NUMBER preserves the original JSON integer or exact decimal string, and supported conversions use the existing normalizer and exact rational check. Fractional JSON numbers, coercible booleans, unsupported enums and incompatible units are quarantined. Missing or unverified units and inexact conversions stay reviewable.
- The server-side support assessment binds to the admitted assertion, page and prerequisite. It takes usable locator references and independently supported attribution, including each member of a shared assertion. It can make a sufficiently supported depicted value eligible while its text-verification state remains UNVERIFIED. A valid box or text match alone cannot establish eligibility. Calculations with unresolved inputs, ambiguous ownership and competing claims stay reviewable with provenance intact. No approval flag exists. B must establish these support facts from bound source artifacts. Source-dependent condition comparison and precedence links remain for the localization and publication milestones; this replay assumes no equality from blank or repeated condition text.

## Frozen replay

The [machine-readable replay](milestone-a-results.json) covers all 27 F1-C3-E fixtures and their 36 assertions. The experimental fixture shape is transcribed only in the [evaluation runner](replay_milestone_a.py). The historical fixture and its results are unchanged. Its old `NORMALIZED` designation measured what could be mechanically converted on a supplied unit. This replay has no verified raster or unit witnesses.

- 32 assertions were admitted, including eight mechanically normalized and 24 unresolved. Four were quarantined for a foreign owner, invalid enum, incompatible unit or inapplicable shared attribute.
- Eighteen historically normalized assertions now retain the proposal with unverified units. The five historical review cases remain unresolved. The historically rejected derived example next to an explicit claim is retained for review. Its fixture's historical precedence verdict came from engineering adjudication, which mechanical admission cannot infer from adjacent claims. The replay preserves both claims.
- All admitted fixture assertions remain review-only in the absence of source verification. Focused synthetic tests separately verify eligible visual interpretation, exact source-unit notation and conversion, matched and mismatched source support, shared attribution and derivation traceability. The P2-R controls verify lossless JSON integers and recoverable invalid locators, including failure to use a rejected locator for eligibility.

## Legacy dependency inventory started in A

- **B dispatch and profile.** `stage_execution.py`, `extraction_profile.py` and the worker's `openai_extraction.py` consume the old `AttributeRequest`, selectors, prompt resources and provider schema. Retire the active Stage 2 uses of `compact_output.py`, `server_owned_output.py` and the old branch in `attribute_admission.py` when their last caller is replaced. Audit `compact_context.py` and `readable_context.py` through execution, `performance.py` and `evidence_localization.py` before removal. Internal source preparation remains.
- **C persistence and consumers.** `publication.py` still calls legacy value normalization, source-value checks and `assertion_consistency.py`. `publication_records.py` and the current head's candidate, evidence and completeness guards still enforce old fields. Trace changes through the Documents publication service and schemas, `apps/web/src/lib/extraction.ts`, the Documents evidence panel, and the Debugger's queries, grants, API and inspector. Scope removals by stage. Preserve Stage 1 candidates, signed artifacts, audit retrieval and the immutability/fencing guards.
- **D package, config and tests.** `powerforge_shared/config.py`, `.env.example` and `docker-compose.yml` publish the three Stage 2 selectors. `packages/extraction/pyproject.toml` packages prompt and source-guidance wildcards, so removal must include unused packaged prompt revisions and inactive guidance. The legacy attribute notes remain imported by the old catalog projection. Recheck the built package and generated API contracts for live references. Replace old-mode-only tests and keep dated assets in evaluations or migration history. Check historical fixture manifests before removing source paths they name.

## Reproduction and tests

From the repository root:

```sh
.venv/bin/python evals/phase6r/f1c5/replay_milestone_a.py /tmp/f1c5-replay.json
diff -u evals/phase6r/f1c5/milestone-a-results.json /tmp/f1c5-replay.json

.venv/bin/pytest -q -rs tests/test_page_attribute_admission.py \
  tests/test_extraction_stage_contracts.py tests/test_extraction_profile.py \
  tests/test_image_recognition_contract.py tests/test_openai_extraction.py \
  tests/test_unit_notation.py tests/test_extraction_publication.py \
  tests/test_extraction_operations.py tests/test_extraction_parallel.py \
  tests/test_extraction_debugger_integration.py evals/phase6r/f1c3/test_examples.py \
  evals/phase6r/f1c5/test_milestone_a_replay.py

PYTHONPATH=evals/phase6r/f1b5:evals/phase6r/f1c3 .venv/bin/pytest -q -rs \
  evals/phase6r/f1c4p1/test_replay_admission.py
```

The main suite passed 581 tests and skipped 136. The skips were service-backed integration tests, two opt-in load benchmarks and one restricted historical archive replay. The separate P2-R suite passed seven tests and skipped one requiring private source directories. Ruff and `git diff --check` passed. No working-database operations or live provider calls were used.
