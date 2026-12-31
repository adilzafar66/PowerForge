from decimal import Decimal

import pytest

from powerforge_ai.models.registry import REGISTRY_PATH
from powerforge_ai.models.usage import Usage
from powerforge_extraction.configuration.stage_models import (
    ATTRIBUTES,
    RECOGNITION,
    baseline_stage,
    effective_stages,
    pinned_stage,
)
from powerforge_extraction.errors import ExtractionError
from powerforge_extraction.orchestration.launch import transport_policy
from powerforge_shared.config import Settings


def test_default_and_mixed_stage_configuration():
    defaults = Settings(_env_file=None)
    assert effective_stages(defaults) == {
        stage: baseline_stage(stage) for stage in (RECOGNITION, ATTRIBUTES)
    }
    settings = defaults.model_copy(
        update={
            "extraction_stage2_model": "gpt-6-luna",
            "extraction_stage2_reasoning_effort": "high",
            "extraction_stage2_max_output_tokens": 16384,
            "extraction_stage2_timeout_seconds": 140,
        }
    )
    stages = effective_stages(settings)
    assert stages[RECOGNITION] == baseline_stage(RECOGNITION)
    luna = stages[ATTRIBUTES]
    assert (luna.model, luna.reasoning_effort, luna.max_output_tokens, luna.timeout_seconds) == (
        "gpt-6-luna",
        "high",
        16384,
        140,
    )
    assert luna.reserve(500) == Decimal("0.008242")
    assert Usage(100, 20, 50, 3).cost(luna, 500) == Decimal("0.0000332")
    assert luna.definition.rates(272000) == tuple(map(Decimal, ("0.1", "0.01", "0.5")))
    assert luna.definition.rates(272001) == tuple(map(Decimal, ("0.2", "0.02", "0.75")))


def test_extraction_limit_environment_keeps_authorized_transport_shape(monkeypatch):
    monkeypatch.setenv("EXTRACTION_MAX_IMAGES", "321")
    monkeypatch.setenv("EXTRACTION_REQUESTS_PER_MINUTE", "2345")
    monkeypatch.setenv("EXTRACTION_TOKENS_PER_MINUTE", "678901")

    transport = transport_policy(Settings(_env_file=None))
    assert transport["limits"]["max_images"] == 321
    assert transport["requests_per_minute"] == 2345
    assert transport["tokens_per_minute"] == 678901


@pytest.mark.parametrize(
    "edit",
    [
        {"extraction_stage1_provider": "google"},
        {"extraction_stage2_model": "unknown"},
        {"extraction_stage2_reasoning_effort": "ultra"},
        {"extraction_stage2_max_output_tokens": 128001},
        {"extraction_stage1_timeout_seconds": 301},
    ],
)
def test_reject_invalid_stage_before_use(edit):
    with pytest.raises(ExtractionError, match="Invalid extraction model configuration"):
        effective_stages(Settings(_env_file=None).model_copy(update=edit))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"original_detail", ', ""),
        ('input_per_million = "1"\n', ""),
        ("context_window = 1050000", "context_window = 200000"),
        ('cached_input_per_million = "0.05"', 'cached_input_per_million = "2"'),
    ],
)
def test_reject_invalid_model_definitions(tmp_path, old, new):
    path = tmp_path / "models.toml"
    path.write_text(REGISTRY_PATH.read_text().replace(old, new))
    with pytest.raises(ExtractionError, match="Invalid extraction model configuration"):
        effective_stages(Settings(_env_file=None, extraction_model_registry=str(path)))


def test_new_compatible_openai_model_only_needs_registry_entry(tmp_path):
    path = tmp_path / "models.toml"
    text = REGISTRY_PATH.read_text()
    _, luna = text.split('[openai."gpt-6-luna"]', 1)
    path.write_text(text + '\n[openai."fixture-compatible-model"]' + luna)
    settings = Settings(
        _env_file=None,
        extraction_model_registry=str(path),
        extraction_stage2_model="fixture-compatible-model",
        extraction_stage2_reasoning_effort="high",
    )
    selected = effective_stages(settings)[ATTRIBUTES]
    assert selected.model == "fixture-compatible-model"
    assert selected.reserve(500) == Decimal("0.016434")


def test_historical_policy_and_snapshot_fingerprint():
    terra = baseline_stage(RECOGNITION)
    previous = {
        "provider": "openai",
        "transport": transport_policy(Settings(_env_file=None)),
        "pricing": {
            "basis": terra.definition.pricing_basis,
            "input_per_million": "1",
            "cached_input_per_million": "0.05",
            "output_per_million": "5",
        },
    }
    assert pinned_stage(previous, RECOGNITION) == terra
    snapshot = {
        "configuration": terra.model_dump(mode="json"),
        "fingerprint": terra.fingerprint,
    }
    assert pinned_stage({"stages": {RECOGNITION: snapshot}}, RECOGNITION) == terra
    snapshot["configuration"]["reasoning_effort"] = "high"
    with pytest.raises(ValueError, match="fingerprint"):
        pinned_stage({"stages": {RECOGNITION: snapshot}}, RECOGNITION)
