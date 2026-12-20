"""Bounded hierarchical consolidation and conservative, deterministic page uses."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import islice
from time import monotonic

from powerforge_extraction.identities import identity_hash

from .contracts import AdmittedAttributeConsolidation, AdmittedConsolidation, numbers
from .evidence_routing import (
    EVIDENCE_COLUMNS,
    MARK_COLUMNS,
    compact_cue,
    evidence_index,
    pack_cue_categories,
)
from .requests import Request, RequestLimit, consolidation_request

ROLE_USES = {
    "identification": "recognition",
    "support": "support",
    "topology": "topology",
    "study": "study",
    "navigation": "navigation",
}
ENGINEERING_USES = {"recognition", "support", "topology", "study"}


def explicit_page_uses(analysis: dict) -> set[str]:
    return {ROLE_USES[role] for role in analysis["roles"] if role in ROLE_USES}


def stage_zero_uses(analysis: dict) -> set[str]:
    uses = explicit_page_uses(analysis)
    if any(item["context"] == "supply_candidate" for item in analysis["equipment"]) or any(
        cue is not None
        and cue["kind"] in {"identity", "selection"}
        and cue["scope"] == "project"
        and cue["basis"] in {"direct", "selection_dependent"}
        for cue in analysis.get("engineering_evidence", [])
    ):
        uses.add("recognition")
    return uses


@dataclass(frozen=True)
class Window:
    pages: tuple[int, ...]
    summary: dict
    identity: str
    affected_pages: tuple[int, ...] = ()


def scope(pages: tuple[int, ...]) -> list[int]:
    return [pages[0], pages[-1]]


PAGE_COLUMNS = (
    "page",
    "status",
    "page_type",
    "relevance",
    "roles",
    "equipment",
    "references",
    "section_hint",
    "continuation_hint",
    "uncertainty_reasons",
    "relevance_reason",
)
TYPE_COLUMNS = ("type", "context", "subtype", "other_label")
ANCHOR_COLUMNS = ("kind", "text")
ATTRIBUTE_COLUMNS = ("basis", "equipment_type", "field_family", "anchor")
WINDOW_COLUMNS = {
    "equipment": ("pages", "equipment"),
    "sections": ("pages", "section_id", "label", "type"),
    "relationships": ("source", "target", "kind", "reason"),
    "uses": ("pages", "uses", "reason"),
    "unresolved": ("pages", "reason", "awaiting_selection_hint"),
    "attribute_candidates": ("page", "hint", "selection_page", "reason"),
}


EVIDENCE_WINDOW_COLUMNS = {
    key: value for key, value in WINDOW_COLUMNS.items() if key != "attribute_candidates"
} | {"unresolved": ("pages", "reason")}


def compact_window(summary: dict, columns=WINDOW_COLUMNS) -> dict:
    return {
        key: [[item[column] for column in columns[key]] for item in value]
        if key in columns
        else value
        for key, value in summary.items()
    }


def compact_page(
    row: dict,
    *,
    attribute_routing: bool = False,
    evidence_routing: bool = False,
) -> list:
    output = row["analysis"]
    if output is None:
        column_count = len(PAGE_COLUMNS) + attribute_routing + 2 * evidence_routing
        return [row["page"], row["status"], *([None] * (column_count - 2))]
    data = output | {
        "status": row["status"],
        "equipment": [[item[key] for key in TYPE_COLUMNS] for item in output["equipment"]],
        "references": [[item[key] for key in ANCHOR_COLUMNS] for item in output["references"]],
    }
    values = [data[key] for key in PAGE_COLUMNS]
    if attribute_routing:
        evidence = output.get("attribute_evidence")
        values.append(
            None
            if evidence is None
            else [[item[key] for key in ATTRIBUTE_COLUMNS] for item in evidence]
        )
    if evidence_routing:
        values.extend(
            (
                [compact_cue(cue) for cue in output["engineering_evidence"]],
                output["evidence_overflow"],
            )
        )
    return values


def candidates(rows: list[dict]) -> list[dict]:
    """Index literal anchors across the whole document without asserting equivalence."""
    anchors = defaultdict(set)
    for row in rows:
        for ref in (row["analysis"] or {}).get("references", []):
            if ref["kind"] in {"tag", "model", "feature", "drawing"}:
                key = ref["kind"], " ".join(ref["text"].casefold().split())
                anchors[key].add(row["page"])
    return [
        {"kind": kind, "anchor": anchor, "pages": sorted(pages)}
        for (kind, anchor), pages in sorted(anchors.items())
        if len(pages) > 1
    ]


def consolidate(source, rows, profile, material, execute):
    """Use complete rows in the first pass and bound every subsequent reduction."""
    proposed = []
    proposal_scopes = {}
    failures = []
    consolidation_diagnostics = []
    local_anchors = candidates(rows)
    type_pages = defaultdict(set)
    stage_zero_unresolved = []
    candidate_cues = []
    for row in rows:
        analysis = row["analysis"]
        if (
            row["status"] != "completed"
            or analysis is None
            or analysis["relevance"] == "uncertain"
            or analysis["uncertainty_reasons"]
        ):
            stage_zero_unresolved.append(row["page"])
        for hint in (analysis or {}).get("equipment", []):
            type_pages[tuple(hint[column] for column in TYPE_COLUMNS)].add(row["page"])
        if profile.attribute_routing and analysis is not None and row["status"] == "completed":
            candidate_cues.extend(
                [row["page"], index, *(cue[key] for key in ATTRIBUTE_COLUMNS)]
                for index, cue in enumerate(analysis.get("attribute_evidence") or [], start=1)
                if cue["basis"] in {"direct", "selection_dependent"}
            )
    rare_types = [
        (hint, sorted(pages))
        for hint, pages in type_pages.items()
        if len(pages) <= max(3, len(rows) // 20)
    ]
    planning_started = monotonic()

    def accept(request, final, result):
        diagnostics = result.get("diagnostics", [])
        identity = result.get("admission_sha256") or identity_hash(
            {
                "request": request.identity,
                "result": result["result_sha256"],
                "status": result["status"],
                "diagnostics": diagnostics,
            }
        )
        consolidation_diagnostics.extend(
            issue | {"request_identity": request.identity, "final": final} for issue in diagnostics
        )
        output = result["output"]
        affected = ()
        if output is None:
            affected = request.pages
            failures.append((affected, f"consolidation_{result['status']}"))
        else:
            proposed.append((request.identity, final, output))
            if profile.attribute_routing:
                proposal_scopes[request.identity] = request.pages
            if result["status"] == "partial":
                affected = tuple(sorted({page for issue in diagnostics for page in issue["pages"]}))
                # Use singleton spans so scattered errors do not mark intervening pages.
                failures.extend(
                    ((page,), "consolidation_component_quarantined") for page in affected
                )
        return Window(request.pages, output or {"status": result["status"]}, identity, affected)

    def first_pass(group, final):
        pages = tuple(row["page"] for row in group)
        parent_ids = tuple(dict.fromkeys(row["settlement_identity"] for row in group))
        page_rows = [
            compact_page(
                row,
                attribute_routing=profile.attribute_routing,
                evidence_routing=profile.evidence_routing,
            )
            for row in group
        ]
        cue_category_labels = (
            pack_cue_categories(cue for row in page_rows for cue in (row[-2] or []))
            if profile.evidence_routing
            else []
        )
        try:
            request = consolidation_request(
                source,
                pages,
                {
                    "scope": scope(pages),
                    "whole_document": final,
                    "page_columns": PAGE_COLUMNS
                    + (("attribute_evidence",) if profile.attribute_routing else ())
                    + (
                        ("engineering_evidence", "evidence_overflow")
                        if profile.evidence_routing
                        else ()
                    ),
                    "equipment_columns": TYPE_COLUMNS,
                    "reference_columns": ANCHOR_COLUMNS,
                    "page_rows": page_rows,
                    **(
                        {"attribute_columns": ATTRIBUTE_COLUMNS}
                        if profile.attribute_routing
                        else {}
                    ),
                    **(
                        {
                            "cue_columns": EVIDENCE_COLUMNS,
                            "mark_columns": MARK_COLUMNS,
                            "cue_category_labels": cue_category_labels,
                        }
                        if profile.evidence_routing
                        else {}
                    ),
                },
                parent_ids,
                profile,
                material,
            )
        except RequestLimit:
            if len(group) == 1:
                failures.append((pages, "consolidation_single_page_input_limit"))
                return [Window(pages, {"status": "input_limit"}, identity_hash(parent_ids))]
            pivot = len(group) // 2
            return first_pass(group[:pivot], False) + first_pass(group[pivot:], False)
        return [(request, final)]

    def reduce(group, final):
        pages = tuple(page for child in group for page in child.pages)
        parent_ids = tuple(child.identity for child in group)
        relevant_anchors = [
            candidate
            for candidate in local_anchors
            if pages[0] <= candidate["pages"][0] and candidate["pages"][-1] <= pages[-1]
        ]
        columns = (
            EVIDENCE_WINDOW_COLUMNS
            if profile.evidence_routing
            else WINDOW_COLUMNS
            if profile.attribute_routing
            else None
        )
        child_windows = [
            {
                "scope": scope(child.pages),
                "summary": (
                    compact_window(child.summary, columns) if columns is not None else child.summary
                ),
            }
            | ({"recovery_pages": child.affected_pages} if child.affected_pages else {})
            for child in group
        ]
        context = {
            "scope": scope(pages),
            "whole_document": final,
            "windows": child_windows,
            "repeated_source_anchors": relevant_anchors,
            "minority_equipment": [
                {"equipment": dict(zip(TYPE_COLUMNS, hint, strict=True)), "pages": matching}
                for hint, occurrences in rare_types
                if (matching := [page for page in occurrences if pages[0] <= page <= pages[-1]])
            ],
            "unresolved_page_analysis": [
                page for page in stage_zero_unresolved if pages[0] <= page <= pages[-1]
            ],
        }
        if profile.attribute_routing:
            # The final pass can resolve a selection from another window even
            # when neither window could propose the complete candidate.
            cues = [cue for cue in candidate_cues if pages[0] <= cue[0] <= pages[-1]]
            types = sorted({cue[3] for cue in cues if cue[3] is not None})
            type_indexes = {name: index for index, name in enumerate(types)}
            context["attribute_index_columns"] = (
                "page",
                "hint",
                "basis",
                "equipment_type_index",
                "field_family",
                "anchor",
            )
            context["attribute_equipment_types"] = types
            context["attribute_index"] = [
                [page, hint, basis, type_indexes.get(equipment_type), field, anchor]
                for page, hint, basis, equipment_type, field, anchor in cues
            ]
            context["window_columns"] = WINDOW_COLUMNS
        if profile.evidence_routing:
            context["window_columns"] = EVIDENCE_WINDOW_COLUMNS
            index = evidence_index([row for row in rows if pages[0] <= row["page"] <= pages[-1]])
            index["cue_category_labels"] = pack_cue_categories(
                cue for _, _, cue in index["cue_index"]
            )
            context["engineering_index"] = index
        try:
            request = consolidation_request(
                source, pages, context, parent_ids, profile, material, final_reduction=final
            )
            return accept(request, final, execute(request))
        except RequestLimit:
            return None

    all_pages = tuple(row["page"] for row in rows)
    initial: list[tuple[Request, bool] | Window] = []
    for start in range(0, len(rows), profile.window_pages):
        initial.extend(
            first_pass(
                rows[start : start + profile.window_pages],
                len(rows) <= profile.window_pages,
            )
        )
    windows = []
    with ThreadPoolExecutor(profile.per_document) as pool:
        for offset in range(0, len(initial), profile.per_document):
            group = initial[offset : offset + profile.per_document]
            results = iter(
                pool.map(execute, (item[0] for item in group if not isinstance(item, Window)))
            )
            for item in group:
                if isinstance(item, Window):
                    windows.append(item)
                else:
                    request, is_final = item
                    windows.append(accept(request, is_final, next(results)))
    if len(windows) == 1:
        final = windows[0]
    else:
        final = None
        while len(windows) > 1 and final is None:
            final = reduce(windows, True)
            if final is not None:
                break
            smaller = []
            window_iter = iter(windows)
            while group := list(islice(window_iter, 2)):
                if len(group) == 1:
                    smaller.extend(group)
                    continue
                reduction = reduce(group, False) if len(windows) > 2 else None
                if reduction is None:
                    pair_pages = group[0].pages + group[1].pages
                    failures.append((pair_pages, "consolidation_reduction_input_limit"))
                    reduction = Window(
                        pair_pages,
                        {
                            "status": "local_merge_input_limit",
                            "windows": [scope(child.pages) for child in group],
                        },
                        identity_hash([child.identity for child in group]),
                    )
                smaller.append(reduction)
            windows = smaller
    if final is None:
        failures.append((all_pages, "whole_document_consolidation_unavailable"))

    final_output = None if final is None else final.summary
    page_plan, selection, incomplete = project_plan(
        rows,
        proposed,
        failures,
        proposal_scopes,
        final_output,
        consolidation_diagnostics,
        attribute_routing=profile.attribute_routing,
        allow_exclusions=not profile.evidence_routing,
    )
    document_type = (final_output or {}).get("document_type") or "UNKNOWN"
    handoff = {}
    if profile.evidence_routing:
        handoff["evidence_handoff"] = evidence_index(rows) | {
            "source_sha256": source,
            "page_settlements": [[row["page"], row["settlement_identity"]] for row in rows],
            "document_consolidation_available": "document_type" in (final_output or {}),
        }
    return {
        "document_type": document_type,
        "whole_document_result": final_output if "document_type" in (final_output or {}) else None,
        "completed_windows": [
            {
                "request_identity": request_id,
                "scope": "document" if final else "window",
                "proposal": proposal,
            }
            for request_id, final, proposal in proposed
        ],
        "status": "partial" if incomplete else "completed",
        "consolidation_diagnostics": consolidation_diagnostics,
        "failed_scopes": [{"scope": scope(pages), "reason": reason} for pages, reason in failures],
        "anchor_candidates": local_anchors,
        "pages": page_plan,
        **selection,
        **handoff,
        "offline_consolidation_ms": round((monotonic() - planning_started) * 1000, 2),
    }


def project_plan(
    rows,
    proposed,
    failures,
    proposal_scopes,
    final_output,
    consolidation_diagnostics,
    *,
    attribute_routing,
    allow_exclusions=True,
):
    """Project page uses and any historical attribute shortlist from admitted inputs."""
    incomplete = failures or any(item["status"] != "completed" for item in rows)
    uncertain = any(
        proposal["unresolved"] or any("review" in use["uses"] for use in proposal["uses"])
        for _, _, proposal in proposed
    )
    provisional = defaultdict(list)
    page_plan = reconcile(
        rows,
        proposed,
        failures,
        allow_exclusions=allow_exclusions and not (incomplete or uncertain),
        proposal_scopes=proposal_scopes,
        provisional=provisional,
    )
    selection = {}
    if attribute_routing:
        unavailable = any(
            issue["final"]
            and issue["path"][:1] == ["attribute_candidates"]
            and not (final_output or {}).get("attribute_candidates")
            for issue in consolidation_diagnostics
        )
        selection = {
            "attribute_selection": (
                project_attribute_selection(page_plan, final_output, provisional)
                if final_output is not None
                and "attribute_candidates" in final_output
                and not unavailable
                else None
            )
        }
        settled = {
            (item["page"], item["hint"])
            for item in (selection["attribute_selection"] or {}).get("proposals", [])
            if item["decision"] == "candidate"
        }
        for row in page_plan:
            pending = {
                reason
                for hint, reason, _ in provisional[row["page"]]
                if (row["page"], hint) not in settled
            }
            if pending:
                row["review_reasons"] = sorted(set(row["review_reasons"]) | pending)
                row["uses"] = sorted(set(row["uses"]) | {"review"})
    return page_plan, selection, incomplete


def reconcile(
    rows: list[dict],
    proposals: list[tuple],
    failures: list[tuple],
    *,
    allow_exclusions: bool,
    proposal_scopes: dict | None = None,
    provisional: dict | None = None,
) -> list[dict]:
    by_page = {}
    relationship_pages = set()
    attribute_pages = set()
    for row in rows:
        output = row["analysis"]
        uses = set()
        review = set()
        if output is None:
            review.add(row["status"])
        else:
            if row["status"] != "completed":
                review.add("page_analysis_component_quarantined")
            uses = stage_zero_uses(output)
            if output["relevance"] == "uncertain" or output["uncertainty_reasons"]:
                review.update(output["uncertainty_reasons"] or ["page_analysis_uncertain"])
            if any(cue["basis"] == "uncertain" for cue in output.get("attribute_evidence", [])):
                review.add("attribute_applicability_uncertain")
            if output.get("evidence_overflow"):
                review.add("engineering_evidence_overflow")
            if any(
                cue is None or cue["basis"] == "uncertain"
                for cue in output.get("engineering_evidence", [])
            ):
                review.add("engineering_evidence_requires_review")
        by_page[row["page"]] = {
            **row,
            "uses": uses,
            "review_reasons": review,
            "proposed_exclusions": [],
            "advisory_equipment": list((output or {}).get("equipment", [])),
        }
    for request_id, final, data in proposals:
        if "attribute_candidates" in data:
            output = AdmittedAttributeConsolidation.model_validate(data)
            for item in output.attribute_candidates:
                attribute_pages.add(item.page)
                if item.selection_page is not None:
                    attribute_pages.add(item.selection_page)
        else:
            output = AdmittedConsolidation.model_validate(data)
        for link in output.relationships:
            relationship_pages.update((link.source, link.target))
        for item in output.equipment:
            equipment = item.equipment.model_dump()
            for page in numbers(item.pages):
                row = by_page[page]
                if equipment not in row["advisory_equipment"]:
                    row["advisory_equipment"].append(equipment)
                if equipment["context"] == "supply_candidate":
                    row["uses"].add("recognition")
        for proposal in output.uses:
            for page in numbers(proposal.pages):
                row = by_page[page]
                if proposal.uses == ["exclusion"]:
                    row["proposed_exclusions"].append({"reason": proposal.reason, "final": final})
                else:
                    row["uses"].update(proposal.uses)
                    if "review" in proposal.uses:
                        row["review_reasons"].add(proposal.reason)
        for uncertainty in output.unresolved:
            for page in numbers(uncertainty.pages):
                row = by_page[page]
                hint = getattr(uncertainty, "awaiting_selection_hint", None)
                if (
                    hint is not None
                    and not final
                    and provisional is not None
                    and proposal_scopes
                    and row["status"] == "completed"
                    and (cue := attribute_hint(row, hint)) is not None
                    and cue["basis"] == "selection_dependent"
                ):
                    provisional[page].append(
                        (hint, uncertainty.reason, proposal_scopes[request_id])
                    )
                else:
                    row["review_reasons"].add(uncertainty.reason)
    for pages, reason in failures:
        for page in pages:
            by_page[page]["review_reasons"].add(reason)

    for row in by_page.values():
        uses = row["uses"]
        review = row["review_reasons"]
        if row["proposed_exclusions"] and row["page"] in relationship_pages:
            review.add("exclusion_conflicts_with_relationship")
        if row["proposed_exclusions"] and row["page"] in attribute_pages:
            review.add("exclusion_conflicts_with_attribute_candidate")
        eligible = (
            row["analysis"] is not None
            and row["analysis"]["relevance"] == "irrelevant"
            and not uses.intersection(ENGINEERING_USES)
            and not review
            and "review" not in uses
        )
        excluded = (
            allow_exclusions
            and eligible
            and any(item["final"] for item in row["proposed_exclusions"])
        )
        if row["proposed_exclusions"] and not excluded:
            review.add("exclusion_requires_review")
        if not uses and not excluded:
            review.add("no_validated_page_use")
        if excluded:
            uses.add("exclusion")
        if review:
            uses.add("review")
        row.update(uses=sorted(uses), review_reasons=sorted(review), retained=not excluded)
    return list(by_page.values())


def attribute_hint(row: dict, index: int) -> dict | None:
    cues = (row["analysis"] or {}).get("attribute_evidence", [])
    return cues[index - 1] if 1 <= index <= len(cues) else None


def project_attribute_selection(page_plan: list[dict], final: dict, provisional: dict) -> dict:
    """Publish only final, evidence-bound candidates. Preserve blocked proposals for review."""
    by_page = {row["page"]: row for row in page_plan}
    selection_links = {
        (link["source"], link["target"])
        for link in final["relationships"]
        if link["kind"] == "selection_to_reference"
    }
    shared_ids = {
        frozenset((link["source"], link["target"]))
        for link in final["relationships"]
        if link["kind"] == "shared_identifier"
    }
    usable_sources = {
        row["page"]: row["analysis"]
        for row in page_plan
        if row["status"] == "completed"
        and not row["review_reasons"]
        and row["analysis"] is not None
        and ENGINEERING_USES.intersection(stage_zero_uses(row["analysis"]))
    }
    ready = set()
    for page, analysis in usable_sources.items():
        bases = {cue["basis"] for cue in analysis.get("attribute_evidence", [])}
        if not provisional.get(page) and (
            "direct" in bases
            or ("selection_dependent" not in bases and "recognition" in stage_zero_uses(analysis))
        ):
            ready.add(page)

    resolved_hints = defaultdict(set)
    decisions = []
    pending = []
    for candidate in final["attribute_candidates"]:
        page = candidate["page"]
        row = by_page[page]
        selection = candidate["selection_page"]
        cue = attribute_hint(row, candidate["hint"])
        item = candidate | {"evidence": cue}
        decision = "candidate"
        if row["status"] != "completed" or row["review_reasons"]:
            decision = "candidate_page_requires_review"
        elif cue is None or cue["basis"] not in {"direct", "selection_dependent"}:
            decision = "no_applicable_attribute_hint"
        elif cue["basis"] == "direct" and selection is not None:
            decision = "unexpected_selection_dependency"
        elif cue["basis"] == "selection_dependent":
            decision = "selection_dependency_unresolved"
            if (
                selection in usable_sources
                and (
                    (selection, page) in selection_links
                    or frozenset((selection, page)) in shared_ids
                )
                and not any(
                    hint == candidate["hint"] and selection in pages
                    for hint, _, pages in provisional.get(page, [])
                )
            ):
                pending.append(item)
        item["decision"] = decision
        decisions.append(item)
        if decision == "candidate":
            resolved_hints[page].add(candidate["hint"])

    # Only a path from independent selection evidence can enable a dependent page.
    # Resolve provisional hints before using that page as the source of another link.
    while pending:
        waiting = []
        for item in pending:
            if item["selection_page"] not in ready:
                waiting.append(item)
                continue
            item["decision"] = "candidate"
            page = item["page"]
            resolved_hints[page].add(item["hint"])
            if page in usable_sources and all(
                hint in resolved_hints[page] for hint, _, _ in provisional.get(page, [])
            ):
                ready.add(page)
        if len(waiting) == len(pending):
            break
        pending = waiting

    admitted = set(resolved_hints)
    # Publish review and routing after settlement so proposal order cannot affect eligibility.
    for item in decisions:
        row = by_page[item["page"]]
        if item["decision"] != "candidate":
            row["review_reasons"] = sorted(set(row["review_reasons"]) | {item["decision"]})
            row["uses"] = sorted(set(row["uses"]) | {"review"})
        if row["page"] in admitted:
            row["uses"] = sorted(set(row["uses"]) | {"attribute_candidate"})
    return {"pages": sorted(admitted), "proposals": decisions}
