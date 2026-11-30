"""Rebuild G1 request measurements from the restricted P2 source archive."""

import json
import sys
from pathlib import Path

import pymupdf
from inventory import admit_inventory, page_request, recognition_body
from preflight import digest, encoded, frozen_sources


def describe(request):
    wire = encoded(request)
    return {"bytes": len(wire), "body_sha256": digest(wire)}


def measure(private, archive, source_dirs):
    gold, cases, images, sources, _ = frozen_sources(private, archive, source_dirs)
    output = {"benchmark_sha256": digest(gold), "workloads": {}}
    for name in ("Simson", "Schneider", "Siemens"):
        case = cases[name]
        pages = case["pages"]
        pdf = sources[pages[0]]["pdf"]
        path = next(folder / pdf for folder in source_dirs if (folder / pdf).is_file())
        with pymupdf.open(path) as document:
            if any(sources[page]["pdf"] != pdf for page in pages) or [
                sources[page]["page"] for page in pages
            ] != list(range(1, document.page_count + 1)):
                raise ValueError("Benchmark scope must include every page of one supplied PDF")
        manifest = {page: sources[page]["image_sha256"] for page in pages}
        subjects = [
            {
                "type": typ,
                "tag": tag,
                "relevant_pages": related,
                "tag_locations": [],
                "type_locations": [],
            }
            for _, typ, tag, related in case["subjects"]
        ]
        inventory = admit_inventory({"equipment": subjects}, manifest)
        output["workloads"][name] = {
            "pages": {page: sources[page] for page in pages},
            "global_stage1": describe(recognition_body(pages, images, global_scope=True)),
            "page_stage1": {
                page: describe(recognition_body([page], images, global_scope=False))
                for page in pages
            },
            "stage2_sizing_only": {
                page: describe(page_request(inventory, page, images[page])[1]) for page in pages
            },
        }
    return output


if __name__ == "__main__":
    private, archive, *source_dirs = map(Path, sys.argv[1:])
    print(json.dumps(measure(private, archive, source_dirs), indent=2))
