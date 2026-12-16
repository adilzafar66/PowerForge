"""The installed Phase 6R profile owns the only AI execution manifest."""

import json
from pathlib import Path

import pytest

from powerforge_extraction.extraction_profile import KEY, STAGES, extraction_profile
from powerforge_extraction.identities import content_hash, identity_hash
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


def test_stage_two_prompt_v4_profile_cannot_resume():
    profile = extraction_profile(Settings(_env_file=None))
    retired = profile.model_dump(mode="json")
    retired["prompt_version"] = "attribute-engineering-v4"
    retired["prompt_hash"] = retired["manifest"]["prompt_hash"] = (
        "cc5afdb36d6c2606670fd05526a35c2b820aec4db508c2cf071a36b49f35f818"
    )
    retired["manifest"]["stages"][1].update(
        prompt_version="attribute-engineering-v4",
        prompt_hash="3f49bd1f10beac5056ceaf574c19ca9bc3be850d1b376e0df8908a1a74df6ea2",
    )
    retired["schema_hash"] = identity_hash(retired["manifest"]["stages"])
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


def test_recognition_instructions_and_previous_catalog_pin():
    from powerforge_extraction.recognition import recognition_catalog_text

    profile = extraction_profile(Settings(_env_file=None))
    instructions = profile.instructions_for(STAGES[0])
    catalog = recognition_catalog_text()
    assert content_hash(catalog) == (
        "b912d826659d3364fea81028b9eb0962beced0b07d27a3e813e045dd769e4d0b"
    )
    repository = Path(__file__).resolve().parents[1]
    prompt = (
        repository
        / "packages/extraction/src/powerforge_extraction/prompts/equipment_recognition.txt"
    )
    snapshot = repository / "docs/specs/phase-6r-equipment-recognition-prompt.txt"
    approved = prompt.read_text(encoding="utf-8").removesuffix("\n")
    assert instructions == f"{approved}\n{catalog}"
    assert snapshot.read_text(encoding="utf-8").removesuffix("\n") == instructions

    assert profile.prompt_hash == (
        "de1dca2939590dcc5f1289e54fa0fedc7b01525c5c72ff61e7ae1136a955523d"
    )
    for combined_hash, recognition_hash in (
        (
            "3db53b94226bc10f30fcefe25c381a68a488f0740a0b1a1a1cfc66f515559901",
            "6b9b800d36e8abf192d13ed3138dd730bccf5ca9aa07498b2da636a6cee79acd",
        ),
        (
            "92b3893cf2c6a1d339ddb635f54b63e55a0f38931843b70f67aaa91fe88dde15",
            "45771fc2c1e1d1b29c7a2d705ec634c84c667bee9e7008f598c847375e1d57a9",
        ),
        (
            "eeb5d788985881371d69975c070c239be369f08d33afe426297ba5087e0a0701",
            "d0753497a03f28da570a755f38fd97917248c531cbf5a2c10e6d8904d5c566f7",
        ),
        (
            "c00bf66d2a704a5b75a0d65680a16545ef8d2ccf516e8ea99c021e161c1405ae",
            "6d676d47e879b7f226054574ab8f0f83fc59d472dffa4f312e79ce8382b6dec0",
        ),
        (
            "2c42dcb29b8ce50a820601612208fb23efe941c09094cd1558b39133eead3288",
            "02a2df9854512943ab80e2b845bab18b32a88efe97ca9a6d314c15aa974b621d",
        ),
    ):
        superseded = profile.model_dump(mode="json")
        superseded["prompt_hash"] = superseded["manifest"]["prompt_hash"] = combined_hash
        superseded["manifest"]["stages"][0]["prompt_hash"] = recognition_hash
        with pytest.raises(ValueError, match="Pinned extraction resources"):
            read_profile(superseded)

    retired = profile.model_dump(mode="json")
    retired["prompt_hash"] = retired["manifest"]["prompt_hash"] = (
        "71c8bd5222caae79abc9d805c29f0d385c942c7a8483c59ec9c1b17793756c6d"
    )
    retired["schema_hash"] = "8fef236b08d4909b2bf906b6015280cea665f55d7e6f346e1b9a019c3b15b555"
    retired["manifest"]["stages"][0].update(
        description_version="equipment-descriptions-v3",
        prompt_hash="5560098b7d88f0be87a93d4447107c19ee658bde4b8c04d80f73971a0bdc9d74",
        registry_hash="cf01d86a668b832e5ff433499438e0ef1b7f2e118b4ddd40f4a45f42ed4761f7",
    )
    with pytest.raises(ValueError, match="Pinned extraction resources"):
        read_profile(retired)


