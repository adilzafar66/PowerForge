"""Request-bound structural admission. Admitted data is still unverified source evidence."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from pydantic import Field, ValidationError, field_validator

from powerforge_ai.serialization import identity_hash
from powerforge_ai.transport.errors import EnvelopeError
from powerforge_extraction.configuration.profile import (
    PROFILE,
    is_equipment_type,
)
from powerforge_extraction.configuration.versions import identity_version
from powerforge_extraction.sources.document import digest

if TYPE_CHECKING:
    from powerforge_extraction.orchestration.requests import ExtractionRequest

from powerforge_extraction.validation.admission import (
    Diagnostic,
    Status,
    _Record,
    _response_collections,
    _safe_text,
    meaningful,
)


class _Source(_Record):
    page: int = Field(ge=1)
    description: str
    _description = field_validator("description")(meaningful)


class _InventoryRow(_Record):
    equipment_type: str
    kind: Literal["individual", "group", "context"]
    scope: Literal["supplied", "reference", "auxiliary", "unresolved"]
    tag: str | None
    position: str | None
    parent_assembly: str | None
    quantity: int | None = Field(ge=1)
    sources: list[object]
    uncertainties: list[str]

    @field_validator("tag", "position", "parent_assembly")
    @classmethod
    def nullable_text(cls, value):
        if value is not None and not _safe_text(value).strip():
            raise ValueError("Use null for a missing identity observation")
        return value

    @field_validator("uncertainties")
    @classmethod
    def nonempty_notes(cls, notes):
        if any(not _safe_text(note).strip() for note in notes):
            raise ValueError("Empty recognition uncertainty")
        return notes


@dataclass(frozen=True, slots=True)
class SourceDescription:
    page: int
    description: str


@dataclass(frozen=True, slots=True)
class Occurrence:
    occurrence_id: str
    ordinal: int
    equipment_type: str
    kind: Literal["individual", "group", "context"]
    scope: Literal["supplied", "reference", "auxiliary", "unresolved"]
    tag: str | None
    position: str | None
    parent_assembly: str | None
    quantity: int | None
    sources: tuple[SourceDescription, ...]
    uncertainties: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RecognitionAdmission:
    request_identity: str
    source_identity: str
    pages: tuple[int, ...]
    page_digests: tuple[str, ...]
    result_identity: str
    status: Status
    occurrences: tuple[Occurrence, ...] = ()
    unresolved: tuple[str, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    raw_response: bytes = field(default=b"", repr=False, compare=False)


def admit_recognition(
    request: "ExtractionRequest", raw: bytes, *, result_id: str
) -> RecognitionAdmission:
    """Keep supplier observations and late-bound decisions distinct from provider structure."""
    if request.stage != "recognition" or not result_id:
        raise ValueError("Expected a bound recognition request and immutable result ID")
    binding = identity_hash(
        [request.identity, result_id, digest(raw), identity_version(PROFILE.admission_version)]
    )
    common = (
        request.identity,
        request.source_identity,
        request.pages,
        request.page_digests,
        binding,
    )
    try:
        payload = _response_collections(request, raw, "equipment", "unresolved")
    except EnvelopeError as exc:
        return RecognitionAdmission(
            *common, "invalid", diagnostics=(Diagnostic(str(exc)),), raw_response=raw
        )

    occurrences, diagnostics, unresolved = [], [], []
    pages = set(request.pages)
    for ordinal, item in enumerate(payload["equipment"], 1):
        try:
            row = _InventoryRow.model_validate(item)
        except (ValidationError, UnicodeError):
            diagnostics.append(Diagnostic("invalid_inventory_row", ordinal))
            continue
        if row.equipment_type != "OTHER" and not is_equipment_type(row.equipment_type):
            diagnostics.append(Diagnostic("unknown_equipment_type", ordinal))
            continue
        if row.kind == "individual" and row.quantity not in (None, 1):
            diagnostics.append(Diagnostic("invalid_individual_quantity", ordinal))
            continue
        if row.kind == "group" and row.quantity is None:
            diagnostics.append(Diagnostic("missing_group_quantity", ordinal))
        sources = []
        for source_ordinal, item in enumerate(row.sources, 1):
            try:
                loc = _Source.model_validate(item)
            except (ValidationError, UnicodeError):
                diagnostics.append(Diagnostic("invalid_source", ordinal, source_ordinal))
                continue
            if loc.page not in pages:
                diagnostics.append(Diagnostic("source_outside_request", ordinal, source_ordinal))
                continue
            sources.append(SourceDescription(loc.page, loc.description))
        if not sources:
            diagnostics.append(Diagnostic("no_usable_sources", ordinal))
        occurrence_id = identity_hash([binding, ordinal])
        occurrences.append(
            Occurrence(
                occurrence_id,
                ordinal,
                row.equipment_type,
                row.kind,
                row.scope,
                row.tag,
                row.position,
                row.parent_assembly,
                row.quantity,
                tuple(sources),
                tuple(row.uncertainties),
            )
        )
    for ordinal, note in enumerate(payload["unresolved"], 1):
        try:
            useful = isinstance(note, str) and _safe_text(note).strip()
        except ValueError:
            useful = False
        if useful:
            unresolved.append(note)
        else:
            diagnostics.append(Diagnostic("invalid_unresolved_note", ordinal))
    status = ("partial" if occurrences or unresolved else "invalid") if diagnostics else "completed"
    return RecognitionAdmission(
        *common, status, tuple(occurrences), tuple(unresolved), tuple(diagnostics), raw
    )
