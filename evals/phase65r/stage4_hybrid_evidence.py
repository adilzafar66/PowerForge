"""Bind and localize hybrid evidence offline, without reference data."""

from dataclasses import asdict

from powerforge_extraction.identities import identity_hash
from powerforge_extraction.response_diagnostics import read_response_json
from powerforge_provenance.spatial_geometry import NormalizedRegion

from .experimental_normalization import normalize_labeled_quantity
from .hybrid_investigation import _output
from .hybrid_localization import Result, atoms, locate, native_index
from .ledger import read_json
from .localization_replay import Citation, _json_fields, replay_citation
from .requests import sha
from .stage4_evaluation import locator_key
from .stage4_hybrid_contract import LiteralEvidence, admit_response, evidence_roles
from .stage4_hybrid_preview import SCHEMA_NAME
from .stage4_preview import PROFILE


def _citation(index, binding, kind):
    reported = binding["reported"]
    return Citation(
        index=index,
        path=tuple(binding["path"]),
        page=binding["page"],
        expression=reported["quotation"],
        query_kind=kind,
        box=NormalizedRegion.model_validate(reported["region"]) if reported["region"] else None,
        distinguishing_context=reported["context"],
    )


def _normalization_citations(admission):
    for row in admission["accepted"]:
        for item in row["locators"]:
            if (
                item["status"] == "bound"
                and item["reported"]["representation"] == "LITERAL"
                and "VALUE" in evidence_roles(item["reported"])
                and item["path"][0] == "evidence"
            ):
                yield _citation(row["index"], item, "assertion_literal")


def _table_candidates(item, bindings, index):
    # A short table cell quotation may be indistinguishable on its own.
    # Use the supplied row label to enumerate candidate cells, never to
    # select a column or establish occurrence ownership.
    reported = item["reported"]
    if not reported["table_ref"] or not set(evidence_roles(reported)) & {
        "VALUE",
        "CALCULATION_INPUT",
    }:
        return []
    candidates = {}
    for heading in bindings:
        label = heading["reported"]
        if (
            label["heading_axis"] == "ROW"
            and label["table_ref"] == reported["table_ref"]
            and heading["page"] == item["page"]
            and heading["path"][:-1] == item["path"][:-1]
            and label["representation"] == "LITERAL"
        ):
            for pair in index.table_values(f"{label['quotation']} {reported['quotation']}"):
                hit = asdict(pair["cell"], dict_factory=_json_fields)
                candidates[identity_hash(hit)] = hit
    return list(candidates.values())


def _quotation_location(index, citation, policy):
    strict = locate(
        index, citation.expression, context=citation.distinguishing_context, region=citation.box
    )
    context = citation.distinguishing_context
    if (
        policy == "A"
        or not context
        or strict.selected
        or strict.basis == "unverified_table_columns"
    ):
        return strict
    enclosing = index.search(context)
    if len(enclosing) == 1 and policy in ("C", "D"):
        parts = atoms(context)
        # A bare number or paired number/unit alone cannot serve as context.
        if sum(part.isalpha() and len(part) >= 2 for part in parts) >= 2:
            matches = tuple(
                hit
                for hit in index.search(citation.expression, contextual_number=True)
                if set(hit.refs) <= set(enclosing[0].refs)
            )
            if len(matches) == 1:
                return Result("located", matches, matches[0], "verified_enclosing_text")
            if matches:
                return Result("ambiguous", matches, basis="competing_enclosed_values")
    fallback = locate(index, citation.expression, region=citation.box)
    if not fallback.hits:
        return strict
    if enclosing:
        # An actually located but incompatible context is different from
        # a descriptive context that cannot be found in the document.
        return Result("ambiguous", fallback.hits, basis="context_conflict")
    return Result(fallback.status, fallback.hits, fallback.selected, "optional_context_unlocated")


def _localize(admission, pages, policy="A"):
    candidates, diagnostics = {}, {}
    for row in admission["accepted"]:
        bindings = [item for item in row["locators"] if item["status"] in ("bound", "text_pending")]
        for item in bindings:
            evidence_key = locator_key(row["index"], item["path"])
            reported = item["reported"]
            locations = []
            if item["status"] == "bound":
                locations.append(
                    (
                        "REPORTED",
                        {
                            "region": reported["region"],
                            "whole_page_basis": reported["whole_page_basis"],
                        },
                    )
                )
            if reported["representation"] == "LITERAL":
                item_query = _citation(row["index"], item, "hybrid_literal")
                localized = (
                    replay_citation(item_query, pages)["hybrid"]
                    if policy == "A"
                    else asdict(
                        _quotation_location(pages[item["page"]], item_query, policy),
                        dict_factory=_json_fields,
                    )
                )
                from_table = _table_candidates(item, bindings, pages[item["page"]])
                # Keep the competing cells as alternatives. An engineering
                # reviewer must link a particular cell to its row and column.
                derived = from_table or (
                    localized["hits"] if localized["status"] in ("located", "ambiguous") else []
                )
                selected = localized["selected"]
                if item_query.distinguishing_context and (policy == "A" or from_table):
                    context = pages[item["page"]].search(item_query.distinguishing_context)
                    context_refs = set(context[0].refs) if len(context) == 1 else set()
                    if context or policy == "A":
                        derived = [hit for hit in derived if set(hit["refs"]) <= context_refs]
                    if selected not in derived:
                        selected = None
                if from_table:
                    selected = None
                for hit in derived:
                    locations.append(("DERIVED", hit))
                diagnostics[evidence_key] = (
                    {"localization_basis": localized["basis"]} if policy != "A" else {}
                ) | {
                    "status": "ambiguous"
                    if len(from_table) > 1
                    else ("table_candidate" if from_table else localized["status"]),
                    "nominated_hit": selected,
                    "table_candidates": len(from_table),
                }
            for provenance, location in locations:
                candidate = {
                    "assertion": row["index"],
                    "evidence_key": evidence_key,
                    "path": item["path"],
                    "page": item["page"],
                    "provenance": provenance,
                    **(
                        {"roles": reported["roles"]}
                        if "roles" in reported
                        else {"role": reported["role"]}
                    ),
                    "table_ref": reported["table_ref"],
                    "heading_axis": reported["heading_axis"],
                    "location": location,
                }
                candidates[identity_hash(candidate)] = candidate
    return candidates, diagnostics


