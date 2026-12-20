"""Reviewed, reference-isolated scoring of a recorded hybrid response."""

from collections import Counter
from typing import Literal

from powerforge_extraction.identities import identity_hash
from powerforge_provenance.spatial_geometry import NormalizedRegion

from .attribute_coverage import Record
from .stage4_evaluation import AssertionReview, EvidenceReview, compare_stage4, locator_key
from .stage4_hybrid_contract import EvidenceRole, evidence_roles
from .stage4_hybrid_evidence import resolve_recorded


class HybridAssertionReview(AssertionReview):
    tabular: bool = False
    table_selection_supported: bool = False
    calculation_supported: bool = False


class HybridReview(Record):
    replay_identity: str
    reference_occurrence: str
    locations: dict[str, Literal["ACCURATE", "INCORRECT", "UNRESOLVED"]]
    assertions: list[HybridAssertionReview]
    role_additions: dict[str, list[EvidenceRole]] = {}


def _aligned(cell, heading, axis):
    cell_box = cell["location"]["region"]
    heading_box = heading["location"]["region"]
    if not cell_box or not heading_box or cell_box == heading_box:
        return False
    a, b = (NormalizedRegion.model_validate(box) for box in (cell_box, heading_box))
    if axis == "ROW":
        return max(a.y, b.y) < min(a.bottom, b.bottom)
    return max(a.x, b.x) < min(a.right, b.right)


def _table_linked(cell, picked):
    axes = {
        heading["heading_axis"]
        for heading in picked
        if "HEADING" in evidence_roles(heading)
        and heading["heading_axis"]
        and heading["table_ref"] == cell["table_ref"]
        and heading["page"] == cell["page"]
        and heading["path"][:-1] == cell["path"][:-1]
        and heading["assertion"] == cell["assertion"]
        and _aligned(cell, heading, heading["heading_axis"])
    }
    return axes == {"ROW", "COLUMN"}


def _engineering_gates(row, judgment, picked):
    claim = row["assertion"]
    own = [item for item in picked if item["assertion"] == row["index"]]
    roles = {role for item in picked for role in evidence_roles(item)}
    ownership = bool(roles & {"OWNERSHIP", "SELECTION"})
    conditions = judgment.conditions_supported and (
        claim["condition"] is None or "CONDITION" in roles
    )
    if claim["origin"] == "CALCULATED":
        values = [item for item in own if "CALCULATION_INPUT" in evidence_roles(item)]
        covered = {item["path"][1] for item in values}
        adequate = judgment.calculation_supported and covered == set(range(len(claim["inputs"])))
    else:
        values = [item for item in own if "VALUE" in evidence_roles(item)]
        adequate = bool(values)
    tables = [item for item in values if item["table_ref"]]
    if judgment.tabular or tables:
        adequate = (
            adequate
            and bool(tables)
            and judgment.table_selection_supported
            and all(_table_linked(cell, own) for cell in tables)
        )
    return judgment.applicable and ownership and adequate, conditions


def _project_review(replay, review):
    if review.replay_identity != identity_hash(replay):
        raise ValueError("Hybrid review does not bind this offline replay")
    candidates = replay["candidates"]
    if review.locations.keys() != candidates.keys():
        raise ValueError("Review must cover each reported and derived location")
    original = replay["admission"]
    rows = {row["index"]: row | {"locators": []} for row in original["accepted"]}
    judgments = {row.index: row for row in review.assertions}
    if judgments.keys() != rows.keys() or len(judgments) != len(review.assertions):
        raise ValueError("Review must cover each admitted assertion exactly once")
    accurate = {key for key, state in review.locations.items() if state == "ACCURATE"}
    if review.role_additions:
        if replay.get("localization_policy") != "D" or not review.role_additions.keys() <= accurate:
            raise ValueError("Additional roles require accurate, independently reviewed evidence")
        candidates = dict(candidates)
        for key, roles in review.role_additions.items():
            item = candidates[key]
            if len(set(roles)) != len(roles) or set(roles) & set(evidence_roles(item)):
                raise ValueError("Additional roles must be distinct")
            if {"HEADING", "CALCULATION_INPUT"} & set(roles) or (
                "VALUE" in roles and item["path"][0] != "evidence"
            ):
                raise ValueError("Additional roles cannot manufacture axes or change input scope")
            candidates[key] = item | {"roles": [*evidence_roles(item), *roles]}
    locator_ids = {}
    for key in sorted(accurate):
        source = candidates[key]
        path = ["hybrid", key]
        rows[source["assertion"]]["locators"].append(
            {"path": path, "page": source["page"], "status": "bound"}
        )
        locator_ids[key] = locator_key(source["assertion"], path)
    corrections = {item["index"]: item for item in replay["normalization"]}
    converted = set()
    scored = []
    for index, judgment in judgments.items():
        if (
            len(set(judgment.evidence)) != len(judgment.evidence)
            or not set(judgment.evidence) <= accurate
        ):
            raise ValueError("Engineering support references an unverified or duplicate location")
        picked = [candidates[key] for key in judgment.evidence]
        if len({item["evidence_key"] for item in picked}) != len(picked):
            raise ValueError("Select at most one location per independent evidence item")
        row = rows[index]
        if correction := corrections.get(index):
            # The normalization proposal itself was independently reconstructed.
            # Use it only after the reviewer confirms the exact derived witness.
            if any(
                item["provenance"] == "DERIVED"
                and item["evidence_key"] == correction["evidence_key"]
                and item["location"]["region"] == correction["witness_region"]
                and item["location"]["refs"] == correction["reading_refs"]
                for item in picked
            ):
                row["assertion"] = row["assertion"] | {
                    "canonical_value": correction["canonical_value"]
                }
                converted.add(index)
        applicable, conditions = _engineering_gates(row, judgment, picked)
        scored.append(
            AssertionReview.model_validate(
                judgment.model_dump(
                    exclude={"tabular", "table_selection_supported", "calculation_supported"}
                )
                | {
                    "applicable": applicable,
                    "conditions_supported": conditions,
                    "evidence": [locator_ids[key] for key in judgment.evidence],
                }
            )
        )
    projected = original | {"accepted": list(rows.values())}
    evidence = EvidenceReview(
        admission_identity=identity_hash(projected),
        reference_occurrence=review.reference_occurrence,
        accurate_locators=list(locator_ids.values()),
        assertions=scored,
    )
    return projected, evidence, converted


