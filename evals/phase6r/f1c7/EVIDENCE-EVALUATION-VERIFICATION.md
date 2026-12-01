# F1-C7 evidence evaluation verification

The three reported examples are three different kinds of evidence outcome. The original Schneider and STAMFORD F1-C6 rectangles miss their intended value rows. The ABB rectangle identifies the correct row and value, with the load header outside both rectangles. The checks found no coordinate transform defect on these three pages.

## Overlays on the exact F1-C6 analysis images

The offline renderer reproduced all three original PDF fingerprints and exact frozen PNG bytes in the same Linux renderer used for F1-C6. The retained Stage 2 request pins matched the settled ledger receipts. F1-C6 dispatch verified the image digest in the provider body. The overlay script also checked each retained provider output against its audit hash, then compared the original, admitted and published rectangles for the matching assertion. All five rectangles matched without modification.

Each overlay labels the assertion, value and retained condition. Red identifies provider locator 1 and purple identifies locator 2. Full-page renders and readable crops are stored locally in the private evaluation directory. Crops are taken after drawing the original rectangles in full-page coordinates.

- **F03 / attribute-10 — Schneider JGL36250, 65 kA at 240 V AC, UL 489.** The target row sits directly above the box. The box encloses the 35 kA at 480 V and 18 kA at 600 V rows. It leads a reviewer to the correct breaking-capacity block, but it is adjacent-row evidence for the specific claim. F1-C6 marked collective sufficiency false and did not flag incorrect occurrence localization.
- **F02 / attribute-61 — STAMFORD S1L2-J, 0.556 s open-circuit field time constant.** Locator 1 encloses the adjacent armature time constant, 0.004 s. Locator 2 correctly encloses the “Time Constants (Seconds)” header. The header establishes units but does not supply the intended row or value. The F1-C6 insufficiency and incorrect-localization flags are supported.
- **F01 / attribute-14 — ABB motor, 22.7 A at 100% rated load.** Locator 1 covers the full line-amperes row, including 22.7 A. Locator 2 overlaps its bottom edge and the area below it. Neither locator covers the 100% load header. The column can still be read from the visible surrounding table. This is a usable value locator with incomplete cited condition context. F1-C6 marked insufficiency without flagging incorrect localization.

[Schneider detail](../../extraction/private/f1c6/f1c7-overlay-review/F03-detail.png) · [STAMFORD detail](../../extraction/private/f1c6/f1c7-overlay-review/F02-detail.png) · [ABB detail](../../extraction/private/f1c6/f1c7-overlay-review/F01-detail.png)

## Coordinate and identity verification

- **API and viewer.** The API checks that the evidence points to the pinned page image, verifies the object bytes, and returns the stored region and image dimensions. The viewer uses the image aspect ratio to size the canvas, fills that same canvas with the signed image, and places the selected rectangle using CSS percentages from the upright top-left origin. No PDF point conversion, rotation, or letterbox offset occurs in this evidence view. The overlay multiplies the stored fractions by the pinned width and height. It draws all locators together for review. The frontend shows the selected fragment individually. [API](../../../services/api/src/powerforge_api/services/extraction_publication.py) · [Viewer](../../../apps/web/src/components/document-viewer.tsx)
- **Browser check.** In headless Chrome, the actual viewer's region style function and an image/overlay layout matching the viewer produced **15 matching bounds** across five rectangles at 512, 1024 and 1536 CSS pixel widths. The largest edge difference from the scaled raster coordinates was **0.028 CSS pixels**. This was an isolated geometry fixture, not a rerun of the operator's live Documents session.
- **PDF geometry.** All three retained PDF pages have rotation 0 and a crop origin of (0, 0). The analysis dimensions are 1395 × 2414 (F03), 1700 × 2200 (F02) and 2200 × 1700 (F01). Native PDF points, after normalization by upright page size, agree with the pinned image coordinate frame to raster discretization. F03 has a slight aspect rounding from PDF points to integer raster dimensions. It cannot account for the adjacent-row offsets. The direct raster overlays avoid using a PDF text extraction tolerance to decide the visual verdict.
- **Assertion identity pitfall.** A candidate's publication ordinal is not the provider assertion ordinal. Publication enumerates surviving candidates separately, so filtering by numeric candidate ordinal can select a neighboring claim. For example, F03 assertion 10, F02 assertion 61 and F01 assertion 14 have candidate ordinals 9, 60 and 12 respectively. Join by exact assertion local reference and then candidate UUID. This investigation caught that lookup error in a preliminary manual query. The retained rectangles and the earlier F1-C7 probe are keyed to the admitted assertion, so this is not evidence of a historical scoring or publication defect.

