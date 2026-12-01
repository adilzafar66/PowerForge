"""Opt-in matched offline request sizing against the pre-cutover revision."""

import json
import os
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

import pymupdf
import pytest
from sqlalchemy.engine import make_url

from powerforge_extraction.execution import execute_unit
from powerforge_extraction.provider_body import encoded_body, responses_body
from powerforge_extraction.stage_execution import FakeExtractionProvider
from test_extraction_operations import admitted_page, new_source
from test_extraction_operations import operation_context as operation_context

pytestmark = pytest.mark.integration


def test_stage2_cutover_request_sizes(request):
    corpus_path = os.getenv("F1C5D_SIZING_CORPUS")
    output_path = os.getenv("F1C5D_SIZING_OUTPUT")
    if not corpus_path or not output_path:
        pytest.skip("Closed, local corpus and result path are required for matched request sizing")
    url = make_url(os.environ["DATABASE_URL"])
    assert url.host == "127.0.0.1" and url.database in {"f1c5d_sizing_prior", "f1c5d_sizing_new"}
    ctx = request.getfixturevalue("operation_context")
    results = {}
    for name in ("delta-transformer-drawing", "schneider-panel-drawing", "siemens-panel-drawing"):
        document = Path(corpus_path, f"{name}.pdf").read_bytes()
        with pymupdf.open(stream=document, filetype="pdf") as pdf, pymupdf.open() as first:
            first.insert_pdf(pdf, from_page=0, to_page=0)
            single_page = first.tobytes()
        start = perf_counter()
        source = new_source(ctx, f"{name}.pdf", single_page)
        _, _, stages = admitted_page(ctx, source)
        row = {
            "document_sha256": sha256(document).hexdigest(),
            "page_number": 1,
            "local_processing_and_admission_ms": round((perf_counter() - start) * 1000, 1),
        }

        def capture(wire, row=row):
            if wire.stage == "ATTRIBUTE_EXTRACTION":
                start = perf_counter()
                body = encoded_body(responses_body(wire, wire.response_model))
                row.update(
                    image_sha256=sha256(wire.image).hexdigest(),
                    body_bytes=len(body),
                    image_bytes=len(wire.image),
                    context_bytes=len(wire.text.encode()),
                    assembly_ms=round((perf_counter() - start) * 1000, 2),
                    input_version=wire.input_version,
                )
            return FakeExtractionProvider("success").execute(wire)

        for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
            assert execute_unit(
                stages[stage],
                ctx["factory"],
                ctx["storage"],
                ctx["settings"],
                lambda _: SimpleNamespace(execute=capture),
            )
        assert "body_bytes" in row, f"{name} failed to reach Stage 2"
        results[name] = row
    Path(output_path).write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
