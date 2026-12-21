"""Common offline adjudication and deterministic page-level comparison for H.8."""

import json
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal

from powerforge_extraction.attribute_admission import admit_page_attributes
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.stage_contracts import PageAttributeRequest

from .h7_evaluation import evaluate_assertions
from .h8_text_contract import admit_response
from .multidocument_scoring import AssertionReview, normalize
from .requests import sha


def admit_standard(raw, binding):
    """Run the unchanged Standard envelope and claim admission for a pinned page."""
    wire = PageAttributeRequest.model_validate_json(json.dumps(binding))
    admitted = admit_page_attributes(
        raw,
        upstream=wire.upstream,
        page_context_hash=wire.page_context_hash,
        upstream_hash=wire.upstream_hash,
    )
    result = [] if admitted.result is None else admitted.result.assertions
    return {
        "output_sha256": sha(raw),
        "page": wire.page.owner.page_number,
        "status": "invalid"
        if admitted.result is None
        else "partial"
        if admitted.partial
        else "completed",
        "accepted": [
            {"index": item.ordinal - 1, "assertion": item.model_dump(mode="json")}
            for item in result
        ],
        "rejected": [
            asdict(item) | {"issues": [issue.model_dump(mode="json") for issue in item.issues]}
            for item in admitted.rejected
        ],
        "fatal": [issue.model_dump(mode="json") for issue in admitted.fatal],
    }


def production_projection(row, *, page=None):
    """Project only the comparison fields. Preserve production decisions in the original row."""
    assertion = row["assertion"]
    proposal = assertion["proposal"]
    citations = []
    for locator in row.get("locators", []):
        if locator["status"] == "text_pending":
            citations.append(
                {
                    "page": locator["page"],
                    "anchor": locator["reported"]["anchor"],
                }
            )
    if page is not None:
        # Use original production locator positions, not guessed textual anchors.
        for group, locators in [
            ("evidence", assertion["evidence"]),
            *[
                (f"inputs.{i}.evidence", inp["evidence"])
                for i, inp in enumerate(assertion["inputs"])
            ],
        ]:
            for loc in locators:
                if loc["locator"] is not None:
                    citations.append({"page": page, "anchor": f"{group}.{loc['ordinal']}"})
    return {
        "attribute": assertion["attribute_key"],
        "value": proposal["value"] if proposal else None,
        "unit": proposal["unit"] if proposal else None,
        "origin": assertion["origin"],
        "conditions": assertion["condition"],
        "evidence": citations,
    }


