"""Offline Stages 1–3. Evidence verification never consumes benchmark references."""

import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal

from pydantic import ValidationError

from powerforge_extraction.identities import identity_hash

from .h8_basis import BasisFact, BasisScope, resolve_basis
from .h9_contract import Association, Coverage, EngineeringReview, Evidence, Node, Relationship
from .review_recovery import completed_payload
from .shared_applicability import native_contains

MODEL = "gpt-6-luna"
EMPTY = EngineeringReview(
    document_kind="UNKNOWN",
    evidence=[],
    nodes=[],
    relationships=[],
    associations=[],
    coverage=[],
    unresolved=[],
)
INVENTORY = re.compile(
    r"\b(?:bill of materials|parts list|equipment schedule|"
    r"panel(?:board)? schedule|load schedule)\b",
    re.I,
)
DEVICE = re.compile(
    r"\b(?:breaker|fuse|transformer|transfer switch|alternator|"
    r"generator|rectifier|inverter|ups|switchboard)\b",
    re.I,
)
ROW = re.compile(r"(?m)^\s*(?:\d{1,3}|[A-Z]{1,5}[- ]?\d+[A-Z]?)\s*[:.)\-\t ]+[^\n\r]+")
PLACEHOLDER = re.compile(
    r"\b(?:spare|future|provision|prepared space|blank|reference only)\b", re.I
)


@dataclass(frozen=True)
class PageSignal:
    page: int
    inventory_heading: bool
    device_rows: int
    drawing_dense: bool


def source_signals(document):
    """Small offline coverage index. A signal schedules inspection, never an occurrence."""
    result = []
    for page in document:
        native = page.get_text(sort=True)
        rows = sum(
            bool(DEVICE.search(row)) and not PLACEHOLDER.search(row) for row in ROW.findall(native)
        )
        # Positioned vector items are only a proxy for dense text-poor drawings.
        dense = len(native.split()) < 35 and len(page.get_drawings()) >= 100
        result.append(PageSignal(page.number + 1, bool(INVENTORY.search(native)), rows, dense))
    return result


def admit_review(raw, page_count):
    """Salvage valid observations in a completed, attributable envelope."""
    payload = completed_payload(raw) if raw.get("model") == MODEL else None
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("document_kind"), str)
        or not payload["document_kind"].strip()
    ):
        return EMPTY, [{"code": "invalid_envelope"}]
    diagnostics = []
    kept = {}
    tables = (
        ("evidence", Evidence, "id"),
        ("nodes", Node, "id"),
        ("relationships", Relationship, "id"),
        ("associations", Association, None),
        ("coverage", Coverage, "page"),
    )
    evidence_by_id, nodes_by_id = {}, {}
    for name, schema, key in tables:
        records = payload.get(name)
        if not isinstance(records, list):
            diagnostics.append({"table": name, "code": "missing_collection"})
            records = []
        duplicates = Counter(
            item[key]
            for item in records
            if key and isinstance(item, dict) and type(item.get(key)) in (str, int)
        )
        kept[name] = []
        for index, item in enumerate(records):
            try:
                row = schema.model_validate(item)
                if key and duplicates[getattr(row, key)] > 1:
                    raise ValueError("duplicate_identity")
                if not row_in_scope(row, evidence_by_id, nodes_by_id, page_count):
                    raise ValueError("invalid_source_or_endpoint")
            except (ValidationError, ValueError):
                diagnostics.append({"table": name, "ordinal": index, "code": "quarantined"})
                continue
            kept[name].append(row)
            if name == "evidence":
                evidence_by_id[row.id] = row
            elif name == "nodes":
                nodes_by_id[row.id] = row
    unresolved = payload.get("unresolved")
    if not isinstance(unresolved, list):
        diagnostics.append({"table": "unresolved", "code": "missing_collection"})
        unresolved = []
    if missing := sorted(set(range(1, page_count + 1)) - {row.page for row in kept["coverage"]}):
        diagnostics.append({"table": "coverage", "code": "unreported_pages", "pages": missing})
    return EngineeringReview(
        document_kind=payload["document_kind"],
        **kept,
        unresolved=[
            text
            for text in unresolved
            if isinstance(text, str) and 0 < len(text) <= 48 and text.strip()
        ],
    ), diagnostics


