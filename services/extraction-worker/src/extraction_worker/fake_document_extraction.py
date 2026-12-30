"""Offline provider for the qualified extraction envelope."""

from powerforge_extraction.response_diagnostics import read_response_json
from powerforge_extraction.unified.provider import require_dispatch_window


class FakeDocumentExtraction:
    """Safe worker smoke test when fake processing is explicitly configured."""

    def __init__(self, config):
        self.model = config.model

    def count(self, wire):
        return 128

    def generate(self, wire, *, deadline):
        from powerforge_extraction.identities import canonical_json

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
                "model": self.model,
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
