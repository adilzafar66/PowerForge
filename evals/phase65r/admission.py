"""Recover structured planning evidence after verifying response correspondence."""

from collections import Counter
from typing import get_args

from pydantic import TypeAdapter, ValidationError

from .contracts import (
    AdmittedAttributeConsolidation,
    AdmittedConsolidation,
    AdmittedEvidencePage,
    AnalysisPage,
    AttributeAnalysisPage,
    AttributeEvidence,
    ConsolidationComponents,
    DocumentType,
    EngineeringEvidence,
    EvidenceAnchor,
    Relationship,
    TypeHint,
    check_component,
    numbers,
)

DOCUMENT_TYPE = TypeAdapter(DocumentType)


def diagnostic(path, pages, code, message):
    return {"path": list(path), "pages": list(pages), "code": code, "message": message}


def errors_at(path, pages, exc):
    if isinstance(exc, ValidationError):
        return [
            diagnostic((*path, *error["loc"]), pages, error["type"], error["msg"])
            for error in exc.errors(include_input=False, include_context=False)
        ]
    return [diagnostic(path, pages, "semantic_error", str(exc))]


def list_within(value, field) -> bool:
    # The same list bounds apply to the wire contract and to recovery.
    return isinstance(value, list) and all(
        getattr(limit, "min_length", 0) <= len(value) <= getattr(limit, "max_length", len(value))
        for limit in field.metadata
    )


def recover_engineering_evidence(row, path, page, issues):
    """Retain independent evidence and reserve original ordinals for invalid cues."""
    recovered = {}
    for name, contract in (
        ("engineering_evidence", EngineeringEvidence),
        ("references", EvidenceAnchor),
    ):
        field = AdmittedEvidencePage.model_fields[name]
        records = row.get(name)
        if not list_within(records, field):
            issues.append(
                diagnostic(
                    (*path, name),
                    (page,),
                    "component_list",
                    "Missing, malformed or out-of-bounds evidence list",
                )
            )
        maximum = next(item.max_length for item in field.metadata if hasattr(item, "max_length"))
        recovered[name] = []
        for index, record in enumerate(records[:maximum] if isinstance(records, list) else []):
            try:
                item = contract.model_validate(record).model_dump()
            except ValidationError as exc:
                issues.extend(errors_at((*path, name, index), (page,), exc))
                if name == "engineering_evidence":
                    recovered[name].append(None)
            else:
                recovered[name].append(item)
    return recovered


def admit_pages(
    raw,
    allowed: tuple[int, ...],
    *,
    attribute_routing: bool = False,
    evidence_routing: bool = False,
) -> dict:
    if not isinstance(raw, dict) or set(raw) != {"pages"} or not isinstance(raw["pages"], list):
        return {
            "status": "invalid",
            "output": None,
            "page_statuses": {},
            "diagnostics": [
                diagnostic(("pages",), allowed, "batch_envelope", "Invalid page envelope")
            ],
        }
    rows = raw["pages"]
    ids = [row.get("page") if isinstance(row, dict) else None for row in rows]
    if (
        len(ids) != len(allowed)
        or any(type(page) is not int for page in ids)
        or set(ids) != set(allowed)
    ):
        return {
            "status": "invalid",
            "output": None,
            "page_statuses": {},
            "diagnostics": [
                diagnostic(
                    ("pages",),
                    allowed,
                    "page_correspondence",
                    "Response must cover each expected page exactly once",
                )
            ],
        }
    diagnostics = []
    statuses = {}
    admitted = []
    page_model = (
        AdmittedEvidencePage
        if evidence_routing
        else AttributeAnalysisPage
        if attribute_routing
        else AnalysisPage
    )
    for index, row in enumerate(rows):
        page = row["page"]
        path = ("pages", index)
        equipment = row.get("equipment")
        valid_hints = []
        hint_errors = []
        try:
            if not list_within(equipment, AnalysisPage.model_fields["equipment"]):
                AnalysisPage.model_validate(row)
            for offset, hint in enumerate(equipment):
                try:
                    valid_hints.append(TypeHint.model_validate(hint).model_dump())
                except ValidationError as exc:
                    hint_errors.extend(errors_at((*path, "equipment", offset), (page,), exc))
            if row.get("relevance") == "irrelevant" and any(
                isinstance(hint, dict) and hint.get("context") == "supply_candidate"
                for hint in equipment
            ):
                raise ValueError("An uncertain or possible supply page cannot be irrelevant")
            evidence = {}
            if attribute_routing:
                cues = row.get("attribute_evidence")
                valid_cues = []
                if not list_within(cues, page_model.model_fields["attribute_evidence"]):
                    hint_errors.append(
                        diagnostic(
                            (*path, "attribute_evidence"),
                            (page,),
                            "component_list",
                            "Missing, malformed or out-of-bounds evidence list",
                        )
                    )
                else:
                    for offset, cue in enumerate(cues):
                        try:
                            valid_cues.append(AttributeEvidence.model_validate(cue).model_dump())
                        except ValidationError as exc:
                            hint_errors.extend(
                                errors_at((*path, "attribute_evidence", offset), (page,), exc)
                            )
                evidence = {"attribute_evidence": valid_cues}
            if evidence_routing:
                evidence = recover_engineering_evidence(row, path, page, hint_errors)
            result = page_model.model_validate(row | {"equipment": valid_hints} | evidence)
        except (ValidationError, ValueError) as exc:
            diagnostics.extend(hint_errors)
            diagnostics.extend(errors_at(path, (page,), exc))
            statuses[str(page)] = "invalid"
        else:
            diagnostics.extend(hint_errors)
            statuses[str(page)] = "partial" if hint_errors else "completed"
            admitted.append(result.model_dump())
    status = "completed" if not diagnostics else "partial" if admitted else "invalid"
    return {
        "status": status,
        "output": {"pages": sorted(admitted, key=lambda row: row["page"])} if admitted else None,
        "page_statuses": statuses,
        "diagnostics": diagnostics,
    }


