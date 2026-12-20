"""Trace a settled attribute-routing archive against an offline engineering reference."""

import argparse
import json
import os
from collections import Counter
from pathlib import Path

from powerforge_extraction.identities import canonical_json, identity_hash

from .evidence_evaluation import page_metrics, validate_reference
from .ledger import (
    admission_state,
    admit,
    locked_run,
    publish,
    read_json,
    unique_keys,
    verify_settlement,
)
from .planning import attribute_hint, project_plan, stage_zero_uses
from .requests import DOCUMENT_CONSOLIDATION, PAGE_ANALYSIS, Request, sha

APPLICABLE = {"direct", "selection_dependent"}


def proposal_pages(records, allowed):
    if not isinstance(records, list):
        return set()
    return {
        item["page"]
        for item in records
        if isinstance(item, dict) and type(item.get("page")) is int and item["page"] in allowed
    }


def matching_records(records, page):
    if not isinstance(records, list):
        return []
    return [
        record
        for record in records
        if isinstance(record, dict)
        and any(record.get(key) == page for key in ("page", "source", "target", "selection_page"))
    ]


def covers(record, page):
    return any(span["first"] <= page <= span["last"] for span in record["pages"])


def evidence_check(proposal, row):
    index = proposal["hint"]
    cue = attribute_hint(row, index)
    if row["status"] != "completed":
        return "page_analysis_unavailable"
    if cue is None or cue["basis"] not in APPLICABLE:
        return "no_applicable_attribute_hint"
    if (cue["basis"] == "selection_dependent") != (proposal["selection_page"] is not None):
        return "basis_dependency_mismatch"
    return "hint_and_dependency_shape_match"


def archive_units(directory, binding, summaries):
    """Verify content-bound settlement records, including the exact text-only Stage 1 bodies."""
    for meta in summaries:
        stage, pages = meta["stage"], tuple(meta["pages"])
        unit = directory / "units" / meta["identity"]
        inspection = read_json(unit / "request.json")
        body = canonical_json(inspection.pop("redacted_body")).encode()
        if meta != inspection or stage not in {PAGE_ANALYSIS, DOCUMENT_CONSOLIDATION}:
            raise ValueError("Request inspection and run summary disagree")
        expected_identity = identity_hash(
            {
                "stage": stage,
                "source_sha256": binding["source_sha256"],
                "pages": pages,
                "profile": binding["profile"],
                "body_sha256": meta["body_sha256"],
                "renditions": meta["renditions"],
                "upstream": meta["upstream"],
            }
        )
        if expected_identity != meta["identity"] or (
            stage == DOCUMENT_CONSOLIDATION and sha(body) != meta["body_sha256"]
        ):
            raise ValueError("Archived request binding or Stage 1 body mismatch")
        request = Request(
            stage=stage,
            pages=pages,
            identity=meta["identity"],
            body_sha256=meta["body_sha256"],
            body=body,
            image_tokens=meta["image_tokens"],
            estimated_input=meta["estimated_input_tokens"],
            output_cap=meta["max_output_tokens"],
            rendition=tuple(meta["renditions"]),
            upstream=tuple(meta["upstream"]),
            attribute_routing=True,
        )
        attempt = read_json(unit / "latest.json")
        digest = verify_settlement(unit, request, attempt)
        input_file = unit / f"input-{attempt['attempt_id']}.json"
        raw = read_json(input_file) if input_file.is_file() else {}
        if raw.get("status") == "completed":
            if admission_state(
                {"request_identity": request.identity} | admit(request, raw["output"])
            ) != admission_state(attempt):
                raise ValueError("Raw fixture did not reproduce its archived admission")
        archived = (
            "missing"
            if not input_file.is_file() or raw.get("status") == "missing"
            else "recorded"
            if raw.get("status") == "completed"
            else "noncompleted"
        )
        yield request, attempt, digest, raw, archived


