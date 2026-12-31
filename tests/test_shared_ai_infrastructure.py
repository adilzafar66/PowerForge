"""Shared AI imports, transport envelopes, and pricing independent of domain packages."""

import ast
import json
from decimal import Decimal
from pathlib import Path

import pytest

import powerforge_ai
from powerforge_ai.models.configuration import ModelConfiguration
from powerforge_ai.models.registry import load_model_registry
from powerforge_ai.models.usage import Usage
from powerforge_ai.serialization import read_response_json
from powerforge_ai.transport.errors import EnvelopeError
from powerforge_ai.transport.providers import adapter

AI_ROOT = Path(powerforge_ai.__file__).parent


def test_ai_is_independent_and_vendor_imports_are_confined_to_adapters():
    frameworks = {"boto3", "celery", "fastapi", "pymupdf", "PIL", "sqlalchemy"}
    vendor = {"httpx", "openai"}
    for path in AI_ROOT.rglob("*.py"):
        imports = (
            alias.name if isinstance(node, ast.Import) else node.module
            for node in ast.walk(ast.parse(path.read_text()))
            if isinstance(node, ast.Import) or isinstance(node, ast.ImportFrom) and node.level == 0
            for alias in node.names
        )
        for module in imports:
            root = module.split(".")[0]
            assert not root.startswith("powerforge_") or root == "powerforge_ai", (path, module)
            assert root not in frameworks, (path, module)
            if root in vendor:
                assert path.is_relative_to(AI_ROOT / "adapters" / "openai"), (path, module)


@pytest.mark.parametrize(
    ("package", "module"),
    [
        ("extraction", "powerforge_extraction"),
        ("document-classification", "powerforge_document_classification"),
    ],
)
def test_domains_use_the_shared_provider_boundary(package, module):
    package_root = Path(__file__).resolve().parents[1] / "packages" / package / "src" / module
    for path in package_root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                imports = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                imports = [node.module]
                if node.module == "powerforge_ai":
                    assert all(alias.name != "adapters" for alias in node.names), path
            else:
                continue
            for name in imports:
                assert name.split(".")[0] not in {"httpx", "openai"}, (path, name)
                assert not name.startswith("powerforge_ai.adapters"), (path, name)


def test_registry_configuration_and_cost_are_reusable_without_extraction_features():
    definition = load_model_registry()["openai"]["gpt-6.1-terra"]
    config = ModelConfiguration(
        provider="openai",
        model="gpt-6.1-terra",
        reasoning_effort="low",
        input_limit=300_000,
        max_output_tokens=300,
        timeout_seconds=60,
        definition={**definition, "capabilities": ["text"]},
    )
    assert config.reserve(1_000) == Decimal("0.0025")
    assert config.reserve(272_001) == Decimal("0.546252")
    assert Usage(100, 20, 50, 3).cost(config, 272_001) == Decimal("0.000537")


def test_adapter_parses_structured_output_without_a_domain_schema():
    openai = adapter("openai")
    payload = {"text": "Decision", "confidence": 0.8}
    response = {
        "model": "fixture",
        "status": "completed",
        "output": [
            {"type": "reasoning"},
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": json.dumps(payload)}],
            },
        ],
    }
    raw = json.dumps(response).encode()
    assert openai.payload(raw, "fixture") == payload
    with pytest.raises(EnvelopeError, match="unexpected_model"):
        openai.payload(raw, "other")


@pytest.mark.parametrize("raw", [b'{"a": 1, "a": 2}', b'{"a": NaN}'])
def test_provider_decoder_rejects_ambiguous_json(raw):
    with pytest.raises(ValueError):
        read_response_json(raw)
