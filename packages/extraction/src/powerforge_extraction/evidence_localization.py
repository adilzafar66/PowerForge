"""Localize model citations against the verified, immutable page representations."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from itertools import accumulate, groupby

from powerforge_engineering_model.registry import get_attribute_definition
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
    PageAttributeResult,
    contract_hash,
)
from powerforge_extraction.unit_notation import numeric_unit_spans

# Optional corroboration for canonical Stage 2. Evidence boxes remain model
# reports. This policy consumes only complete, positioned, trustworthy readings
# in those boxes and exact recognition anchors from the committed prerequisite.
ATTRIBUTE_SUPPORT_POLICY = "attribute-source-support-v1"
MAX_WITNESS_COMPARISONS = 512_000


@dataclass(frozen=True)
class _PositionedReading:
    refs: tuple[str, ...]
    text: str
    box: tuple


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
            if members[-1].span.end > ends[index] or line != " ".join(
                " ".join(token.raw_text.split()) for token in members
            ):
                continue
            geometry = [by_token.get((alias, token.ref)) for token in members]
            if any(item is None for item in geometry):
                continue
            refs, boxes = zip(*geometry, strict=True)
            left, top, right, bottom = zip(*boxes, strict=True)
            if list(left) != sorted(left) or max(top) >= min(bottom):
                continue
            yield _PositionedReading(refs, line, (min(left), min(top), max(right), max(bottom)))


class _PageWitnesses:
    def __init__(self, wire, source):
        self.rows = sorted(_complete_lines(wire, source), key=lambda row: row.box[0])
        self.text = {row.refs: row.text for row in self.rows}
        self.starts = [row.box[0] for row in self.rows]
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
            return ()
        self.remaining -= count
        return tuple(row for row in self.rows[start:stop] if _contains(box, row.box))


def _field_label(text):
    # Lexical corroboration of an explicit field label, never semantic mapping.
    return " ".join(text.replace("_", " ").split()).casefold()


def _matches_scalar(proposal, text):
    value = proposal.value
    if type(value) is bool:
        return text.casefold() == ("true" if value else "false")
    return str(value).strip() == text


def _field_witness(claim, text, labels, value_type):
    label, separator, value = text.partition(":")
    if not separator:
        label, separator, value = text.partition("=")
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
        spans = tuple(numeric_unit_spans(value))
        if len(spans) != 1:
            return None
        (start, end), (_, unit_end), unit = spans[0]
        if (
            start != 0
            or end > 128
            or value[unit_end:].strip()
            or not CANONICAL_NUMBER_PATTERN.fullmatch(value[start:end])
        ):
            return None
        # Decimal equality permits presentation-only zeroes, with no conversion.
        return Decimal(str(proposal.value)) == Decimal(value[start:end]), unit
    if value_type == "ENUM":
        # Different words may be an engineering synonym; that is unverified.
        return (True, None) if _matches_scalar(proposal, value) else None
    return _matches_scalar(proposal, value), None


def _owner_regions(wire, witnesses):
    regions = {}
    for occurrence in wire.upstream.equipment:
        locations = []
        for ordinal, evidence in enumerate(occurrence.evidence, 1):
            if evidence.kind != "REGION":
                continue
            box = _bounds(evidence.region)
            if (box[2] - box[0]) * (box[3] - box[1]) > Fraction(1, 4):
                continue
            if evidence.role == "EQUIPMENT" or (
                occurrence.tag and any(row.text == occurrence.tag for row in witnesses.within(box))
            ):
                locations.append((ordinal, box))
        regions[occurrence.local_ref] = locations
    return regions


def _attribute_witnesses(claim, scope, owner_regions):
    if len(claim.definitions) != 1:
        return ()
    ref = claim.definitions[0]
    definition = get_attribute_definition(ref.equipment_type, ref.attribute_key)
    name = definition.display_name
    if definition.canonical_unit:
        name = name.removesuffix(f" ({definition.canonical_unit})")
    labels = {_field_label(item) for item in (definition.key, name, definition.display_name)}
    matches = {}
    for decision in claim.evidence:
        if not decision.locator or decision.locator.region is None:
            continue
        for row in scope.within(_bounds(decision.locator.region)):
            field = _field_witness(claim, row.text, labels, definition.value_type)
            if field is None:
                continue
            owners = {
                owner: next(ordinal for ordinal, box in boxes if _contains(box, row.box))
                for owner, boxes in owner_regions.items()
                if any(_contains(box, row.box) for _, box in boxes)
            }
            owner = next(iter(owners)) if len(owners) == 1 else None
            if owner not in claim.owner_refs:
                owner = None
            # A reading inside several locators is still one witness.
            matches.setdefault(row.refs, (decision.ordinal, *field, owner, owners.get(owner)))
            if len(matches) > MAX_CITATIONS:
                return ()
    return tuple(matches.items())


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
        or contract_hash(wire.upstream) != wire.upstream_hash
    ):
        raise ValueError("Attribute evidence differs from the bound page or prerequisite")

    scope = _PageWitnesses(wire, source)
    regions = _owner_regions(wire, scope)
    found = [_attribute_witnesses(claim, scope, regions) for claim in result.assertions]
    if scope.exhausted:
        return PageAttributeResult.model_validate(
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
            for reading, (_, _, _, owner, _) in matches:
                if owner is not None:
                    claims_by_field[(owner, claim.attribute_key, reading)].append(claim)

    assessed = []
    for claim, matches in zip(result.assertions, found, strict=True):
        if not matches:
            assessed.append(claim)
            continue
        related = set()
        for reading, (_, _, _, owner, _) in matches:
            if owner is None or claim.disposition != "SPECIFIED":
                continue
            for other in claims_by_field[(owner, claim.attribute_key, reading)]:
                if other.ordinal != claim.ordinal and (
                    other.origin != claim.origin or other.proposal != claim.proposal
                ):
                    related.add(other.local_ref)
        conflicts = sorted(related, key=lambda ref: int(ref.removeprefix("attribute-")))
        # Collision is shown for review. Identical condition prose, or absent
        # prose, is never treated as proof of engineering comparability.
        literal_units = tuple(dict.fromkeys(unit for _, (_, _, unit, _, _) in matches if unit))
        any_match = any(equal for _, (_, equal, _, _, _) in matches)
        all_match = all(equal for _, (_, equal, _, _, _) in matches)
        owners = tuple(
            dict.fromkeys(
                owner for _, (_, equal, _, owner, _) in matches if equal and owner is not None
            )
        )
        binding = attribute_support_binding(result, claim)
        trace = AttributeSupportTrace(
            binding_sha256=binding,
            witnesses=tuple(
                AttributeWitness(
                    locator_ordinal=ordinal,
                    reading_refs=reading,
                    owner_ref=owner,
                    recognition_locator_ordinal=anchor,
                )
                for reading, (ordinal, _, _, owner, anchor) in matches
            ),
            supported_owners=owners,
            competing_refs=tuple(conflicts[:MAX_CITATIONS]),
        )
        source_support = "UNVERIFIED"
        if claim.origin == "EXTRACTED":
            if not all_match and all(owner is not None for _, (_, _, _, owner, _) in matches):
                source_support = "TEXT_MISMATCH"
            elif all_match and claim.source.kind == "LITERAL":
                expression = " ".join(claim.source.expression.split())
                if any(
                    expression
                    in (text, text.partition(":")[2].strip(), text.partition("=")[2].strip())
                    for ref, _ in matches
                    if (text := scope.text[ref])
                ):
                    source_support = "TEXT_MATCH"
        support = BoundAttributeSupport(
            binding_sha256=binding,
            source_locators=tuple(dict.fromkeys(item.locator_ordinal for item in trace.witnesses)),
            owner_refs=owners,
            unit_supported=bool(literal_units) and any_match,
            literal_units=literal_units,
            source_support=source_support,
            unresolved_condition=claim.condition is not None,
            competing_claim=bool(conflicts),
            unresolved_interpretation=claim.origin != "EXTRACTED" or not all_match,
            trace=trace,
        )
        assessed.append(assess_attribute_support(result, claim, support))
    return PageAttributeResult.model_validate({**dict(result), "assertions": tuple(assessed)})
