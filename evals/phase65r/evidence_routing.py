"""Lossless carry-forward of admitted engineering cues for experimental consolidation."""

from collections import Counter

EVIDENCE_COLUMNS = (
    "kind",
    "basis",
    "scope",
    "equipment_type",
    "field_family",
    "anchor",
    "identifier",
    "mark",
    "condition",
    "dependency",
)
MARK_COLUMNS = ("kind", "row", "column")
EXACT_REFERENCE_KINDS = {"tag", "model", "drawing"}
CATEGORICAL_CUE_COLUMNS = 5


def compact_cue(cue):
    if cue is None:
        return None
    item = [
        [cue["mark"][key] for key in MARK_COLUMNS]
        if column == "mark" and cue["mark"] is not None
        else cue[column]
        for column in EVIDENCE_COLUMNS
    ]
    while item and item[-1] is None:
        item.pop()
    return item


def pack_cue_categories(cues):
    """Encode repeated categorical fields in place. Literal evidence stays readable."""
    records = [cue for cue in cues if cue is not None]
    values = Counter(
        value
        for cue in records
        for value in cue[:CATEGORICAL_CUE_COLUMNS]
        if isinstance(value, str)
    )
    labels = sorted(value for value, count in values.items() if count >= 3)
    index = {label: offset for offset, label in enumerate(labels)}
    for cue in records:
        cue[:CATEGORICAL_CUE_COLUMNS] = [
            index.get(value, value) for value in cue[:CATEGORICAL_CUE_COLUMNS]
        ]
    return labels


def evidence_index(rows):
    """Use source ordinals, literal text and settlement bindings independent of window proposals."""
    cues, exact_references, review_pages = [], [], []
    for row in rows:
        page, status, analysis = row["page"], row["status"], row["analysis"]
        data = analysis or {}
        for index, cue in enumerate(data.get("engineering_evidence", []), start=1):
            cues.append([page, index, compact_cue(cue)])
        exact_references.extend(
            [page, item["kind"], item["text"]]
            for item in data.get("references", [])
            if item["kind"] in EXACT_REFERENCE_KINDS
        )
        if (
            status != "completed"
            or analysis is None
            or data["relevance"] == "uncertain"
            or data["uncertainty_reasons"]
            or data.get("evidence_overflow")
            or any(
                cue is None or cue["basis"] == "uncertain"
                for cue in data.get("engineering_evidence", [])
            )
        ):
            review_pages.append(page)
    return {
        "cue_columns": EVIDENCE_COLUMNS,
        "mark_columns": MARK_COLUMNS,
        "cue_index": cues,
        "exact_reference_columns": ("page", "kind", "text"),
        "exact_references": exact_references,
        "evidence_review_pages": review_pages,
    }


def legacy_evidence_row(row):
    """Project old cue fields without interpreting scope, marks or missing dependencies."""
    analysis = row["analysis"]
    if analysis is None:
        return row
    current = {key: value for key, value in analysis.items() if key != "attribute_evidence"}
    cues = [
        {
            **cue,
            "kind": "attribute",
            "scope": "unknown",
            "identifier": None,
            "mark": None,
            "condition": None,
            "dependency": None,
        }
        for cue in analysis.get("attribute_evidence", [])
    ]
    return row | {"analysis": current | {"engineering_evidence": cues, "evidence_overflow": False}}
