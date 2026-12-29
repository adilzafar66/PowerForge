"""Raw Responses transport for the frozen document requests."""

import httpx

from powerforge_extraction.response_diagnostics import read_response_json
from powerforge_extraction.stage_contracts import MAX_RESPONSE_BYTES
from powerforge_extraction.unified.provider import require_dispatch_window


class OpenAIDocumentExtraction:
    def __init__(self, settings):
        self.key = settings.openai_api_key
        self.timeout = settings.extraction_timeout_seconds

    def _post(self, path, wire, *, deadline=None):
        def check_lease(_request):
            require_dispatch_window(deadline)

        with httpx.Client(
            base_url="https://api.openai.com/v1/",
            timeout=self.timeout,
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
            transport=httpx.HTTPTransport(retries=0),
            follow_redirects=False,
            trust_env=False,
            event_hooks={"request": [check_lease]} if deadline is not None else None,
        ) as client:
            with client.stream("POST", path, content=wire) as response:
                response.raise_for_status()
                raw = bytearray()
                for chunk in response.iter_bytes():
                    if len(raw) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise ValueError("Provider response exceeds the fixed audit bound")
                    raw.extend(chunk)
        return bytes(raw)

    def count(self, wire):
        return read_response_json(self._post("responses/input_tokens", wire))["input_tokens"]

    def generate(self, wire, *, deadline):
        return self._post("responses", wire, deadline=deadline)


class FakeDocumentExtraction:
    """Safe worker smoke test when fake processing is explicitly configured."""

    def count(self, wire):
        return 128

    def generate(self, wire, *, deadline):
        from powerforge_extraction.identities import canonical_json
        from powerforge_extraction.unified.profile import PROFILE

        require_dispatch_window(deadline)
        result = {"equipment": [], "unresolved": []}
        fmt = read_response_json(wire)["text"]["format"]
        if fmt["name"] == "multi_page_attribute_trial":
            result = {"assertions": []}
        elif fmt["name"] == "multi_page_equipment_batch":
            owners = fmt["schema"]["properties"]["equipment"]["items"]["properties"]
            result = {
                "equipment": [
                    {"equipment_id": owner, "assertions": []}
                    for owner in owners["equipment_id"]["enum"]
                ]
            }
        return canonical_json(
            {
                "model": PROFILE.model,
                "status": "completed",
                "usage": {"input_tokens": 128, "output_tokens": 10},
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": canonical_json(result)}],
                    }
                ],
            }
        ).encode()