def score_recorded(
    previews, number, receipt, pdf, review, reference, interpretation, matched, **replay_options
):
    """Recompute evidence and corrections from the receipt before any scoring."""
    replay = resolve_recorded(previews, number, receipt, pdf, **replay_options)
    if reference.source_sha256 != replay["admission"]["source_sha256"]:
        raise ValueError("Engineering reference differs from the reviewed source")
    projected, evidence, converted = _project_review(replay, review)
    score = compare_stage4(
        reference, interpretation, matched, replay["request"], projected, evidence
    )
    outcomes = {"REPORTED": Counter(), "DERIVED": Counter()}
    nominations = Counter()
    for key, item in replay["candidates"].items():
        status = review.locations[key]
        outcomes[item["provenance"]][status] += 1
        diagnostic = replay["diagnostics"].get(item["evidence_key"])
        if (
            diagnostic
            and diagnostic["nominated_hit"] == item["location"]
            and item["provenance"] == "DERIVED"
        ):
            nominations[status] += 1
    return score | {
        "original_admission_identity": identity_hash(replay["admission"]),
        "baseline_body_sha256": replay["request"]["baseline_body_sha256"],
        "baseline_response_sha256": replay["request"]["baseline_response_sha256"],
        "evidence_quality": {
            "localization_by_provenance": {name: dict(counts) for name, counts in outcomes.items()},
            "deterministic_nominations": dict(nominations),
            "literal_evidence_status": dict(
                Counter(d["status"] for d in replay["diagnostics"].values())
            ),
            "quarantined_evidence": sum(
                item["status"] not in ("bound", "text_pending")
                for row in replay["admission"]["accepted"]
                for item in row["locators"]
            ),
            "automatic_engineering_verifications": 0,
        },
        "normalization_applied": sorted(converted),
        "accounting": replay["accounting"],
    }


def compare_hybrid_with_h3c(candidate, baseline):
    historical = baseline["stage4"]
    attempt = baseline["attempt"]
    if (
        candidate["baseline_body_sha256"] != historical["request_identity"]
        or candidate["baseline_response_sha256"] != attempt["response_sha256"]
        or any(
            candidate[key] != historical[key] for key in ("frozen_identity", "alternative_identity")
        )
    ):
        raise ValueError("Hybrid score does not match the pinned H.3C trial and references")
    paired = {}
    for interpretation in ("frozen", "alternative"):
        before, after = historical[interpretation], candidate[interpretation]
        if after["expected_fields"] != before["expected_fields"]:
            raise ValueError("Paired scores must preserve the reference denominator")
        gain = set(after["supported_keys"]) - set(before["supported_keys"])
        loss = set(before["supported_keys"]) - set(after["supported_keys"])
        paired[interpretation] = {
            "h3c": before,
            "hybrid": after,
            "gains": sorted(gain),
            "regressions": sorted(loss),
        }
    return paired | {
        "h3c_evidence_quality": historical["evidence_quality"],
        "hybrid_evidence_quality": candidate["evidence_quality"],
        "h3c_accounting": {
            "latency_ms": attempt["latency_ms"],
            "usage": attempt["usage"],
            "standard_usage_cost_estimate_usd": attempt["price_estimate_usd"],
        },
        "hybrid_accounting": candidate["accounting"],
    }
