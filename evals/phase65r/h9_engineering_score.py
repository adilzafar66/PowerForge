"""Score H.9C human occurrence judgments separately from frozen execution."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf

from powerforge_extraction.identities import identity_hash

from .direct_review import private_destination
from .h9_contract import EngineeringReview
from .h9_pipeline import VerifiedDecision, consolidate, localize
from .h9_scoring import evidence_metrics, tag_metrics
from .ledger import publish, read_json
from .multidocument_scoring import reopen_reference
from .requests import sha

DISPOSITIONS = {"match", "repeat", "configuration", "group", "context", "excluded", "unresolved"}


def check_review(receipt, rows, judgments, key, members):
    if (
        judgments["response_sha256"] != receipt["response_sha256"]
        or judgments["request_sha256"] != receipt["request_sha256"]
        or set(rows) != judgments["rows"].keys()
    ):
        raise ValueError(f"Occurrence review coverage or request binding differs for {key}")
    for label, row in rows.items():
        review = judgments["rows"][label]
        result, expected = review["disposition"], review["occurrence_id"]
        if (
            not review["rationale"].strip()
            or review["row_sha256"] != identity_hash(row)
            or result not in DISPOSITIONS
            or (
                result in {"match", "repeat", "configuration"}
                and (
                    expected not in members
                    or members[expected].equipment_type != row.get("registry_type")
                    or (result != "configuration") != members[expected].individual
                )
            )
            or (result not in {"match", "repeat", "configuration"} and expected is not None)
        ):
            raise ValueError(f"Unbound or incompatible occurrence decision for {key}/{label}")
    return judgments["rows"]


def collect_tags(rows, matches):
    tags = defaultdict(set)
    for key, occurrence in matches.items():
        row = rows[key]
        claims = {item["value"] for item in row.get("identity", []) if item["role"] == "tag"}
        tags[occurrence].update(claims or {row.get("tag")})
    return tags


def scored_routes(reference, handoffs, matches):
    result = evidence_metrics(reference, handoffs, matches)
    for role in ("primary", "selection"):
        flags = Counter(
            association["location_status"]
            for handoff in handoffs
            for association in handoff["associations"]
            if association["role"] == role
        )
        result[role]["original_locator_status"] = dict(flags)
    return result


def reviewed_relationships(source, name, packet, judgments):
    review = EngineeringReview.model_validate(packet)
    evidence = {item.id: item for item in review.evidence}
    edges = {edge.id: edge for edge in review.relationships}
    with pymupdf.open(source / f"{name}.pdf") as doc:
        pages = {page.number + 1: page.get_text() for page in doc}
    source_hash = sha((source / f"{name}.pdf").read_bytes())
    packet_hash = identity_hash(packet)
    independent, counts = {}, Counter(proposed_edges=len(edges))
    for key, finding in judgments.items():
        edge = edges[key]
        digest = identity_hash(edge.model_dump(mode="json"))
        status = finding["status"]
        if (
            digest != finding["edge_sha256"]
            or not finding["rationale"].strip()
            or status
            not in {
                "reviewed_supported",
                "wrong_role",
                "contradicted",
                "insufficient",
            }
        ):
            raise ValueError("Relationship adjudication differs from archived proposal")
        counts[status] += 1
        if status == "reviewed_supported":
            independent[key] = VerifiedDecision(
                source_hash,
                packet_hash,
                digest,
                "independent_engineer",
                tuple(
                    identity_hash(evidence[ref].model_dump(mode="json")) for ref in edge.evidence
                ),
            )
    for loc in evidence.values():
        counts[f"locator_{localize(loc, pages)}"] += 1
    result = consolidate(source_hash, review, pages, reviews=independent)
    counts["confirmed_independent_links"] = len(
        [key for key in independent if result["relationships"][key] == "verified_review"]
    )
    counts["verified_physical_parent"] = sum(
        bool(item["physical_parent"]) for item in result["handoffs"]
    )
    counts["inspected_edges"] = len(judgments)
    return dict(counts), result


def model_metrics(members, rows, matches):
    observed = defaultdict(set)
    for key, occurrence in matches.items():
        observed[occurrence].update(
            " ".join(item["value"].casefold().split())
            for item in rows[key]["identity"]
            if item["role"] in {"model", "catalogue"}
        )
    counts = Counter()
    for occurrence, submitted in observed.items():
        expected = members[occurrence].model
        if expected is None:
            continue
        counts["matched_model_comparable"] += 1
        kind = (
            "model_missing"
            if not submitted
            else "model_competing"
            if len(submitted) > 1
            else "model_literal_match"
            if submitted == {" ".join(expected.casefold().split())}
            else "model_other_text"
        )
        counts[kind] += 1
    return dict(counts)


def parent_metrics(members, handoffs, matches):
    """Require the independently matched child and its immediate physical parent."""
    canonical = {}
    for row in handoffs:
        linked = {
            matches[member["id"]] for member in row["observations"] if member["id"] in matches
        }
        if len(linked) == 1:
            canonical[row["id"]] = next(iter(linked))
    expected = {
        (key, row.parent_id) for key, row in members.items() if row.individual and row.parent_id
    }
    proposed = {
        (canonical.get(row["id"]), canonical.get(row["physical_parent"]))
        for row in handoffs
        if row["physical_parent"]
    }
    return {
        "physical_parent_expected": len(expected),
        "physical_parent_recognized_child": sum(key in canonical.values() for key, _ in expected),
        "physical_parent_verified_exact": len(expected & proposed),
    }


def score(source, archive, execution, review_path, output):
    execution = read_json(execution)
    review = read_json(review_path)
    receipts = {row["key"]: row for row in execution["receipts"]}
    if (
        review["receipt_binding"] != execution["receipt_binding"]
        or identity_hash(execution["receipts"]) != execution["receipt_binding"]
    ):
        raise ValueError("Scoring judgments refer to a different execution")
    docs, aggregate, aggregate_tags, aggregate_edges = {}, Counter(), Counter(), Counter()
    by_type = defaultdict(Counter)
    for name, current in execution["fresh_stage1"].items():
        reference = reopen_reference(
            archive / "r13h6" / "corrected" / f"{name}.json", source / f"{name}.pdf"
        )
        members = {item.id: item for item in reference.occurrences}
        refs = read_json(archive / "r13h7d" / "corrected" / f"{name}.json")["occurrences"]
        source_tags = {
            key: row["source_tag"]
            for key, row in refs.items()
            if "source_tag" in row and members[key].individual
        }
        stage1 = {node["id"]: node for node in current["packet"]["nodes"]}
        stage1_key = f"review-{name}"
        stage1_reviews = check_review(
            receipts[stage1_key], stage1, review["occurrences"][stage1_key], stage1_key, members
        )
        stage1_matches = {
            key: val["occurrence_id"]
            for key, val in stage1_reviews.items()
            if val["disposition"] in {"match", "repeat"}
        }
        proposals = Counter(val["disposition"] for val in stage1_reviews.values())
        unique = set(stage1_matches.values())
        stages = {"stage2_graphical": set(), "stage2_control": set()}
        valid_config = {
            val["occurrence_id"]
            for val in stage1_reviews.values()
            if val["disposition"] == "configuration"
        }
        target_tags = defaultdict(set)
        claims = {}
        for key, receipt in receipts.items():
            arm = receipt["arm"]
            if arm not in stages or receipt["entry"]["document"] != name:
                continue
            result = execution["admissions"].get(key, {}).get("result") or {}
            rows = {row["local_ref"]: row for row in result.get("equipment", [])}
            notes = check_review(receipt, rows, review["occurrences"][key], key, members)
            matches = {
                label: row["occurrence_id"]
                for label, row in notes.items()
                if row["disposition"] in {"match", "repeat"}
            }
            for occurrence, tags in collect_tags(rows, matches).items():
                if arm == "stage2_graphical":
                    target_tags[occurrence].update(tags)
            stages[arm].update(matches.values())
            claims[key] = {
                "counts": dict(Counter(row["disposition"] for row in notes.values())),
                "matches": sorted(set(matches.values())),
                "tags": dict(tag_metrics(source_tags, {}, collect_tags(rows, matches))),
            }
        tag_counts = tag_metrics(source_tags, collect_tags(stage1, stage1_matches), target_tags)
        for key in (
            "incorrect_tag_exposures",
            "incorrect_tags_corrected",
            "spurious_tag_exposures",
            "spurious_tags_corrected",
        ):
            tag_counts[key] = 0
        before = collect_tags(stage1, stage1_matches)
        for occurrence, observed in target_tags.items():
            if occurrence not in before or occurrence not in source_tags:
                continue
            truth = source_tags[occurrence]
            previous = before[occurrence] - {None}
            given = observed - {None}
            if truth is not None and len(previous) == 1 and previous != {truth}:
                tag_counts["incorrect_tag_exposures"] += 1
                tag_counts["incorrect_tags_corrected"] += given == {truth}
            elif truth is None and previous:
                tag_counts["spurious_tag_exposures"] += 1
                tag_counts["spurious_tags_corrected"] += not given
        aggregate_tags.update(tag_counts)
        role_matches = {
            key: val["occurrence_id"]
            for key, val in stage1_reviews.items()
            if val["disposition"] in {"match", "repeat", "configuration"}
        }
        stage3 = current["consolidation"]
        edge_counts, independent = reviewed_relationships(
            source, name, current["packet"], review.get("relationship_sample", {}).get(name, {})
        )
        aggregate_edges.update(edge_counts)
        recognized_source_claims = {
            occurrence
            for key, occurrence in stage1_matches.items()
            if stage1[key]["scope"] == "supplied"
        }
        canonical_matches = {
            role_matches[raw["id"]]
            for item in stage3["handoffs"]
            for raw in item["observations"]
            if raw["id"] in stage1_matches
        }
        for key, member in members.items():
            if member.individual:
                by_type[member.equipment_type].update(
                    expected=1,
                    stage1=int(key in unique),
                    graphical=int(key in stages["stage2_graphical"]),
                    fresh_stage3=int(key in canonical_matches),
                    diagnostic_union=int(key in (unique | stages["stage2_graphical"])),
                )
        counts = {
            "expected_individuals": sum(item.individual for item in members.values()),
            "configuration_matches": len(valid_config),
            "stage1_individual_matches": len(unique),
            "stage1_matched_supplied_scope": len(recognized_source_claims),
            "stage1_matched_position_field": len(
                {
                    occurrence
                    for key, occurrence in stage1_matches.items()
                    if stage1[key]["position"]
                }
            ),
            **model_metrics(members, stage1, stage1_matches),
            "stage1_supported_row_duplicates": len(stage1_matches) - len(unique),
            "stage1_reviewed_false_positive": proposals["excluded"],
            "stage1_unresolved": proposals["unresolved"],
            "stage1_groups": proposals["group"],
            "stage1_context": proposals["context"],
            "graphical_individual_diagnostic_matches": len(stages["stage2_graphical"]),
            "graphical_increment_over_fresh_stage1": len(stages["stage2_graphical"] - unique),
            "stage1_plus_frozen_graphical_individual_union": len(
                unique | stages["stage2_graphical"]
            ),
            "production_control_individual_diagnostic_matches": len(stages["stage2_control"]),
            "stage3_individual_canonical_matches": len(canonical_matches),
            **parent_metrics(members, stage3["handoffs"], stage1_matches),
            "stage3_route_candidate_only": sum(
                item["route"] == "candidate_only" for item in stage3["handoffs"]
            ),
            "stage3_automatic_relationships": sum(
                state == "verified_review" for state in stage3["relationships"].values()
            ),
        }
        routes = scored_routes(reference, stage3["handoffs"], role_matches)
        aggregate.update(counts)
        for role, data in routes.items():
            aggregate.update(
                {f"{role}_{key}": data[key] for key in ("exact", "proposed", "expected")}
            )
        docs[name] = {
            "counts": counts,
            "tags": dict(tag_counts),
            "role_metrics": routes,
            "stage2": claims,
            "relationship_sample": edge_counts,
            "reviewed_merge_or_hold": independent["relationships"],
            "stage1_recognized_ids": sorted(unique),
            "diagnostic_only_recoveries": sorted(stages["stage2_graphical"] - unique),
        }
    out = private_destination(output)
    publish(
        out,
        {
            "review_sha256": identity_hash(review),
            "aggregate": dict(aggregate),
            "tags": dict(aggregate_tags),
            "relationship_sample": dict(aggregate_edges),
            "equipment_types": {key: dict(row) for key, row in by_type.items()},
            "documents": docs,
        },
    )
    return docs


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("source", "archive", "execution", "review_path", "output"):
        cli.add_argument(field, type=Path)
    score(**vars(cli.parse_args()))
