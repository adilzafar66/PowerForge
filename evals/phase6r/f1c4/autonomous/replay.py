"""Measure deterministic baselines on audited observations and raw synthetic controls."""

import argparse
import hashlib
import json
import re
from collections import Counter
from fractions import Fraction
from pathlib import Path

from check_examples import verify_scalar

from powerforge_engineering_model.registry import get_equipment_definition

HERE = Path(__file__).resolve().parent
LINK = re.compile(r"See sheet ([A-Z][0-9]+), equipment ([A-Za-z0-9-]+)\.")


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def archive_observation(private, pointer):
    campaign, slot, ordinal = pointer
    if campaign == "g2":
        summary = load(HERE.parents[1] / "f1c4g1/g2_results.json")["slots"][slot - 1]
        record = load(private / "f1c4-g2" / f"{slot:02}.result")
        assert sha(encode(record["result"])) == summary["result_sha256"]
        observation = record["result"]["equipment"][ordinal - 1]
        return {
            "document": summary["document"],
            "page": summary["pages"][0],
            "type": observation["type"],
            "tag": observation["tag"],
        }
    summary = load(HERE.parents[1] / "f1c4p1/p2-results.json")["slots"][slot - 1]
    raw = (private / "f1c4-p2" / f"{slot:02}.response").read_bytes()
    assert sha(raw) == summary["output_sha256"]
    return json.loads(raw)["equipment"][ordinal - 1] | {
        "document": summary["workload"],
        "page": summary["pages"][0],
    }


def identity(a, b, *, exact_tag_only=False):
    if a["document"] != b["document"]:
        return "DISTINCT"
    if a["type"] != b["type"]:
        return "ABSTAIN"
    if exact_tag_only:
        return "SAME" if a["tag"] is not None and a["tag"] == b["tag"] else "ABSTAIN"

    def points_to(source, target):
        # Controlled, unique literal reference format. General prose stays unresolved.
        target_tag = target["tag"]
        return bool(
            target_tag
            and target.get("printed_ids", []).count(target_tag) == 1
            and any(
                (match := LINK.fullmatch(line)) and match.groups() == (target["page"], target_tag)
                for line in source.get("bound_text", [])
            )
        )

    if a["page"] != b["page"] and (points_to(a, b) or points_to(b, a)):
        if not a["tag"] or not b["tag"] or a["tag"] == b["tag"]:
            return "SAME"
    return "ABSTAIN"


def exact_scalar(equipment_type, key, assertion):
    proposal = assertion.get("proposal")
    if proposal is None:
        return None
    fields = {a.key: a for a in get_equipment_definition(equipment_type).attributes}
    if key not in fields:
        return None
    kind = fields[key].value_type
    if kind == "NUMBER" and type(proposal["value"]) is int:
        proposal = proposal | {"value": str(proposal["value"])}
    status, _, normalized = verify_scalar(equipment_type, key, proposal)
    if status != "NORMALIZED":
        return None
    return str(Fraction(normalized)) if kind == "NUMBER" else normalized


def condition(a, b):
    # Literal agreement is usable only for a shared anchored context.
    if (
        a.get("anchor")
        and a["anchor"] == b.get("anchor")
        and a.get("condition") == b.get("condition")
    ):
        return "COMPARABLE"
    return "ABSTAIN"


def precedence(eq, key, a, b):
    if condition(a, b) != "COMPARABLE" or any(
        x["owner"] != "INDIVIDUAL" or x["disposition"] != "SPECIFIED" for x in (a, b)
    ):
        return "ABSTAIN"
    values = [exact_scalar(eq, key, x) for x in (a, b)]
    if None in values:
        return "ABSTAIN"
    explicit = [i for i, x in enumerate((a, b)) if x["origin"] == "EXTRACTED"]
    if len(explicit) == 1:
        return "EXPLICIT"
    return "CONSISTENT" if values[0] == values[1] else "CONFLICT"


def configuration(case, *, required_only=False):
    a, b = case["pair"]
    if (a["document"], a["type"], a["tag"]) != (b["document"], b["type"], b["tag"]):
        return "DISTINCT"
    definition = get_equipment_definition(a["type"])
    required = {v.key for v in definition.attributes if v.required}
    keys = required if required_only else {v.key for v in definition.attributes}
    established = []
    for subject in (a, b):
        established.append(
            {
                key: exact_scalar(subject["type"], key, {"proposal": proposal})
                for key, proposal in subject["values"].items()
            }
        )
    x, y = established
    compare = keys if required_only else set(x) & set(y)
    if any(x.get(k) is not None and y.get(k) is not None and x[k] != y[k] for k in compare):
        return "DISTINCT"
    if not keys or any(v.get(k) is None for v in established for k in keys):
        return "ABSTAIN"
    return "EQUIVALENT"


def evaluate(private):
    fixtures = load(HERE / "fixtures.json")
    results = {}
    for family, cases in fixtures.items():
        rows = []
        for case in cases:
            if family == "identity":
                pair = (
                    [archive_observation(private, ref) for ref in case["archive"]]
                    if ("archive" in case)
                    else case["pair"]
                )
                decisions = {
                    "exact_tag": identity(*pair, exact_tag_only=True),
                    "bounded_source": identity(*pair),
                }
            elif family == "condition":
                decisions = {"bounded_source": condition(*case["pair"])}
            elif family == "precedence":
                pair = case.get("pair")
                if "p2_ordinals" in case:
                    raw = (private / "f1c4-p2/02.response").read_bytes()
                    pin = load(HERE.parents[1] / "f1c4p1/p2-results.json")["slots"][1]
                    assert sha(raw) == pin["output_sha256"]
                    values = json.loads(raw)["assertions"]
                    pair = [
                        values[n - 1] | {"owner": values[n - 1]["owner_mode"]}
                        for n in case["p2_ordinals"]
                    ]
                decisions = {"bounded_source": precedence(case["type"], case["key"], *pair)}
            else:
                decisions = {
                    "required_only": configuration(case, required_only=True),
                    "full_registry": configuration(case),
                }
            rows.append(
                {
                    "id": case["id"],
                    "basis": case["basis"],
                    "gold": case["gold"],
                    "decisions": decisions,
                }
            )
        results[family] = {
            "cases": rows,
            "outcomes": {
                name: dict(
                    Counter(
                        "correct_abstention"
                        if row["gold"] == row["decisions"][name] == "ABSTAIN"
                        else "correct_decision"
                        if row["gold"] == row["decisions"][name]
                        else "missed_decision"
                        if row["decisions"][name] == "ABSTAIN"
                        else "incorrect_decision"
                        for row in rows
                    )
                )
                for name in rows[0]["decisions"]
            },
        }
    return {"version": "f1-c4-autonomous-baseline-v1", "results": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private", type=Path)
    print(json.dumps(evaluate(parser.parse_args().private), indent=2))
