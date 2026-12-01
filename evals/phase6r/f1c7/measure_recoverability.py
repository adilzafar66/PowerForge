"""Measure bounded source recoverability on preselected F1-C6 claims.

The source anchors are engineering review inputs, not learned registry synonyms.
An answer is a diagnostic observation, never a replacement provider locator.
"""

import argparse
import json
import re
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from powerforge_provenance.layout_observations import LAYOUT_POLICY

TRANSFORM = str.maketrans({"’": "'", "′": "'", "–": "-", "−": "-"})
BASELINE_OVERLAP = float(LAYOUT_POLICY["baseline_overlap"])
PROBES = {
    "D02": [(3, r"800\s*a", r"system\s+ampacity\s*:?\s*800\s*a", None)],
    "D03": [
        (17, r"4000\s*a", r"rating\s+plug\s*:\s*4000\s*a", None),
        (20, r"l3f340zgxxxxxxn", r"catalog\s+number\s*:\s*l3f340zgxxxxxxn", None),
    ],
    "D07": [
        (ordinal, r"delta\s*-\s*wye", rf"\btx-{owner}\b.*delta\s*-\s*wye", None)
        for ordinal, owner in [(16, "i"), (17, "i"), (21, "b"), (22, "b")]
    ],
    "F01": [(14, r"22\.7", r"line\s+amperes.*\b22\.7\b", ("load", "100"))],
    "F02": [
        (
            ordinal,
            re.escape(value),
            rf"dir\.?\s+axis\s+subtransient.*\b{re.escape(value)}\b",
            (state, voltage),
        )
        for ordinal, value, state, voltage in [
            (25, "0.104", "saturated", "380"),
            (26, "0.094", "saturated", "400"),
            (27, "0.087", "saturated", "416"),
            (46, "0.122", "unsaturated", "380"),
            (47, "0.110", "unsaturated", "400"),
            (48, "0.102", "unsaturated", "416"),
        ]
    ]
    + [(61, r"(?:0\.)?556", r"o\.?\s*c\.?\s+field\s+time\s+const\.?\s+0\.556", ("time", None))],
    "F03": [
        (ordinal, rf"{value}\s*ka", rf"{value}\s*ka\s+{voltage}\s*v\s+{acdc}.*?ul\s*489", None)
        for ordinal, value, voltage, acdc in [
            (10, 65, 240, "ac"),
            (11, 35, 480, "ac"),
            (12, 18, 600, "ac"),
            (13, 20, 250, "dc"),
            (14, 20, 500, "dc"),
        ]
    ],
}


def center(word):
    return (word[1] + word[3]) / 2, (word[2] + word[4]) / 2


def baseline(a, b):
    # Same baseline overlap rule used by the source layout reader.
    overlap = min(a[4], b[4]) - max(a[2], b[2])
    return overlap >= BASELINE_OVERLAP * min(a[4] - a[2], b[4] - b[2])


def lex(word):
    return word[0].translate(TRANSFORM).casefold()


def matching(words, pattern):
    row = " ".join(map(lex, words))
    positions = []
    start = 0
    for word in words:
        end = start + len(lex(word))
        positions.append((start, end, word))
        start = end + 1
    for match in re.finditer(pattern, row):
        yield [word for a, b, word in positions if b > match.start() and a < match.end()]


def context(words, target, spec):
    if spec is None:
        return []
    feature, value = spec
    y = center(target)[1]
    if feature == "load":
        row_pattern = r"(?:%\s+of\s+)?rated\s+load"
        columns = {"25", "50", "75", "100", "125", "150"}
    elif feature == "time":
        row_pattern = r"time\s+constants\s*\(?seconds"
        columns = set()
    else:
        row_pattern = r"voltage\s+series\s+star"
        columns = {"380", "400", "416"}
    # Explicit anchor starts without deriving them from the model's region.
    starts = {"load": {"%", "rated"}, "time": {"time"}}
    headings = [
        anchor
        for anchor in words
        if center(anchor)[1] < y and lex(anchor) in starts.get(feature, {"voltage"})
    ]
    candidates = []
    for anchor in headings:
        row = sorted((word for word in words if baseline(anchor, word)), key=lambda word: word[1])
        for label in matching(row, row_pattern):
            if value is None:
                candidates.append((abs(center(anchor)[1] - y), label))
                continue
            cells = [word for word in row if lex(word).strip("|") in columns]
            if len(cells) != len(columns):
                continue
            distances = sorted(
                (abs(center(word)[0] - center(target)[0]), i) for i, word in enumerate(cells)
            )
            chosen = cells[distances[0][1]]
            if lex(chosen).strip("|") != value:
                continue
            # The nearest column is eligible only inside half its adjacent spacing.
            spacing = min(
                abs(center(chosen)[0] - center(word)[0]) for word in cells if word is not chosen
            )
            if distances[0][0] >= spacing / 2:
                continue
            candidates.append((abs(center(anchor)[1] - y), [*label, chosen]))
    if not candidates:
        return None
    selected = min(candidates, key=lambda option: option[0])[1]
    if feature not in ("load", "time"):
        headers = [
            word
            for word in words
            if lex(word) in {"saturated", "unsaturated"} and center(word)[1] < y
        ]
        if not headers or lex(header := max(headers, key=lambda word: center(word)[1])) != feature:
            return None
        selected = [*selected, header]
    return selected


