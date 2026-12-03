# PowerForge v2 prototype QA

The five pytest modules replace the eleven revision-specific scripts. Run from the root of `design-reference/v2` (containing `prototypes/`, `assets/`, and `qa/`).

```sh
python -m pip install pytest playwright
python -m playwright install chromium
python -m pytest qa -q -rxX
```

If using an installed Chromium binary, set `CHROMIUM_EXECUTABLE` to its path. Tests use the standalone HTML specimens and block network requests. Browser contexts are isolated per test. A storage/query shim supports offline fixture loading and simulated register-to-viewer handoff; it does not verify real cross-file navigation, backend persistence, or provider calls. The topology validation test sets underlying select values directly; shared selection widget interaction is tested separately. No screenshots are written by tests.

## Coverage

- `test_projects_revisions.py`: project lifecycle, unified overview, revision creation/activation/metadata, read-only behavior.
- `test_engineering_model.py`: topology validation/lifecycle and equipment inspection/editor tabs.
- `test_design_system.py`: shared CSS/JS consistency, selection, checkbox, hover, keyboard, reduced motion, async states, narrow viewport.
- `test_documents.py`: register, metadata, filters, coverage, page ranges, consent, bulk selection/cancellation, retry, preparation failure, read-only, narrow viewport and simulated viewer handoff.
- `test_document_viewer.py`: sidebar hierarchy, scoped search/counts, context preservation, page navigation, sidebar resizing, historical runs, re-extraction, progress, pagination, conditional ratings and evidence/ownership distinctions.

## Known regression

`test_no_duplicate_active_revision_card` is a strict expected failure: the current Projects prototype still has the duplicate Active Revision card that the supplied earlier acceptance test prohibited. The existing prototype was not modified by this QA update. Resolve the design discrepancy and remove the xfail marker once corrected. An unexpected pass is treated as a failure so the marker cannot become stale.

These are prototype regression tests, not production integration, security, or engineering-validation tests. Existing application tests remain separate.
