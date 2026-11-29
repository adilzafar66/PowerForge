"""Offline C3/C4 admission and source-reviewed evidence scoring."""

import json
import re
from collections import Counter
from decimal import Decimal
from types import SimpleNamespace

from investigation_a import digest

ROLES = ("type_locations", "tag_locations")
MAX_LOCATIONS = 12
DECIMAL = re.compile(r"(?:0|1)(?:\.[0-9]{1,16})?\Z")


def coordinates(values):
    if not isinstance(values, dict) or values.keys() != {"x", "y", "width", "height"}:
        return None
    ordered = [values[key] for key in ("x", "y", "width", "height")]
    if any(not isinstance(value, str) or not DECIMAL.fullmatch(value) for value in ordered):
        return None
    x, y, width, height = map(Decimal, ordered)
    if width <= 0 or height <= 0 or x + width > 1 or y + height > 1:
        return None
    return x, y, width, height


def exposed_readings(supplement, expected_sha256):
    if digest(supplement.encode()) != expected_sha256:
        raise ValueError("Supplement does not match the frozen projection")
    header, *lines = supplement.splitlines()
    if header != "Positioned readings. Coordinates are normalized page x, y, width, height.":
        raise ValueError("Unexpected reading projection")
    readings = {}
    for line in lines:
        match = re.match(r"^(\S+) \[([^\]]+)\] ", line)
        if match is None or match[1] in readings:
            raise ValueError("Malformed or duplicate projected reading")
        ref, position = match.groups()
        if position == "unpositioned":
            readings[ref] = False
        else:
            values = dict(zip(("x", "y", "width", "height"), position.split(","), strict=True))
            if coordinates(values) is None:
                raise ValueError("Invalid frozen reading geometry")
            readings[ref] = True
    return readings


def location_kind(location, readings):
    if not isinstance(location, dict):
        return None
    kind = location.get("kind")
    if kind == "REGION" and location.keys() == {"kind", "region"}:
        return kind if coordinates(location["region"]) is not None else None
    if kind == "PAGE" and location.keys() == {"kind", "basis"}:
        basis = location["basis"]
        return kind if isinstance(basis, str) and 0 < len(basis.strip()) <= 512 else None
    if kind == "READING" and location.keys() == {"kind", "reading_ref"}:
        ref = location["reading_ref"]
        return kind if isinstance(ref, str) and ref in readings else None
    return None


class EvidenceAdmissionError(ValueError):
    """A bounded provider-output failure. Audit and review errors use separate exceptions."""


def admit_evidence(raw, registry):
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        raise EvidenceAdmissionError("INVALID_JSON") from None
    if not isinstance(body, dict) or body.keys() != {"equipment"}:
        raise EvidenceAdmissionError("INVALID_ENVELOPE")
    items = body["equipment"]
    if not isinstance(items, list) or len(items) > 128:
        raise EvidenceAdmissionError("INVALID_OBSERVATION_COUNT")
    for item in items:
        if not isinstance(item, dict) or item.keys() != {"type", "tag", *ROLES}:
            raise EvidenceAdmissionError("INVALID_OBSERVATION")
        if not isinstance(item["type"], str) or item["type"] not in registry:
            raise EvidenceAdmissionError("INVALID_REGISTRY_TYPE")
        tag = item["tag"]
        if tag is not None and (not isinstance(tag, str) or not tag.strip() or len(tag) > 128):
            raise EvidenceAdmissionError("INVALID_TAG")
        if any(
            not isinstance(item[role], list) or len(item[role]) > MAX_LOCATIONS for role in ROLES
        ):
            raise EvidenceAdmissionError("INVALID_EVIDENCE_COLLECTION")
    return items


