"""Localize model citations against the verified, immutable page representations."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from itertools import accumulate, groupby

from powerforge_engineering_model.registry import get_attribute_definition, supported_input_units
from powerforge_extraction.attribute_admission import (
    BoundAttributeSupport,
    assess_attribute_support,
    attribute_support_binding,
)
from powerforge_extraction.stage_contracts import (
    CANONICAL_NUMBER_PATTERN,
    MAX_CITATIONS,
    AttributeSupportTrace,
    AttributeWitness,
    DirectAttributeRequest,
    contract_hash,
)
from powerforge_extraction.unit_notation import (
    matches_proposal,
    resolve_proposed_unit,
    simple_unit_quantity,
)

# Optional corroboration for canonical Stage 2. Evidence boxes remain model
# reports. This policy consumes only complete, positioned, trustworthy readings
# in those boxes. Stage 1 geometry does not corroborate ownership.
ATTRIBUTE_SUPPORT_POLICY = "attribute-source-support-v3"
MAX_WITNESS_COMPARISONS = 512_000


@dataclass(frozen=True)
class _PositionedReading:
    refs: tuple[str, ...]
    text: str
    box: tuple
    value_start: int
    boxes: tuple

    @property
    def witness_refs(self):
        return self.refs[self.value_start :]

    @property
    def start(self):
        return self.boxes[self.value_start][0]


def _bounds(region):
    x, y, width, height = map(Fraction, (region.x, region.y, region.width, region.height))
    return x, y, x + width, y + height


def _contains(outer, inner):
    return (
        outer[0] <= inner[0]
        and outer[1] <= inner[1]
        and outer[2] >= inner[2]
        and outer[3] >= inner[3]
    )


def _field_parts(text):
    parts = text.partition(":")
    return parts if parts[1] else text.partition("=")


def _complete_lines(wire, source):
    by_token = {
        (reading.preferred.representation_ref, reading.preferred.ref): (
            reading.ref,
            _bounds(reading.region),
        )
        for text, reading in zip(wire.page.readings, wire.page.layout.readings, strict=True)
        if reading.region is not None
        and not reading.issues
        and all(alternate.split() == text.text.split() for alternate in text.alternate_texts)
    }
    for alias, body in source.bodies.items():
        lines = source.text[alias].decode().splitlines(keepends=True)
        ends = list(accumulate(map(len, lines)))
        tokens = sorted(body.tokens, key=lambda token: token.span.start)
        for index, group in groupby(
            tokens, key=lambda token: bisect_left(ends, token.span.start + 1)
        ):
            members = list(group)
            if index >= len(lines) or len(members) > 24 or len(lines[index]) > 4096:
                continue
            line = " ".join(lines[index].split())
            texts = [" ".join(token.raw_text.split()) for token in members]
            if members[-1].span.end > ends[index] or line != " ".join(texts):
                continue
            geometry = [by_token.get((alias, token.ref)) for token in members]
            if any(item is None for item in geometry):
                continue
            refs, boxes = zip(*geometry, strict=True)
            left, top, right, bottom = zip(*boxes, strict=True)
            if list(left) != sorted(left) or max(top) >= min(bottom):
                continue
            label, delimiter, tail = _field_parts(line)
            # Only split at a reading boundary. A clipped reading containing
            # both label and value cannot supply a trustworthy value box.
            value_offset = len(label) + len(delimiter) + len(tail) - len(tail.lstrip())
            offsets = accumulate((0, *(len(text) + 1 for text in texts[:-1])))
            value_start = next((i for i, offset in enumerate(offsets) if offset == value_offset), 0)
            yield _PositionedReading(
                refs, line, (min(left), min(top), max(right), max(bottom)), value_start, boxes
            )


class _PageWitnesses:
    def __init__(self, wire, source):
        self.rows = sorted(_complete_lines(wire, source), key=lambda row: row.start)
        self.text = {row.witness_refs: row.text for row in self.rows}
        self.starts = [row.start for row in self.rows]
        self.remaining = MAX_WITNESS_COMPARISONS
        self.exhausted = False

    def within(self, box):
        start = bisect_left(self.starts, box[0])
        stop = bisect_left(self.starts, box[2])
        count = stop - start
        if count > self.remaining:
            # Leave this and subsequent assessments unresolved rather than
            # treating a budget-dependent subset as corroboration.
            self.exhausted = True
            self.remaining = 0
            return
        self.remaining -= count
        for row in self.rows[start:stop]:
            if _contains(box, row.box):
                yield row, False
            elif (
                row.value_start
                and box[1] <= row.box[1]
                and row.box[3] <= box[3]
                and any(
                    label[0] < box[0] < label[2] <= row.start
                    for label in row.boxes[: row.value_start]
                )
                and all(_contains(box, value) for value in row.boxes[row.value_start :])
            ):
                # The citation cuts through the leading label on this same
                # authoritative line and includes every value reading.
                yield row, True


def _field_label(text):
    # Lexical corroboration of an explicit field label, never semantic mapping.
    return " ".join(text.replace("_", " ").split()).casefold()


def _matches_scalar(proposal, text):
    value = proposal.value
    if type(value) is bool:
        return text.casefold() == ("true" if value else "false")
    return str(value).strip() == text


def _field_witness(claim, text, labels, value_type):
    label, separator, value = _field_parts(text)
    if not separator or _field_label(label) not in labels or not value.strip():
        return None
    value = value.strip()
    proposal = claim.proposal
    if proposal is None:
        literal = " ".join(claim.source.expression.split())
        return (True, None) if literal in (text, value) else None
    if value_type in {"NUMBER", "INTEGER"}:
        if proposal.unit is None:
            if value_type == "INTEGER" and CANONICAL_NUMBER_PATTERN.fullmatch(value):
                return _matches_scalar(proposal, value), None
            return None
        quantity = simple_unit_quantity(value)
        return (Decimal(str(proposal.value)) == quantity[0], quantity[1]) if quantity else None
    if value_type == "ENUM":
        # Different words may be an engineering synonym; that is unverified.
        return (True, None) if _matches_scalar(proposal, value) else None
    return _matches_scalar(proposal, value), None


def _literal_matches(claim, text):
    return (
        claim.origin == "EXTRACTED"
        and claim.source.kind == "LITERAL"
        and " ".join(claim.source.expression.split()) in (text, _field_parts(text)[2].strip())
    )


def _attribute_witnesses(claim, scope):
    if len(claim.definitions) != 1:
        return ()
    ref = claim.definitions[0]
    definition = get_attribute_definition(ref.equipment_type, ref.attribute_key)
    name = definition.display_name
    if definition.canonical_unit:
        name = name.removesuffix(f" ({definition.canonical_unit})")
    labels = {_field_label(item) for item in (definition.key, name, definition.display_name)}
    units = supported_input_units(ref.equipment_type, ref.attribute_key)
    effective_unit = (
        resolve_proposed_unit(claim.proposal.unit, units)
        if claim.proposal and claim.proposal.unit is not None
        else None
    )
    matches = {}
    for decision in claim.evidence:
        if not decision.locator or decision.locator.region is None:
            continue
        for row, clipped in scope.within(_bounds(decision.locator.region)):
            field = _field_witness(claim, row.text, labels, definition.value_type)
            if field is None:
                continue
            equal, literal_unit = field
            compatible = literal_unit is None or (
                effective_unit is not None and matches_proposal(literal_unit, effective_unit, units)
            )
            usable = not clipped or (equal and compatible and _literal_matches(claim, row.text))
            # A reading inside several locators is still one witness.
            # Distinct labeled rows are ambiguous regardless of numerical agreement.
            if row.witness_refs not in matches or not clipped:
                matches[row.witness_refs] = (
                    decision.ordinal,
                    equal,
                    literal_unit,
                    compatible,
                    usable,
                )
            if len(matches) > 1:
                return ()
    return tuple((refs, result[:4]) for refs, result in matches.items() if result[4])


def assess_page_attribute_evidence(wire, result, source):
    """Resolve conservative, independently source-bound corroboration for this page.

    The caller loads and verifies the exact prepared artifacts before building
    the wire context. Geometry alone says where the model looked. It does not
    establish a value, condition, or engineering interpretation.
    """
    if (
        result.page_context_hash != wire.page_context_hash
        or result.upstream_hash != wire.upstream_hash
        or source.layout.identity_hash != wire.page.layout_sha256
        or source.snapshot.image.sha256 != wire.page.image_sha256
        or source.snapshot.image.id != wire.page.page_image_id
        or source.prepared.identity_hash != wire.page.preparation_sha256
        or contract_hash(wire.page) != wire.page_context_hash
        or contract_hash(
            wire.confirmed_owner if isinstance(wire, DirectAttributeRequest) else wire.upstream
        )
        != wire.upstream_hash
    ):
        raise ValueError("Attribute evidence differs from the bound page or prerequisite")

    scope = _PageWitnesses(wire, source)
    found = [_attribute_witnesses(claim, scope) for claim in result.assertions]
    if scope.exhausted:
        return type(result).model_validate(
            {
                **dict(result),
                "assertions": tuple(
                    claim.model_copy(
                        update={
                            "review_reasons": (*claim.review_reasons, "SUPPORT_BUDGET_EXHAUSTED"),
                        }
                    )
                    for claim in result.assertions
                ),
            }
        )
    claims_by_field = defaultdict(list)
    for claim, matches in zip(result.assertions, found, strict=True):
        if claim.disposition == "SPECIFIED":
            for reading, _ in matches:
                claims_by_field[(claim.attribute_key, reading)].append(claim)

    assessed = []
    for claim, matches in zip(result.assertions, found, strict=True):
        if not matches:
            assessed.append(claim)
            continue
        related = set()
        for reading, _ in matches:
            if claim.disposition != "SPECIFIED":
                continue
            for other in claims_by_field[(claim.attribute_key, reading)]:
                if (
                    other.ordinal != claim.ordinal
                    and set(other.owner_refs).intersection(claim.owner_refs)
                    and (other.origin != claim.origin or other.proposal != claim.proposal)
                ):
                    related.add(other.ordinal)
        conflicts = tuple(f"attribute-{ordinal}" for ordinal in sorted(related)[:MAX_CITATIONS])
        # A collision of claims with shared proposed scope identifies review
        # context, without establishing ownership or comparable conditions.
        literal_units = (
            tuple(dict.fromkeys(unit for _, (_, equal, unit, _) in matches if unit and equal))
            if claim.origin == "EXTRACTED"
            else ()
        )
        binding = attribute_support_binding(result, claim)
        trace = AttributeSupportTrace(
            binding_sha256=binding,
            witnesses=tuple(
                AttributeWitness(locator_ordinal=ordinal, reading_refs=reading)
                for reading, (ordinal, _, _, _) in matches
            ),
            competing_refs=conflicts,
        )
        source_support = "UNVERIFIED"
        if claim.origin == "EXTRACTED":
            ((reading, (_, equal, _, compatible)),) = matches
            if not equal:
                source_support = "TEXT_MISMATCH"
            elif compatible and _literal_matches(claim, scope.text[reading]):
                source_support = "TEXT_MATCH"
        support = BoundAttributeSupport(
            binding_sha256=binding,
            source_locators=tuple(dict.fromkeys(item.locator_ordinal for item in trace.witnesses)),
            literal_units=literal_units,
            source_support=source_support,
            trace=trace,
        )
        assessed.append(assess_attribute_support(result, claim, support))
    return type(result).model_validate({**dict(result), "assertions": tuple(assessed)})
