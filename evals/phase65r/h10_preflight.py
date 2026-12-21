"""Prepare offline H.10A request pairs from the settled H.9F recognition run."""

import argparse
import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from powerforge_extraction.identities import canonical_json, identity_hash

from .attribute_supplement_preview import COUNT_FIELDS
from .attribute_trial_admission import admit_provider_response
from .attribute_trial_preview import build_preview
from .direct_review import private_destination, verify_preflight
from .h9_live import check_schema
from .inventory_refinement_live import replay, verify
from .inventory_trial import LUNA, OUTPUT, TERRA, full_output_cost
from .ledger import locked_run, publish, read_json
from .requests import sha

LOW_BINDING = "d02bce0352507353914ceb43a1d7e072088caa3a9be5cf8f7873483b82637fd3"
INPUT_GATE = 60_000
CEILING = Decimal("0.74")
CONFIGS = {"A": (LUNA, "high"), "B": (TERRA, "low")}
# Document, admitted H.9F ordinal and independently reviewed identity claim pages.
CASES = {
    "schneider": ("dist_drawings_schneider", 13, ()),
    "teksan": ("generator_drawings_teksan_2", 1, (3,)),
    "ups": ("ups_mixed_drawings", 1, ()),
}


def reopen_low(source, private):
    high = private / "r13h9e"
    low = private / "r13h9f"
    pins = verify(source, high / "previews", high / "reproduced.lx45aZ" / "previews")
    checked = []
    for pin in pins:
        folder = low / "live" / pin.key
        wire, count = [
            (folder / name).read_bytes() for name in ("request.json", "count-request.json")
        ]
        for actual, previous in ((wire, pin.wire), (count, pin.count_wire)):
            expected = json.loads(previous) | {"reasoning": {"effort": "low"}}
            if actual != canonical_json(expected).encode():
                raise ValueError("H.9F differs from H.9E outside reasoning effort")
        entry = pin.entry | {
            "body_sha256": sha(wire),
            "count_sha256": sha(count),
            "bytes": len(wire),
            "high_body_sha256": pin.entry["body_sha256"],
            "high_count_sha256": pin.entry["count_sha256"],
        }
        checked.append(replace(pin, wire=wire, count_wire=count, entry=entry))
    if identity_hash([pin.entry for pin in checked]) != LOW_BINDING:
        raise ValueError("H.9F manifest differs from the reported batch")
    receipts, admissions = replay(checked, low / "live")
    return {
        pin.key: (pin, receipt, admissions[pin.key])
        for pin, receipt in zip(checked, receipts, strict=True)
    }


def handoff(document, ordinal, identity_pages, admission, judgment):
    """Map the original occurrence and independently verified pages to H.3B."""
    row = next(item for item in admission["admitted"] if item["ordinal"] == ordinal)
    if (
        row["kind"] != "individual"
        or row["scope"] != "supplied"
        or row["quantity"] != 1
        or judgment["disposition"] != "match"
        or judgment["admitted_sha256"] != identity_hash(row)
        or judgment["submitted_sha256"] != identity_hash(admission["submitted"][ordinal - 1])
    ):
        raise ValueError("Handoff is not a source-reviewed supplied individual")
    sources = {source["page"]: source["description"] for source in row["sources"]}
    if set(judgment["pages"]) != {str(page) for page in sources}:
        raise ValueError("H.9F source review does not cover the admitted pages")
    pages = {
        page
        for page in sources
        if judgment["pages"][str(page)]["outcome"] == "verified"
        and judgment["pages"][str(page)]["adequate_description"]
    }
    if not pages or not set(identity_pages) <= pages:
        raise ValueError("Handoff has no independently applicable source or identity claim")
    distinguishing = [part for part in (row["position"], row["parent_assembly"]) if part]
    distinguishing.extend(f"Page {page}: {sources[page]}" for page in identity_pages)
    distinguishing.extend(row["uncertainties"])
    return {
        "subject_id": f"h9f-{document}-{ordinal}",
        "equipment_type": row["equipment_type"],
        "tag": row["tag"],
        "model": None,  # H.9F has no typed model field. Keep role-specific claims verbatim.
        "distinguishing_identity": " | ".join(distinguishing) or None,
    }, pages


