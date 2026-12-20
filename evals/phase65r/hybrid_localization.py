"""Offline, page-scoped lexical localization using production positioned geometry."""

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from powerforge_document_processing.native_spatial import extract_native
from powerforge_engineering_model.units import UNITS
from powerforge_extraction.unit_notation import _SI_SYMBOL
from powerforge_provenance.spatial_geometry import (
    CoordinateFrame,
    NormalizedRegion,
    Rectangle,
    UprightTransform,
    contained,
    union_regions,
)

from .requests import sha

# Fractional, scale and comparison markers are significant, even when they
# are separate native readings. Do not compatibility-fold exponent glyphs.
NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
NUMBER_RE = re.compile(NUMBER)
WORD = r"[^\W\d_][^\W_]*(?:[./_+:-][^\W_]+)*"
LEXEMES = re.compile(
    rf"(?P<quantity>{NUMBER})(?P<suffix>{WORD})?|(?P<word>{WORD})|"
    r"(?P<operator>[%‰±/@<>≤≥≈°×·⋅+−–^*=#&_\\⁰¹²³⁴⁵⁶⁷⁸⁹-])"
)
PHASE_GLYPHS = str.maketrans({"Ø": "ø", "φ": "ø", "ϕ": "ø", "ɸ": "ø", "∅": "ø", "׎": "ø"})
QUOTES = re.compile(r'“([^”]+)”|"([^"]+)"')
MAX_HITS = 64


def _unit_symbol(text):
    return text in UNITS or _SI_SYMBOL.fullmatch(text) is not None


def _number(text):
    return re.sub(r"^([+-]?)\.", r"\g<1>0.", text)


def atoms(text):
    normalized = unicodedata.normalize("NFC", text).translate(PHASE_GLYPHS).replace("−", "-")
    normalized = (
        normalized.replace("℃", "°C").replace("℉", "°F").replace("<=", "≤").replace(">=", "≥")
    )
    result = []
    for match in LEXEMES.finditer(normalized):
        if quantity := match["quantity"]:
            suffix = match["suffix"]
            if suffix and not (_unit_symbol(suffix) or suffix == "ø"):
                # Keep numeric-leading catalogue codes such as 3.3S intact.
                result.append(quantity + suffix)
            else:
                result.append(_number(quantity))
                if suffix:
                    result.append(suffix.replace("µ", "μ"))
        elif word := match["word"]:
            if _unit_symbol(word):
                result.append(word.replace("µ", "μ"))
            elif word.casefold() in ("percent", "pct"):
                result.append("%")
            elif any(letter.isdigit() for letter in word):
                result.append(word)
            else:
                result.append(word.casefold())
        else:
            result.append(match["operator"])
    return tuple(result)


def distinctive(parts):
    # Numeric scalars (including a scale suffix) cannot localize on their own.
    return (
        len(parts) >= 2
        and any(part.isalpha() and len(part) >= 2 for part in parts)
        or (
            len(parts) == 1
            and len(parts[0]) >= 5
            and (
                parts[0].isalpha()
                or any(c.isalpha() for c in parts[0])
                and any(c.isdigit() for c in parts[0])
            )
        )
    )


@dataclass(frozen=True)
class Reading:
    ref: str
    text: str
    region: NormalizedRegion
    trusted: bool = True


@dataclass(frozen=True)
class Hit:
    text: str
    refs: tuple[str, ...]
    region: NormalizedRegion


@dataclass(frozen=True)
class Result:
    status: Literal["located", "ambiguous", "unresolved", "no_text"]
    hits: tuple[Hit, ...] = ()
    selected: Hit | None = None
    basis: str | None = None


def horizontal_rows(readings):
    # Fragmented table rows can have several native PDF line IDs. Group by
    # physical baseline proximity. Keep vertical and conflicting readings out.
    rows = []
    centers = []
    for item in sorted(readings, key=lambda r: r.region.y + r.region.height / 2):
        region = item.region
        center = region.y + region.height / 2
        tolerance = region.height * Decimal("0.33")
        start = bisect_left(centers, center - tolerance)
        stop = bisect_right(centers, center + tolerance)
        options = [
            (abs(center - centers[i]), i)
            for i in range(start, stop)
            if abs(center - centers[i]) <= rows[i][0].region.height * Decimal("0.33")
        ]
        if options:
            rows[min(options)[1]].append(item)
        else:
            centers.append(center)
            rows.append([item])
    for row in rows:
        ordered = sorted(row, key=lambda r: r.region.x)
        if any(
            left.region.right - right.region.x > Decimal("0.002")
            for left, right in zip(ordered, ordered[1:], strict=False)
        ):
            # Such a row may contain alternative or overlapping readings, which
            # have no trustworthy ordering in this adapter.
            yield from (
                (item,)
                for item in ordered
                if item.trusted
                and not any(
                    other.ref != item.ref
                    and min(other.region.right, item.region.right)
                    - max(other.region.x, item.region.x)
                    > Decimal("0.002")
                    for other in ordered
                )
            )
        else:
            yield tuple(ordered)


