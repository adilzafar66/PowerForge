"""Independent scoring for the H.9B archived projection. Never imported by execution."""

import argparse
from collections import Counter
from pathlib import Path

from powerforge_extraction.identities import identity_hash

from .direct_review import private_destination
from .h9_archive import bind_targeted
from .ledger import publish, read_json
from .multidocument_scoring import reopen_reference
from .requests import sha


def evidence_metrics(reference, handoffs, matches):
    """Score exact roles without assuming a page outside gold is irrelevant."""
    observed, known = set(), set()
    refs = {occurrence.id: occurrence for occurrence in reference.occurrences}
    for item in handoffs:
        subject = item["id"]
        match = matches.get(subject)
        occurrence = refs.get(match)
        for row in item["associations"]:
            if row["role"] not in {"primary", "selection"}:
                continue
            role, page = row["role"], row["page"]
            observed.add((match or f"unmatched:{subject}", role, page))
            if occurrence:
                corresponding = {x.page for x in getattr(occurrence, role)}
                opposite = {
                    x.page
                    for x in getattr(occurrence, "selection" if role == "primary" else "primary")
                }
                identified = {x.page for x in occurrence.identification}
                if page in corresponding:
                    category = "exact"
                elif page in opposite:
                    category = "other_reference_role"
                elif page in identified:
                    category = "identification_only"
                else:
                    category = "outside_exact_needs_review"
            else:
                category = "unmatched_subject"
            known.add((match or f"unmatched:{subject}", role, page, category))
    expected = {
        (row.id, role, item.page)
        for row in reference.occurrences
        for role in ("primary", "selection")
        for item in getattr(row, role)
    }
    result = {}
    for role in ("primary", "selection"):
        hits = {row for row in observed & expected if row[1] == role}
        offered = {row for row in observed if row[1] == role}
        counts = Counter()
        counts.update(detail[3] for detail in known if detail[1] == role)
        result[role] = {
            "exact": len(hits),
            "proposed": len(offered),
            "expected": sum(row[1] == role for row in expected),
            "categories": dict(counts),
        }
    return result


TAG_OUTCOMES = (
    "tag_correct",
    "tag_incorrect",
    "missing_tag",
    "spurious_tag",
    "correct_null",
    "competing_tags",
)


def tag_outcome(expected, claims):
    """Vote once per matched physical identity. Two printed claims are a conflict."""
    printed = claims - {None}
    if len(printed) > 1:
        return "competing_tags"
    if expected is None:
        return "spurious_tag" if printed else "correct_null"
    if not printed:
        return "missing_tag"
    return "tag_correct" if printed == {expected} else "tag_incorrect"


def tag_metrics(source_tags, baseline, targeted):
    """Keep tag accuracy and exposure to genuine missing-tag recovery separate."""
    counts = Counter(exposed_missing_tag=0, recovered_missing_tag=0)
    for arm, observed in (("baseline", baseline), ("targeted", targeted)):
        for state in (*TAG_OUTCOMES, "printed_tag", "untagged"):
            counts[f"{arm}_{state}"] = 0
        for key, claims in observed.items():
            if key not in source_tags:
                continue
            expected = source_tags[key]
            outcome = tag_outcome(expected, claims)
            counts[f"{arm}_{'printed_tag' if expected is not None else 'untagged'}"] += 1
            counts[f"{arm}_{outcome}"] += 1
            if arm == "baseline" and outcome == "missing_tag" and key in targeted:
                counts["exposed_missing_tag"] += 1
                counts["recovered_missing_tag"] += (
                    tag_outcome(expected, targeted[key]) == "tag_correct"
                )
    return counts