def request_pair(archive, manifest, subject, pages):
    base, sizing = build_preview(archive, manifest, subject, pages)
    check_schema(base["text"]["format"]["schema"])
    if max(sizing["hypothetical_input_tokens"]) > INPUT_GATE:
        raise ValueError("H.10A capacity sensitivity exceeds the proposed exact-input gate")
    for arm, (model, effort) in CONFIGS.items():
        body = base | {"model": model, "reasoning": {"effort": effort}, "max_output_tokens": OUTPUT}
        wire = canonical_json(body).encode()
        count = canonical_json({key: body[key] for key in COUNT_FIELDS}).encode()
        yield (
            arm,
            wire,
            count,
            sizing
            | {
                "model": model,
                "reasoning": effort,
                "body_sha256": sha(wire),
                "count_sha256": sha(count),
                "bytes": len(wire),
                "max_input_tokens": INPUT_GATE,
                "max_output_tokens": OUTPUT,
                "full_reservation_usd": str(full_output_cost(model, INPUT_GATE)),
                "hypothetical_cost_at_output_cap_usd": [
                    str(full_output_cost(model, tokens))
                    for tokens in sizing["hypothetical_input_tokens"]
                ],
            },
        )


def admit_h10_response(response, arm, subject, pages):
    model, _ = CONFIGS[arm]
    return admit_provider_response(response, model, subject, pages, allowed_models=(model,))


def prepare(source, private, output):
    reopened = reopen_low(source, private)
    low = private / "r13h9f"
    projection = read_json(low / "projection.json")
    review = read_json(low / "judgments.json")
    if review["projection_binding"] != projection["binding"] or projection[
        "binding"
    ] != identity_hash(projection["documents"]):
        raise ValueError("H.9F review does not bind the archived projection")
    requests, entries = [], []
    for case, (document, ordinal, identity_pages) in CASES.items():
        pin, receipt, admission = reopened[document]
        projected = projection["documents"][document]
        if any(
            projected[key] != value for key, value in (admission | {"receipt": receipt}).items()
        ):
            raise ValueError("H.9F projection differs from recomputed admission")
        judgment = review["documents"][document][str(ordinal)]
        subject, pages = handoff(document, ordinal, identity_pages, admission, judgment)
        # The H.4 archive supplies the existing H.3B builder's rendering metadata.
        # Compare its complete page stream with H.9F before using any page bytes.
        original = private / "r13h4" / "previews" / document
        manifest = verify_preflight(original)
        archive = read_json(original / "request.json")
        if (
            manifest["source_sha256"] != pin.entry["source_sha256"]
            or archive["input"][0]["content"][1:] != json.loads(pin.wire)["input"][0]["content"][1:]
        ):
            raise ValueError("H.3B rendition differs from the frozen H.9F document")
        for arm, wire, count, sizing in request_pair(archive, manifest, subject, pages):
            requests.append((f"{case}-{arm}", wire, count))
            entries.append(
                sizing
                | {
                    "case": case,
                    "arm": arm,
                    "subject": subject,
                    "document": document,
                    "source_sha256": manifest["source_sha256"],
                    "recognition_request_sha256": receipt["request_sha256"],
                    "recognition_response_sha256": receipt["response_sha256"],
                    "recognition_row_sha256": judgment["admitted_sha256"],
                    "page_review_sha256": identity_hash(judgment["pages"]),
                }
            )
    reserve = sum(Decimal(row["full_reservation_usd"]) for row in entries)
    if len(entries) != 6 or reserve > CEILING:
        raise ValueError("H.10A previews exceed the proposed limits")
    target = private_destination(output)
    with locked_run(target):
        if any(path.name != ".lock" for path in target.iterdir()):
            raise ValueError("Use a fresh preview directory")
        for key, wire, count in requests:
            (target / f"{key}.json").write_bytes(wire)
            (target / f"{key}-count.json").write_bytes(count)
        publish(
            target / "manifest.json",
            {
                "entries": entries,
                "binding": identity_hash(entries),
                "maximum_counts": 6,
                "maximum_generations": 6,
                "max_in_flight": 1,
                "retries": 0,
                "full_reservation_usd": str(reserve),
                "proposed_ceiling_usd": str(CEILING),
                "requires_live_approval": True,
            },
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("source", "private", "output"):
        parser.add_argument(argument, type=Path)
    prepare(**vars(parser.parse_args()))
