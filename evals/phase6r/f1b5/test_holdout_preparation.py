"""Verify all approved holdout images against actual production preparation before dispatch."""

import json
import os
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

import pytest
from test_offline import STAGE1, admit, prepare

from extraction_worker.tesseract import TesseractProvider
from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.orchestration import ExtractionCoordinator
from powerforge_extraction.stage_execution import validate_plan
from powerforge_shared.config import get_settings
from test_extraction_operations import advance, new_source
from test_extraction_operations import operation_context as operation_context

HERE = Path(__file__).resolve().parent


@pytest.mark.integration
def test_holdout_production_prepare_and_image_pins(operation_context):
    given = os.getenv("F1_B5_HOLDOUT_DIR")
    if not given:
        pytest.skip("Set local authorized holdout directory")
    root = Path(given)
    manifest = json.loads((HERE / "holdout-preflight.json").read_bytes())
    ctx = operation_context
    settings = ctx["settings"]
    settings.extraction_use_fake_provider = False
    settings.openai_api_key = "offline-only"
    settings.extraction_max_attempts = 1
    settings.extraction_attribute_prompt_variant = "core-catalog-v1"
    settings.extraction_attribute_output_version = "server-owned-assertions-v1"
    engine_settings = get_settings()
    engine = TesseractProvider(
        engine_settings.enrichment_tesseract_binary,
        engine_settings.enrichment_tessdata_directory,
    )
    settings.enrichment_ocr_configuration = json.dumps(
        {
            "identity": engine.identity.model_dump(mode="json"),
            "settings": engine.settings.model_dump(mode="json"),
        }
    )
    profile = extraction_profile(settings)
    assert profile.identity_hash == manifest["profile_sha256"]
    files = defaultdict(list)
    for row in manifest["pages"]:
        files[row["pdf"]].append(row)
    for filename, pages in files.items():
        original = (root / filename).read_bytes()
        assert all(sha256(original).hexdigest() == row["pdf_sha256"] for row in pages)
        uploaded = new_source(ctx, filename, original)
        for row in pages:
            selected = {**uploaded, "pages": [row["page"]]}
            prepare(ctx, selected, engine)
            operation, run_id, units = admit(ctx, selected)
            with ctx["factory"].begin() as session:
                unit = session.get(ExtractionWorkUnit, units[STAGE1])
                snapshot = validate_plan(session, unit, profile)
                assert snapshot.image.sha256 == row["image_sha256"], row["id"]
                ExtractionCoordinator(session, settings).cancel(run_id)
            advance(ctx, operation)
            print(row["id"], "production image pin verified", flush=True)
