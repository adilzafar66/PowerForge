"""Parent-aware Stage 2 planning and versioned batch admission."""

import json
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from heapq import heappop, heappush
from itertools import combinations

from powerforge_extraction.identities import canonical_json, identity_hash

from .admission import (
    AttributeAdmission,
    EnvelopeError,
    RecognitionAdmission,
    Status,
    _admit_assertions,
    _payload,
)
from .profile import INDIVIDUAL_SENTENCE, PROFILE, attribute_instructions, response_format
from .requests import RequestCapacityError, UnifiedRequest, _build, _context
from .routing import ExtractionPlan
from .source import PreparedSource

LEGACY_BATCH_VERSION = "stage2-page-overlap-v1"
BATCH_VERSION = "stage2-parent-overlap-v2"
MAX_MEMBERS = 4
OUTPUT_ALLOWANCE_PER_MEMBER = 8192
# Planning sensitivity only. Terra's exact vision token count is provider-side.
IMAGE_TOKEN_ALLOWANCE = 4096
BATCH_SUBJECT = (
    "Extract all determinable registry attributes independently for each recognized equipment "
    "occurrence supplied in the user message."
)
BATCH_OUTPUT = (
    "Return one result for every supplied equipment_id, in the supplied order, with its own "
    "structured assertions collection. Return an empty assertions collection when no attribute "
    "can be established and no applicable unresolved claim can be reported. Never copy a value "
    "between occurrences without independently establishing applicability for each. Use only "
    "the occurrence's authorized_pages for every citation, including calculation inputs. "
    "Reported recognition context is unverified and does not replace the extraction subject."
)


def batch_response_format(member_count: int) -> dict:
    output = response_format("attributes")
    fmt = output["format"]
    fmt["name"] = "multi_page_equipment_batch"
    schema = fmt["schema"]
    schema["title"] = "EquipmentBatchResult"
    schema["properties"] = {
        "equipment": {
            "type": "array",
            "minItems": member_count,
            "maxItems": member_count,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["equipment_id", "assertions"],
                "properties": {
                    "equipment_id": {
                        "type": "string",
                        "enum": [f"E{index}" for index in range(1, member_count + 1)],
                    },
                    "assertions": schema["properties"]["assertions"],
                },
            },
        }
    }
    schema["required"] = ["equipment"]
    return output


@dataclass(frozen=True, slots=True)
class BatchMember:
    equipment_id: str
    control: UnifiedRequest


@dataclass(frozen=True, slots=True)
class BatchRequest:
    request: UnifiedRequest
    members: tuple[BatchMember, ...]
    estimated_input: int
    version: str = BATCH_VERSION

    @property
    def identity(self) -> str:
        return identity_hash(
            [
                self.version,
                self.request.identity,
                [(member.equipment_id, member.control.identity) for member in self.members],
            ]
        )


@dataclass(frozen=True, slots=True)
class BatchPlan:
    requests: tuple[UnifiedRequest | BatchRequest, ...]
    capacity_fallbacks: tuple[tuple[tuple[str, ...], str], ...]


def estimate_input(request: UnifiedRequest) -> int:
    """Upper planning sensitivity: one token per UTF-8 non-image byte plus image allowance."""
    # Payload contains base64 imagery. Exclude only its URL bytes, retaining text and framing.
    wire = json.loads(request.count_wire)
    urls = [
        item["image_url"] for item in wire["input"][0]["content"] if item["type"] == "input_image"
    ]
    return len(request.count_wire) - sum(map(len, urls)) + len(urls) * IMAGE_TOKEN_ALLOWANCE


