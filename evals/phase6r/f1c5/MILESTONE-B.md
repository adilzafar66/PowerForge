# F1-C5 · Milestone B verification

The single canonical Stage 2 profile, `recognition-and-page-attributes-v1`, pins the `attribute-engineering-v1` prompt, `attribute-page-image-v1` input, `attribute-assertions-v1` response, registry and transport-schema digests, and `attribute-source-support-v1` policy. Stage 1 retains its original prompt, schema, image-only body and digest semantics. Stage 2 sends one high-detail PNG and one text item with the committed occurrence refs, exact tags, usable recognition locations and applicable consolidated registry catalog. The image is the sole source content sent. The worker retains the versioned preparation and layout artifacts internally.

Both stages send the exact canonical bytes through the existing Responses SDK transport. For Stage 2 the coordinator rechecks the current attempt, source snapshot, page, image, exact committed prerequisite, and pinned profile before writing the dispatch receipt. An empty successful prerequisite produces a zero-call result. Settlement and the response audit independently use the dispatch hash. Bounded output text is retained unchanged when available, including for incomplete responses. It does not enter public diagnostics. Consent, deadlines, cancellation, retries, heartbeats, call budgets and page concurrency use the existing controls.

## Autonomous corroboration and abstention

The worker optionally compares a reported region with complete positioned source lines reconstructed from pinned text offsets. All constituent readings must have reliable geometry and compatible transcriptions. Each usable corroboration identifies the reported locator, exact reading refs and any independently matching Stage 1 owner anchor. The bounded check recognizes direct field labels and simple scalar forms. It does not interpret equipment symbols, schedule hierarchies, synonyms, formulas or conditions. A broad whole-page location, region coordinates alone, or coincidentally matching text does not verify a claim. An exhausted comparison budget remains review-only and is explicitly diagnosed.

An explicit, owner-bound field can corroborate the proposed amount and source unit and permit exact normalization. A corroborated depicted assertion can qualify while text verification remains UNVERIFIED. When there is no usable text, the worker retains the reported region or whole-page evidence, original interpretation and any mechanically valid normalization. Diagram-only semantics, applicability beyond positively attributed members, causal derivations, manufacturer-dependent inferences and engineering condition comparability generally cannot be independently established by this policy. Keep such claims review-only for downstream resolution. A region is still approximate and a text observation is still distinct from engineering correctness.

Possible competition is recorded only for claims on the same actual owner, registry key and pinned field witness. The trace retains relevant assertion refs and exact source/owner locators. Different locations with the same label or similar claims for neighboring owners do not establish conflict. The policy preserves both claims and does not select a winner from condition text, matching amounts or absent qualifiers.

## Cutover and dependency audit

The active code has no superseded Stage 2 dispatch, prompt, output parser or input selector. The old packers and prompt resources, wire envelopes and publication normalizer have been removed. Earlier evaluation harnesses that import those resources, including the C2 and Milestone D performance replays, require their archived Git revision. Historical fixtures, annotations and results remain in the repository.

The current database head still enforces prior Stage 2 payloads. Admission, retry and dispatch therefore fail closed until C implements the canonical writer and `6r_0014o_attribute_publication`. The existing table models, Documents/Debugger projections, old comparator used by Documents, and grants remain C dependencies. The existing extraction integration and prefork fixture suites also need their Stage 2 payloads and persistence expectations replaced in C. They are gated on the successor schema, and a passing unit suite does not establish database publication or concurrent end-to-end execution of the successor. Stage 1 and local source enrichment maintain their separate contracts. D owns final packaged/runtime reference checks and authorized activation.

## Verification

The no-network HTTP tests used the installed SDK and captured its request bytes. Coordinator boundary tests exercised exact source/prerequisite and receipt binding, a prior database head, denied consent, cancellation, an expired lease, duplicate dispatch and past-deadline settlement. The no-network execution tests exercised admission and evidence preparation through the writer boundary, including partial quarantine, invalid response association, over-budget responses and audit byte verification. They did not emulate durable C writes. Existing retry/unknown-outcome and near-deadline persistence tests remain gated on the successor database.

```sh
.venv/bin/pytest -q --tb=short \
  tests/test_extraction_stage_contracts.py tests/test_image_recognition_contract.py \
  tests/test_extraction_profile.py tests/test_openai_extraction.py \
  tests/test_page_attribute_admission.py tests/test_extraction_performance.py \
  tests/test_unit_notation.py tests/test_extraction_operations.py \
  tests/test_extraction_parallel.py tests/test_extraction_debugger_integration.py \
  evals/phase6r/f1c5/test_milestone_a_replay.py

.venv/bin/pytest -q --tb=short
```

The focused suite passed 318 tests with 135 integration and opt-in benchmark skips. The broader suite passed 996 with 733 skips, one failure and three fixture setup errors. All four unsuccessful cases required the local Tesseract executable, which is absent from this host. Ruff and `git diff --check` passed. No paid calls, working-database operations or application-data deletions were performed.
