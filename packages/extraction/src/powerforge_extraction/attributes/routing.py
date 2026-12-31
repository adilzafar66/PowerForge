"""Derive Stage 2 work from an immutable recognition admission without dispatch."""

from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Literal

from powerforge_ai.serialization import identity_hash
from powerforge_extraction.configuration.profile import PROFILE
from powerforge_extraction.configuration.versions import ROUTING_VERSION
from powerforge_extraction.orchestration.requests import (
    NO_TRANSPORT_LIMITS,
    ExtractionRequest,
    RequestCapacityError,
    TransportLimits,
    build_attribute_request,
)
from powerforge_extraction.recognition.admission import (
    Occurrence,
    RecognitionAdmission,
    SourceDescription,
)
from powerforge_extraction.sources.document import PreparedSource
from powerforge_extraction.validation.admission import Diagnostic

_REJECTED_ROW_CODES = frozenset(
    {"invalid_inventory_row", "unknown_equipment_type", "invalid_individual_quantity"}
)


@dataclass(frozen=True, slots=True)
class VerifiedConfiguration:
    """Server-established common selection, never inferred from an inventory row."""

    recognition_result_identity: str
    member_ids: tuple[str, ...]
    evidence: tuple[SourceDescription, ...]


@dataclass(frozen=True, slots=True)
class RouteDecision:
    ordinal: int
    disposition: Literal["routed", "held", "excluded", "rejected"]
    reason: str
    occurrence: Occurrence | None = None
    pages: tuple[int, ...] = ()
    unit_id: str | None = None


@dataclass(frozen=True, slots=True)
class SharedGroupSource:
    """A common page reference, with no decision about overlapping physical membership."""

    group_id: str
    other_occurrence_id: str
    pages: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ExtractionPlan:
    source_identity: str
    recognition_request_identity: str
    recognition_result_identity: str
    recognition_status: str
    recognition_pages: tuple[int, ...]
    profile_fingerprint: str
    limits: TransportLimits
    status: Literal["ready", "partial", "empty", "blocked"]
    decisions: tuple[RouteDecision, ...]
    requests: tuple[ExtractionRequest, ...]
    diagnostics: tuple[Diagnostic, ...]
    unresolved: tuple[str, ...]
    shared_group_sources: tuple[SharedGroupSource, ...]
    verified_configurations: tuple[VerifiedConfiguration, ...]

    def manifest(self) -> dict:
        """Return deterministic routing metadata and exact byte bindings without source bytes."""
        return {
            "version": ROUTING_VERSION,
            "source_identity": self.source_identity,
            "recognition_request_identity": self.recognition_request_identity,
            "recognition_result_identity": self.recognition_result_identity,
            "recognition_status": self.recognition_status,
            "recognition_pages": self.recognition_pages,
            "profile_fingerprint": self.profile_fingerprint,
            "limits": asdict(self.limits),
            "status": self.status,
            "decisions": [asdict(row) for row in self.decisions],
            "units": [
                {
                    "unit": asdict(request.unit),
                    "request_identity": request.identity,
                    "body_sha256": request.body_sha256,
                    "count_sha256": request.count_sha256,
                    "pages": request.pages,
                }
                for request in self.requests
            ],
            "diagnostics": [asdict(item) for item in self.diagnostics],
            "unresolved": self.unresolved,
            "shared_group_sources": [asdict(link) for link in self.shared_group_sources],
            "verified_configurations": [asdict(proof) for proof in self.verified_configurations],
        }

    @property
    def identity(self) -> str:
        return identity_hash(self.manifest())


def _disposition(row: Occurrence) -> tuple[str, str] | None:
    if row.scope in {"reference", "auxiliary"}:
        return "excluded", f"{row.scope}_scope"
    if row.scope == "unresolved":
        return "held", "unresolved_supply"
    if row.equipment_type == "OTHER":
        return "held", "unresolved_equipment_type"
    if row.kind == "context":
        return "excluded", "context_only"
    if not row.sources:
        return "held", "no_usable_sources"
    if row.kind == "group" and row.quantity is None:
        return "held", "missing_group_quantity"
    return None