def _build_batch(
    source, recognition, rows, controls, limits, exact_counts, *, version=BATCH_VERSION
):
    equipment_type = controls[0].unit.equipment_type
    owners = tuple(BatchMember(f"E{index}", control) for index, control in enumerate(controls, 1))
    subjects = []
    for member in owners:
        control = member.control
        row = rows[control.unit.unit_id]
        subjects.append(
            {
                "equipment_id": member.equipment_id,
                "equipment_type": equipment_type,
                "tag": row.tag,
                "model": None,
                "authorized_pages": control.pages,
                "reported_recognition_context": _context(row),
            }
        )
    pages = tuple(sorted({page for control in controls for page in control.pages}))
    instructions = attribute_instructions(equipment_type)
    for original, replacement in (
        (INDIVIDUAL_SENTENCE, BATCH_SUBJECT),
        ("Review all\nsupplied pages together", "Review all authorized pages together"),
        ("Return only the structured assertions\ncollection.", BATCH_OUTPUT),
    ):
        if instructions.count(original) != 1:
            raise ValueError("Batch instructions no longer match the pinned individual prompt")
        instructions = instructions.replace(original, replacement, 1)
    request = _build(
        source,
        pages,
        "attribute_batch",
        instructions,
        "Recognized occurrences\n" + canonical_json(subjects),
        limits,
        output_format=batch_response_format(len(owners)),
    )
    actual_digests = dict(zip(request.pages, request.page_digests, strict=True))
    upstream = dict(zip(recognition.pages, recognition.page_digests, strict=True))
    if any(
        actual_digests[page] != upstream[page] or actual_digests[page] != page_hash
        for control in controls
        for page, page_hash in zip(control.pages, control.page_digests, strict=True)
    ):
        raise ValueError("Batch source blocks differ from the bound recognition and controls")
    estimate = estimate_input(request)
    count_key = request.count_sha256
    try:
        request.check_exact_input(exact_counts.get(count_key, estimate), limits)
    except ValueError as exc:
        code = (
            "batch_exact_input_capacity"
            if count_key in exact_counts
            else "batch_estimated_input_capacity"
        )
        raise RequestCapacityError(code, str(exc)) from exc
    return BatchRequest(request, owners, estimate, version)


def rebuild_batch(source, recognition, controls, limits, *, version=BATCH_VERSION):
    """Rebuild the sealed member order without applying the current grouping preferences."""
    if (
        version not in {BATCH_VERSION, LEGACY_BATCH_VERSION}
        or not 2 <= len(controls) <= MAX_MEMBERS
        or any(not set(a.pages).intersection(b.pages) for a, b in combinations(controls, 2))
    ):
        raise ValueError("Invalid sealed batch version, membership or page overlap")
    identities = {control.unit.unit_id for control in controls}
    if len(identities) != len(controls) or any(
        control.unit.kind != "individual"
        or control.unit.equipment_type != controls[0].unit.equipment_type
        or control.source_identity != source.identity
        or control.unit.recognition_result_identity != recognition.result_identity
        for control in controls
    ):
        raise ValueError(
            "Batch controls must be distinct, same-type individuals from this document"
        )
    rows = {row.occurrence_id: row for row in recognition.occurrences}
    return _build_batch(source, recognition, rows, controls, limits, {}, version=version)