def adjudicate(occurrence, admissions, reviews, pages, *, rejected_fields=()):
    """Apply one rubric with native admissions preserved and receipt-separated outcomes."""
    if set(admissions) != set(reviews):
        raise ValueError("Review must cover every planned outcome, including unavailable pages")
    rows, decisions, provenance = {}, [], []
    diagnostics = Counter()
    normalization_unresolved = 0
    rejected = 0
    for label, admission in admissions.items():
        review = reviews[label]
        if review["admission_sha256"] != identity_hash(admission):
            raise ValueError("Review must bind the original admission")
        proposed = {row["index"]: row for row in admission["accepted"]}
        by_index = {item["index"]: item for item in review["assertions"]}
        if set(proposed) != set(by_index) or len(by_index) != len(review["assertions"]):
            raise ValueError("Review must cover exactly the admitted assertion ordinals")
        provenance.append(
            {
                "request": label,
                "status": admission["status"],
                "page": admission.get("page"),
                "accepted": len(proposed),
                "rejected": len(admission.get("rejected", [])),
            }
        )
        rejected += len(admission.get("rejected", []))
        for index, original in proposed.items():
            judgment = AssertionReview.model_validate(by_index[index])
            raw = original["assertion"]
            if judgment.assertion_sha256 != identity_hash(raw):
                raise ValueError("Judgment refers to a different original assertion")
            production = "proposal" in raw
            projected = (
                production_projection(original, page=admission.get("page")) if production else raw
            )
            if not {loc["page"] for loc in projected["evidence"]} <= pages:
                raise ValueError("Assertion evidence is outside the paired source bundle")
            idx = judgment.field_index
            if idx is not None and (
                idx >= len(occurrence.fields)
                or occurrence.fields[idx].key != projected["attribute"]
            ):
                raise ValueError("Field judgment changes the admitted attribute")
            if any(
                (loc.page, loc.anchor)
                not in {
                    (item["page"], item["anchor"])
                    for item in projected["evidence"]
                    + [cite for term in projected.get("inputs", []) for cite in term["evidence"]]
                }
                for loc in judgment.equivalent_evidence
            ):
                raise ValueError("Equivalent evidence must use an original admitted locator")
            diagnostics[f"reviewed_evidence_{judgment.evidence}"] += 1
            if production:
                diagnostics["owner_not_individual"] += int(raw["owner_mode"] != "INDIVIDUAL")
                diagnostics["disposition_not_specified"] += int(raw["disposition"] != "SPECIFIED")
                usable = raw["owner_mode"] == "INDIVIDUAL" and raw["disposition"] == "SPECIFIED"
                if not usable:
                    judgment = judgment.model_copy(
                        update={
                            "evidence": "insufficient",
                            "conditions_correct": False,
                            "additional_valid": False,
                        }
                    )
                if projected["value"] is not None:
                    canonical = raw["canonical_value"]
                    if canonical is None or normalize(
                        occurrence.equipment_type,
                        projected["attribute"],
                        canonical["value"],
                        canonical["unit"],
                    ) != normalize(
                        occurrence.equipment_type,
                        projected["attribute"],
                        projected["value"],
                        projected["unit"],
                    ):
                        normalization_unresolved += 1
                        continue
            if judgment.evidence == "valid" and not projected["evidence"]:
                raise ValueError("Verified assertion requires a bound original locator")
            offset = len(rows)
            rows[offset] = projected
            decisions.append(judgment.model_copy(update={"index": offset}))
    counts, fields, decision_rows = evaluate_assertions(
        occurrence, rows, decisions, pages, rejected_fields
    )
    conflicts = defaultdict(set)
    for assertion in rows.values():
        if assertion["value"] is None:
            continue
        key = assertion["attribute"]
        normalized = normalize(
            occurrence.equipment_type, key, assertion["value"], assertion["unit"]
        )
        conflicts[(key, assertion.get("conditions"))].add(str(normalized))
    return {
        "counts": dict(counts),
        "fields": fields,
        "assertions": decision_rows,
        "normalization_unresolved_non_null": normalization_unresolved,
        "locally_rejected": rejected,
        "evidence_diagnostics": dict(diagnostics),
        "engineering_precision_denominator": counts["engineering_unique_submissions"]
        + normalization_unresolved,
        "page_outcomes": provenance,
        "competing_values": [
            {"attribute": key, "conditions": condition, "values": sorted(values)}
            for (key, condition), values in conflicts.items()
            if len(values) > 1
        ],
    }


def admit_candidate(provider_response, model, occurrence, pages):
    return admit_response(provider_response, model, occurrence, pages)


def combine_operations(attempts):
    """Keep failures in operational denominators and retain original usage totals."""
    statuses = Counter(item["status"] for item in attempts)
    return {
        "attempts": len(attempts),
        "statuses": dict(statuses),
        "input_tokens": sum(row.get("usage", {}).get("input_tokens", 0) for row in attempts),
        "output_tokens": sum(row.get("usage", {}).get("output_tokens", 0) for row in attempts),
        "latency_seconds": sum(row.get("latency_seconds", 0) for row in attempts),
        "review_seconds": sum(row.get("review_seconds", 0) for row in attempts),
        "cost_usd": str(sum((Decimal(row.get("cost_usd", "0")) for row in attempts), Decimal(0))),
    }


