from pathlib import Path

from reconstruct import HERE, Word, contains_literal, read, sha, witnesses


def test_literal_boundary_preserves_magnitude_and_punctuation():
    row = [Word("q1", "125hp,", None, "NATIVE_PDF")]
    assert contains_literal(row, "125hp")
    assert not contains_literal(row, "25hp")
    assert not contains_literal([Word("q1", "30.5", None, "NATIVE_PDF")], "30")
    assert not contains_literal([Word("q1", "125.5", None, "NATIVE_PDF")], "5")


def test_local_matching_keeps_neighboring_rows_and_alternate_witnesses_separate():
    probe = [["row", "condition", [0, 0, 1, 0.5], ["600 V"]]]
    neighbor = Word("q2", "600 V", (0, 0.6, 1, 0.7), "NATIVE_PDF")
    native = Word("q1", "600", (0, 0.2, 0.1, 0.3), "NATIVE_PDF")
    ocr = Word("q1", "V", (0.2, 0.2, 0.3, 0.3), "OCR")
    alternate = Word("q1", "600 V", (0, 0.2, 0.1, 0.3), "OCR")
    assert witnesses(probe, [neighbor], [[native], [ocr]]) == {"row": ["NO_LOCALIZED_MATCH"]}
    assert witnesses(probe, [neighbor], [[alternate]]) == {"row": ["ALTERNATE"]}


def test_frozen_reconstruction_keeps_raster_and_text_accounting():
    reconstruction = read(HERE / "reconstructions.json")
    assert reconstruction["probes_sha256"] == sha((HERE / "probes.json").read_bytes())
    assert set(reconstruction["pages"]) == {"D04", "D05", "D06", "H05", "H07"}
    gold_path = Path(HERE.parent / "f1c1" / "adjudication.json")
    pins = read(gold_path)["recognition_sha256"]
    for case_id, page in reconstruction["pages"].items():
        slot = case_id if case_id.startswith("D") else f"{case_id}-A"
        assert page["historical_parent_audit_sha256"] == pins[slot]
        for name in ("existing", "hybrid"):
            arm = page["preparation"][name]
            projections = arm["projections"]
            baseline, candidate = projections["compact"], projections["positioned_probe"]
            for field in (
                "witnesses",
                "source_reading_count",
                "prompt_sha256",
                "schema_sha256",
                "provider_prerequisite_sha256",
                "catalog_sha256",
            ):
                assert baseline[field] == candidate[field]
            assert candidate["source_page_bytes"] < baseline["source_page_bytes"]
            assert candidate["body_bytes"] < baseline["body_bytes"]
        image_only = page["preparation"]["existing"]["projections"]["image-only-v1"]
        assert image_only["source_reading_count"] == 0
        assert image_only["witnesses"] is None
        assert all(
            "ALTERNATE" not in statuses for statuses in page["native_extraction_witnesses"].values()
        )