def _configurations(recognition, eligible, verified_configurations):
    by_member = {}
    for configuration in verified_configurations:
        members = set(configuration.member_ids)
        if (
            configuration.recognition_result_identity != recognition.result_identity
            or len(members) < 2
            or len(members) != len(configuration.member_ids)
            or not members <= eligible.keys()
            or members.intersection(by_member)
            or not configuration.evidence
        ):
            raise ValueError("Verified configuration must bind distinct eligible inventory members")
        rows = tuple(row for key, row in eligible.items() if key in members)
        if any(
            row.kind != "individual" or row.equipment_type != rows[0].equipment_type for row in rows
        ):
            raise ValueError("Verified configuration requires same-type individuals")
        canonical = VerifiedConfiguration(
            configuration.recognition_result_identity,
            tuple(row.occurrence_id for row in rows),
            configuration.evidence,
        )
        by_member.update(dict.fromkeys(canonical.member_ids, canonical))
    return by_member


def _group_source_links(occurrences):
    """Surface common pages separately from occurrence identity and quantities."""
    by_page = defaultdict(list)
    for row in occurrences:
        if row.scope == "supplied" and row.kind in {"individual", "group"}:
            for page in sorted({loc.page for loc in row.sources}):
                by_page[row.equipment_type, page].append(row.occurrence_id)
    links = []
    for row in occurrences:
        if row.scope != "supplied" or row.kind != "group":
            continue
        shared = defaultdict(list)
        for page in sorted({loc.page for loc in row.sources}):
            for other in by_page[row.equipment_type, page]:
                if other != row.occurrence_id:
                    shared[other].append(page)
        links.extend(
            SharedGroupSource(row.occurrence_id, other, tuple(pages))
            for other, pages in shared.items()
        )
    return tuple(links)


def plan_extraction(
    source: PreparedSource,
    recognition: RecognitionAdmission,
    *,
    limits: TransportLimits = NO_TRANSPORT_LIMITS,
    verified_configurations: tuple[VerifiedConfiguration, ...] = (),
    configuration=None,
) -> ExtractionPlan:
    """Route all eligible subjects in original ordinal order from admitted source descriptions."""
    if source.identity != recognition.source_identity:
        raise ValueError("Recognition and extraction must bind the same prepared source")
    decisions = {
        item.ordinal: RouteDecision(item.ordinal, "rejected", item.code)
        for item in recognition.diagnostics
        if item.ordinal is not None and item.code in _REJECTED_ROW_CODES
    }
    eligible, requests = {}, []
    associated = {}
    for row in recognition.occurrences:
        pages = tuple(sorted({loc.page for loc in row.sources}))
        associated[row.occurrence_id] = pages
        if disposition := _disposition(row):
            status, reason = disposition
            decisions[row.ordinal] = RouteDecision(row.ordinal, status, reason, row, pages)
        else:
            eligible[row.occurrence_id] = row
    configurations = _configurations(recognition, eligible, verified_configurations)
    available = {page.number for page in source.pages}
    for key, row in eligible.items():
        if row.ordinal in decisions:
            continue
        verified = configurations.get(key)
        member_ids = verified.member_ids if verified else (key,)
        member_pages = {page for member in member_ids for page in associated[member]}
        # A group row's own sources are its reported common scope, without verification credit.
        evidence = verified.evidence if verified else (row.sources if row.kind == "group" else ())
        unit_id = None
        if not member_pages <= available:
            status, reason = "held", "source_blocks_unavailable"
        else:
            try:
                request = build_attribute_request(
                    source,
                    recognition,
                    occurrence_ids=member_ids,
                    common_selection=evidence,
                    limits=limits,
                    configuration=configuration,
                )
            except RequestCapacityError as exc:
                status, reason = "held", exc.code
            else:
                requests.append(request)
                unit_id = request.unit.unit_id
                status, reason = "routed", request.unit.kind
        for member in member_ids:
            owner = eligible[member]
            decisions[owner.ordinal] = RouteDecision(
                owner.ordinal, status, reason, owner, associated[member], unit_id
            )

    ordered = tuple(decisions[ordinal] for ordinal in sorted(decisions))
    issues = (
        recognition.status != "completed"
        or bool(recognition.unresolved)
        or any(row.disposition in {"held", "rejected"} for row in ordered)
    )
    if requests:
        status = "partial" if issues else "ready"
    else:
        status = "blocked" if issues else "empty"
    return ExtractionPlan(
        source.identity,
        recognition.request_identity,
        recognition.result_identity,
        recognition.status,
        recognition.pages,
        PROFILE.fingerprint,
        limits,
        status,
        ordered,
        tuple(requests),
        recognition.diagnostics,
        recognition.unresolved,
        _group_source_links(recognition.occurrences),
        tuple(
            configurations[key]
            for key in eligible
            if key in configurations and configurations[key].member_ids[0] == key
        ),
    )
