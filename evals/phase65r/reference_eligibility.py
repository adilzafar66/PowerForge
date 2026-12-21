"""Audit a separate evaluation reference against production recognition eligibility."""

import argparse
from pathlib import Path

from powerforge_engineering_model.extraction_descriptions import EQUIPMENT_DESCRIPTIONS
from powerforge_extraction.identities import identity_hash

from .attribute_coverage import Locator, registry_fingerprint
from .direct_review import private_destination
from .ledger import locked_run, publish, read_json
from .multidocument import DOCUMENTS
from .multidocument_scoring import (
    ExpectedField,
    reopen_reference,
    replay_corpus,
    validate_reference,
)


def eligibility(occurrence):
    """Use only adjudicated exact pole counts. Phase count and model families are insufficient."""
    if occurrence.equipment_type != "LV_BREAKER":
        return "retain", "registered_type"
    counts = {item.value for item in occurrence.fields if item.key == "pole_count"}
    if len(counts) != 1 or any(type(count) is not int for count in counts):
        return "review", "missing_or_conflicting_pole_count"
    if counts == {3}:
        return "retain", "three_pole"
    return "exclude", "outside_three_pole_scope"


def correct_reference(original, reviewed_pole_fields=None):
    reviewed_pole_fields = reviewed_pole_fields or {}
    if not reviewed_pole_fields.keys() <= {item.id for item in original.occurrences}:
        raise ValueError("Reviewed pole evidence refers to an unknown occurrence")
    decisions = []
    retained = []
    for item in original.occurrences:
        field = reviewed_pole_fields.get(item.id)
        if field:
            if (
                item.equipment_type != "LV_BREAKER"
                or field.key != "pole_count"
                or "pole_count" not in item.unresolved
                or type(field.value) is not int
            ):
                raise ValueError("Reviewed pole evidence must resolve an open breaker field")
            facts = {locator.page: locator for locator in item.primary}
            for path in field.paths:
                for locator in path.facts:
                    facts.setdefault(locator.page, Locator.model_validate(locator))
            item = item.model_copy(
                update={
                    "fields": [*item.fields, field],
                    "primary": list(facts.values()),
                    "unresolved": {
                        key: reason
                        for key, reason in item.unresolved.items()
                        if key != "pole_count"
                    },
                }
            )
        action, reason = eligibility(item)
        decisions.append(
            {
                "occurrence_id": item.id,
                "action": action,
                "reason": reason,
                "identification": [loc.model_dump() for loc in item.identification],
                "supported_fields": len(item.fields),
                "pole_evidence": [
                    field.model_dump() for field in item.fields if field.key == "pole_count"
                ],
            }
        )
        if action == "retain":
            retained.append(item)
    ids = {item.id for item in retained}
    if any(item.parent_id and item.parent_id not in ids for item in retained):
        raise ValueError("Retained child requires independent assembly review")
    corrected = original.model_copy(
        update={
            "occurrences": retained,
            "registry_sha256": registry_fingerprint(item.equipment_type for item in retained),
        }
    )
    return corrected, decisions


def rescore_judgments(corrected, reviewed):
    ids = {item.id for item in corrected.occurrences}
    return [
        item.model_copy(
            update={
                "grouped_occurrences": [key for key in item.grouped_occurrences if key in ids],
                **(
                    {
                        "occurrence_id": None,
                        "page_judgments": [],
                        "assertions": [
                            assertion.model_copy(
                                update={
                                    "field_index": None,
                                    "equivalent_text_value": False,
                                    "equivalent_evidence": [],
                                    "additional_valid": False,
                                    "abstention_scope_unresolved": False,
                                }
                            )
                            for assertion in item.assertions
                        ],
                    }
                    if item.occurrence_id is not None and item.occurrence_id not in ids
                    else {}
                ),
            }
        )
        for item in reviewed
    ]


def correction_run(source, previews, archive, references, judgments, output, evidence=None):
    if not all(
        term in EQUIPMENT_DESCRIPTIONS["LV_BREAKER"] for term in ("3-pole", "Ignore 1-pole")
    ):
        raise ValueError("Review eligibility policy against the updated registry description")
    output = private_destination(output)
    histories = []
    reviewed = read_json(evidence) if evidence is not None else {}
    if not reviewed.keys() <= set(DOCUMENTS):
        raise ValueError("Reviewed evidence refers to an unknown document")
    with locked_run(output):
        if (output / "index.json").exists():
            raise ValueError("Use a new correction directory")
        corrected = {}
        for name in DOCUMENTS:
            path = references / f"{name}.json"
            pdf = source / f"{name}.pdf"
            reference = reopen_reference(path, pdf)
            notes = reviewed.get(name)
            additions = {}
            if notes is not None:
                if notes["original_reference_sha256"] != read_json(path)["sha256"]:
                    raise ValueError("Pole evidence is bound to a different frozen reference")
                additions = {
                    key: ExpectedField.model_validate(field)
                    for key, field in notes["fields"].items()
                }
            corrected[name], decisions = correct_reference(reference, additions)
            validate_reference(corrected[name], pdf)
            payload = corrected[name].model_dump(mode="json")
            digest = identity_hash(payload)
            publish(output / f"{name}.json", {"reference": payload, "sha256": digest})
            publish(output / f"{name}.changes.json", decisions)
            histories.append(
                {
                    "document": name,
                    "original_reference_sha256": read_json(path)["sha256"],
                    "reference_sha256": digest,
                    "decisions_sha256": identity_hash(decisions),
                }
            )
        scores = replay_corpus(
            source,
            previews,
            archive,
            references,
            judgments,
            detailed=True,
            scoring_projection=lambda name, _, reviewed: (
                corrected[name],
                rescore_judgments(corrected[name], reviewed),
            ),
        )
        publish(output / "original-admission-scores.json", scores)
        publish(
            output / "index.json",
            {
                "policy": "h5a-production-recognition-eligibility-v1",
                "references": histories,
                "reference_binding": identity_hash(histories),
            },
        )
    return scores


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "previews", "archive", "references", "judgments", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--pole-evidence", type=Path)
    args = parser.parse_args()
    correction_run(
        args.source,
        args.previews,
        args.archive,
        args.references,
        args.judgments,
        args.output,
        args.pole_evidence,
    )
