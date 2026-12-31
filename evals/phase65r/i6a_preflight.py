"""Build production Stage 1 requests locally and emit only binding and capacity metadata."""

import argparse
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pymupdf

from powerforge_extraction.configuration.profile import PROFILE
from powerforge_extraction.configuration.stage_models import (
    RECOGNITION,
    baseline_stage,
)
from powerforge_extraction.orchestration.launch import limits
from powerforge_extraction.orchestration.requests import build_recognition_request
from powerforge_extraction.sources.document import (
    SourceBinding,
    digest,
    prepare_source,
)
from powerforge_shared.config import Settings


def preview(path: Path, settings: Settings) -> dict:
    if path.stat().st_size > settings.extraction_max_document_bytes:
        raise ValueError(f"{path.name} exceeds the production source byte limit")
    raw = path.read_bytes()
    source_hash = digest(raw)
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        pages = len(pdf)

    def identifier(role: str) -> str:
        return str(uuid5(NAMESPACE_URL, f"powerforge-i6a:{source_hash}:{role}"))

    binding = SourceBinding(
        project_id=identifier("project"),
        revision_id=identifier("revision"),
        revision_document_id=identifier("document"),
        processing_run_id=identifier("processing"),
        source_sha256=source_hash,
        page_ids=tuple(identifier(f"page-{page}") for page in range(1, pages + 1)),
    )
    source = prepare_source(raw, binding)
    request = build_recognition_request(source, limits=limits(settings))
    return {
        "filename": path.name,
        "source_sha256": source_hash,
        "pages": pages,
        "image_only_pages": sum(not page.native_text.strip() for page in source.pages),
        "largest_image_pixels": max(page.width * page.height for page in source.pages),
        "generation_bytes": len(request.wire),
        "generation_sha256": request.body_sha256,
        "count_sha256": request.count_sha256,
        "maximum_generation_reservation_usd": str(
            baseline_stage(RECOGNITION).reserve(PROFILE.recognition_input_limit)
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", nargs="+", type=Path)
    args = parser.parse_args()
    settings = Settings(_env_file=None)
    print(
        json.dumps(
            {
                "profile_fingerprint": PROFILE.fingerprint,
                "documents": [preview(path, settings) for path in args.pdf],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