def row_in_scope(row, evidence, nodes, page_count):
    if isinstance(row, Evidence):
        bounds = row.region
        return (
            row.page <= page_count
            and bool(row.text.strip())
            and (row.modality == "literal" or bounds is not None or bool(row.context.strip()))
            and (
                bounds is None
                or (
                    len(bounds) == 4
                    and all(0 <= value <= 1 for value in bounds)
                    and bounds[0] < bounds[2]
                    and bounds[1] < bounds[3]
                )
            )
        )
    if isinstance(row, Node):
        return (
            bool(row.evidence)
            and (row.quantity is None or row.quantity > 0)
            and all(item.value.strip() for item in row.identity)
            and (set(row.evidence) | {item.evidence for item in row.identity}) <= evidence.keys()
        )
    if isinstance(row, Relationship):
        return (
            bool(row.evidence)
            and set(row.evidence) <= evidence.keys()
            and row.source != row.target
            and {row.source, row.target} <= nodes.keys()
            and relationship_type_matches(row, nodes)
        )
    if isinstance(row, Association):
        return row.node in nodes and row.evidence in evidence
    return (
        row.page <= page_count
        and (row.depicted_count is None or row.depicted_count >= 0)
        and set(row.evidence) <= evidence.keys()
        and all(evidence[ref].page == row.page for ref in row.evidence)
    )


def relationship_type_matches(edge, nodes):
    target = nodes[edge.target].kind
    if edge.kind == "system_member":
        return target == "system"
    if edge.kind == "selected_component":
        return target == "component" and nodes[edge.source].kind in {"principal", "assembly"}
    if edge.kind == "technical_reference":
        return target == "configuration"
    if edge.kind == "physical_parent":
        return target in {"principal", "component", "assembly"}
    return True


def targeting(review, signals, *, limit=8, blind_spot_check=False):
    evidence = {item.id: item for item in review.evidence}
    coverage = {item.page: item for item in review.coverage}
    located = defaultdict(set)
    for node in review.nodes:
        if node.kind != "group" and node.scope == "supplied":
            for ref in node.evidence:
                located[evidence[ref].page].add(node.id)
    reasons = defaultdict(set)
    for node in review.nodes:
        if node.kind == "group" and node.scope in {"supplied", "unresolved"}:
            for ref in node.evidence:
                page = evidence[ref].page
                if node.quantity is None or (
                    page in coverage
                    and coverage[page].role == "inventory"
                    and coverage[page].completeness in {"grouped", "uncertain"}
                ):
                    reasons[page].add("declared_group")
    for page, row in coverage.items():
        if row.role == "inventory" and (
            row.completeness in {"grouped", "uncertain"}
            or (row.depicted_count is not None and row.depicted_count > len(located[page]))
        ):
            reasons[page].add("review_coverage_gap")
    for signal in signals:
        page = signal.page
        if signal.inventory_heading and (
            not located[page] or signal.device_rows > len(located[page])
        ):
            reasons[page].add("independent_inventory_gap")
        if blind_spot_check and signal.drawing_dense and not located[page] and page not in coverage:
            reasons[page].add("text_poor_drawing_check")
    priority = {
        "review_coverage_gap": 0,
        "independent_inventory_gap": 1,
        "declared_group": 2,
        "text_poor_drawing_check": 3,
    }
    ordered = sorted(reasons, key=lambda page: (min(priority[x] for x in reasons[page]), page))
    return [
        {
            "page": n,
            "reasons": sorted(reasons[n]),
            "state": "target" if i < limit else "held_budget",
        }
        for i, n in enumerate(ordered)
    ]


def localize(evidence, native_pages):
    if evidence.modality == "visual":
        return "visual_review"
    if not native_contains(native_pages.get(evidence.page, ""), evidence.text):
        return "literal_unverified"
    return "literal_located"


@dataclass(frozen=True)
class VerifiedDecision:
    """Trusted local adjudication input. The provider schema has no authority field."""

    source_sha256: str
    packet_sha256: str
    edge_sha256: str
    authority: str
    evidence_sha256: tuple[str, ...]


def decision_for(source, review, link, verification, native_pages):
    evidence = {item.id: item for item in review.evidence}
    if verification is None:
        return (
            "focus"
            if all(localize(evidence[x], native_pages) == "literal_located" for x in link.evidence)
            else "review"
        )
    if (
        verification.source_sha256 != source
        or verification.packet_sha256 != identity_hash(review.model_dump(mode="json"))
        or verification.edge_sha256 != identity_hash(link.model_dump(mode="json"))
        or verification.authority != "independent_engineer"
        or verification.evidence_sha256
        != tuple(identity_hash(evidence[x].model_dump(mode="json")) for x in link.evidence)
        or any(localize(evidence[x], native_pages) == "literal_unverified" for x in link.evidence)
    ):
        return "review"
    return "verified_review"


