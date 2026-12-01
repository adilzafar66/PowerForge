"""Reproduce the F1-C6 scope-only view of the immutable F1-C5 evaluation."""

import json
from hashlib import sha256
from pathlib import Path

BASELINE = Path(__file__).resolve().parent.parent / "f1c5/initial-live-screen-results.json"
COHORTS = {
    "development": tuple(f"D{i:02}" for i in range(1, 8)),
    "acceptance_scope_holdout_and_negative_control": ("H02", "H03", "H04"),
    "in_scope_positive_holdout_diagnostic": ("H02", "H03"),
    "negative_control": ("H04",),
    "excluded_historical_system_drawing": ("H01",),
}


def summarize(baseline):
    raw = baseline.read_bytes()
    pages = json.loads(raw)["pages"]
    if set(pages) != set().union(*map(set, COHORTS.values())):
        raise ValueError("Unexpected historical page identities")

    def cohort(ids):
        reviews = [pages[case]["engineering_review"] for case in ids]

        def count(field):
            return sum(row[field] for row in reviews)

        result = {
            "pages": ids,
            "confirmed_owner_anchors": count("owner_anchors_matched"),
            "expected_owner_anchors": sum(pages[case]["owner_anchors"] for case in ids),
            "coverage_on_confirmed_owners": [
                count("complete_opportunities"),
                count("known_recognized_opportunities"),
            ],
            "end_to_end_correct": [count("correct_opportunities"), count("opportunity_count")],
            "correctness_lower": [
                count("engineering_correct_claims_lower"),
                count("claims_reviewed"),
            ],
            "correctness_upper": [
                count("engineering_correct_claims_upper"),
                count("claims_reviewed"),
            ],
            "unsupported": [
                sum(len(row["unsupported_claim_ordinals"]) for row in reviews),
                count("claims_reviewed"),
            ],
            "ownership": [count("correct_assigned_links"), count("assigned_links")],
            "sufficient_extracted_evidence": [
                count("sufficient_extracted_evidence"),
                count("extracted_claims"),
            ],
            "occurrence_specific_localization": [
                count("occurrence_localization_correct"),
                count("occurrence_localization_eligible"),
            ],
            "end_to_end_evidence_yield": [
                count("well_evidenced_correct_opportunities"),
                count("opportunity_count"),
            ],
            "provider_calls": sum(
                stage["state"] == "settled"
                for case in ids
                for stage in pages[case]["stages"].values()
            ),
            "assertions_quarantined": sum(
                pages[case]["stages"]["A"]["counts"]["quarantined"] for case in ids
            ),
        }
        return result

    return {
        "version": "f1c6-scope-only-v1",
        "historical_sha256": sha256(raw).hexdigest(),
        "cohorts": {label: cohort(ids) for label, ids in COHORTS.items()},
    }


if __name__ == "__main__":
    print(json.dumps(summarize(BASELINE), indent=2))
