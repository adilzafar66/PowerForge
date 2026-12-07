"""The installed Phase 6R profile owns the only AI execution manifest."""

import json

import pytest

from powerforge_extraction.extraction_profile import KEY, STAGES, extraction_profile
from powerforge_extraction.profiles import read_profile, resolve_profile
from powerforge_shared.config import Settings


def test_profile_round_trips_and_rejects_pinned_manifest_drift():
    settings = Settings(_env_file=None, extraction_use_fake_provider=True)
    profile = resolve_profile(KEY, settings)
    assert profile.provider == "fake"
    assert profile.prompt_version == "attribute-engineering-v5"
    assert profile.stages == STAGES
    assert read_profile(json.loads(profile.model_dump_json())) == profile
    stored = profile.model_dump(mode="json")
    stored["manifest"]["stages"][0]["schema_hash"] = "0" * 64
    with pytest.raises(ValueError, match="resources"):
        read_profile(stored)
    assert extraction_profile(
        settings.model_copy(update={"extraction_max_calls": 2})
    ).identity_hash != (profile.identity_hash)


def test_condition_guidance_is_retained():
    profile = extraction_profile(Settings(_env_file=None))
    instructions = " ".join(profile.instructions_for(STAGES[1]).split())
    assert "when the reported or proposed value applies" in instructions
    assert "Otherwise return null." in instructions
    assert (
        "Keep equipment tags, source locations, table references, diagram callouts, "
        "evidence descriptions, and general explanatory notes out of condition."
    ) in instructions
    assert "Preserve distinct value-specific qualifications as reported" in instructions


@pytest.mark.parametrize(
    ("stage_index", "old_hash"),
    [
        (0, "9ea162b44cd2bc047c352aa1760b6d92b1df5268e2c3a29ec2a63a4e41afbe47"),
        (1, "3f49bd1f10beac5056ceaf574c19ca9bc3be850d1b376e0df8908a1a74df6ea2"),
    ],
)
def test_previous_source_eligibility_stage_pin_cannot_resume(stage_index, old_hash):
    profile = extraction_profile(Settings(_env_file=None))
    retired = profile.model_dump(mode="json")
    retired["manifest"]["stages"][stage_index]["prompt_hash"] = old_hash
    with pytest.raises(ValueError, match="Pinned extraction resources"):
        read_profile(retired)


def test_lossless_rendition_is_default_and_frozen_settings_remain_pinnable():
    settings = Settings(_env_file=None)
    default = extraction_profile(settings)
    frozen = extraction_profile(
        settings.model_copy(
            update={
                "extraction_lossless_image_rendition": False,
                "extraction_max_input_bytes": 2_000_000,
                "extraction_max_request_bytes": 4 * 1024**2,
            }
        )
    )
    assert default.image_rendition == "lossless-indexed-png-v1"
    assert default.max_input_bytes == 12 * 1024**2
    assert default.max_transport_bytes == 20 * 1024**2
    assert frozen.max_image_pixels == default.max_image_pixels == 20_000_000
    assert frozen.manifest == default.manifest
    assert frozen.identity_hash != default.identity_hash
    assert "image_rendition" not in frozen.model_dump(mode="json")
    assert read_profile(frozen.model_dump(mode="json")) == frozen
    assert read_profile(default.model_dump(mode="json")) == default


@pytest.mark.parametrize("version", [f"execution-profile-v{i}" for i in range(1, 7)])
def test_legacy_profile_versions_are_not_readable(version):
    with pytest.raises(ValueError, match="Unsupported pinned"):
        read_profile({"version": version})


@pytest.mark.parametrize(
    "key",
    [
        "infrastructure-fake-v1",
        "infrastructure-openai-v1",
        "engineering-openai-v1",
        "engineering-openai-text-v1",
        "engineering-test-v1",
        "engineering-test-text-v1",
        "tables-openai-v1",
        "tables-openai-text-v1",
        "tables-test-v1",
        "tables-test-text-v1",
        "engineering-openai-enriched-v1",
        "engineering-test-enriched-v1",
        "tables-openai-enriched-v1",
        "tables-test-enriched-v1",
    ],
)
def test_legacy_profile_keys_are_not_admitted(key):
    with pytest.raises(ValueError, match="Unknown extraction profile"):
        resolve_profile(key, Settings(_env_file=None))


