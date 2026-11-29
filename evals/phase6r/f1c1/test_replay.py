import json
import os
from pathlib import Path

import pytest
from replay import HERE, digest, load, replay, verified_stage

from powerforge_engineering_model.registry import get_equipment_definition


def test_benchmark_covers_complete_registry_key_inventory():
    gold = load(HERE / "gold.json")
    for case in gold["cases"]:
        definitions = get_equipment_definition(case["registry_type"]).attributes
        assert set(case["attributes"]) == {item.key for item in definitions}
        for item in case["attributes"].values():
            if item["state"] != "NOT_ESTABLISHED":
                assert item["locator"]
    assert len({case["registry_type"] for case in gold["cases"]}) == 6


def test_changed_audit_bytes_fail_before_scoring(tmp_path):
    original = b'{"attributes":[],"raw_unmapped":[]}'
    (tmp_path / "A01.response").write_bytes(original + b" ")
    (tmp_path / "A01.json").write_text(json.dumps({"audit_sha256": digest(original)}))
    with pytest.raises(ValueError, match="Audit pin differs"):
        verified_stage(tmp_path, "A01", digest(original))


def test_frozen_baseline_keeps_missing_owner_and_unexecuted_pages_separate():
    result = load(HERE / "results.json")
    for name, sha in result["fixture_sha256"].items():
        assert digest((HERE / name).read_bytes()) == sha
    missing = result["cases"]["siemens-missed"]
    assert missing["counts"]["opportunities"] == 2
    assert missing["counts"]["correct"] == 0
    assert any(
        row["mapping_status"] == "MAPPED" and row["owner"] == "NO" for row in missing["assertions"]
    )
    assert result["groups"]["historical_end_to_end"]["opportunities"] == (
        result["groups"]["conditional_recognition"]["opportunities"] + 2
    )
    assert result["cases"]["ups"]["coverage"] == "STAGE2_NOT_RUN"
    assert result["cases"]["generator"]["coverage"] == "STAGE2_NOT_RUN"


def test_replay_against_restricted_export():
    root = os.environ.get("F1C_ARCHIVE")
    sources = os.environ.get("F1C_SOURCE_DIRS")
    if not root or not sources:
        pytest.skip("Requires the restricted historical export and original source directories")
    actual = replay(Path(root), [Path(p) for p in sources.split(os.pathsep)])
    assert actual == load(HERE / "results.json")
