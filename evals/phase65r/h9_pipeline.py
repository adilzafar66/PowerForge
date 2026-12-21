"""Offline Stages 1–3. Evidence verification never consumes benchmark references."""

import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal

from pydantic import ValidationError

from powerforge_extraction.identities import identity_hash

from .h8_basis import BasisFact, BasisScope, resolve_basis
from .h9_contract import (
    Association,
    Coverage,
    EngineeringReview,
    Evidence,
    FocusedRelationship,
    FocusedUnresolved,
    Node,
    Relationship,
)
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
    tagged_rows: tuple[str, ...] = ()
    identity_rows: tuple[str, ...] = ()


# Positive labels only. Blank, unknown and catalogue identifiers never imply a tag.
TAG_MARK = re.compile(
    r"\b(?:equipment\s+|asset\s+|device\s+)?tag(?:\s+(?:no\.?|number))?\s*[:=]\s*([A-Za-z0-9][A-Za-z0-9./_-]*)",
    re.I,
)
IDENTITY_MARK = re.compile(
    r"\b(?:model|order code|catalogue number|circuit|position)\s*[:=]\s*[A-Za-z0-9]", re.I
)
UNTAGGED = {"none", "null", "na", "n/a", "unknown", "tbd", "unassigned"}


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
        lines = tuple(line.strip() for line in native.splitlines() if not PLACEHOLDER.search(line))
        tag_rows = tuple(
            line
            for line in lines
            if any(match.casefold() not in UNTAGGED for match in TAG_MARK.findall(line))
        )
        identity_rows = tuple(line for line in lines if IDENTITY_MARK.search(line))
        result.append(
            PageSignal(
                page.number + 1,
                bool(INVENTORY.search(native)),
                rows,
                dense,
                tag_rows,
                identity_rows,
            )
        )
    return result


def admit_review(raw, page_count, *, model=MODEL):
    """Salvage valid observations in a completed, attributable envelope."""
    payload = (
        completed_payload(raw) if isinstance(raw, dict) and raw.get("model") == model else None
    )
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


def identity_recovery(node, evidence, page_signals):
    """Ask only when the source contains a locator-bound positive identifier cue."""
    role_values = defaultdict(set)
    for identity in node.identity:
        role_values[identity.role].add(identity.value)
    for ref in set(node.evidence) | {claim.evidence for claim in node.identity}:
        loc = evidence[ref]
        signal = page_signals.get(loc.page)
        if (
            signal is None
            or node.kind not in {"principal", "assembly", "component"}
            or (node.registry_type == "OTHER" or node.scope not in {"supplied", "unresolved"})
        ):
            continue
        # A tag elsewhere on the same page cannot trigger recovery for this occurrence.
        anchors = ([loc.text] if loc.modality == "literal" else []) + (
            [node.position] if node.position else []
        )
        tag_rows = tuple(
            row for row in signal.tagged_rows if any(native_contains(row, x) for x in anchors)
        )
        tag_values = {
            value
            for row in tag_rows
            for value in TAG_MARK.findall(row)
            if value.casefold() not in UNTAGGED
        }
        known_tags = role_values["tag"]
        if tag_values and not known_tags:
            yield loc.page, "missing_tag_with_source"
        elif tag_values and (len(known_tags | tag_values) > 1):
            yield loc.page, "ambiguous_tag_with_source"
        identity_rows = any(
            native_contains(row, x) for row in signal.identity_rows for x in anchors
        )
        if (identity_rows or tag_values) and (
            node.scope == "unresolved"
            or any(len(role_values[role]) > 1 for role in ("model", "catalogue", "position"))
        ):
            yield loc.page, "unresolved_identity_with_source"


EXPLORATORY = {
    "independent_inventory_gap",
    "adjacent_inventory_continuation",
    "text_poor_drawing_check",
}


def rank_targets(rows, limit):
    """Use one exploratory slot alongside explicit coverage or identity recovery."""

    def priority(row):
        reasons = set(row["reasons"])
        return (
            "scope_selection_conflict" not in reasons,
            "corroborated_inventory_neighbor" not in reasons,
            "adjacent_inventory_continuation" not in reasons,
            -len(reasons),
            row.get("document", ""),
            row["page"],
        )

    explicit = sorted((row for row in rows if set(row["reasons"]) - EXPLORATORY), key=priority)
    explore = sorted((row for row in rows if set(row["reasons"]) <= EXPLORATORY), key=priority)
    order = explicit + explore
    if explore and limit and len(explicit) >= limit:
        order = explicit[: limit - 1] + explore[:1] + explicit[limit - 1 :] + explore[1:]
    return [
        row | {"state": "target" if i < limit else "held_budget"} for i, row in enumerate(order)
    ]