def component_pages(
    raw, allowed: tuple[int, ...], *, attribute_candidate: bool = False
) -> tuple[int, ...]:
    if not isinstance(raw, dict):
        return allowed
    if attribute_candidate:
        page = raw.get("page")
        return (page,) if type(page) is int and page in allowed else allowed
    if "source" in raw and "target" in raw:
        endpoints = (raw["source"], raw["target"])
        if all(type(page) is int and page in allowed for page in endpoints):
            return tuple(sorted(set(endpoints)))
    else:
        spans = raw.get("pages")
        if (
            isinstance(spans, list)
            and spans
            and all(
                isinstance(span, dict)
                and type(span.get("first")) is int
                and type(span.get("last")) is int
                and allowed[0] <= span["first"] <= span["last"] <= allowed[-1]
                for span in spans
            )
        ):
            return tuple(
                sorted({page for span in spans for page in range(span["first"], span["last"] + 1)})
            )
    # A malformed span cannot prove that its impact was limited to a subset.
    return allowed


def admit_consolidation(raw, allowed: tuple[int, ...], *, attribute_routing: bool = False) -> dict:
    if not isinstance(raw, dict):
        return {
            "status": "invalid",
            "output": None,
            "diagnostics": [
                diagnostic((), allowed, "consolidation_envelope", "Expected a consolidation object")
            ],
        }
    diagnostics = []
    projection = AdmittedAttributeConsolidation if attribute_routing else AdmittedConsolidation
    fields = (
        {name: field for name, field in projection.model_fields.items() if name != "document_type"}
        if attribute_routing
        else ConsolidationComponents.model_fields
    )
    for key in sorted(set(raw) - (set(fields) | {"document_type"})):
        diagnostics.append(diagnostic((key,), allowed, "extra_forbidden", "Unexpected field"))
    try:
        document_type = DOCUMENT_TYPE.validate_python(raw.get("document_type"), strict=True)
    except ValidationError as exc:
        diagnostics.extend(errors_at(("document_type",), allowed, exc))
        document_type = None

    components = {}
    for name, field in fields.items():
        entries = raw.get(name)
        components[name] = records = []
        if not list_within(entries, field):
            diagnostics.append(
                diagnostic(
                    (name,), allowed, "component_list", "Missing, malformed or out-of-bounds list"
                )
            )
            continue
        model = get_args(field.annotation)[0]
        duplicate_keys = Counter()
        candidates = []
        for index, entry in enumerate(entries):
            key = None
            if isinstance(entry, dict):
                if name == "sections" and isinstance(entry.get("section_id"), str):
                    key = entry["section_id"]
                if (
                    name == "relationships"
                    and isinstance(entry.get("kind"), str)
                    and type(entry.get("source")) is int
                    and type(entry.get("target")) is int
                ):
                    key = (entry["kind"], entry["source"], entry["target"])
                if (
                    name == "attribute_candidates"
                    and type(entry.get("page")) is int
                    and type(entry.get("hint")) is int
                ):
                    key = (entry["page"], entry["hint"])
            if key is not None:
                duplicate_keys[key] += 1
            try:
                item = model.model_validate(entry)
                check_component(item, allowed)
            except ValueError as exc:
                diagnostics.extend(
                    errors_at(
                        (name, index),
                        component_pages(
                            entry, allowed, attribute_candidate=name == "attribute_candidates"
                        ),
                        exc,
                    )
                )
            else:
                candidates.append((index, item, key))

        for index, item, key in candidates:
            if duplicate_keys[key] > 1:
                diagnostics.append(
                    diagnostic(
                        (name, index),
                        component_pages(
                            item.model_dump(),
                            allowed,
                            attribute_candidate=name == "attribute_candidates",
                        ),
                        "duplicate_component",
                        "Ambiguous repeated identity",
                    )
                )
            else:
                records.append((index, item))

    protected = set()
    for _, item in components["relationships"]:
        assert isinstance(item, Relationship)
        protected.update((item.source, item.target))
    for _, item in components["unresolved"]:
        protected.update(numbers(item.pages))
    for _, item in components["equipment"]:
        if item.equipment.context == "supply_candidate":
            protected.update(numbers(item.pages))
    for _, item in components["uses"]:
        if any(use not in {"exclusion", "navigation"} for use in item.uses):
            protected.update(numbers(item.pages))
    for _, item in components.get("attribute_candidates", []):
        protected.add(item.page)
        if item.selection_page is not None:
            protected.add(item.selection_page)

    for index, item in components["uses"]:
        if item.uses == ["exclusion"] and (
            conflicts := sorted(protected.intersection(numbers(item.pages)))
        ):
            diagnostics.append(
                diagnostic(
                    ("uses", index),
                    conflicts,
                    "exclusion_dependency_conflict",
                    "Exclusion conflicts with engineering or unresolved evidence",
                )
            )

    # Syntactically valid exclusions remain diagnostic proposals. The planner
    # grants authority only to a fully admitted, unambiguous consolidation.
    data = projection(
        document_type=document_type,
        **{name: [item for _, item in entries] for name, entries in components.items()},
    ).model_dump()
    has_evidence = document_type is not None or any(components.values())
    return {
        "status": "completed" if not diagnostics else "partial" if has_evidence else "invalid",
        "output": data if not diagnostics or has_evidence else None,
        "diagnostics": diagnostics,
    }