def analyze(words, value, field, spec, regions):
    raw_hits = {}
    resolved = {}
    for token in words:
        if not re.search(r"[a-z0-9]", lex(token)):
            continue
        if not re.search(value.split(r"\s*")[0], lex(token)):
            continue
        row = sorted((word for word in words if baseline(token, word)), key=lambda word: word[1])
        for hit in matching(row, rf"(?<![\w.])(?:{value})(?![\w.])"):
            if token in hit:
                raw_hits[tuple(map(tuple, hit))] = hit
        for section in matching(row, field):
            for hit in matching(section, rf"(?<![\w.])(?:{value})(?![\w.])"):
                if token not in hit:
                    continue
                extra = context(words, token, spec)
                if extra is not None:
                    resolved[tuple(map(tuple, hit))] = (hit, section + extra)

    def cited(candidate):
        x, y = center(candidate)
        return any(a <= x <= c and b <= y <= d for a, b, c, d in regions)

    def fully_cited(candidate):
        _, x0, y0, x1, y1 = candidate
        return any(a <= x0 and b <= y0 and x1 <= c and y1 <= d for a, b, c, d in regions)

    unique = next(iter(resolved.values())) if len(resolved) == 1 else None
    return {
        "value_hits": len(raw_hits),
        "contextual_hits": len(resolved),
        "full_context_in_citation": bool(unique and all(map(cited, unique[1]))),
        "value_in_citation": bool(unique and all(map(cited, unique[0]))),
        "value_boxes_wholly_cited": bool(unique and all(map(fully_cited, unique[0]))),
    }


def measure(archive, readings):
    totals = defaultdict(Counter)
    rows = []
    for case, specs in PROBES.items():
        enc = (archive / f"{case}A.output").read_bytes()
        record = json.loads((archive / f"{case}A.settlement.json").read_bytes())
        if sha256(enc).hexdigest() != record["audit_sha256"]:
            raise ValueError("Retained output differs from its audit")
        source = readings[case]
        lookup = {claim["ordinal"]: claim for claim in record["result"]["assertions"]}
        for ordinal, value, field, spec in specs:
            claim = lookup[ordinal]
            regions = []
            for evidence in claim["evidence"]:
                locator = evidence["locator"]
                if locator and (r := locator["region"]):
                    x, y, width, height = (float(r[key]) for key in ("x", "y", "width", "height"))
                    regions.append((x, y, x + width, y + height))
            results = {}
            for modality in ("NATIVE_PDF", "OCR"):
                row = analyze(source["modalities"].get(modality, []), value, field, spec, regions)
                results[modality] = row
                group = totals[modality]
                group["probes"] += 1
                group["value_missing"] += row["value_hits"] == 0
                group["value_ambiguous"] += row["value_hits"] > 1
                group["context_missing"] += row["contextual_hits"] == 0
                group["context_ambiguous"] += row["contextual_hits"] > 1
                group["context_unique"] += row["contextual_hits"] == 1
                group["unique_value_outside_citation"] += (
                    row["contextual_hits"] == 1 and not row["value_in_citation"]
                )
                group["unique_context_outside_citation"] += (
                    row["contextual_hits"] == 1 and not row["full_context_in_citation"]
                )
            rows.append({"case": case, "ordinal": ordinal, "modalities": results})
    return {
        "version": "f1c7-positioned-source-probe-v1",
        "automatic_modalities": {case: readings[case]["automatic_modalities"] for case in PROBES},
        "totals": dict(totals),
        "probes": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("readings", type=Path)
    args = parser.parse_args()
    print(json.dumps(measure(args.archive, json.loads(args.readings.read_bytes())), indent=2))