def consolidate(source, review, native_pages, *, reviews=None, basis_packets=()):
    """Resolve only independently verified edges. Preserve competing physical claims."""
    reviews = reviews or {}
    nodes = {item.id: item for item in review.nodes}
    aliases = {item: {item} for item in nodes}
    states = {
        edge.id: decision_for(source, review, edge, reviews.get(edge.id), native_pages)
        for edge in review.relationships
    }
    distinct = {
        frozenset((edge.source, edge.target))
        for edge in review.relationships
        if edge.kind == "distinct"
    }
    comparable = defaultdict(set)
    for edge in review.relationships:
        if edge.kind == "same" and states[edge.id] == "verified_review":
            comparable[edge.source].add(edge.target)
            comparable[edge.target].add(edge.source)
    visited = set()
    for start in sorted(comparable):
        if start in visited:
            continue
        members, pending = set(), [start]
        while pending:
            current = pending.pop()
            if current not in members:
                members.add(current)
                pending.extend(comparable[current])
        visited.update(members)
        facts = [nodes[key] for key in members]
        positions = {item.position for item in facts if item.position}
        if (
            any(pair <= members for pair in distinct)
            or len({(item.kind, item.registry_type, item.scope) for item in facts}) != 1
            or len(positions) > 1
            or any(item.kind in {"configuration", "group"} for item in facts)
        ):
            for edge in review.relationships:
                if edge.kind == "same" and {edge.source, edge.target} <= members:
                    states[edge.id] = "conflict"
            continue
        for key in members:
            aliases[key] = members
    canonical = {key: min(members) for key, members in aliases.items()}
    hierarchy = defaultdict(set)
    for edge in review.relationships:
        if edge.kind == "physical_parent" and states[edge.id] == "verified_review":
            hierarchy[canonical[edge.source]].add(canonical[edge.target])
    for edge in review.relationships:
        if edge.kind != "physical_parent" or states[edge.id] != "verified_review":
            continue
        start = canonical[edge.source]
        pending = list(hierarchy[start])
        seen = set()
        while pending:
            cursor = pending.pop()
            if cursor not in seen:
                seen.add(cursor)
                pending.extend(hierarchy[cursor])
        if len(hierarchy[start]) > 1 or start in seen:
            states[edge.id] = "conflict"
    evidence = {item.id: item for item in review.evidence}
    associations = defaultdict(list)
    for item in review.associations:
        locator = evidence[item.evidence]
        associations[canonical[item.node]].append(
            item.model_dump(mode="json")
            | {"page": locator.page, "location_status": localize(locator, native_pages)}
        )
    resolved_edges = [
        edge.model_dump(mode="json")
        | {
            "decision": states[edge.id],
            "source": canonical[edge.source],
            "target": canonical[edge.target],
        }
        for edge in review.relationships
    ]
    handoffs = []
    for key in sorted(set(canonical.values())):
        node = nodes[key]
        members = sorted(aliases[key])
        related = [edge for edge in resolved_edges if key in {edge["source"], edge["target"]}]
        routed = associations[key]
        eligible_routes = [row for row in routed if row["location_status"] != "literal_unverified"]
        pages = sorted(
            {row["page"] for row in eligible_routes if row["role"] in {"primary", "selection"}}
        )
        physical = node.kind in {"principal", "component", "assembly"}
        parent_conflict = any(
            edge["kind"] == "physical_parent"
            and edge["source"] == key
            and edge["decision"] == "conflict"
            for edge in related
        )
        bases = [
            packet
            for packet in basis_packets
            if verified_basis(packet, source, key, resolved_edges, evidence, native_pages)
        ]
        by_scope = defaultdict(set)
        for packet in bases:
            by_scope[packet.scope].add(
                tuple(sorted((fact.kind, fact.quantity) for fact in packet.facts))
            )
        conflicts = {scope for scope, variants in by_scope.items() if len(variants) > 1}
        accepted_bases = [basis_json(packet) for packet in bases if packet.scope not in conflicts]
        handoffs.append(
            {
                "id": key,
                "source_sha256": source,
                "revision": identity_hash(
                    {
                        "source": source,
                        "members": [nodes[member].model_dump(mode="json") for member in members],
                        "evidence": [
                            evidence[ref].model_dump(mode="json")
                            for ref in sorted(
                                {row["evidence"] for row in routed}
                                | {ref for member in members for ref in nodes[member].evidence}
                                | {ref for edge in related for ref in edge["evidence"]}
                            )
                        ],
                        "relationships": related,
                        "associations": routed,
                        "operating_bases": accepted_bases,
                        "basis_conflicts": [
                            asdict(scope) for scope in by_scope if scope in conflicts
                        ],
                    }
                ),
                "observations": [nodes[member].model_dump(mode="json") for member in members],
                "kind": node.kind,
                "registry_type": node.registry_type,
                "scope": node.scope,
                "associations": routed,
                "relationships": related,
                "candidate_pages": pages,
                "physical_parent": next(
                    (
                        edge["target"]
                        for edge in related
                        if edge["kind"] == "physical_parent"
                        and edge["source"] == key
                        and edge["decision"] == "verified_review"
                    ),
                    None,
                ),
                "route": "candidate_only"
                if physical
                and node.scope == "supplied"
                and node.registry_type != "OTHER"
                and any(row["role"] == "primary" for row in eligible_routes)
                and not parent_conflict
                else "held",
                "applicability_and_bases": accepted_bases,
                "basis_conflicts": [asdict(scope) for scope in by_scope if scope in conflicts],
            }
        )
    return {
        "source_sha256": source,
        "relationships": states,
        "handoffs": handoffs,
        "coverage": [item.model_dump(mode="json") for item in review.coverage],
        "source_evidence": [item.model_dump(mode="json") for item in review.evidence],
        "unresolved": review.unresolved,
    }