def test_successor_resources_frozen_and_obsolete_stage_two_modes_rejected():
    from powerforge_extraction.extraction_profile import manifest
    from powerforge_extraction.recognition import instructions

    profile = extraction_profile(Settings(_env_file=None, extraction_external_enabled=True))
    assert profile.instructions_for(STAGES[0]) == instructions()
    resources = manifest()
    assert resources["attribute_descriptions"] == "registry-attribute-notes-v4"
    recognition, identity = resources["stages"]
    assert recognition["description_version"] == "equipment-descriptions-v5"
    assert identity_hash(recognition) == (
        "5e73394308772850c726189f39494f4e7cb13ac9c7df65ca71b2e9d98dde1c50"
    )
    assert recognition["prompt_hash"] == (
        "c3d2673fd13e7dd20ef91f1d09638c6c8b430caae658f5b6ab4a4ef7de40f00a"
    )
    assert identity["version"] == "attribute-assertions-v1"
    assert identity["input_version"] == "attribute-page-image-v2"
    assert identity["request_digest_version"] == "responses-body-v1"
    assert identity["equipment_guidance_version"] == "equipment-extraction-guidance-v3"
    assert identity["prompt_version"] == "attribute-engineering-v5"
    assert identity["registry_hash"] == (
        "54e47650d30ed856ae40306d20283ab5cfa196bfd9a45a3e291714409aa213ca"
    )
    assert (
        identity["prompt_hash"]
        == "c32dd6061eb61100e0d224da212207a06897b3db742433ba81bdce3ab0804a53"
    )
    assert identity["transport_schema_hash"] == (
        "303e512a11819a80ad0cbc76d86321807371d403626a192929a255a2a79c0e38"
    )
    assert identity["publication_policy"] == "attribute-publication-v4"
    assert identity["source_support_policy"] == "attribute-source-support-v3"
    assert identity["admission_policy"] == "attribute-admission-v3"
    assert identity["unit_interpretation_version"] == "source-unit-interpretation-v4"
    previous_guidance = profile.model_dump(mode="json")
    previous_guidance["manifest"]["stages"][1].update(
        equipment_guidance_version="equipment-extraction-guidance-v4",
        registry_hash="2555dcc553c8eed2c2b8a85e4e4bf0d8f35ea1ab73ed9f46ea3bb4160846f818",
    )
    previous_guidance["schema_hash"] = identity_hash(previous_guidance["manifest"]["stages"])
    with pytest.raises(ValueError, match="Pinned extraction resources"):
        read_profile(previous_guidance)
    previous = profile.model_dump(mode="json")
    previous["manifest"]["attribute_descriptions"] = "registry-attribute-notes-v3"
    previous["manifest"]["stages"][1].update(
        equipment_guidance_version="equipment-extraction-guidance-v2",
        registry_hash="84922004ac0ad421e8622d8fb207e6177ff9bb5ba76c93163db7d38b941bf8b0",
    )
    with pytest.raises(ValueError, match="Pinned extraction resources"):
        read_profile(previous)
    for key in (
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


def test_cleanup_preserves_release_profile_identity_and_stored_reexecution():
    pins = json.loads(
        (Path(__file__).resolve().parents[1] / "docs/phase6r-release-pins.json").read_text()
    )
    current = extraction_profile(Settings(_env_file=None))
    assert current.identity_hash == pins["default_profile_sha256"]

    one_attempt = extraction_profile(Settings(_env_file=None, extraction_max_attempts=1))
    assert one_attempt.identity_hash == pins["one_attempt_profile_sha256"]
    assert read_profile(pins["profile"]) == one_attempt
