"""Failure-inclusive scoring, joined on the exact reference PDF and original page."""

from collections import Counter

GOLD_USES = {
    "equipment_identification": "recognition",
    "supporting_engineering": "support",
    "topology_connectivity": "topology",
    "other_study_information": "study",
}


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def precision_recall(expected, actual):
    hits = len(expected & actual)
    return {
        "expected": len(expected),
        "proposed": len(actual),
        "matched": hits,
        "precision": ratio(hits, len(actual)),
        "recall": ratio(hits, len(expected)),
    }


def boundary_scores(expected, actual):
    # Match boundaries at most once, preferring exact matches.
    remaining = actual - expected
    tolerant = len(expected & actual)
    for boundary in sorted(expected - actual):
        neighbors = remaining.intersection({boundary - 1, boundary + 1})
        if neighbors:
            remaining.remove(min(neighbors))
            tolerant += 1
    return precision_recall(expected, actual) | {"matched_within_one_page": tolerant}


def score(plan: dict, reference: dict) -> dict:
    matches = [
        doc for doc in reference["documents"] if doc["source_sha256"] == plan["source_sha256"]
    ]
    if len(matches) != 1:
        raise ValueError("Expected exactly one reference for the source SHA-256")
    gold = matches[0]
    expected_pages = list(range(1, gold["page_count"] + 1))
    if [row["page"] for row in gold["pages"]] != expected_pages:
        raise ValueError("Reference page index must be complete and ordered")
    if plan["page_count"] != len(expected_pages):
        raise ValueError("Plan page count disagrees with pinned reference")
    counts = Counter(row["page"] for row in plan["pages"])
    duplicates = sorted(page for page, number in counts.items() if number > 1)
    extra = sorted(set(counts) - set(expected_pages))
    missing = sorted(set(expected_pages) - set(counts))
    actual = {row["page"]: row for row in plan["pages"] if counts[row["page"]] == 1}
    relevant = critical = retention = critical_retained = 0
    required_roles = Counter()
    matched_roles = Counter()
    issues = []
    pages = []
    for expected in gold["pages"]:
        page = expected["page"]
        row = actual.get(page, {})
        uses = set(row.get("uses", []))
        retained = row.get("retained", False)
        positive = expected["relevance"] == "relevant"
        unresolved = expected["relevance"] == "unresolved" or "uncertain" in expected["roles"]
        is_critical = expected["critical"]
        relevant += positive
        critical += is_critical
        retention += positive and retained
        critical_retained += is_critical and retained
        required = {GOLD_USES[role] for role in expected["roles"] if role in GOLD_USES}
        role_hits = required & uses if retained else set()
        required_roles.update(required)
        matched_roles.update(role_hits)
        flags = []
        if positive and not retained:
            flags.append("relevant_page_lost")
        if is_critical and (not retained or role_hits != required):
            flags.append("critical_retention_or_routing_miss")
        if unresolved and not retained:
            flags.append("unresolved_page_lost")
        if expected["relevance"] == "irrelevant" and retained:
            flags.append("irrelevant_page_retained")
        if row.get("status") != "completed":
            flags.append("analysis_unavailable")
        if flags:
            issues.append({"page": page, "flags": flags})
        pages.append(
            {
                "page": page,
                "reference_relevance": expected["relevance"],
                "reference_reason": expected["reason"],
                "expected_uses": sorted(required),
                "uses": sorted(uses),
                "retained": retained,
                "flags": flags,
                "proposal_reasons": row.get("proposed_exclusions", []),
                "review_reasons": row.get("review_reasons", []),
            }
        )

    outputs = [item["proposal"] for item in plan.get("completed_windows", [])]
    proposal_boundaries = {
        part["first"]
        for output in outputs
        for section in output["sections"]
        for part in section["pages"]
        if part["first"] != 1
    }
    expected_boundaries = {
        row["page"]
        for previous, row in zip(gold["pages"][:-1], gold["pages"][1:], strict=True)
        if row["section"] != previous["section"]
    }
    link_keys = {
        (link["kind"], link["source"], link["target"])
        for output in outputs
        for link in output["relationships"]
    }
    type_keys = {
        (item["type"], item["subtype"], item["other_label"], item["context"])
        for row in actual.values()
        for item in row.get("advisory_equipment", [])
    }
    observed_uses = Counter(use for data in pages for use in data["uses"])
    return {
        "source_sha256": plan["source_sha256"],
        "reference_status": reference["status"],
        "accounting": {
            "missing": missing,
            "duplicate": duplicates,
            "extra": extra,
            "complete_ordered": [row["page"] for row in plan["pages"]] == expected_pages,
        },
        "document_type": {
            "actual": plan["document_type"],
            "expected": gold["document_type"],
            "exact": plan["document_type"] == gold["document_type"],
            "accepted_alternative": (
                plan["document_type"] in gold["engineering_review_alternatives"]
            ),
        },
        "retention": {
            "relevant": relevant,
            "retained_relevant": retention,
            "relevant_recall": ratio(retention, relevant),
            "critical": critical,
            "retained_critical": critical_retained,
            "critical_recall": ratio(critical_retained, critical),
        },
        "use_rates": {
            name: ratio(count, len(expected_pages)) for name, count in sorted(observed_uses.items())
        },
        "role_recall": {
            name: ratio(matched_roles[name], count)
            for name, count in sorted(required_roles.items())
        },
        "section_boundaries": boundary_scores(expected_boundaries, proposal_boundaries),
        "relationships": (
            precision_recall({tuple(item) for item in gold["scorable_relationships"]}, link_keys)
            if "scorable_relationships" in gold
            else None
        ),
        "equipment": (
            precision_recall({tuple(item) for item in gold["scorable_equipment"]}, type_keys)
            if "scorable_equipment" in gold
            else None
        ),
        "issues": issues,
        "pages": pages,
    }
