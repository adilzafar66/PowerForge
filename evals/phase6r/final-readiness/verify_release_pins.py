"""Reproduce Milestone 1 pins with the production renderer and request encoder."""

import argparse
import json
import sys
from pathlib import Path

import PIL
import pymupdf

from powerforge_extraction.extraction_profile import extraction_profile
from powerforge_shared.config import Settings

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_directory", type=Path)
    args = parser.parse_args()

    sys.path.insert(0, str(HERE.parent / "stage2-e1"))
    from historical import DEFAULT_PROFILE, page_pin

    pins = json.loads((HERE / "milestone-1-pins.json").read_bytes())
    profile = extraction_profile(Settings(_env_file=None, extraction_max_attempts=1))
    assert profile.identity_hash == pins["isolated_profile"]["profile_sha256"]
    assert extraction_profile(Settings(_env_file=None)).identity_hash == pins[
        "repository_default_profile_sha256"
    ]
    assert DEFAULT_PROFILE.profile_hash == pins["renderer"]["processing_profile_sha256"]
    for case, frozen in pins["pages"].items():
        actual = page_pin(args.source_directory / frozen["source"], frozen["page"], profile)
        differences = sorted(key for key, value in actual.items() if frozen.get(key) != value)
        assert not differences, (case, differences)
        print(f"{case} PDF, analysis PNG, provider PNG and Stage 1 body exact")
    print(f"PyMuPDF {pymupdf.__version__}, Pillow {PIL.__version__}")
    print(f"Profile {profile.identity_hash}")


if __name__ == "__main__":
    main()
