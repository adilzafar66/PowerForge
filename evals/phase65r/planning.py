"""Bounded hierarchical consolidation and conservative, deterministic page uses."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import islice
from time import monotonic

from powerforge_extraction.identities import identity_hash

from .contracts import AdmittedConsolidation, numbers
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
    if any(item["context"] == "supply_candidate" for item in analysis["equipment"]):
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


def compact_page(row: dict) -> list:
    output = row["analysis"]
    if output is None:
        return [row["page"], row["status"], *([None] * (len(PAGE_COLUMNS) - 2))]
    data = output | {
        "status": row["status"],
        "equipment": [[item[key] for key in TYPE_COLUMNS] for item in output["equipment"]],
        "references": [[item[key] for key in ANCHOR_COLUMNS] for item in output["references"]],
    }
    return [data[key] for key in PAGE_COLUMNS]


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
    failures = []
    consolidation_diagnostics = []
    local_anchors = candidates(rows)
    type_pages = defaultdict(set)
    stage_zero_unresolved = []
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
        try:
            request = consolidation_request(
                source,
                pages,
                {
                    "scope": scope(pages),
                    "whole_document": final,
                    "page_columns": PAGE_COLUMNS,
                    "equipment_columns": TYPE_COLUMNS,
                    "reference_columns": ANCHOR_COLUMNS,
                    "page_rows": [compact_page(row) for row in group],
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
        child_windows = [
            {"scope": scope(child.pages), "summary": child.summary}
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
        try:
            request = consolidation_request(source, pages, context, parent_ids, profile, material)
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
    document_type = (final_output or {}).get("document_type") or "UNKNOWN"
    incomplete = failures or any(item["status"] != "completed" for item in rows)
    uncertain = any(
        proposal["unresolved"] or any("review" in use["uses"] for use in proposal["uses"])
        for _, _, proposal in proposed
    )
    page_plan = reconcile(rows, proposed, failures, allow_exclusions=not (incomplete or uncertain))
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
        "offline_consolidation_ms": round((monotonic() - planning_started) * 1000, 2),
    }


def reconcile(
    rows: list[dict], proposals: list[tuple], failures: list[tuple], *, allow_exclusions: bool
) -> list[dict]:
    by_page = {}
    relationship_pages = set()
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
        by_page[row["page"]] = {
            **row,
            "uses": uses,
            "review_reasons": review,
            "proposed_exclusions": [],
            "advisory_equipment": list((output or {}).get("equipment", [])),
        }
    for _, final, data in proposals:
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
                by_page[page]["review_reasons"].add(uncertainty.reason)
    for pages, reason in failures:
        for page in pages:
            by_page[page]["review_reasons"].add(reason)

    for row in by_page.values():
        uses = row["uses"]
        review = row["review_reasons"]
        if row["proposed_exclusions"] and row["page"] in relationship_pages:
            review.add("exclusion_conflicts_with_relationship")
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
