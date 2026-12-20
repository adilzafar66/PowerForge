"""The score entry point re-reads and verifies replay inputs before normalization."""

from copy import deepcopy

import pymupdf
import pytest
from evals.phase65r.hybrid_investigation import _verified_replay, aggregate, blind_replay
from evals.phase65r.ledger import publish
from evals.phase65r.requests import sha
from evals.phase65r.stage4_contract import admit_provider_response

from powerforge_extraction.identities import canonical_json, identity_hash


@pytest.fixture
def archived_correction(tmp_path):
    text = "3 Phase Ratings (0.8 power factor)"
    with pymupdf.open() as pdf:
        for _ in range(2):
            page = pdf.new_page(width=400, height=200)
            page.insert_text((40, 30), text)
        original = pdf.tobytes()
    source = tmp_path / "source.pdf"
    source.write_bytes(original)
    occurrence = {
        "subject_id": "generator",
        "equipment_type": "SYNCHRONOUS_GENERATOR",
        "model": None,
        "tag": None,
        "distinguishing_identity": "Test generator",
    }
    owner = {
        "local_ref": occurrence["subject_id"],
        "registry_type": occurrence["equipment_type"],
        **{key: occurrence[key] for key in ("model", "tag", "distinguishing_identity")},
    }
    box = {"x": "0.04", "y": "0.05", "width": "0.9", "height": "0.2"}
    assertion = {
        "attribute_key": "rated_power_factor",
        "owner_refs": ["generator"],
        "owner_mode": "INDIVIDUAL",
        "disposition": "SPECIFIED",
        "origin": "EXTRACTED",
        "proposal": {"value": "0.8", "unit": None},
        "source": {"kind": "LITERAL", "expression": text},
        "condition": None,
        "rationale": None,
        "inputs": [],
        "evidence": [{"page": 1, "region": box, "whole_page_basis": None}],
    }
    previews = tmp_path / "stage4-previews"
    previews.mkdir()
    archive = tmp_path / "stage4-archive"
    generation = archive / "generations/01"
    settlement = generation / "settlement"
    settlement.mkdir(parents=True)
    body = {
        "model": "gpt-6-luna",
        "input": [
            {
                "content": [
                    {"text": canonical_json({"upstream": {"equipment": [owner]}})},
                    {"text": "Original PDF page 1 of 2."},
                    {"type": "input_image"},
                    {"text": "Original PDF page 2 of 2."},
                    {"type": "input_image"},
                ]
            }
        ],
    }
    body_file = previews / "request-01.json"
    publish(body_file, body)
    digest = sha(body_file.read_bytes())
    request = {"body_sha256": digest, "original_pages": [1, 2], "occurrence": occurrence}
    publish(
        previews / "manifest.json",
        {
            "requests": [request],
            "source_sha256": sha(original),
            "request_batch_identity": identity_hash([request]),
        },
    )
    response = {
        "model": "gpt-6-luna",
        "status": "completed",
        "output": [
            {
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [
                    {"type": "output_text", "text": canonical_json({"assertions": [assertion]})}
                ],
            }
        ],
    }
    response_file = generation / "provider-response.bin"
    publish(response_file, response)
    publish(
        generation / "attempt.json",
        {"request_body_sha256": digest, "response_sha256": sha(response_file.read_bytes())},
    )
    receipt = settlement / "receipt.json"
    publish(receipt, {"request_identity": digest, "response": response})
    admission = admit_provider_response(response, "gpt-6-luna", occurrence, {1, 2})
    publish(
        settlement / "admission.json",
        admission | {"request_identity": digest, "receipt_sha256": sha(receipt.read_bytes())},
    )
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    publish(
        legacy / "manifest.json",
        {
            "requests": [],
            "source_sha256": sha(original),
            "request_batch_identity": identity_hash([]),
        },
    )
    trials = {
        "H.3B": {"previews": legacy, "archive": legacy},
        "H.3C": {"previews": previews, "archive": archive},
    }
    return source, trials, body_file, response_file


@pytest.mark.parametrize(
    ("key", "replacement"),
    [
        ("source_sha256", "wrong document"),
        ("request_identity", "wrong request"),
        ("response_identity", "wrong response"),
        ("output_sha256", "wrong output"),
        ("occurrence_identity", "wrong occurrence"),
        ("assertion_identity", "wrong assertion"),
        ("index", 1),
        ("page", 2),
        ("citation_path", ["evidence", 1]),
        ("citation_region", {"x": "0.9"}),
        ("witness_region", {"x": "0.9"}),
        ("reading_refs", ["unrelated source reading"]),
        ("canonical_value", {"value": "0.9", "value_type": "NUMBER", "unit": None}),
        ("duplicate", None),
        ("missing", None),
    ],
)
def test_aggregate_rejects_modified_correction_before_scoring(
    archived_correction, key, replacement
):
    pdf, trials, _, _ = archived_correction
    replay = blind_replay(pdf.read_bytes(), trials)
    corrections = replay["runs"]["H.3C"][0]["normalization"]
    assert len(corrections) == 1
    assert corrections[0]["canonical_value"]["value"] == "0.8"
    if key == "duplicate":
        corrections.append(deepcopy(corrections[0]))
    elif key == "missing":
        corrections.clear()
    else:
        corrections[0][key] = replacement
    # Deliberately omit benchmark files. The integrity guard must run before
    # a reference can be loaded or an engineering score can be increased.
    with pytest.raises(ValueError, match="independently rebuilt"):
        aggregate(replay, {"pdf": pdf}, trials)


def test_verified_replay_recomputes_proof_and_ignores_only_timings(archived_correction):
    pdf, trials, _, _ = archived_correction
    original = pdf.read_bytes()
    replay = blind_replay(original, trials)
    replay["timings"] = {}
    replay["runs"]["H.3C"][0]["duration"] = [0, 0]
    rebuilt = _verified_replay(replay, original, trials)
    assert rebuilt is not replay
    assert rebuilt["runs"]["H.3C"][0]["normalization"] == replay["runs"]["H.3C"][0]["normalization"]


@pytest.mark.parametrize("artifact", [0, 2, 3])
def test_scoring_checks_source_and_archives_again(archived_correction, artifact):
    pdf, trials, _, _ = archived_correction
    replay = blind_replay(pdf.read_bytes(), trials)
    changed = archived_correction[artifact]
    changed.write_bytes(changed.read_bytes() + b" ")
    with pytest.raises(ValueError, match="Archive differs|settled response"):
        aggregate(replay, {"pdf": pdf}, trials)