def test_unsupported_model_and_invalid_policy_fail_early():
    from pydantic import ValidationError

    from powerforge_extraction.errors import ExtractionDisabled

    with pytest.raises(ValidationError):
        Settings(_env_file=None, extraction_attribute_reasoning_effort="high")
    with pytest.raises(ExtractionDisabled, match="unsupported"):
        extraction_profile(Settings(_env_file=None, extraction_model="unsupported-model"))
    profile = extraction_profile(Settings(_env_file=None))
    configuration = profile.model_dump(mode="json")
    configuration["model"] = "unsupported-model"
    with pytest.raises(ValidationError, match="Unsupported model"):
        read_profile(configuration)


def test_profiles_without_the_recognition_provider_contract_fail_closed():
    profile = extraction_profile(Settings(_env_file=None))
    pinned = profile.model_dump(mode="json")
    assert (
        pinned["manifest"]["stages"][0].pop("occurrence_identity_policy") == "response-ordinal-v1"
    )
    with pytest.raises(ValueError, match="Pinned extraction resources"):
        read_profile(pinned)


def test_retired_recognition_variant_manifest_cannot_execute():
    profile = extraction_profile(Settings(_env_file=None, extraction_use_fake_provider=True))
    assert "recognition_prompt_variant" not in profile.manifest
    assert "extraction_recognition_prompt_variant" not in Settings.model_fields
    retired = profile.model_dump(mode="json")
    retired["manifest"]["recognition_prompt_variant"] = "occurrence-evidence-v1"
    with pytest.raises(ValueError, match="Pinned extraction resources"):
        read_profile(retired)


def test_successor_resources_frozen_and_obsolete_stage_two_modes_rejected():
    from powerforge_extraction.extraction_profile import manifest
    from powerforge_extraction.recognition import instructions

    profile = extraction_profile(Settings(_env_file=None, extraction_external_enabled=True))
    assert profile.instructions_for(STAGES[0]) == instructions()
    recognition, identity = manifest()["stages"]
    assert recognition["prompt_hash"] == (
        "2ebc40f795101473bb32504a8fa5bbab45e51595aa2652dfba3b07e0e88a6519"
    )
    assert identity["version"] == "attribute-assertions-v1"
    assert identity["input_version"] == "attribute-page-image-v1"
    assert identity["request_digest_version"] == "responses-body-v1"
    assert (
        identity["prompt_hash"]
        == "e27d3993c3232d8fba6b7f589b7c9e6cb43161623de79160eb1ed6f7c8ee430b"
    )
    assert identity["transport_schema_hash"] == (
        "303e512a11819a80ad0cbc76d86321807371d403626a192929a255a2a79c0e38"
    )
    assert identity["publication_policy"] == "attribute-publication-v4"
    assert identity["source_support_policy"] == "attribute-source-support-v3"
    assert identity["admission_policy"] == "attribute-admission-v3"
    assert identity["unit_interpretation_version"] == "source-unit-interpretation-v4"
    for key in (
        "prompt_hash",
        "admission_policy",
        "unit_interpretation_version",
        "publication_policy",
        "registry_hash",
        "transport_schema_hash",
        "source_support_policy",
    ):
        stored = profile.model_dump(mode="json")
        stored["manifest"]["stages"][1][key] = "replaced"
        with pytest.raises(ValueError, match="Pinned extraction resources"):
            read_profile(stored)
    for mode in ("legacy-v7", "compact-assertions-v1", "server-owned-assertions-v1"):
        stored = profile.model_dump(mode="json")
        stored["manifest"]["attribute_output_version"] = mode
        with pytest.raises(ValueError, match="Pinned extraction resources"):
            read_profile(stored)