def resolve_recorded(
    previews,
    number,
    receipt,
    pdf,
    *,
    policy="A",
    schema_name=SCHEMA_NAME,
    admit=admit_response,
    literal_type=LiteralEvidence,
):
    """Re-admit and independently localize one receipt for the pinned hybrid arm."""
    manifest = read_json(previews / "manifest.json")
    entries = manifest["requests"]
    if (
        type(number) is not int
        or not 1 <= number <= len(entries)
        or identity_hash(entries) != manifest["request_batch_identity"]
        or sha(pdf) != manifest["source_sha256"]
    ):
        raise ValueError("Invalid hybrid request batch or source document")
    entry = entries[number - 1]
    path = previews / f"request-{number:02}.json"
    request_wire, receipt_wire = path.read_bytes(), receipt.read_bytes()
    body = read_response_json(request_wire)
    wrapped = read_response_json(receipt_wire)
    if (
        sha(request_wire) != entry["body_sha256"]
        or entry["body_sha256"] != wrapped["request_identity"]
        or body["text"]["format"]["name"] != schema_name
    ):
        raise ValueError("Hybrid receipt does not bind to the exact request")
    content = body["input"][0]["content"]
    scope = [int(item["text"].splitlines()[0].split()[3]) for item in content[1::2]]
    if scope != entry["original_pages"]:
        raise ValueError("Hybrid receipt is scoped to different page images")
    [subject] = read_response_json(content[0]["text"].encode())["upstream"]["equipment"]
    occurrence = entry["occurrence"]
    if (
        subject["local_ref"] != occurrence["subject_id"]
        or subject["registry_type"] != occurrence["equipment_type"]
        or any(
            subject.get(key) != occurrence.get(key)
            for key in ("tag", "model", "distinguishing_identity")
        )
    ):
        raise ValueError("Hybrid receipt is scoped to a different equipment occurrence")
    response = wrapped.get("response")
    admission = admit(response, body["model"], entry["occurrence"], set(scope)) | {
        "request_identity": entry["body_sha256"],
        "receipt_sha256": sha(receipt_wire),
        "source_sha256": manifest["source_sha256"],
    }
    pages = {page: native_index(pdf, page) for page in scope} if admission["accepted"] else {}
    candidates, diagnostics = _localize(admission, pages, policy)
    normalization = {}
    citations = tuple(_normalization_citations(admission))
    if citations:
        output = _output(response)
        for citation in citations:
            if citation.index not in normalization and (
                result := normalize_labeled_quantity(
                    output,
                    admission,
                    entry["occurrence"],
                    citation,
                    pages[citation.page],
                    citation_source=_normalization_citations,
                    locator_type=literal_type,
                )
            ):
                normalization[citation.index] = result | {
                    "evidence_key": locator_key(citation.index, citation.path)
                }
    return ({"localization_policy": policy} if policy != "A" else {}) | {
        "request": entry,
        "admission": admission,
        "candidates": candidates,
        "diagnostics": diagnostics,
        "normalization": list(normalization.values()),
        "accounting": _accounting(wrapped),
    }


def _accounting(wrapped):
    response = wrapped.get("response")
    usage = response.get("usage") if isinstance(response, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    n, out = usage.get("input_tokens"), usage.get("output_tokens")
    detail = usage.get("input_tokens_details") or {}
    cached = detail.get("cached_tokens", 0) if isinstance(detail, dict) else None
    valid = (
        all(type(i) is int and i >= 0 for i in (n, out, cached))
        and cached <= n <= PROFILE.context_gate
        and out <= PROFILE.output_limit
        and (not detail.get("cache_write_tokens", 0) if isinstance(detail, dict) else False)
        and response.get("model") == PROFILE.model
        and response.get("service_tier") == "default"
    )
    return {
        "latency_ms": wrapped.get("latency_ms"),
        "usage": usage,
        "standard_usage_cost_estimate_usd": PROFILE.cost(n, out, cached_input=cached)
        if valid
        else None,
    }