def load_trace(directory, plan, rows, summary):
    by_page = {row["page"]: row for row in rows}
    stage_zero = {}
    stage_one = []
    projections = {item["request_identity"]: item for item in plan["completed_windows"]}
    source_parents = set()
    reduction_parents = set()
    units = list(archive_units(directory, plan, summary["requests"]))
    for request, attempt, digest, raw, archived in units:
        if request.stage != PAGE_ANALYSIS:
            continue
        entries = {record["page"]: record for record in (attempt["output"] or {}).get("pages", [])}
        raw_output = raw.get("output")
        raw_rows = raw_output.get("pages") if isinstance(raw_output, dict) else None
        for page in request.pages:
            row = by_page[page]
            if (
                page in stage_zero
                or row["analysis"] != entries.get(page)
                or row["status"]
                != attempt.get("page_statuses", {}).get(str(page), attempt["status"])
                or row["settlement_identity"] != digest
            ):
                raise ValueError("Stage 0 page index disagrees with settlement")
            stage_zero[page] = {
                "request_identity": request.identity,
                "response_archive": archived,
                "recorded_rows": [
                    record
                    for record in (raw_rows if isinstance(raw_rows, list) else [])
                    if isinstance(record, dict) and record.get("page") == page
                ],
                "diagnostics": [
                    item for item in attempt.get("diagnostics", []) if page in item["pages"]
                ],
            }
        source_parents.add(digest)

    for page in by_page.keys() - stage_zero.keys():
        row = by_page[page]
        expected_digest = identity_hash(
            {"source": plan["source_sha256"], "page": page, "status": row["status"]}
        )
        if row["analysis"] is not None or row["settlement_identity"] != expected_digest:
            raise ValueError(
                "Stage 0 row has no verifiable settlement or unavailable-page identity"
            )
        source_parents.add(expected_digest)

    for request, attempt, digest, raw, archived in units:
        if request.stage != DOCUMENT_CONSOLIDATION:
            continue
        body = json.loads(request.body)
        context = json.loads(body["input"][0]["content"][0]["text"])
        final = context["whole_document"]
        parent_set = source_parents if "page_rows" in context else reduction_parents
        if not set(request.upstream) <= parent_set:
            raise ValueError("Stage 1 request has unverifiable upstream settlements")
        expected = projections.pop(request.identity, None)
        output = attempt["output"]
        if expected != (
            {
                "request_identity": request.identity,
                "scope": "document" if final else "window",
                "proposal": output,
            }
            if output is not None
            else None
        ):
            raise ValueError("Stage 1 plan projection disagrees with settlement")
        if not final:
            reduction_parents.add(digest)
        raw_output = raw.get("output")
        stage_one.append(
            {
                "scope": [request.pages[0], request.pages[-1]],
                "final": final,
                "request_identity": request.identity,
                "status": attempt["status"],
                "response_archive": archived,
                "raw": raw_output if isinstance(raw_output, dict) else {},
                "admitted": output,
                "diagnostics": attempt.get("diagnostics", []),
            }
        )
    final = [record for record in stage_one if record["final"]]
    if (
        projections
        or len(final) > 1
        or plan["whole_document_result"] != (final[0]["admitted"] if final else None)
    ):
        raise ValueError("Whole-document result disagrees with the archived Stage 1 plan")
    return stage_zero, stage_one


def reconstruct_admission(rows, plan, stages):
    """Regenerate the local decisions from archived admissions before scoring."""
    proposals, failures, scope_by_request, diagnostics = [], [], {}, []
    final = None
    for record in stages:
        start, end = record["scope"]
        pages = tuple(range(start, end + 1))
        request_id, is_final = record["request_identity"], record["final"]
        if is_final:
            final = record["admitted"]
        diagnostics.extend(
            item | {"request_identity": request_id, "final": is_final}
            for item in record["diagnostics"]
        )
        if record["admitted"] is None:
            failures.append((pages, f"consolidation_{record['status']}"))
        else:
            proposals.append((request_id, is_final, record["admitted"]))
            scope_by_request[request_id] = pages
            if record["status"] == "partial":
                affected = sorted(
                    {page for item in record["diagnostics"] for page in item["pages"]}
                )
                failures.extend(
                    ((page,), "consolidation_component_quarantined") for page in affected
                )
    if not any(record["final"] for record in stages):
        failures.append(
            (tuple(row["page"] for row in rows), "whole_document_consolidation_unavailable")
        )
    failure_index = {(pages[0], pages[-1], reason) for pages, reason in failures}
    stored_failures = {(*item["scope"], item["reason"]) for item in plan["failed_scopes"]}
    if stored_failures != failure_index:
        raise ValueError("Cannot reconstruct all stored recovery scopes from the request archive")
    projected, selection, _ = project_plan(
        rows,
        proposals,
        failures,
        scope_by_request,
        final,
        diagnostics,
        attribute_routing=True,
    )
    selection = selection["attribute_selection"]
    if identity_hash(selection) != identity_hash(plan["attribute_selection"]):
        raise ValueError("Stored shortlist differs from reconstructed local admission")
    fields = (
        "page",
        "status",
        "analysis",
        "settlement_identity",
        "review_reasons",
        "uses",
        "retained",
    )

    def comparable(records):
        return [{key: row[key] for key in fields} for row in records]

    if identity_hash(comparable(projected)) != identity_hash(comparable(plan["pages"])):
        raise ValueError("Stored page routing differs from reconstructed local admission")
    return {row["page"]: row for row in projected}, selection