def _pack(controls, rows, build, fallbacks):
    """Rank compatible merges globally. A rejected merge leaves both partitions available."""
    parents = [(rows[control.unit.unit_id].parent_assembly or "").strip() for control in controls]
    pages = [frozenset(control.pages) for control in controls]
    limit = min(MAX_MEMBERS, PROFILE.max_output_tokens // OUTPUT_ALLOWANCE_PER_MEMBER)
    active = {(index,): control for index, control in enumerate(controls)}
    candidates = []

    def enqueue(left, right):
        group = tuple(sorted(left + right))
        if len(group) > limit:
            return
        overlap = min(
            Fraction(len(pages[i] & pages[j]), len(pages[i] | pages[j]))
            for i, j in combinations(group, 2)
        )
        if not overlap:
            return
        same_parent = bool(parents[group[0]]) and all(
            parents[i] == parents[group[0]] for i in group
        )
        identical_pages = all(pages[i] == pages[group[0]] for i in group)
        heappush(
            candidates,
            (-int(same_parent), -int(identical_pages), -overlap, -len(group), group, left, right),
        )

    for left, right in combinations(active, 2):
        enqueue(left, right)
    while candidates:
        *_, group, left, right = heappop(candidates)
        if left not in active or right not in active:
            continue
        members = tuple(controls[i] for i in group)
        try:
            batch = build(members)
        except RequestCapacityError as exc:
            fallbacks.append((tuple(member.unit.unit_id for member in members), exc.code))
            continue
        del active[left], active[right]
        for other in active:
            enqueue(other, group)
        active[group] = batch
    return active.values()


def plan_batches(
    source: PreparedSource,
    recognition: RecognitionAdmission,
    plan: ExtractionPlan,
    *,
    exact_counts: Mapping[str, int] | None = None,
) -> BatchPlan:
    """Apply the current parent-aware strategy to the sealed recognition inventory."""
    if (
        source.identity != plan.source_identity
        or recognition.source_identity != source.identity
        or recognition.request_identity != plan.recognition_request_identity
        or recognition.result_identity != plan.recognition_result_identity
        or plan.profile_fingerprint != PROFILE.fingerprint
    ):
        raise ValueError("Batching requires the bound production extraction plan")
    rows = {row.occurrence_id: row for row in recognition.occurrences}
    exact_counts = {} if exact_counts is None else exact_counts
    buckets = defaultdict(list)
    outputs, fallbacks = [], []
    for control in plan.requests:
        if control.unit.kind != "individual":
            outputs.append(control)
            continue
        row = rows[control.unit.unit_id]
        if (
            control.source_identity != source.identity
            or control.unit.recognition_result_identity != recognition.result_identity
            or control.unit.member_ids != (row.occurrence_id,)
            or control.unit.equipment_type != row.equipment_type
            or row.kind != "individual"
            or row.scope != "supplied"
            or control.pages != tuple(sorted({loc.page for loc in row.sources}))
        ):
            raise ValueError("Individual control differs from the admitted occurrence")
        buckets[control.unit.equipment_type].append(control)

    def ordinal(control):
        return min(rows[member].ordinal for member in control.unit.member_ids)

    def build(members):
        return _build_batch(source, recognition, rows, members, plan.limits, exact_counts)

    for equipment_type in sorted(buckets):
        controls = sorted(buckets[equipment_type], key=ordinal)
        outputs.extend(_pack(controls, rows, build, fallbacks))
    outputs.sort(
        key=lambda item: ordinal(
            item.members[0].control if isinstance(item, BatchRequest) else item
        )
    )
    return BatchPlan(tuple(outputs), tuple(dict.fromkeys(fallbacks)))


@dataclass(frozen=True, slots=True)
class BatchDiagnostic:
    code: str
    equipment_id: str | None = None
    ordinal: int | None = None


@dataclass(frozen=True, slots=True)
class BatchOwnerResult:
    equipment_id: str
    ordinal: int
    admission: AttributeAdmission


@dataclass(frozen=True, slots=True)
class BatchAdmission:
    request_identity: str
    status: Status
    results: tuple[BatchOwnerResult, ...]
    diagnostics: tuple[BatchDiagnostic, ...]
    raw_response: bytes = field(repr=False, compare=False)


def admit_batch(batch: BatchRequest, raw: bytes) -> BatchAdmission:
    """Admit only unambiguous owner rows; return raw bytes and original ordinals for audit."""
    if batch.request.stage != "attribute_batch":
        raise ValueError("Expected a bound batch request")
    binding = batch.identity
    try:
        payload = _payload(raw, PROFILE.model, "equipment")
    except EnvelopeError as exc:
        return BatchAdmission(binding, "invalid", (), (BatchDiagnostic(str(exc)),), raw)

    owners = {member.equipment_id: member.control for member in batch.members}
    entries = payload["equipment"]
    ids = [entry.get("equipment_id") if isinstance(entry, dict) else None for entry in entries]
    counts = Counter(value for value in ids if isinstance(value, str))
    results, diagnostics = [], []
    for ordinal, (equipment_id, entry) in enumerate(zip(ids, entries, strict=True), 1):
        if not isinstance(equipment_id, str) or equipment_id not in owners:
            diagnostics.append(BatchDiagnostic("unknown_or_invalid_equipment_id", ordinal=ordinal))
            continue
        if counts[equipment_id] != 1:
            diagnostics.append(BatchDiagnostic("duplicate_equipment_id", equipment_id, ordinal))
            continue
        if set(entry) != {"equipment_id", "assertions"} or not isinstance(
            entry["assertions"], list
        ):
            diagnostics.append(BatchDiagnostic("invalid_equipment_result", equipment_id, ordinal))
            continue
        control = owners[equipment_id]
        unit = control.unit
        status, assertions, issues = _admit_assertions(
            entry["assertions"], unit.equipment_type, set(control.pages)
        )
        result = AttributeAdmission(
            binding, unit.unit_id, unit.member_ids, status, assertions, issues
        )
        results.append(BatchOwnerResult(equipment_id, ordinal, result))
    diagnostics.extend(
        BatchDiagnostic("missing_equipment_id", key) for key in owners if key not in counts
    )
    incomplete = bool(diagnostics) or any(item.admission.status != "completed" for item in results)
    usable = any(item.admission.status != "invalid" for item in results)
    status: Status = ("partial" if usable else "invalid") if incomplete else "completed"
    return BatchAdmission(binding, status, tuple(results), tuple(diagnostics), raw)
