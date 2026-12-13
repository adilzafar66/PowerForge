"""Freeze metadata for the reviewed holdout. Keep values, tags and regions private."""

import argparse
import json
from pathlib import Path

from historical import checked_stage_one_profile, digest, page_pin, read

HERE = Path(__file__).resolve().parent


def freeze(annotations, source_dir):
    profile = checked_stage_one_profile()
    cases = read(annotations)["pages"]
    historical = read(HERE / "historical-pages.json")
    prior_rasters = {row["analysis_png_sha256"] for row in historical["pages"]}
    rows = []
    for case, marks in cases.items():
        source = page_pin(source_dir / marks["pdf"], marks["page"], profile)
        assert source["pdf_sha256"] == marks["pdf_sha256"]
        assert source["analysis_png_sha256"] not in prior_rasters
        prior_rasters.add(source["analysis_png_sha256"])
        rows.append(
            {
                "id": case,
                "pdf": marks["pdf"],
                **source,
                "owner_anchors": len(marks["owners"]),
                "attribute_opportunities": len(marks["opportunities"]),
                "arm_order": ["B", "A"] if len(rows) % 2 == 0 else ["A", "B"],
                "recognition_plan": "FRESH_SHARED_STAGE_1",
                "sharing": "REQUIRES_EXPLICIT_E2_AUTHORIZATION",
            }
        )
    assert len(rows) == 8
    return {
        "state": "OFFLINE_FROZEN_FOR_REVIEW",
        "annotation_sha256": digest(annotations.read_bytes()),
        "renderer": historical["renderer"],
        "pages": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("annotations", type=Path)
    parser.add_argument("source_dir", type=Path)
    args = parser.parse_args()
    print(json.dumps(freeze(args.annotations, args.source_dir), indent=2, sort_keys=True))