@dataclass(frozen=True)
class BasisPacket:
    scope: BasisScope
    component_link: str
    technical_link: str
    facts: tuple[BasisFact, ...]
    allowed_attributes: tuple[str, ...]
    conditions: tuple[str, ...]
    # Each fact's value comes from the same typed, independently reviewed scope.
    # Proof of table/row semantics is external to simple literal matching.


def verified_basis(packet, source, owner, edges, evidence, native_pages):
    links = {edge["id"]: edge for edge in edges if edge["decision"] == "verified_review"}
    selected, technical = links.get(packet.component_link), links.get(packet.technical_link)
    return bool(
        packet.scope.source_sha256 == source
        and packet.scope.occurrence == owner
        and selected
        and selected["kind"] == "selected_component"
        and selected["source"] == owner
        and selected["target"] == packet.scope.component
        and technical
        and technical["kind"] == "technical_reference"
        and technical["source"] == packet.scope.component
        and technical["target"] == packet.scope.source_group
        and packet.conditions
        and packet.allowed_attributes
        and resolve_basis(packet.scope, packet.facts)
        and all(
            fact.witness in technical["evidence"]
            and fact.witness in evidence
            and localize(evidence[fact.witness], native_pages) == "literal_located"
            and fact.scope == packet.scope
            and basis_quantity_present(fact, evidence[fact.witness].text)
            for fact in packet.facts
        )
    )


def eligible_attribute(
    packet, *, owner, attribute, operating_point, conditions, local_value_verified
):
    """Shared scope augments provenance. It cannot transfer ownership or supply a value."""
    return (
        local_value_verified
        and packet.scope.occurrence == owner
        and operating_point == packet.scope.operating_point
        and tuple(conditions) == packet.conditions
        and attribute in packet.allowed_attributes
        and attribute not in {"manufacturer", "model", "catalogue", "tag"}
    )


def basis_json(packet):
    return asdict(packet) | {
        "facts": [asdict(fact) | {"quantity": str(fact.quantity)} for fact in packet.facts]
    }


BASIS_UNITS = {
    "apparent_power_va": {"VA": 1, "kVA": 1000, "MVA": 1_000_000},
    "voltage_ll_v": {"V": 1, "kV": 1000, "MV": 1_000_000},
    "impedance_ohm": {"Ω": 1, "ohm": 1, "ohms": 1, "mΩ": Decimal("0.001")},
}


def basis_quantity_present(fact, text):
    units = BASIS_UNITS[fact.kind]
    suffixes = "|".join(map(re.escape, units))
    # Strict numeric comparison of explicit source quantities. Reject competing values.
    matches = {
        Decimal(number.replace(",", ".")) * units[unit]
        for number, unit in re.findall(
            rf"(?<![\w.,+\-])([0-9]+(?:[.,][0-9]+)?)\s*({suffixes})(?!\w)", text
        )
    }
    return matches == {fact.quantity}


def apply_focus_reply(review, raw, allowed_relations):
    """Accept only named questions, within their original source/endpoint boundaries."""
    payload = completed_payload(raw) if raw.get("model") == MODEL else None
    if not isinstance(payload, dict):
        return review, ["unavailable_focus"]
    if not isinstance(payload.get("relationships"), list):
        return review, ["invalid_focus"]
    edges = {edge.id: edge for edge in review.relationships}
    seen = Counter(
        row.get("id")
        for row in payload["relationships"]
        if isinstance(row, dict) and isinstance(row.get("id"), str)
    )
    diagnostics = []
    proposals = []
    for item in payload["relationships"]:
        try:
            reply = Relationship.model_validate(item)
            original = edges[reply.id]
            if (
                seen[reply.id] != 1
                or reply.id not in allowed_relations
                or (original.kind, original.source, original.target)
                != (reply.kind, reply.source, reply.target)
                or not reply.evidence
                or not set(reply.evidence) <= set(original.evidence)
            ):
                raise ValueError("focus reply exceeds scope")
            new_id = f"f-{identity_hash(reply.model_dump(mode='json'))[:20]}"
            if new_id not in edges:
                proposals.append(reply.model_copy(update={"id": new_id}))
        except (KeyError, ValueError, ValidationError):
            diagnostics.append("quarantined_focus_relationship")
    return review.model_copy(
        update={"relationships": review.relationships + proposals}
    ), diagnostics
