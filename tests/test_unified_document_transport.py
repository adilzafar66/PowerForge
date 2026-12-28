from time import monotonic

import httpx
import pytest

from extraction_worker.openai_document_extraction import OpenAIDocumentExtraction
from powerforge_extraction.unified.provider import DispatchLeaseExpired
from powerforge_shared.config import Settings


def test_responses_transport_posts_exact_pinned_bytes_without_retries(monkeypatch):
    received = []

    def respond(request):
        received.append((request.url.path, request.read()))
        if request.url.path.endswith("/input_tokens"):
            return httpx.Response(200, json={"input_tokens": 900})
        return httpx.Response(200, content=b'{"status":"completed"}')

    real_client = httpx.Client

    def client(**options):
        transport = options.pop("transport")
        transport.close()
        assert options["follow_redirects"] is False
        assert options["trust_env"] is False
        return real_client(**options, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(httpx, "Client", client)
    provider = OpenAIDocumentExtraction(Settings(_env_file=None, openai_api_key="offline-fixture"))
    count_wire = b'{ "model": "gpt-6.1-terra" }'
    generation_wire = b'{"model":"gpt-6.1-terra", "max_output_tokens":32768}'
    assert provider.count(count_wire) == 900
    assert (
        provider.generate(generation_wire, deadline=monotonic() + 10) == b'{"status":"completed"}'
    )
    with pytest.raises(DispatchLeaseExpired):
        provider.generate(generation_wire, deadline=monotonic() - 1)
    assert received == [
        ("/v1/responses/input_tokens", count_wire),
        ("/v1/responses", generation_wire),
    ]
