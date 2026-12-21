"""Independent promotion of admitted recognition sightings, kept outside provider inputs."""

from dataclasses import asdict, dataclass
from typing import Literal

from powerforge_extraction.identities import identity_hash

from .h9_contract import Association
from .h9_pipeline import consolidate, decision_for, localize


@dataclass(frozen=True)
class SightingReview:
    source_sha256: str
    packet_sha256: str
    node_sha256: str
    evidence_sha256: tuple[str, ...]
    disposition: Literal["new", "same", "excluded", "unresolved"]
    supply: str
    physical: str
    position: str | None
    duplicate: str | None
    distinct_from: tuple[str, ...]
    parent_state: Literal["standalone", "member", "unresolved"]
    parent: str | None
    parent_link: str | None
    primary: tuple[str, ...]
    selection: tuple[str, ...]
    rationale: str
    eligibility: tuple[str, ...] = ()


def overlaps(left, right):
    return (
        left.page == right.page
        and left.region is not None
        and right.region is not None
        and max(left.region[0], right.region[0]) < min(left.region[2], right.region[2])
        and max(left.region[1], right.region[1]) < min(left.region[3], right.region[3])
    )


def promotion_refs(decision):
    return tuple(
        dict.fromkeys(
            (
                decision.supply,
                decision.physical,
                *decision.primary,
                *decision.selection,
                *decision.eligibility,
            )
        )
    )