def admit_archived(preflight, entry, occurrence, response_bytes, receipt):
    """Reconstruct an admission from a bound archived receipt without dispatching."""
    from .attribute_trial_admission import admit_provider_response
    from .ledger import read_json, unique_keys
    from .review_recovery import completed_payload

    folder = preflight / entry["case"]
    wire = (folder / f"{entry['request']}.json").read_bytes()
    if (
        sha(wire) != entry["sha256"]
        or receipt["request_sha256"] != entry["sha256"]
        or receipt["response_sha256"] != sha(response_bytes)
    ):
        raise ValueError("Request or response receipt identity differs")
    raw = json.loads(response_bytes, object_pairs_hook=unique_keys)
    if entry["arm"] == "A":
        output = completed_payload(raw) if raw.get("model") == entry["model"] else None
        if output is None:
            return {
                "page": entry["pages"][0],
                "status": "unavailable",
                "accepted": [],
                "rejected": [],
            }
        # Use the original provider text in production admission.
        message = next(
            part["text"]
            for msg in raw["output"]
            if msg["type"] == "message"
            for part in msg["content"]
            if part["type"] == "output_text"
        )
        binding = read_json(folder / f"{entry['request']}-binding.json")
        if identity_hash(binding) != entry["production_binding_sha256"]:
            raise ValueError("Production prerequisite binding differs from the pinned manifest")
        return admit_standard(message.encode(), binding)
    submit = admit_provider_response if entry["arm"] == "B" else admit_candidate
    return submit(raw, entry["model"], occurrence, set(entry["pages"]))


def replay_arm(preflight, arm, cases, receipts, engineering_reviews):
    """Evaluate exact archived bytes for a complete arm, retaining missing outcomes.

    The caller supplies frozen occurrences and request-bound engineering judgments
    after the provider inputs have been pinned. This is an offline scorer only.
    """
    from .ledger import read_json
    from .review_recovery import completed_payload

    manifest = read_json(preflight / "manifest.json")
    if identity_hash(manifest["entries"]) != manifest["binding"]:
        raise ValueError("Preflight manifest identity differs")
    entries = [item for item in manifest["entries"] if item["arm"] == arm]
    expected = {(entry["case"], entry["request"]) for entry in entries}
    if set(receipts) != expected or set(cases) != {case for case, _ in expected}:
        raise ValueError("Archived arm must enumerate all pinned request outcomes")
    scored = {}
    for case, (subject, reference) in cases.items():
        admitted = {}
        operations = []
        bundle = set()
        rejected_fields = set()
        indices = defaultdict(list)
        for index, field in enumerate(reference.fields):
            indices[field.key].append(index)
        for entry in entries:
            if entry["case"] != case:
                continue
            label = entry["request"]
            response, receipt = receipts[case, label]
            bundle.update(entry["pages"])
            if receipt["request_sha256"] != entry["sha256"]:
                raise ValueError("Outcome refers to another request")
            if response is None:
                admission = {
                    "status": receipt["status"],
                    "accepted": [],
                    "rejected": [],
                    "page": entry["pages"][0] if arm == "A" else None,
                }
            else:
                admission = admit_archived(preflight, entry, subject, response, receipt)
                if admission.get("rejected"):
                    payload = completed_payload(json.loads(response))
                    for item in admission["rejected"]:
                        original = payload["assertions"][item["index"]]
                        if not isinstance(original, dict):
                            continue
                        attr = original.get("attribute") or original.get("attribute_key")
                        proposal = original.get("proposal") or {}
                        if (
                            original.get("value") is not None or proposal.get("value") is not None
                        ) and len(indices.get(attr, [])) == 1:
                            rejected_fields.add(indices[attr][0])
            admitted[label] = admission
            operations.append(receipt)
        scored[case] = adjudicate(
            reference, admitted, engineering_reviews[case], bundle, rejected_fields=rejected_fields
        ) | {"operations": combine_operations(operations)}
    return scored
