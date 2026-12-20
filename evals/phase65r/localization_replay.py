"""Reference-free replay projections for archived H.3B and H.3C citations."""

import re
from dataclasses import asdict, dataclass

from powerforge_provenance.spatial_geometry import NormalizedRegion

from .hybrid_localization import Result, locate, quoted_anchors


@dataclass(frozen=True)
class Citation:
    index: int
    path: tuple[str | int, ...]
    page: int
    expression: str
    query_kind: str
    box: NormalizedRegion | None = None
    whole_page_reason: str | None = None
    distinguishing_context: str | None = None


def stage4_citations(admission):
    for row in admission["accepted"]:
        claim = row["assertion"]
        literal = claim["source"] if claim["origin"] in ("EXTRACTED", "INFERRED") else None
        for bound in row["locators"]:
            if bound["status"] != "bound":
                continue
            path = bound["path"]
            if path[0] == "evidence":
                decision = claim["evidence"][path[-1]]
                expression = (
                    literal["expression"] if literal and literal["kind"] == "LITERAL" else ""
                )
                kind = "assertion_literal" if expression else "untranscribed"
            else:
                decision = claim["inputs"][path[1]]["evidence"][path[-1]]
                # A calculation input name/value is not a source quotation.
                expression, kind = "", "untranscribed_calculation_input"
            geometry = decision["locator"]
            region = geometry["region"]
            yield Citation(
                row["index"],
                tuple(path),
                bound["page"],
                expression,
                kind,
                NormalizedRegion.model_validate(region) if region else None,
                geometry["whole_page_basis"],
            )


def prose_citations(rows):
    for row in rows:
        claim = row["assertion"]
        evidence = [(("evidence", i), item) for i, item in enumerate(claim["evidence"])]
        for i, entry in enumerate(claim.get("inputs", ())):
            evidence.extend(
                (("inputs", i, "evidence", k), item) for k, item in enumerate(entry["evidence"])
            )
        for path, item in evidence:
            yield Citation(row["index"], path, item["page"], item["anchor"], "prose_anchor")


def _json_fields(fields):
    return {
        key: value.model_dump(mode="json") if isinstance(value, NormalizedRegion) else value
        for key, value in fields
    }


def replay_citation(citation, pages):
    if citation.page not in pages:
        raise ValueError("Cannot localize against an unsupplied page")
    index = pages[citation.page]
    if index.page is not None and index.page != citation.page:
        raise ValueError("Position index differs from the cited page")
    query = citation.expression
    fragments = ()
    if citation.query_kind == "prose_anchor":
        fragments = quoted_anchors(query)
    text = locate(index, query, context=citation.distinguishing_context)
    hybrid = locate(index, query, context=citation.distinguishing_context, region=citation.box)
    clauses = (
        (part.strip() for part in re.split(r";|,\s+", query))
        if citation.query_kind == "assertion_literal"
        else ()
    )
    groups = [
        (clause, candidates) for clause in clauses if (candidates := index.table_values(clause))
    ]
    competing = tuple(
        candidate["cell"]
        for _, candidates in groups
        if len(candidates) > 1
        for candidate in candidates
    )
    if competing:
        text = hybrid = Result("ambiguous", competing, basis="unverified_table_columns")
    table = [
        {
            "clause": clause,
            "status": "needs_column_context",
            "candidates": [
                {role: asdict(hit, dict_factory=_json_fields) for role, hit in pair.items()}
                for pair in candidates
            ],
        }
        for clause, candidates in groups
    ]
    return {
        "table_rows": table,
        "original": asdict(citation, dict_factory=_json_fields),
        "text": asdict(text, dict_factory=_json_fields),
        "hybrid": asdict(hybrid, dict_factory=_json_fields),
        "quoted_fragments": [
            {
                "text": quote,
                "result": asdict(
                    locate(index, quote, context=citation.distinguishing_context),
                    dict_factory=_json_fields,
                ),
            }
            for quote in fragments
        ],
    }