class PageIndex:
    def __init__(self, rows, *, source_sha256=None, page=None):
        # Original provider/renderer order is immaterial. Index exact atom
        # sequences within a physical row and hold token bounds for witnesses.
        postings = defaultdict(list)
        for row in rows:
            entries = tuple((token, part) for part in row for token in atoms(part.text))
            for index, (token, _) in enumerate(entries):
                postings[token].append((index, entries))
        self.postings = dict(postings)
        self.source_sha256 = source_sha256
        self.page = page

    def table_values(self, query):
        # A value can occur in several columns on one physical row. Retain
        # each cell as a separate candidate, including the original row label.
        phrase = atoms(query)
        unit = _table_unit(phrase[-1:])
        end = len(phrase) - bool(unit)
        if end < 2 or not _plain_number(phrase[end - 1]):
            return ()
        label, value = phrase[: end - 1], Decimal(phrase[end - 1])
        if not any(part.isalpha() and len(part) >= 2 for part in label):
            return ()
        found = {}
        for index, entries in self.postings.get(label[0], ()):
            stop = index + len(label)
            span = entries[index:stop]
            if tuple(part for part, _ in span) != label or not _reading_boundary(entries, index):
                continue
            if not _reading_boundary(entries, stop):
                continue
            label_tokens = tuple(dict.fromkeys(item for _, item in span))
            if not all(item.trusted for item in label_tokens):
                continue
            tail = tuple(dict.fromkeys(item for _, item in entries[stop:]))
            matches = [
                (source_unit, cell)
                for magnitude, source_unit, cell in _table_cells(tail)
                if magnitude == value and (unit is None or source_unit == unit)
            ]
            counts = Counter(source_unit for source_unit, _ in matches)
            for source_unit, cell in matches:
                # A bare quote may identify repeated equal cells with a common
                # unit, but never combine conflicting units into one group.
                if unit is None and source_unit is not None and counts[source_unit] < 2:
                    continue
                found[cell[0].ref] = {"label": _hit(label_tokens), "cell": _hit(cell)}
                if len(found) >= MAX_HITS:
                    return tuple(found.values())
        return tuple(found.values())

    def search(self, query, *, contextual_number=False):
        phrase = atoms(query)
        if (
            not phrase
            or len(phrase) > 64
            or not (distinctive(phrase) or contextual_number and _plain_number(phrase[0]))
        ):
            return ()
        hits = {}
        for i, entries in self.postings.get(phrase[0], ()):
            window = entries[i : i + len(phrase)]
            if tuple(token for token, _ in window) != phrase:
                continue
            # Do not return an entire token when the match cut a compound word
            # or silently dropped a trailing percent sign or another value.
            if i and entries[i - 1][1].ref == window[0][1].ref:
                continue
            end = i + len(phrase)
            if end < len(entries):
                following, following_reading = entries[end]
                if following_reading.ref == window[-1][1].ref or (
                    _plain_number(phrase[-1])
                    and (
                        following
                        in ("%", "‰", "^", "⁰", "¹", "²", "³", "⁴", "⁵", "⁶", "⁷", "⁸", "⁹")
                        or _unit_symbol(following)
                    )
                ):
                    continue
            if (
                i
                and _plain_number(phrase[0])
                and entries[i - 1][0]
                in (
                    "<",
                    ">",
                    "≤",
                    "≥",
                    "≈",
                    "±",
                    "+",
                    "-",
                    "–",
                )
            ):
                continue
            readings = tuple(dict.fromkeys(item for _, item in window))
            if not all(item.trusted for item in readings):
                continue
            hit = _hit(readings)
            hits[hit.refs] = hit
            if len(hits) >= MAX_HITS:
                break
        return tuple(hits.values())


def _reading_boundary(entries, offset):
    return offset in (0, len(entries)) or entries[offset - 1][1].ref != entries[offset][1].ref


def _hit(readings):
    return Hit(
        " ".join(item.text for item in readings),
        tuple(item.ref for item in readings),
        union_regions(tuple(item.region for item in readings)),
    )


def _table_unit(parts):
    if len(parts) == 1 and (_unit_symbol(parts[0]) or parts[0] in ("%", "‰")):
        return parts[0]
    return None


def _near_inline(left, right):
    return right.region.x - left.region.right <= min(left.region.height, right.region.height)


