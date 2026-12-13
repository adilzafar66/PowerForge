"""Freeze and compare the runtime resources from the two approved commits."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from copy import deepcopy
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARMS = {
    "A": "b08c70294077b6982f5db6afb7b712b7a0e850ac",
    "B": "9dd7bde3ef32ed69cceeca37c7d9a38c7c338c0b",
}
RUNTIME = ("packages", "services", "database", "pyproject.toml")
ALLOWED = {
    "packages/engineering-model/src/powerforge_engineering_model/extraction_descriptions.py",
    "packages/engineering-model/src/powerforge_engineering_model/registry_v1.py",
    "packages/extraction/src/powerforge_extraction/extraction_profile.py",
    "packages/extraction/src/powerforge_extraction/prompts/attribute_engineering.txt",
}


def archive(commit, target):
    target.mkdir()
    contents = subprocess.check_output(["git", "archive", commit, *RUNTIME])
    subprocess.run(["tar", "-xf", "-", "-C", target], input=contents, check=True)
    return target


def environment(export):
    paths = [
        *sorted(export.glob("packages/*/src")),
        *sorted(export.glob("services/*/src")),
        HERE.parent.parent.parent / "tests",
        HERE.parent / "f1a",
        HERE.parent / "f1b",
        HERE.parent / "f1b3",
        HERE.parent / "f1b5",
        HERE.parent / "f1c5",
    ]
    env = {key: value for key, value in os.environ.items() if not key.endswith("API_KEY")}
    env["PYTHONPATH"] = os.pathsep.join(map(str, paths))
    env["PF_E1_EXPORT"] = str(export)
    return env


def probe():
    from dataclasses import asdict

    from powerforge_engineering_model import REGISTRY
    from powerforge_extraction.extraction_profile import extraction_profile, identity_hash
    from powerforge_extraction.stage_contracts import (
        attribute_catalog_for_types,
        consolidated_catalog,
    )
    from powerforge_shared.config import Settings

    def without_notes(registry):
        for kind in registry["equipment_types"]:
            for attribute in kind["attributes"]:
                del attribute["notes"]
        return registry

    catalog = consolidated_catalog(
        attribute_catalog_for_types({e.key for e in REGISTRY.equipment_types})
    )
    profile = extraction_profile(Settings(_env_file=None, extraction_max_attempts=1))
    print(
        json.dumps(
            {
                "profile": profile.model_dump(mode="json"),
                "profile_sha256": profile.identity_hash,
                "registry_structure_sha256": identity_hash(
                    json.loads(json.dumps(without_notes(asdict(REGISTRY)), default=str))
                ),
                "notes_sha256": identity_hash(
                    {
                        (e.key.value): {a.key: a.notes for a in e.attributes}
                        for e in REGISTRY.equipment_types
                    }
                ),
                "guidance_sha256": identity_hash(catalog["equipment_extraction_guidance"]),
            },
            sort_keys=True,
        )
    )


def verify_arms(arms):
    a, b = (deepcopy(arms[arm]) for arm in ARMS)
    for row, versions in zip(
        (a, b),
        (
            (
                "attribute-engineering-v4",
                "registry-attribute-notes-v2",
                "equipment-extraction-guidance-v2",
            ),
            (
                "attribute-engineering-v5",
                "registry-attribute-notes-v4",
                "equipment-extraction-guidance-v3",
            ),
        ),
        strict=True,
    ):
        profile = row["profile"]
        manifest = profile["manifest"]
        stage = manifest["stages"][1]
        assert (
            profile["prompt_version"],
            manifest["attribute_descriptions"],
            stage["equipment_guidance_version"],
        ) == versions
    for row in (a, b):
        for key in ("commit", "profile_sha256", "notes_sha256", "guidance_sha256"):
            row.pop(key)
        profile = row["profile"]
        for key in ("prompt_version", "prompt_hash", "schema_hash"):
            profile.pop(key)
        manifest = profile["manifest"]
        for key in ("prompt_hash", "attribute_descriptions"):
            manifest.pop(key)
        for key in ("prompt_version", "prompt_hash", "registry_hash", "equipment_guidance_version"):
            manifest["stages"][1].pop(key)
    assert a == b, "The arms differ beyond their approved Stage 2 resources"


def main(output, rehearsal_output=None):
    changed = subprocess.check_output(
        ["git", "diff", "--name-only", *ARMS.values(), "--", *RUNTIME], text=True
    )
    assert set(changed.splitlines()) == ALLOWED
    arms = {}
    with tempfile.TemporaryDirectory(prefix="pf-e1-arms-") as directory:
        exports = {}
        for arm, commit in ARMS.items():
            export = archive(commit, Path(directory) / arm)
            exports[arm] = export
            env = environment(export)
            observed = subprocess.check_output(
                [sys.executable, str(Path(__file__).resolve()), "--probe"],
                cwd=export,
                env=env,
            )
            arms[arm] = json.loads(observed) | {"commit": commit}
        verify_arms(arms)
        if rehearsal_output:
            for arm, export in exports.items():
                env = environment(export) | {
                    "PF_E1_ARM_PROFILE": arms[arm]["profile_sha256"],
                    "PF_E1_RESULT": str(rehearsal_output / f"{arm}.json"),
                }
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "pytest",
                        "-o",
                        "pythonpath=",
                        "-p",
                        "conftest",
                        "-q",
                        str(HERE / "test_rehearsal.py"),
                    ],
                    cwd=export,
                    env=env,
                    check=True,
                )
            results = {
                arm: json.loads((rehearsal_output / f"{arm}.json").read_bytes()) for arm in ARMS
            }
            for key in (
                "recognition_body_sha256",
                "admitted_equipment_sha256",
                "attribute_body_without_instruction_resources_sha256",
            ):
                assert results["A"][key] == results["B"][key], key
            assert results["A"]["attribute_body_sha256"] != results["B"]["attribute_body_sha256"]
        output.write_text(json.dumps(arms, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--output", type=lambda path: Path(path).resolve())
    parser.add_argument("--rehearsal-output", type=lambda path: Path(path).resolve())
    args = parser.parse_args()
    if args.probe:
        probe()
    else:
        main(args.output, args.rehearsal_output)