def targeting(review, signals, *, limit=8, blind_spot_check=False):
    evidence = {item.id: item for item in review.evidence}
    coverage = {item.page: item for item in review.coverage}
    page_signals = {signal.page: signal for signal in signals}
    located = defaultdict(set)
    reasons = defaultdict(set)
    for node in review.nodes:
        if node.scope == "supplied" and node.kind in {"principal", "component", "assembly"}:
            for ref in node.evidence:
                located[evidence[ref].page].add(node.id)
        for page, reason in identity_recovery(node, evidence, page_signals):
            reasons[page].add(reason)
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
        if row.role == "selection" and row.completeness == "uncertain" and row.evidence:
            reasons[page].add("scope_selection_conflict")
    for signal in signals:
        page = signal.page
        if signal.inventory_heading and (
            not located[page] or signal.device_rows > len(located[page])
        ):
            reasons[page].add("independent_inventory_gap")
        if blind_spot_check and signal.drawing_dense and not located[page] and page not in coverage:
            reasons[page].add("text_poor_drawing_check")
    inventory = {
        page
        for page, cues in reasons.items()
        if "review_coverage_gap" in cues
        or (
            "declared_group" in cues
            and page in page_signals
            and page_signals[page].inventory_heading
        )
    }
    for signal in signals:
        page = signal.page
        if (
            not signal.device_rows
            or ("review_coverage_gap" in reasons.get(page, ()))
            or (
                page in coverage
                and coverage[page].completeness == "enumerated"
                and signal.device_rows <= len(located[page])
            )
        ):
            continue
        for adjacent in {page - 1, page + 1} & inventory:
            # A group covering both pages does not enumerate the continuation.
            reasons[page].discard("declared_group")
            reasons[page].add("adjacent_inventory_continuation")
            reasons[adjacent].add("corroborated_inventory_neighbor")
    return rank_targets(
        [{"page": n, "reasons": sorted(cues)} for n, cues in reasons.items() if cues], limit
    )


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
    nodes = {node.id: node for node in review.nodes}
    if not row_in_scope(link, evidence, nodes, max(native_pages, default=0)) or any(
        evidence[ref].page not in native_pages for ref in link.evidence
    ):
        return "review"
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


def consolidate(source, review, native_pages, *, reviews=None, basis_packets=(), preferred_ids=()):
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
    preferred = set(preferred_ids)
    canonical = {
        key: min(members, key=lambda member: (member not in preferred, member))
        for key, members in aliases.items()
    }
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


@dataclass(frozen=True)
class FocusScope:
    endpoints: frozenset[str]
    pages: frozenset[int]
    existing_evidence: frozenset[str]
    kinds: frozenset[str]


@dataclass(frozen=True)
class FocusAdmission:
    packet: EngineeringReview
    findings: tuple[dict, ...]
    diagnostics: tuple[str, ...]


def apply_focus_reply(review, raw, scope, native_pages):
    """Allow new claims inside a pinned question, with no verification authority."""
    payload = (
        completed_payload(raw) if isinstance(raw, dict) and raw.get("model") == MODEL else None
    )
    if not isinstance(payload, dict) or not scope.pages or not scope.endpoints:
        return FocusAdmission(review, (), ("unavailable_focus",))
    # Bound each collection independently. Keep valid siblings from partial responses.
    if any(
        not isinstance(payload.get(key), list) or len(payload[key]) > limit
        for key, limit in (("evidence", 12), ("relationships", 6), ("unresolved", 6))
    ):
        return FocusAdmission(review, (), ("invalid_focus_collection",))
    evidence = {row.id: row for row in review.evidence}
    nodes = {node.id: node for node in review.nodes if node.id in scope.endpoints}
    admitted = {
        key: evidence[key]
        for key in scope.existing_evidence
        if key in evidence and evidence[key].page in scope.pages
    }
    new_ids = Counter(
        item.get("id")
        for item in payload["evidence"]
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    )
    namespace = identity_hash(payload)[:16]
    aliases, diagnostics, findings = {}, [], []
    for item in payload["evidence"]:
        try:
            loc = Evidence.model_validate(item)
            if (
                loc.id in evidence
                or new_ids[loc.id] != 1
                or loc.page not in scope.pages
                or not row_in_scope(loc, {}, {}, max(scope.pages))
                or (loc.modality == "visual" and loc.region is None)
                or localize(loc, native_pages) == "literal_unverified"
            ):
                raise ValueError("unbound focus locator")
            key = f"f-{namespace}-{len(aliases)}"
            if key in evidence:
                raise ValueError("duplicate focus locator")
            aliases[loc.id] = key
            admitted[key] = loc.model_copy(update={"id": key})
        except (ValidationError, ValueError):
            diagnostics.append("quarantined_focus_locator")

    proposals = []
    for i, item in enumerate(payload["relationships"]):
        try:
            row = FocusedRelationship.model_validate(item)
            edge = Relationship.model_validate(
                row.model_dump(exclude={"counterevidence"})
                | {
                    "id": f"q-{namespace}-{i}",
                    "evidence": [aliases.get(key, key) for key in row.evidence],
                }
            )
            counter = [aliases.get(key, key) for key in row.counterevidence]
            if (
                edge.id in {original.id for original in review.relationships}
                or edge.kind not in scope.kinds
                or not row_in_scope(edge, admitted, nodes, max(scope.pages))
                or not set(counter) <= admitted.keys()
            ):
                raise ValueError("focus relationship exceeds scope")
            proposals.append(edge)
            findings.append(
                {
                    "edge": edge.id,
                    "counterevidence": counter,
                    "authority": "ai_proposed",
                    "submitted_id": row.id,
                }
            )
        except (ValidationError, ValueError):
            diagnostics.append("quarantined_focus_relationship")
    for item in payload["unresolved"]:
        try:
            row = FocusedUnresolved.model_validate(item)
            refs = [aliases.get(key, key) for key in row.evidence]
            if (
                not row.reason.strip()
                or not set(row.endpoints) <= nodes.keys()
                or not set(refs) <= admitted.keys()
            ):
                raise ValueError("focus unresolved exceeds scope")
            findings.append(
                row.model_dump(mode="json") | {"evidence": refs, "authority": "unresolved"}
            )
        except (ValidationError, ValueError):
            diagnostics.append("quarantined_focus_unresolved")

    packet = review.model_copy(
        update={
            "evidence": review.evidence + [admitted[key] for key in aliases.values()],
            "relationships": review.relationships + proposals,
        }
    )
    return FocusAdmission(packet, tuple(findings), tuple(diagnostics))