def resolve_sightings(
    source, packet, sightings, native_pages, *, decisions=None, relationship_reviews=None
):
    """Use digest-bound independent decisions. Matching identifiers can only flag collisions.

    The original packet stays in the replay. The returned handoff is a separate
    projection. No extraction body is built here.
    """
    decisions = decisions or {}
    nodes = {node.id: node for node in packet.nodes}
    evidence = {item.id: item for item in packet.evidence}
    packet_hash = identity_hash(packet.model_dump(mode="json"))
    preliminary = consolidate(source, packet, native_pages, reviews=relationship_reviews)
    links = {row.id: row for row in packet.relationships}
    selected, reports = {}, {}
    for key in sorted(sightings):
        node = nodes[key]
        decision = decisions.get(key)
        if decision is None:
            reports[key] = {
                "state": "held",
                "authority": "ai_proposed",
                "reason": "no independent decision",
            }
            continue
        refs = promotion_refs(decision)
        if not (
            decision.source_sha256 == source
            and decision.packet_sha256 == packet_hash
            and decision.node_sha256 == identity_hash(node.model_dump(mode="json"))
            and all(
                ref in evidence and localize(evidence[ref], native_pages) != "literal_unverified"
                for ref in refs
            )
            and decision.evidence_sha256
            == tuple(identity_hash(evidence[ref].model_dump(mode="json")) for ref in refs)
            and decision.rationale.strip()
        ):
            reports[key] = {
                "state": "held",
                "authority": "deterministic_rejection",
                "reason": "stale or invalid evidence",
            }
            continue
        if decision.disposition in {"excluded", "unresolved"}:
            reports[key] = {
                "state": decision.disposition,
                "authority": "independent_engineer",
                "reason": decision.rationale,
            }
            continue
        tags = {(claim.role, claim.value) for claim in node.identity if claim.role == "tag"}
        physical = evidence[decision.physical]
        collisions = {
            other.id
            for other in nodes.values()
            if other.id != key
            and other.registry_type == node.registry_type
            and other.kind in {"principal", "component", "assembly"}
            and (
                any(overlaps(physical, evidence[ref]) for ref in other.evidence)
                or bool(tags & {(claim.role, claim.value) for claim in other.identity})
            )
        }
        parent_edge = links.get(decision.parent_link)
        parent_verified = (
            parent_edge is not None
            and parent_edge.kind == "physical_parent"
            and (parent_edge.source, parent_edge.target) == (key, decision.parent)
            and preliminary["relationships"].get(parent_edge.id) == "verified_review"
        )
        conflicting_parent = any(
            edge.kind == "physical_parent" and edge.source == key for edge in links.values()
        )
        parent_ok = (decision.parent_state == "member" and parent_verified) or (
            decision.parent_state == "standalone"
            and not conflicting_parent
            and decision.parent is None
            and decision.parent_link is None
        )
        precise = (
            physical.page in native_pages
            and (physical.region is not None or physical.modality == "literal")
            and decision.physical in node.evidence
            and bool(decision.position and decision.position.strip())
        )
        if decision.disposition == "same":
            duplicate = nodes.get(decision.duplicate)
            same_edges = [
                edge
                for edge in links.values()
                if {edge.source, edge.target} == {key, decision.duplicate}
            ]
            same = (
                duplicate is not None
                and duplicate.scope == "supplied"
                and (duplicate.kind, duplicate.registry_type) == (node.kind, node.registry_type)
                and not (duplicate.position and duplicate.position != decision.position)
                and not any(edge.kind == "distinct" for edge in same_edges)
                and any(
                    edge.kind == "same"
                    and decision_for(
                        source,
                        packet,
                        edge,
                        (relationship_reviews or {}).get(edge.id),
                        native_pages,
                    )
                    == "verified_review"
                    for edge in same_edges
                )
            )
            reports[key] = {
                "state": "repeated_sighting" if same and precise and parent_ok else "held",
                "authority": "independent_engineer",
                "reason": decision.rationale,
                "existing_occurrence": decision.duplicate
                if same and precise and parent_ok
                else None,
            }
            continue
        if (
            node.kind not in {"principal", "component", "assembly"}
            or node.registry_type == "OTHER"
            or node.quantity not in {None, 1}
            or not precise
            or not parent_ok
            or decision.duplicate is not None
            or not collisions <= set(decision.distinct_from)
        ):
            reports[key] = {
                "state": "held",
                "authority": "deterministic_rejection",
                "reason": "scope, position, duplicate or parent unresolved",
            }
            continue
        selected[key] = decision
        reports[key] = {
            "state": "extraction_candidate"
            if decision.primary and decision.eligibility
            else "canonical_identity_only",
            "authority": "independent_engineer",
            "reason": decision.rationale,
            "physical_evidence": decision.physical,
            "supply_evidence": decision.supply,
            "physical_parent": decision.parent,
            "decision_sha256": identity_hash(asdict(decision)),
        }

    # Distinct human conclusions cannot create two candidates at the same precise locator.
    by_position = {}
    for key, decision in selected.items():
        loc = evidence[decision.physical]
        marker = (
            nodes[key].registry_type,
            loc.page,
            tuple(loc.region or ()),
            loc.text if loc.region is None else "",
        )
        by_position.setdefault(marker, []).append(key)
    blocked = {key for group in by_position.values() if len(group) > 1 for key in group}
    for key in blocked:
        selected.pop(key)
        reports[key] = {
            "state": "held",
            "authority": "deterministic_rejection",
            "reason": "distinct claims share the same source position",
        }
    projection = packet.model_copy(
        update={
            "nodes": [
                node.model_copy(
                    update={"scope": "supplied", "position": selected[node.id].position}
                )
                if node.id in selected
                else node
                for node in packet.nodes
            ],
            "associations": packet.associations
            + [
                Association(node=key, role=role, evidence=ref, rationale=decision.rationale)
                for key, decision in selected.items()
                for role, refs in (("primary", decision.primary), ("selection", decision.selection))
                for ref in refs
            ],
        }
    )
    result = consolidate(source, projection, native_pages)
    for item in result["handoffs"]:
        if item["id"] in selected:
            report = reports[item["id"]]
            item["route"] = report["state"]
            item["physical_parent"] = report["physical_parent"]
            item["promotion"] = report
            item["revision"] = identity_hash({"projection": item["revision"], "promotion": report})
    return {"handoff": result, "decisions": reports}
