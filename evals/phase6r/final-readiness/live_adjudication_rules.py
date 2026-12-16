"""Offline source-review judgments by case and original provider ordinal."""

# Each reviewed inventory is bound to the exact retained response via the scorer.
# Codes are claim-level judgments, so shared ownership does not inflate the denominator.
REVIEW = {
    "R02": {
        "inventory": range(1, 42),
        "engineering": (
            ("incorrect", "catalog_transcription", (20,)),
            ("incorrect", "trip_function_in_model", (24,)),
            ("unresolved", "manufacturer_origin", (18, 27, 32, 37)),
            ("unresolved", "branch_frame_vs_trip", (30, 35, 40)),
        ),
        "unsupported_uncertain": (30, 35, 40),
        "evidence": (
            ("wrong", "no", "differing_section", (9, 10, 11)),
            ("wrong", "no", "shifted_below_printed_line", (12, 13, 14)),
            ("uncertain", "uncertain", "clipped_overall_width", (15,)),
            ("broad", "no", "issuer_footer_without_device_model", (18, 27, 32, 37)),
            ("wrong", "no", "wrong_section_line", (17,)),
            ("wrong", "no", "main_device_heading_only", (19, 21, 22, 26)),
            ("correct", "no", "transcription_differs_from_cited_identifier", (20, 24)),
            ("correct", "uncertain", "frame_basis_not_printed", (30, 35)),
            ("wrong", "no", "adjacent_padlock_line", (38, 39, 40, 41)),
        ),
        "readability": (
            ("wrong_or_missing", (9, 10, 11, 12, 13, 14, 17, 19, 21, 22, 26, 38, 39, 40, 41)),
            ("uncertain", (15,)),
        ),
    },
    "R03": {
        "inventory": tuple(i for i in range(1, 53) if i not in (28, 35, 42)),
        "engineering": (
            ("incorrect", "tmf_semantic_origin", (7, 14)),
            ("unresolved", "t3n_trip_setting", (29, 36, 43, 50)),
        ),
        "unsupported_uncertain": (29, 36, 43, 50),
        "evidence": (
            ("wrong", "no", "adjacent_breaker_same_values", (25, 26, 27, 29, 30, 31)),
            ("correct", "uncertain", "t3n_trip_vs_current", (36, 43, 50)),
        ),
        "readability": (("same_printing_wrong_occurrence", (25, 26, 27, 29, 30, 31)),),
    },
    "N01": {
        "inventory": range(1, 55),
        "engineering": (("unresolved", "breaker_frame_as_model", (15, 24, 33, 42)),),
        "unsupported_uncertain": (),
        "evidence": (
            ("correct", "no", "title_block_value_below_crop", (12,)),
            ("correct", "uncertain", "frame_label_as_series", (15, 24, 33, 42)),
            (
                "broad",
                "no",
                "table_lacks_owner_to_nonuniform_row_link",
                (16, 17, 25, 26, 34, 35, 43, 44, 51, 52),
            ),
            (
                "broad",
                "yes",
                "table_covers_all_devices_with_uniform_value",
                (18, 19, 27, 28, 36, 37, 45, 46, 53, 54),
            ),
        ),
        "readability": (("wrong_or_missing", (12,)),),
    },
    "N02": {
        "inventory": range(1, 7),
        "engineering": (),
        "unsupported_uncertain": (),
        "evidence": (),
        "readability": (),
    },
    "N03": {
        "inventory": (1, 2),
        "engineering": (),
        "unsupported_uncertain": (),
        "evidence": (),
        "readability": (),
    },
}

# Other-role values supplement the original frozen result only in an explicitly
# separate reference sensitivity. The owner, complete value, and all other
# engineering/evidence decisions stay fixed.
ALTERNATE_ROLE = {
    "R03-09": 3,
    "R03-10": 10,
    "R03-11": 27,
    "R03-12": 34,
    "R03-13": 41,
    "R03-14": 48,
    "N01-25": 50,
}

# Sorted frozen owner indexes in original recognition order, reviewed against
# the positions and designations on the source. Actual project tags stay private.
OWNER_INDEX = {
    "01R": (0, 4, 5, 6, 1, 2, 3),
    "02R": (3, 4, 1, 0, 2),
    "03R": (1, 7, 3, 6, 2, 5, 4, 0),
    "04R": (5, 0, 1, 2, 3, 4),
    "05R": (1, 0, 2),
    "06R": (0, 1),
    "07R": (),
    "08R": (7, 0, 4, 5, 6, 1, 2, 3),
}

# Exact original provider ordinals of explicitly reviewed non-assertions.
R03_QUARANTINED = (28, 35, 42)