def evaluate_evidence(raw, review, supplied, exclusions, registry, readings, output_sha256, *, arm):
    """Score source support from digest-bound human verdicts, independently of semantics."""
    from summarize_a import evaluate

    if arm not in {"C3", "C4"} or (arm == "C3" and readings):
        raise ValueError("Evidence readings are outside the approved arm")
    if digest(raw) != output_sha256 or review["output_sha256"] != output_sha256:
        raise ValueError("Evidence review is bound to a different original response")
    items = admit_evidence(raw, registry)
    rows = review["observations"]
    if len(items) != len(rows):
        raise ValueError("Adjudication observation count differs from response")
    counts = {role: Counter() for role in ROLES}
    projected = []
    role_reviews = []
    seen = set()
    for item, row in zip(items, rows, strict=True):
        projected.append(SimpleNamespace(type=item["type"], tag=item["tag"]))
        role_review = {}
        anchor = row["anchor"]
        primary = anchor in supplied and anchor not in seen
        if primary:
            seen.add(anchor)
        for role in ROLES:
            locations = item[role]
            verdicts = row[role]
            if len(locations) != len(verdicts):
                raise ValueError("Evidence review count differs from response")
            expected = primary and (role == "type_locations" or supplied[anchor][1] is not None)
            if expected:
                counts[role]["expected_occurrences"] += 1
            if expected and not locations:
                counts[role]["missing"] += 1
            supports = False
            specific = False
            for location, verdict in zip(locations, verdicts, strict=True):
                kind = location_kind(location, readings)
                if kind is None:
                    counts[role]["invalid_reference"] += 1
                    continue
                if verdict not in {"OCCURRENCE", "CONTEXT", "WRONG_OCCURRENCE", "UNSUPPORTED"}:
                    raise ValueError("Unknown evidence review verdict")
                if kind == "PAGE" and verdict == "OCCURRENCE":
                    raise ValueError("Whole-page evidence cannot establish occurrence localization")
                if kind == "READING" and verdict == "OCCURRENCE":
                    if not readings[location["reading_ref"]]:
                        raise ValueError("Unpositioned reading cannot establish localization")
                if role == "tag_locations" and item["tag"] is None:
                    counts[role]["unexpected_tag_evidence"] += 1
                    continue
                if anchor not in supplied:
                    counts[role]["excluded_or_unmatched"] += 1
                    continue
                if verdict in {"OCCURRENCE", "CONTEXT"}:
                    supports = True
                    specific |= verdict == "OCCURRENCE"
                    label = "justified_page" if kind == "PAGE" else kind.lower()
                    counts[role][label] += 1
                else:
                    counts[role][verdict.lower()] += 1
            collective = row["collective"][role]
            if collective not in (
                {"SUFFICIENT", "INSUFFICIENT"} if expected else {"NOT_APPLICABLE"}
            ):
                raise ValueError("Invalid collective evidence verdict")
            if collective == "SUFFICIENT" and not supports:
                raise ValueError("Sufficient evidence requires an eligible supporting citation")
            role_review[role] = {
                "collective": collective,
                "occurrence_specific_citation": specific,
            }
            if expected:
                counts[role]["supported_occurrences"] += int(supports)
                counts[role]["occurrence_specific"] += int(specific)
                counts[role]["collectively_sufficient"] += int(collective == "SUFFICIENT")
                counts[role]["sufficient_and_occurrence_specific"] += int(
                    collective == "SUFFICIENT" and specific
                )
        role_reviews.append(role_review)
    semantic = evaluate(b"", arm, review, supplied, exclusions, registry, structured=projected)
    for role, denominator in (
        ("type_locations", len(supplied)),
        ("tag_locations", sum(tag is not None for _, tag in supplied.values())),
    ):
        counts[role]["missed_occurrences"] = denominator - counts[role]["expected_occurrences"]
    for row, role_review in zip(semantic["observation_verdicts"], role_reviews, strict=True):
        row["evidence"] = role_review
    return semantic | {"evidence": {role: dict(counter) for role, counter in counts.items()}}


def preflight(bundle):
    from pathlib import Path

    from investigation_a import HERE, revised_gold

    path = HERE / "c-preflight.json"
    c_manifest = json.loads(path.read_bytes())
    if revised_gold()[2] != c_manifest["gold_sha256"]:
        raise ValueError("Revised gold differs from the frozen campaign")
    name = Path(c_manifest["pdf"]).stem
    metadata = c_manifest["requests"]
    bodies = {}
    for arm in ("C2", "C3", "C4"):
        raw = (bundle / f"{name}-{arm}.json").read_bytes()
        if digest(raw) != metadata[arm]["body_sha256"]:
            raise ValueError("Request differs from the frozen C manifest")
        bodies[arm] = json.loads(raw)
    without_supplement = dict(bodies["C4"])
    content = bodies["C4"]["input"][0]["content"]
    if len(content) != 2 or content[0]["type"] != "input_text":
        raise ValueError("Expected one frozen text supplement")
    without_supplement["input"] = [{"role": "user", "content": content[1:]}]
    if without_supplement != bodies["C3"]:
        raise ValueError("C3/C4 differ outside the approved supplement")
    control = bodies["C2"]
    if bodies["C3"] | {"instructions": control["instructions"], "text": control["text"]} != control:
        raise ValueError("C3 differs from C2 outside its output instructions and schema")
    readings = exposed_readings(content[0]["text"], metadata["C4"]["source_projection_sha256"])
    return {
        "version": "f1b3-c-b-preflight-v1",
        "c_manifest_sha256": digest(path.read_bytes()),
        **{
            key: c_manifest[key]
            for key in ("pdf", "pdf_page", "pdf_sha256", "image_sha256", "gold_sha256")
        },
        "requests": {arm: metadata[arm] for arm in ("C3", "C4")},
        "reading_count": len(readings),
        "order": ["C3", "C4", "C4", "C3"],
        "max_calls": 4,
        "retries": 0,
        "hard_cap_usd": "2.20",
        "provider_calls": 0,
    }


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    args.manifest.write_text(json.dumps(preflight(args.bundle), indent=2) + "\n")
