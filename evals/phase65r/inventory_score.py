"""Score bound engineering judgments across the H.9D whole-document response formats."""

import argparse
from collections import Counter
from pathlib import Path

from powerforge_extraction.identities import identity_hash

from .direct_review import private_destination
from .h9_scoring import tag_outcome
from .ledger import publish, read_json
from .multidocument_scoring import reopen_reference
from .requests import sha

TECHNICAL = ("technical", "selection")
DISPOSITIONS = {"match", "repeat", "wrong_type", "excluded", "unresolved", "group", "context"}
REFERENCE_BINDING = "396497f003f2482d11d39625c0523fa92b2468499ad07b35bbbddea21f651a7e"


def normalization(text):
    return " ".join(text.casefold().split())


def compare_value(values, expected, counts, key):
    if not expected:
        return
    counts[f"{key}_expected"] += 1
    values = {normalization(value) for value in values if value}
    truth = normalization(expected)
    state = (
        "missing"
        if not values
        else "match"
        if values == {truth}
        else "competing"
        if len(values) > 1
        else "different"
    )
    counts[f"{key}_{state}"] += 1


def score_trial(case, ref, roles, decisions):
    """Use ordinal-bound decisions; recovered rows may not contribute to the raw match twice."""
    stages = {}
    for stage in ("raw", "admitted", "usable"):
        counts = Counter()
        page_pairs = {key: set() for key in TECHNICAL}
        exact_pages = {key: set() for key in TECHNICAL}
        support_pages = {key: set() for key in TECHNICAL}
        expected = {row.id: row for row in ref.occurrences if row.individual}
        counts["expected"] = len(expected)
        counts["parent_expected"] = sum(
            bool(roles[row.id].get("relationship", {}).get("physical_parent") or row.parent_id)
            for row in expected.values()
        )
        matched = set()
        for row in case["submitted"]:
            key = str(row["ordinal"])
            decision = decisions[key]
            if (
                decision["row_sha256"] != identity_hash(row)
                or decision["disposition"] not in DISPOSITIONS
                or decision["occurrence"] not in (expected.keys() | {None})
                or not decision["reason"].strip()
            ):
                raise ValueError("Unbound source adjudication")
            disposition = decision["disposition"]
            occurrence = decision["occurrence"]
            if (occurrence is not None) != (disposition in {"match", "repeat", "wrong_type"}):
                raise ValueError("Inconsistent occurrence adjudication")
            retained = case["admitted"].get(key)
            if stage == "admitted" and retained is None:
                continue
            current = row if stage == "raw" else retained
            if current is None:
                continue
            if stage == "usable" and not decision["usable"]:
                continue
            counts[disposition] += 1
            supplied = current["scope"] in {"supplied", "assembly_member"}
            if (
                supplied
                and current["kind"] == "individual"
                and (current["equipment_type"] != "OTHER" or disposition == "wrong_type")
            ):
                counts["eligible_claims"] += 1
            truth = expected.get(occurrence)
            for role in TECHNICAL:
                claimed = set(current["pages"][role])
                confirmed = set(decision["verified_pages"][role])
                if not confirmed <= set(row["pages"][role]):
                    raise ValueError("Verified page was absent from the original claim")
                if claimed:
                    identity = occurrence if truth is not None else f"unmatched:{key}"
                    page_pairs[role].update((identity, n) for n in claimed)
                if truth and disposition == "match":
                    frozen = {
                        loc.page
                        for loc in (truth.primary if role == "technical" else truth.selection)
                    }
                    exact_pages[role].update((truth.id, n) for n in claimed & frozen)
                    support_pages[role].update((truth.id, n) for n in claimed & confirmed)
            if disposition != "match":
                if stage == "usable":
                    raise ValueError("Only a verified match can be usable")
                continue
            if current["equipment_type"] != truth.equipment_type or occurrence in matched:
                raise ValueError("Wrong-type or repeated occurrence marked as match")
            if stage == "usable" and (
                not supplied
                or current["kind"] != "individual"
                or not (
                    set(current["pages"]["technical"])
                    & set(decision["verified_pages"]["technical"])
                )
            ):
                raise ValueError(
                    "Usable row lacks supplied physical identity or verified technical evidence"
                )
            matched.add(occurrence)
            source_roles = roles[occurrence]
            if "source_tag" in source_roles:
                tags = set(current["tags"]) or {None}
                counts[tag_outcome(source_roles["source_tag"], tags)] += 1
            counts[f"position_{decision['position']}"] += 1
            if truth.parent_id or source_roles.get("relationship", {}).get("physical_parent"):
                parent = decision["parent"] if current["parents"] else "missing"
                counts[f"parent_{parent}"] += 1
            manufacturer = next(
                (item.value for item in truth.fields if item.key == "manufacturer"), None
            )
            models, manufacturers = current["models"], current["manufacturers"]
            if manufacturer and truth.model and not manufacturers:
                combined = normalization(f"{manufacturer} {truth.model}")
                if {normalization(value) for value in models} == {combined}:
                    # H.4 reports these source-backed identity roles in one field.
                    models, manufacturers = [truth.model], [manufacturer]
            compare_value(models, truth.model, counts, "model")
            compare_value(manufacturers, manufacturer, counts, "manufacturer")
        counts["matched"] = len(matched)
        for role in TECHNICAL:
            counts[f"{role}_expected"] = sum(
                len({loc.page for loc in (r.primary if role == "technical" else r.selection)})
                for r in expected.values()
            )
            counts[f"{role}_offered"] = len(page_pairs[role])
            counts[f"{role}_exact"] = len(exact_pages[role])
            counts[f"{role}_verified"] = len(support_pages[role])
            counts[f"{role}_verified_exact"] = len(support_pages[role] & exact_pages[role])
        stages[stage] = dict(counts)
    return stages


def score(source, archive, projection, judgments, output):
    projection, judgments = read_json(projection), read_json(judgments)
    if (
        projection["binding"] != identity_hash(projection["cases"])
        or judgments["projection"] != projection["binding"]
    ):
        raise ValueError("Judgments and exact source projection differ")
    refs = read_json(archive / "recognition-comparison" / "evaluation-reference-binding.json")
    if refs["binding"] != REFERENCE_BINDING or identity_hash(refs["digests"]) != REFERENCE_BINDING:
        raise ValueError("Frozen reference manifest differs")
    total, result = {}, {}
    for key, case in projection["cases"].items():
        arm, name = key.split("-", 1)
        path = archive / "r13h6" / "corrected" / f"{name}.json"
        role_path = archive / "r13h7d" / "corrected" / f"{name}.json"
        if [sha(path.read_bytes()), sha(role_path.read_bytes())] != refs["digests"][name]:
            raise ValueError("Frozen role or reference was changed")
        ref = reopen_reference(path, source / f"{name}.pdf")
        if ref.source_sha256 != case["source_sha256"]:
            raise ValueError("Review uses a different original PDF")
        rows = judgments["cases"][key]
        if set(rows) != {str(row["ordinal"]) for row in case["submitted"]}:
            raise ValueError("Adjudication must cover every submitted row")
        stages = score_trial(case, ref, read_json(role_path)["occurrences"], rows)
        result[key] = stages
        stages_total = total.setdefault(arm, {stage: Counter() for stage in stages})
        for stage, counts in stages.items():
            stages_total[stage].update(counts)
    publish(
        private_destination(output),
        {"cases": result, "totals": total, "binding": projection["binding"]},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("source", "archive", "projection", "judgments", "output"):
        parser.add_argument(field, type=Path)
    score(**vars(parser.parse_args()))