def _table_cells(tail):
    tokens = [atoms(item.text) for item in tail]
    trailing = _table_unit(tokens[-1]) if tokens and tail[-1].trusted else None
    cells = []
    for i, (item, parts) in enumerate(zip(tail, tokens, strict=True)):
        if not item.trusted or not parts or not _plain_number(parts[0]):
            continue
        unit = _table_unit(parts[1:])
        if len(parts) > 1 and unit is None:
            continue  # A range, compound expression or unrecognized suffix.
        if i and (
            tokens[i - 1]
            in (("+",), ("±",), ("–",), ("/",), ("<",), (">",), ("≤",), ("≥",), ("≈",))
            or (tokens[i - 1] == ("-",) and _near_inline(tail[i - 1], item))
        ):
            continue
        cell = (item,)
        if i + 1 < len(tail):
            following = tokens[i + 1]
            next_unit = _table_unit(following)
            if following in (("+",), ("±",), ("–",), ("/",), ("^",)) or (
                following == ("-",)
                and _near_inline(item, tail[i + 1])
                and i + 2 < len(tail)
                and tokens[i + 2]
                and _plain_number(tokens[i + 2][0])
            ):
                continue
            if next_unit:
                if not tail[i + 1].trusted or unit is not None:
                    continue
                unit = next_unit
                if i + 1 < len(tail) - 1:
                    cell += (tail[i + 1],)
        cells.append((Decimal(parts[0]), unit, cell))
    # A terminal unit can qualify the row when every explicit unit agrees.
    # Keep the terminal reading separate from every candidate cell geometry.
    if trailing and all(unit in (None, trailing) for _, unit, _ in cells):
        return [(value, unit or trailing, cell) for value, unit, cell in cells]
    return cells


def native_index(document, page):
    native = extract_native(document, page)
    source = CoordinateFrame(
        unit="PDF_POINTS", width=native.source_width, height=native.source_height
    )
    target = CoordinateFrame(unit="PDF_POINTS", width=native.width, height=native.height)
    transform = UprightTransform(
        source_frame=source,
        target_frame=target,
        source_region=source.bounds,
        target_region=target.bounds,
        rotation_degrees=native.rotation,
    )
    readings = []
    for i, reading in enumerate(native.readings):
        if reading.box is None or "\ufffd" in reading.text:
            continue
        x, y, width, height = reading.box
        try:
            region = transform.map_rectangle(Rectangle(x=x, y=y, width=width, height=height))
        except ValueError:
            continue
        # Tokens running vertically after the page rotation remain individual.
        dx, dy = map(Decimal, reading.direction)
        inline = abs(dx) > abs(dy) if native.rotation in (0, 180) else abs(dy) > abs(dx)
        item = Reading(f"native:{page}:{i}", reading.text, region)
        readings.append((item, inline))
    return PageIndex(
        (
            *horizontal_rows(item for item, inline in readings if inline),
            *((item,) for item, inline in readings if not inline),
        ),
        source_sha256=sha(document),
        page=page,
    )


def _plain_number(atom):
    return NUMBER_RE.fullmatch(atom) is not None


def _near_with_axis_overlap(box, target):
    slack = Decimal("0.02")
    overlaps_x = box.x < target.right and box.right > target.x
    overlaps_y = box.y < target.bottom and box.bottom > target.y
    return (
        (overlaps_x or overlaps_y)
        and box.x - slack <= target.x
        and target.right <= box.right + slack
        and box.y - slack <= target.y
        and target.bottom <= box.bottom + slack
    )


def locate(index, query, context=None, region=None):
    """Find textual witnesses, without verifying engineering interpretation."""
    if not index.postings:
        return Result("no_text")
    hits = index.search(query)
    table = index.table_values(query)
    if len(table) > 1:
        return Result(
            "ambiguous", tuple(row["cell"] for row in table), basis="unverified_table_columns"
        )
    if not hits:
        return Result("unresolved")
    choices = hits
    basis = "unique_text"
    if len(hits) >= MAX_HITS:
        return Result("ambiguous", hits)
    if context:
        # An explicitly supplied phrase may disambiguate only when it includes
        # the actual candidate readings. Never rank unrelated nearby numbers.
        context_hits = index.search(context)
        if len(context_hits) == 1:
            in_context = tuple(hit for hit in hits if set(hit.refs) <= set(context_hits[0].refs))
            if not in_context:
                return Result("unresolved", hits)
            choices, basis = in_context, "text_and_context"
        else:
            return Result(
                "ambiguous" if context_hits else "unresolved", hits, basis="context_not_established"
            )
    if len(choices) > 1 and region and region.width * region.height <= Decimal("0.06"):
        inside = tuple(hit for hit in choices if contained(hit.region, region))
        if len(inside) == 1:
            return Result("located", hits, inside[0], "text_and_spatial_hint")
        if not inside:
            nearby = tuple(hit for hit in choices if _near_with_axis_overlap(region, hit.region))
            if len(nearby) == 1:
                return Result("located", hits, nearby[0], "text_and_nearby_spatial_hint")
    if len(choices) != 1:
        return Result("ambiguous", hits)
    return Result("located", hits, choices[0], basis)


def quoted_anchors(anchor):
    """Legacy prose can yield explicit fragments, with no claim of anchor completeness."""
    return tuple(match.strip() for quoted in QUOTES.findall(anchor) for match in quoted if match)
