import json

import investigation_d1
import pytest
from investigation_a import build_body, digest
from investigation_c import build

from powerforge_extraction.provider_body import encoded_body


def test_d1_preserves_c2_and_changes_only_reasoning(tmp_path, monkeypatch):
    c2 = build(build_body("A3", b"pinned"), "C2")
    raw = encoded_body(c2)
    manifest = {
        "requests": {
            "C2": {
                "body_sha256": digest(raw),
                "prompt_sha256": "prompt",
                "schema_sha256": "schema",
            }
        },
        "gold_sha256": "gold",
        "pdf": "schneider-panel-drawing.pdf",
        "pdf_page": 1,
        "pdf_sha256": "pdf",
        "image_sha256": "image",
    }
    (tmp_path / "c-preflight.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(investigation_d1, "HERE", tmp_path)
    monkeypatch.setattr(investigation_d1, "revised_gold", lambda: (None, None, "gold"))
    result = investigation_d1.prepare(raw, tmp_path)
    assert (tmp_path / "default.json").read_bytes() == raw
    explicit = json.loads((tmp_path / "medium.json").read_bytes())
    assert explicit.pop("reasoning") == {"effort": "medium"}
    assert explicit == c2
    assert result["initial_order"] == ["default", "medium", "medium", "default"]
    with pytest.raises(ValueError, match="differs"):
        investigation_d1.prepare(raw + b" ", tmp_path)


def test_d1_dispatch_has_only_four_unique_approved_slots():
    from live_b import trial_slots

    manifest = json.loads((investigation_d1.HERE / "d1-preflight.json").read_bytes())
    slots = list(trial_slots(manifest))
    assert len(dict(slots)) == 4
    assert [slot.rsplit("/", 1)[-1] for slot, _ in slots] == manifest["initial_order"]
    assert all(
        sha == manifest["arms"][slot.rsplit("/", 1)[-1]]["request_sha256"] for slot, sha in slots
    )