## Evaluation criteria

The F1-C6 metrics distinguish occurrence localization from sufficient evidence but do not separately report how useful a nearby or partial locator is for navigation. A binary sufficiency failure can therefore describe several materially different outcomes. ABB is the clearest example. Its row and value are readable in the region, but the header establishing the rated-load condition is outside. The prior decision is consistent with strict collective sufficiency. It should not be described as a wrong bounding box.

For the next evaluation protocol, record these independently:

1. **Region target.** Right source row or feature, adjacent row, wrong area, or unresolved.
2. **Value coverage.** Complete, readable with minor clipping, or absent/ambiguous. A readable clipped glyph is different from a rectangle selecting another row's number. Apply visual review to boundary cases and preserve the exact original region.
3. **Context coverage.** Complete across the submitted fragments, recoverable from the immediate visible table context, or missing/ambiguous. Report navigation usefulness separately from whether the submitted fragments alone establish the full claim.
4. **Mechanical corroboration.** A separate outcome under the bounded source-reading rules. All three retained claims were mechanically UNVERIFIED. That does not determine whether the plotted regions are useful or whether the extracted value is correct.

No coordinate defect or mistaken historical claim selection was demonstrated for these three assertions. The review found a reporting limitation in how broad sufficiency failures were summarized and a lookup mistake that would select a different claim if repeated. Preserve the current metrics and thresholds. Use visually reviewed, hash-bound overlays to validate any revised scoring protocol before interpreting recovery rates. Separate true adjacent-row cases from minor clipping and header omissions.

## PDF-rendered versus direct PNG input

The same production renderer was applied to each pinned image as a new PNG upload. All three PNG analysis outputs had **identical decoded RGB pixels and dimensions** to the original pinned rasters. All three had different PNG byte encodings and no native PDF text. Exact-pixel PNG upload therefore leaves the normalized visual coordinate system unchanged in these cases. It can change source preparation metadata and available corroboration readings. Stage 2 still receives image source content with separate recognition and registry context.

The independently rendered 1250-pixel previews in the private corpus were not the pinned rasters. Their analysis dimensions were 723 × 1250 (Schneider), 966 × 1250 (STAMFORD) and 1250 × 966 (ABB). Different raster size, cropping, rotation, or a fresh model response can change the localization a run produces. The controlled comparison did not replay a provider call and does not establish why the manually observed runs differed. Matching their run ID, assertion reference, original analysis hash and region would distinguish a fresh better locator from a display discrepancy.

## Reproduction and review gate

Use the same Linux renderer and original frozen pages to reproduce the pinned PNGs. Put the three hash-matching images in the private directory as F03-pinned.png, F02-pinned.png and F01-pinned.png. Run:

```sh
out=evals/extraction/private/f1c6/f1c7-overlay-review
.venv/bin/python evals/phase6r/f1c7/render_evidence_overlays.py \
  evals/extraction/private/f1c6/live "$out" "$out" >"$out/region-pins.json"
```

The script reads the dispatch ledger in read-only mode and checks the frozen matrix, image hash, audit, assertion reference, and publication identity. All annotated images remain outside version control. F1-C6 scores and retained artifacts were preserved. This offline review made no paid calls or production changes and implemented no evidence resolver.
