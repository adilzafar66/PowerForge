"""Check the reviewable manifests without source access or provider transport."""

import json
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read(name):
    return json.loads((HERE / name).read_bytes())


def test_matrix_uses_only_frozen_pages_with_unique_admissions():
    matrix = read("live-matrix.json")
    development = read("development-results.json")
    holdout = read("holdout-preflight.json")
    for name, digest in matrix["manifest_sha256"].items():
        assert sha256((HERE / name).read_bytes()).hexdigest() == digest
    assert matrix["execution_profile_sha256"] == development["offline_profile_sha256"]
    assert matrix["execution_profile_sha256"] == holdout["profile_sha256"]
    assert matrix["sdk_max_retries"] == 0
    assert matrix["work_unit_max_attempts"] == development["offline_profile"]["max_attempts"] == 1
    success = [r for r in development["rows"] if r["scenario"] == "success"]
    assert len(success) == 7 and all(r["image_matches_c3"] for r in success)
    assert development["paid_provider_calls"] == 0
    assert len(holdout["pages"]) == 8 and all(
        not r["external_processing_approved"] for r in holdout["pages"]
    )
    rows = {r["slot"]: r for r in matrix["slots"]}
    assert len(rows) == len(matrix["slots"]) == matrix["max_paid_admissions"] == 30
    recognition = [r for r in rows.values() if r["stage"] == "EQUIPMENT_RECOGNITION"]
    holdout_bodies = Counter(
        (r["body_sha256"], r["image_sha256"], r["pdf_sha256"]) for r in holdout["pages"]
    )
    development_bodies = Counter(
        (r["recognition_body_sha256"], r["analysis_image_sha256"], r["pdf_sha256"]) for r in success
    )
    assert Counter((r["body_pin"], r["image_pin"], r["source_pin"]) for r in recognition) == (
        development_bodies + holdout_bodies + holdout_bodies
    )
    children = [r for r in rows.values() if r["stage"] == "ATTRIBUTE_EXTRACTION"]
    assert {r["prerequisite_slot"] for r in children} == {
        "D01",
        "D02",
        "D04",
        "D05",
        "H03-A",
        "H06-A",
        "H07-A",
    }
    assert sum(r["ownership_opportunities"] for r in children) == 30


def test_hard_cap_covers_every_full_reservation_without_cache_credit():
    matrix = read("live-matrix.json")
    tariff = matrix["tariff"]
    prices = tariff["worst_case_reserved_usd_per_million"]
    per_call = (
        matrix["max_context_tokens_per_call"] * Decimal(prices["input_including_cache_write"])
        + matrix["max_output_tokens_per_call"] * Decimal(prices["output"])
    ) / 1_000_000
    count = matrix["max_paid_admissions"]
    tokens = matrix["token_reservation"]
    assert tokens["input"] == matrix["max_context_tokens_per_call"] * count
    assert tokens["output_including_reasoning"] == matrix["max_output_tokens_per_call"] * count
    assert tokens["total"] == tokens["input"] + tokens["output_including_reasoning"]
    assert per_call == Decimal(tariff["reserved_per_call_usd"])
    assert per_call * count == Decimal(tariff["max_reservation_usd"])
    assert per_call * count <= Decimal(tariff["proposed_hard_cap_usd"])
