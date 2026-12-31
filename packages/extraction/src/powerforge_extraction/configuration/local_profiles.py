"""Read the pinned profiles for standalone source preparation and layout."""

import json

from powerforge_extraction.evidence.layout_profile import SourceLayoutProfile
from powerforge_extraction.sources.preparation_profile import PreparationProfile

LocalSourceProfile = SourceLayoutProfile | PreparationProfile


def read_profile(configuration: dict) -> LocalSourceProfile:
    version = configuration.get("version")
    if version == "source-layout-profile-v1":
        return SourceLayoutProfile.model_validate_json(json.dumps(configuration))
    if version == "source-preparation-profile-v1":
        return PreparationProfile.model_validate_json(json.dumps(configuration))
    raise ValueError("Unsupported pinned execution profile version")