def run(source, archive, preview, output):
    output = private_destination(output)
    plan = read_json(preview / "manifest.json")
    replay = read_json(preview / "replay.json")
    if (
        identity_hash(plan["entries"]) != plan["binding"]
        or identity_hash(replay) != plan["replay_binding"]
        or any(
            sha((preview / f"{item['key']}.json").read_bytes()) != item["body_sha256"]
            or sha((preview / f"{item['key']}-count.json").read_bytes()) != item["count_sha256"]
            for item in plan["entries"]
        )
    ):
        raise ValueError("Preview inventory differs before evaluating")
    h6 = archive / "r13h6"
    reviews = read_json(h6 / "recovery-judgments.json")["documents"]
    targeted = read_json(h6 / "live-judgments.json")["targeted"]
    total = Counter()
    tags_total = Counter()
    by_doc = {}
    for name, doc in replay.items():
        reference = reopen_reference(h6 / "corrected" / f"{name}.json", source / f"{name}.pdf")
        h4 = archive / "r13h4"
        live_raw = h4 / "live" / name / "review" / "provider-response.bin"
        if (
            sha(live_raw.read_bytes()) != doc["response_sha256"]
            or reference.source_sha256 != doc["source_sha256"]
        ):
            raise ValueError("Evaluation source or archive differs")
        historical = read_json(h4 / "judgments" / f"{name}.json")["occurrences"]
        adjudicated = reviews.get(name, historical)
        refs = {item.id: item for item in reference.occurrences}
        handoffs = doc["stage1_handoff"]["handoffs"]
        provider_ids = {row["id"] for row in handoffs}
        matches = {
            row["subject_id"]: row["occurrence_id"]
            for row in adjudicated
            if row["subject_id"] in provider_ids and row["occurrence_id"] in refs
        }
        grouped = {
            key
            for row in adjudicated
            if row["subject_id"] in provider_ids
            for key in row["grouped_occurrences"]
        }
        individual = {key for key, row in refs.items() if row.individual}
        matched = set(matches.values()) & individual
        missing = individual - matched
        declared_pages = set(doc["original_targets"])
        queue = {
            row["page"]
            for row in plan["target_queue"]
            if row["document"] == name and row["state"] == "preview"
        }
        all_coverage = {
            row["page"]
            for row in plan["target_queue"]
            if row["document"] == name
            and {"independent_inventory_gap", "adjacent_inventory_continuation"}.intersection(
                row["reasons"]
            )
        }
        pages_for = {key: {loc.page for loc in refs[key].identification} for key in missing}
        silent = {key for key in missing - grouped if not (pages_for[key] & declared_pages)}
        silent_surfaced = {key for key in silent if pages_for[key] & all_coverage}
        silent_queued = {key for key in silent_surfaced if pages_for[key] & queue}
        target_matches = set()
        attempted_tags = {}
        target_dispositions = Counter()
        for item in doc["historical_targeted_reuse"]:
            key = f"targeted-{name}-{item['page']:03d}"
            record, rows = bind_targeted(h6 / "live" / key)
            judgment = targeted[key]
            if any(
                judgment[part] != record[part] for part in ("request_sha256", "response_sha256")
            ):
                raise ValueError("Historical targeted judgment differs")
            for observation in rows:
                reviewed = judgment["rows"][observation["local_ref"]]
                if identity_hash(observation) != reviewed["observation_sha256"]:
                    raise ValueError("Targeted judgment refers to different evidence")
                target_dispositions[reviewed["disposition"]] += 1
                if reviewed["disposition"] == "match":
                    target_matches.add(reviewed["occurrence_id"])
                if reviewed["disposition"] in {"match", "duplicate"}:
                    attempted_tags.setdefault(reviewed["occurrence_id"], set()).add(
                        observation["tag"]
                    )
        tags = {
            key: row["source_tag"]
            for key, row in read_json(archive / "r13h7d" / "corrected" / f"{name}.json")[
                "occurrences"
            ].items()
            if "source_tag" in row and key in individual
        }
        baseline_tags = {}
        for handoff in handoffs:
            occurrence = matches.get(handoff["id"])
            if occurrence not in individual:
                continue
            claims = {
                identity["value"]
                for node in handoff["observations"]
                for identity in node["identity"]
                if identity["role"] == "tag"
            }
            baseline_tags.setdefault(occurrence, set()).update(claims or {None})
        tag_counts = tag_metrics(tags, baseline_tags, attempted_tags)
        tags_total.update(tag_counts)
        page_metrics = evidence_metrics(reference, handoffs, matches)
        counts = {
            "expected_individual": len(individual),
            "whole_document_individual_matches": len(matched),
            "targeted_archived_new_matches": len((target_matches & individual) - matched),
            "silent_missing_under_baseline": len(silent),
            "silent_signal_reach": len(silent_surfaced),
            "silent_queued_reach": len(silent_queued),
            "archived_missing_page_reach": sum(
                bool(pages_for[key] & declared_pages) for key in missing
            ),
            "proposed_missing_page_reach": sum(bool(pages_for[key] & queue) for key in missing),
        }
        total.update(counts)
        for role, metrics in page_metrics.items():
            total.update(
                {f"{role}_{part}": metrics[part] for part in ("exact", "proposed", "expected")}
            )
        by_doc[name] = {
            **counts,
            "targeted_archived_dispositions": dict(target_dispositions),
            "page_association": page_metrics,
            "tags": dict(tag_counts),
            "silent_review_ids": sorted(silent),
            "silent_surfaced_review_ids": sorted(silent_surfaced),
            "silent_queued_review_ids": sorted(silent_queued),
        }
    publish(
        output,
        {
            "preview_binding": plan["binding"],
            "aggregate": dict(total),
            "tag_metrics": dict(tags_total),
            "documents": by_doc,
        },
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("archive", type=Path)
    cli.add_argument("preview", type=Path)
    cli.add_argument("output", type=Path)
    run(**vars(cli.parse_args()))