def trace_pages(gold, rows, plan, stage_zero, stage_one):
    expected = set(gold["engineer_selected_pages"])
    indexed_rows = {row["page"]: row for row in rows}
    allowed = set(indexed_rows)
    stages = {
        "stage_zero_identification": set(),
        "stage_zero_direct": set(),
        "stage_zero_selection_dependent": set(),
        "stage_zero_applicable_union": set(),
    }
    for page, row in indexed_rows.items():
        if row["status"] != "completed" or row["analysis"] is None:
            continue
        analysis = row["analysis"]
        bases = {cue["basis"] for cue in analysis["attribute_evidence"]}
        if "recognition" in stage_zero_uses(analysis):
            stages["stage_zero_identification"].add(page)
        for basis in sorted(APPLICABLE & bases):
            stages[f"stage_zero_{basis}"].add(page)
        if APPLICABLE & bases:
            stages["stage_zero_applicable_union"].add(page)

    for label, final in (("window", False), ("final", True)):
        group = [record for record in stage_one if record["final"] == final]
        for variant in ("raw", "admitted"):
            if variant == "admitted":
                scoped = [record for record in group if record["admitted"] is not None]
            else:
                scoped = [record for record in group if "attribute_candidates" in record["raw"]]
            stages[f"{label}_{variant}_proposals"] = (
                set().union(
                    *(
                        proposal_pages(record[variant].get("attribute_candidates", []), allowed)
                        for record in scoped
                    )
                )
                if scoped and (variant == "admitted" or len(scoped) == len(group))
                else None
            )
    final_rows, selection = reconstruct_admission(rows, plan, stage_one)
    stages["final_shortlist"] = None if selection is None else set(selection["pages"])

    groups = {row["id"]: set(row["pages"]) for row in gold["extraction_groups"]}
    reference_rows = {row["page"]: row for row in gold["pages"]}
    traces = []
    # Partial raw archives still support positive observations, never a claim of silence.
    window_raw = set().union(
        *(
            proposal_pages(record["raw"].get("attribute_candidates", []), allowed)
            for record in stage_one
            if not record["final"]
        )
    )
    final_raw = set().union(
        *(
            proposal_pages(record["raw"].get("attribute_candidates", []), allowed)
            for record in stage_one
            if record["final"]
        )
    )
    misses = Counter()
    for page in sorted(expected | (stages["final_shortlist"] or set())):
        if page not in expected:
            finding = "additional_shortlist_page"
        elif stages["final_shortlist"] is None:
            finding = (
                "final_response_unavailable"
                if any(
                    record["final"] and record["response_archive"] != "recorded"
                    for record in stage_one
                )
                else "final_shortlist_unavailable"
            )
        elif indexed_rows[page]["status"] != "completed":
            finding = "stage_zero_analysis_unavailable"
        elif page in stages["final_shortlist"]:
            finding = "matched"
        elif page not in stages["stage_zero_applicable_union"]:
            finding = (
                "stage_zero_applicable_hint_missing"
                if (stage_zero.get(page) or {}).get("response_archive") == "recorded"
                else "stage_zero_response_unavailable"
            )
        elif page in (stages["final_admitted_proposals"] or set()):
            finding = "local_admission_blocked"
        elif page in final_raw:
            finding = "final_proposal_quarantined"
        elif any(
            record["final"] and record["response_archive"] != "recorded" for record in stage_one
        ):
            finding = "final_response_unavailable"
        elif page in (stages["window_admitted_proposals"] or set()):
            finding = "window_proposal_omitted_at_reduction"
        elif page in window_raw:
            finding = "window_proposal_quarantined_and_not_recovered"
        elif any(
            not record["final"]
            and record["scope"][0] <= page <= record["scope"][1]
            and record["response_archive"] != "recorded"
            for record in stage_one
        ):
            finding = "window_response_unavailable"
        else:
            finding = "no_window_or_final_attribute_proposal"
        if page in expected and finding != "matched":
            misses[finding] += 1

        consolidation = []
        for record in stage_one:
            if not record["scope"][0] <= page <= record["scope"][1]:
                continue
            raw = record["raw"]
            admitted = record["admitted"] or {}
            proposals = matching_records(admitted.get("attribute_candidates", []), page)
            consolidation.append(
                {
                    **{
                        key: record[key]
                        for key in (
                            "scope",
                            "final",
                            "request_identity",
                            "status",
                            "response_archive",
                        )
                    },
                    "raw_candidates_or_dependents": matching_records(
                        raw.get("attribute_candidates", []), page
                    ),
                    "admitted_candidates_or_dependents": [
                        proposal
                        | {
                            "evidence_check": evidence_check(
                                proposal, indexed_rows[proposal["page"]]
                            )
                        }
                        for proposal in proposals
                    ],
                    "relationships": matching_records(admitted.get("relationships", []), page),
                    "uses": [item for item in admitted.get("uses", []) if covers(item, page)],
                    "unresolved": [
                        item for item in admitted.get("unresolved", []) if covers(item, page)
                    ],
                    "quarantine": [item for item in record["diagnostics"] if page in item["pages"]],
                }
            )
        traces.append(
            {
                "page": page,
                "benchmark_page": reference_rows[page],
                "earliest_observable_routing_outcome": finding,
                "stage_zero": indexed_rows[page] | {"archive": stage_zero.get(page)},
                "stage_one": consolidation,
                "local_admission": {
                    "decisions": [
                        item
                        for item in (selection or {}).get("proposals", [])
                        if item["page"] == page
                    ],
                    "uses": final_rows[page]["uses"],
                    "review_reasons": final_rows[page]["review_reasons"],
                    "retained": final_rows[page]["retained"],
                },
            }
        )
    return {
        "stage_metrics": {
            key: None
            if pages is None
            else {
                **page_metrics(expected, pages),
                "equipment_specific_pages": {
                    group: {"matched": sorted(pages & members), "expected": len(members)}
                    for group, members in groups.items()
                },
            }
            for key, pages in stages.items()
        },
        "earliest_observable_misses": dict(misses),
        "recorded_stage_one_scopes": [
            {
                key: record[key]
                for key in ("scope", "final", "status", "response_archive", "diagnostics")
            }
            for record in stage_one
        ],
        "traces": traces,
    }


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    archive, destination = args.archive.resolve(), args.destination.resolve()
    if destination == archive or archive in destination.parents:
        raise ValueError("Write diagnostics outside the settled trial")
    plan = read_json(archive / "plan.json")
    source = plan["source_sha256"]
    profile = plan["profile"]
    if profile.get("attribute_routing") is not True:
        raise ValueError("Expected a settled attribute-routing trial")
    frozen = args.reference.read_bytes()
    if sha(frozen) != read_json(archive / "provider-accounting.json")["reference_sha256"]:
        raise ValueError("Reference differs from the frozen trial snapshot")
    reference = json.loads(frozen, object_pairs_hook=unique_keys)
    (gold,) = [doc for doc in reference["documents"] if doc["source_sha256"] == source]
    pages = read_json(archive / "page-analysis.json")
    summary = read_json(archive / "summary.json")
    binding = {"source_sha256": source, "profile": profile, "page_count": plan["page_count"]}
    if any({key: item[key] for key in binding} != binding for item in (pages, summary)):
        raise ValueError("Run artifacts disagree on the bound source and profile")
    rows = pages["pages"]
    if [row["page"] for row in rows] != list(range(1, binding["page_count"] + 1)):
        raise ValueError("Expected every original page once and in order")
    validate_reference(gold, {row["page"] for row in rows})
    stage_zero, stage_one = load_trace(archive, plan, rows, summary)
    report = trace_pages(gold, rows, plan, stage_zero, stage_one)
    with locked_run(destination):
        path = destination / "attribute-trace.json"
        if path.exists():
            raise ValueError("Diagnostic output already exists")
        publish(
            path,
            {
                "source_sha256": source,
                "reference_sha256": sha(frozen),
                "plan_sha256": sha((archive / "plan.json").read_bytes()),
                **report,
            },
        )
    print("Offline attribute trace written locally.")


if __name__ == "__main__":
    main()
