"""Independent promotion of admitted recognition sightings, kept outside provider inputs."""

from dataclasses import asdict, dataclass, replace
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
    valid_reviews = {
        key: review
        for key, review in (relationship_reviews or {}).items()
        if key in links
        and decision_for(source, packet, links[key], review, native_pages) == "verified_review"
    }
    selected, repeated, reports = {}, {}, {}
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
                ref in evidence
                and evidence[ref].page in native_pages
                and localize(evidence[ref], native_pages) != "literal_unverified"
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
            and parent_edge.target == decision.parent
            and (
                parent_edge.source == key
                or (decision.disposition == "same" and parent_edge.source == decision.duplicate)
            )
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
            and (node.position is None or node.position == decision.position)
            and node.scope in {"unresolved", "supplied"}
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
                and any(edge.kind == "same" and edge.id in valid_reviews for edge in same_edges)
            )
            confirmed = (
                same
                and precise
                and node.quantity in {None, 1}
                and (
                    parent_ok
                    or (
                        decision.parent_state == "unresolved"
                        and not conflicting_parent
                        and decision.parent is None
                        and decision.parent_link is None
                    )
                )
            )
            if confirmed:
                repeated[key] = decision
            reports[key] = {
                "state": "repeated_sighting" if confirmed else "held",
                "authority": "independent_engineer",
                "reason": decision.rationale,
                "existing_occurrence": decision.duplicate if confirmed else None,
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
            or any(
                edge.kind == "same"
                and edge.id in valid_reviews
                and key in {edge.source, edge.target}
                for edge in links.values()
            )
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
    while True:
        result = consolidate_projection(
            source, packet, selected, repeated, native_pages, valid_reviews
        )
        by_member = {
            node["id"]: item for item in result["handoffs"] for node in item["observations"]
        }
        failed = set()
        for key, promotion in (selected | repeated).items():
            handoff = by_member[key]
            expected_parent = by_member[promotion.parent]["id"] if promotion.parent else None
            parent_conflict = any(
                edge["kind"] == "physical_parent"
                and edge["source"] == handoff["id"]
                and edge["decision"] == "conflict"
                for edge in handoff["relationships"]
            )
            if (
                parent_conflict
                or (
                    promotion.parent_state != "unresolved"
                    and handoff["physical_parent"] != expected_parent
                )
                or (key in repeated and by_member[promotion.duplicate]["id"] != handoff["id"])
            ):
                failed.add(key)
        if not failed:
            break
        # Failed projections cannot supply authority to another occurrence.
        for key in failed:
            selected.pop(key, None)
            repeated.pop(key, None)
            reports[key] = {
                "state": "held",
                "authority": "deterministic_rejection",
                "reason": "conflicting projected identity or physical parent",
            }

    for key, promotion in repeated.items():
        reports[key]["existing_occurrence"] = by_member[promotion.duplicate]["id"]
    for key in selected:
        item = by_member[key]
        report = reports[key]
        report["physical_parent"] = item["physical_parent"]
        item["route"] = report["state"]
        item["promotion"] = report
        item["revision"] = identity_hash({"projection": item["revision"], "promotion": report})
    return {"handoff": result, "decisions": reports}


def consolidate_projection(source, packet, selected, repeated, native_pages, reviews):
    """Rebind only verified decisions over unchanged edges and witness records."""
    if not selected and not repeated:
        return consolidate(source, packet, native_pages, reviews=reviews)
    updates = selected | repeated
    projection = packet.model_copy(
        update={
            "nodes": [
                node.model_copy(update={"scope": "supplied", "position": updates[node.id].position})
                if node.id in updates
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
    digest = identity_hash(projection.model_dump(mode="json"))
    rebound = {key: replace(review, packet_sha256=digest) for key, review in reviews.items()}
    return consolidate(
        source,
        projection,
        native_pages,
        reviews=rebound,
        preferred_ids={node.id for node in packet.nodes if node.scope == "supplied"}
        - repeated.keys(),
    )
