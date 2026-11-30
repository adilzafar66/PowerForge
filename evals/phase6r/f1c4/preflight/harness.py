"""Isolated shared-evidence packet builder, admission, reducer and scoring."""

import hashlib
import json
import re
from collections import Counter
from itertools import combinations
from pathlib import Path

from review_replay import effective, equivalent, group

from powerforge_engineering_model.registry import get_attribute_definition
from powerforge_extraction.response_diagnostics import read_response_json

HERE = Path(__file__).resolve().parent
ACTIONS = {
    "identity": {"SAME", "DISTINCT"},
    "context": {"COMPARABLE", "SEPARATE"},
    "applicability": {"INAPPLICABLE"},
}


def wire(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(name):
    return json.loads((HERE / name).read_bytes())


def retrieve(packet):
    """Exhaust within one capped document packet and type/key block."""
    equipment = packet["occurrences"]
    assertions = packet["assertions"]
    if len(equipment) > 12 or len(assertions) > 40 or len(packet["witnesses"]) > 40:
        raise ValueError("Packet capacity exceeded")
    out = {}
    for a, b in combinations(equipment, 2):
        if a["type"] == b["type"]:
            out[f"i:{a['id']}:{b['id']}"] = ("identity", a["id"], b["id"])
    for a, b in combinations(assertions, 2):
        if a["key"] == b["key"] and a["owner_mode"] == b["owner_mode"] == "INDIVIDUAL":
            out[f"c:{a['id']}:{b['id']}"] = ("context", a["id"], b["id"])
    for a in equipment:
        for key in packet["roles"].get(a["type"], []):
            if not any(c["owner"] == a["id"] and c["key"] == key for c in assertions):
                out[f"n:{a['id']}:{key}"] = ("applicability", a["id"], key)
    if len(out) > 96:
        raise ValueError("Candidate capacity exceeded")
    return out


def index(packet):
    es = {x["id"]: x for x in packet["occurrences"]}
    cs = {x["id"]: x for x in packet["assertions"]}
    ws = {x["id"]: x for x in packet["witnesses"]}
    for coll, ids in ((es, "occurrences"), (cs, "assertions"), (ws, "witnesses")):
        if len(coll) != len(packet[ids]):
            raise ValueError("Duplicate packet identity")
    for e in es.values():
        if any(w not in ws or ws[w]["page"] != e["page"] for w in e["witnesses"]):
            raise ValueError("Occurrence/source binding")
    for a in cs.values():
        e = es[a["owner"]]
        get_attribute_definition(e["type"], a["key"])
        if not set(a["witnesses"]).issubset(e["witnesses"]):
            raise ValueError("Assertion/source binding")
    return es, cs, ws


def deterministic(packet):
    """Both arms see identical text and observed assertions; only lexical anchors resolve here."""
    es, cs, ws = index(packet)
    out = []
    for cid, (kind, a, b) in retrieve(packet).items():
        decision = None
        evidence = None
        if kind == "identity":
            left, right = es[a], es[b]
            # Require explicit sheet continuity from distinct printed sheets with a common ID.
            for x, y in ((left, right), (right, left)):
                for lx in x["witnesses"]:
                    for ry in y["witnesses"]:
                        # Same printed identifier is only a lead without paired sheet markers.
                        t, u = ws[lx]["text"], ws[ry]["text"]
                        if (
                            x["page"] != y["page"]
                            and x["tag"]
                            and x["tag"] == y["tag"]
                            and x["tag"] in t
                            and x["tag"] in u
                            and re.search(r"\b1 of 2\b", t, re.I)
                            and re.search(r"\b2 of 2\b", u, re.I)
                            and len(re.findall(re.escape(x["tag"]), t)) == 1
                            and len(re.findall(re.escape(x["tag"]), u)) == 1
                        ):
                            decision, evidence = "SAME", [lx, ry]
        elif kind == "context":
            left, right = cs[a], cs[b]
            shared = sorted(set(left["witnesses"]) & set(right["witnesses"]))
            if shared and left["condition"] == right["condition"] and left["condition"]:
                decision, evidence = "COMPARABLE", shared
        if decision:
            out.append(
                {
                    "candidate": cid,
                    "action": decision,
                    "witnesses": evidence,
                    "basis": "Matching scoped source anchors.",
                }
            )
    return {"proposals": out}


def admit(packet, reply):
    es, cs, _ = index(packet)
    candidates = retrieve(packet)
    if (
        not isinstance(reply, dict)
        or set(reply) != {"proposals"}
        or not isinstance(reply["proposals"], list)
        or len(reply["proposals"]) > 96
    ):
        raise ValueError("Invalid envelope")
    accepted, seen = {}, set()
    rejected = []
    for ordinal, p in enumerate(reply["proposals"], 1):
        if not isinstance(p, dict) or set(p) != {"candidate", "action", "witnesses", "basis"}:
            rejected.append((ordinal, "shape"))
            continue
        cid = p["candidate"]
        if not isinstance(cid, str) or cid not in candidates:
            rejected.append((ordinal, "foreign_candidate"))
            continue
        if cid in seen:
            accepted.pop(cid, None)
            rejected.append((ordinal, "duplicate"))
            continue
        seen.add(cid)
        kind, a, b = candidates[cid]
        source = cs if kind == "context" else es
        witnesses = p["witnesses"]
        if (
            not isinstance(witnesses, list)
            or not 1 <= len(witnesses) <= 4
            or not all(isinstance(w, str) for w in witnesses)
            or len(set(witnesses)) != len(witnesses)
        ):
            rejected.append((ordinal, "shape"))
            continue
        left = set(source[a]["witnesses"])
        right = set(source[b]["witnesses"]) if kind != "applicability" else left
        selected = set(witnesses)
        if (
            not isinstance(p["action"], str)
            or p["action"] not in ACTIONS[kind]
            or not selected <= left | right
            or not selected & left
            or not selected & right
            or not isinstance(p["basis"], str)
            or not 1 <= len(p["basis"].strip()) <= 240
        ):
            rejected.append((ordinal, "action_or_binding"))
            continue
        accepted[cid] = p
    return accepted, rejected


def reduce(packet, reply):
    es, cs, _ = index(packet)
    candidates = retrieve(packet)
    votes, rejected = admit(packet, reply)
    links = {frozenset(candidates[k][1:]) for k, v in votes.items() if v["action"] == "SAME"}
    physical = group(es, links)
    subject = {member: members[0] for members in physical for member in members}
    contexts = {
        frozenset((a, b))
        for k, v in votes.items()
        if v["action"] == "COMPARABLE"
        for _, a, b in [candidates[k]]
        if subject[cs[a]["owner"]] == subject[cs[b]["owner"]]
        and cs[a]["disposition"] == cs[b]["disposition"] == "SPECIFIED"
    }
    buckets = group(cs, contexts)
    effective_rows = []
    for ids in buckets:
        first = cs[ids[0]]
        typ = es[first["owner"]]["type"]
        assertions = [cs[i] for i in ids]
        result = effective(
            typ,
            first["key"],
            [
                {
                    "id": a["id"],
                    "proposal": a["proposal"],
                    "origin": a["origin"],
                    "owner": a["owner_mode"],
                    "disposition": "SUPPLIED" if a["disposition"] == "SPECIFIED" else "OTHER",
                    "established": a["eligible"],
                    "evidence": a["witnesses"],
                }
                for a in assertions
            ],
        )
        if any(
            a["origin"] == "EXTRACTED" and a["proposal"] is None and a["disposition"] == "SPECIFIED"
            for a in assertions
        ):
            result.update(state="UNRESOLVED", value=None, support=[], precedence_alternatives=[])
        effective_rows.append(
            {"subject": subject[first["owner"]], "key": first["key"], "assertions": ids, **result}
        )

    # Coverage roles are fixed scope conjectures reviewed independently per evaluation packet.
    # An empty list or conflicting tags cannot establish configuration equivalence.
    profiles = {}
    for members in physical:
        rep = members[0]
        typ = es[rep]["type"]
        roles = set(packet["roles"].get(typ, []))
        tags = {es[m]["tag"] for m in members}
        values, coverage = {}, {}
        rows = [row for row in effective_rows if row["subject"] == rep]
        for key in roles | {row["key"] for row in rows}:
            same_key = [row for row in rows if row["key"] == key]
            # Multiple remaining condition buckets may not be scalarized into a signature.
            if (
                len(same_key) == 1
                and same_key[0]["state"] == "ESTABLISHED"
                and all(cs[i]["condition"] is None for i in same_key[0]["assertions"])
            ):
                coverage[key], values[key] = "ESTABLISHED", same_key[0]["value"]
            elif not same_key and all(
                votes.get(f"n:{member}:{key}", {}).get("action") == "INAPPLICABLE"
                for member in members
            ):
                coverage[key] = "INAPPLICABLE"
            else:
                coverage[key] = "UNKNOWN"
        profiles[rep] = {
            "document": packet["document"],
            "type": typ,
            "tag": es[rep]["tag"],
            "coverage": coverage,
            "values": values,
            "coverage_reviewed": bool(roles) and len(tags) == 1,
        }
    equivalent_edges = {
        frozenset((a, b))
        for a, b in combinations(profiles, 2)
        if equivalent(profiles[a], profiles[b]) == "EQUIVALENT"
    }
    return {
        "physical": physical,
        "contexts": buckets,
        "effective": effective_rows,
        "configurations": group(profiles, equivalent_edges),
        "rejected": rejected,
        "record_ids": sorted(es.keys() | cs.keys()),
        "admitted_actions": {k: p["action"] for k, p in votes.items()},
    }


def finalize(packet, output_text):
    """Run the full hybrid path on retained provider bytes, with deterministic fallback."""
    base, _ = admit(packet, deterministic(packet))
    if output_text is None:
        return reduce(packet, {"proposals": list(base.values())}) | {
            "semantic_status": "UNAVAILABLE",
            "provider_rejections": [],
        }
    try:
        if len(output_text) > 2 * 1024 * 1024:
            raise ValueError("Output exceeds audit limit")
        additions, rejected = admit(packet, read_response_json(output_text))
    except (ValueError, RecursionError):
        return reduce(packet, {"proposals": list(base.values())}) | {
            "semantic_status": "INVALID_ENVELOPE",
            "provider_rejections": [],
        }
    combined = base | additions
    disagreements = {
        k for k in base.keys() & additions.keys() if base[k]["action"] != additions[k]["action"]
    }
    return reduce(
        packet,
        {"proposals": [proposal for key, proposal in combined.items() if key not in disagreements]},
    ) | {
        "semantic_status": "COMPLETE",
        "provider_rejections": rejected,
        "semantic_disagreements": sorted(disagreements),
    }


def pair_in(groups, a, b):
    return any(a in g and b in g for g in groups)


def score(packet, gold, result):
    candidates = retrieve(packet)
    subject = {m: group_[0] for group_ in result["physical"] for m in group_}
    rows = []
    for item in gold:
        a, b = item["pair"]
        task = item["task"]
        if task == "identity":
            actual = "same" if pair_in(result["physical"], a, b) else "separate"
        elif task == "context":
            actual = "same" if pair_in(result["contexts"], a, b) else "separate"
        elif task == "precedence":
            actual = next(
                (
                    r["state"]
                    if r["state"] == "CONFLICT"
                    else "EXPLICIT"
                    if r["precedence_alternatives"]
                    else "UNRESOLVED"
                    for r in result["effective"]
                    if {a, b}.issubset(r["assertions"])
                ),
                "UNRESOLVED",
            )
        else:
            actual = (
                "same"
                if subject[a] != subject[b]
                and pair_in(result["configurations"], subject[a], subject[b])
                else "separate"
            )
        votes = [
            result["admitted_actions"][cid]
            for cid, (kind, x, y) in candidates.items()
            if kind == task and {x, y} == {a, b} and cid in result["admitted_actions"]
        ]
        rows.append(
            item
            | {
                "actual": actual,
                "semantic_action": votes[0] if votes else "ABSTAIN",
                "retrieved": (
                    any(
                        {x, y} == {a, b}
                        for k, x, y in candidates.values()
                        if k == ("context" if task == "precedence" else task)
                    )
                    if task != "configuration"
                    else tuple(sorted((a, b)))
                    in {tuple(sorted((x, y))) for k, x, y in candidates.values() if k == "identity"}
                ),
            }
        )
    return rows


def summary(rows):
    out = {}
    for row in rows:
        counter = out.setdefault(row["task"], Counter())
        counter["opportunities"] += 1
        counter["retrieved"] += row["retrieved"]
        actual, expected = row["actual"], row["expected"]
        if row["task"] in {"identity", "context"}:
            if row.get("uncertain"):
                expected_action = "ABSTAIN"
            elif row["task"] == "identity":
                expected_action = "SAME" if expected == "same" else "DISTINCT"
            else:
                expected_action = "COMPARABLE" if expected == "same" else "SEPARATE"
            action = row["semantic_action"]
            counter[
                "semantic_correct"
                if action == expected_action
                else "semantic_abstained"
                if action == "ABSTAIN"
                else "semantic_incorrect"
            ] += 1
        if actual == expected:
            counter[
                "correct_abstention"
                if expected in {"separate", "UNRESOLVED"} and row.get("uncertain")
                else "correct"
            ] += 1
        elif actual in {"separate", "UNRESOLVED"}:
            counter["missed"] += 1
        else:
            counter["incorrect"] += 1
    return {k: dict(v) for k, v in out.items()}
