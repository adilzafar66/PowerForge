"""Targeted H.11D request changes applied to frozen experimental inputs."""

import json
import tomllib

from powerforge_extraction.identities import canonical_json

from .h10d_preflight import FIELDS, OVERRIDES
from .ledger import unique_keys

LEGACY_HEADER = "Recognized occurrence\n"
CONTEXT_HEADER = (
    "\nReported recognition context (context only)\n"
    "The occurrence above is the extraction subject. A reported parent or associated "
    "item is separate from the subject. Verify any reported relationship from the "
    "supplied pages before using it to establish applicability.\n"
)
PRINTED_IDENTIFIER = (
    "Extract the catalogue number or product identifier exactly as "
    "printed for the selected device, even if it is incomplete relative "
    "to the manufacturer's full ordering format. Do not invent missing "
    "suffixes or options. Preserve any uncertainty about completeness "
    "in the accompanying explanation."
)
CATALOGUE_NOTE = (
    PRINTED_IDENTIFIER
    + " Identify whether the printed code represents the complete breaker or a separately "
    "specified frame. A generic product family or an unselected catalogue example does "
    "not establish the selected device identifier."
)


def reframe_handoff(body, subject, row, identity_pages):
    """Keep physical position, parent claims and uncertainties outside the subject."""
    subject_keys = ("subject_id", "equipment_type", "tag", "model", "distinguishing_identity")
    legacy = {key: subject[key] for key in subject_keys}
    user = body["input"][0]
    intro, *pages = user["content"]
    if (
        len(body["input"]) != 1
        or user["role"] != "user"
        or intro != {"type": "input_text", "text": LEGACY_HEADER + canonical_json(legacy)}
        or any(legacy[key] != row[key] for key in ("equipment_type", "tag"))
    ):
        raise ValueError("Expected the pinned Stage 2 subject and its original recognition row")
    reported_pages = {item["page"]: item["description"] for item in row["sources"]}
    identity_sources = [
        {"page": page, "description": reported_pages[page]} for page in identity_pages
    ]
    legacy_parts = [part for part in (row["position"], row["parent_assembly"]) if part]
    legacy_parts.extend(f"Page {item['page']}: {item['description']}" for item in identity_sources)
    legacy_parts.extend(row["uncertainties"])
    if legacy["distinguishing_identity"] != (" | ".join(legacy_parts) or None):
        raise ValueError("Legacy subject context does not bind the supplied recognition row")
    subject_identity = {key: legacy[key] for key in subject_keys[:-1]}
    context = {
        "reported_position": row["position"],
        "reported_parent_assembly": (
            {"description": row["parent_assembly"], "status": "unverified"}
            if row["parent_assembly"]
            else None
        ),
        "reviewed_identity_source_descriptions": identity_sources,
        "reported_uncertainties": row["uncertainties"],
    }
    text = (
        LEGACY_HEADER + canonical_json(subject_identity) + CONTEXT_HEADER + canonical_json(context)
    )
    return body | {"input": [user | {"content": [intro | {"text": text}, *pages]}]}


def revise_breaker_catalogue_note(body, equipment_type):
    if equipment_type != "LV_BREAKER":
        raise ValueError("Printed identifier correction applies only to the LV breaker note")
    before, delimiter, registry = body["instructions"].partition(FIELDS)
    if not delimiter:
        raise ValueError("Expected the pinned registry fields")
    fields = json.loads(registry, object_pairs_hook=unique_keys)
    expected = tomllib.loads(OVERRIDES.read_text())["LV_BREAKER"]["notes"]["catalog_number"]
    matches = [field for field in fields if field["key"] == "catalog_number"]
    if len(matches) != 1 or matches[0]["notes"] != expected or registry != canonical_json(fields):
        raise ValueError("Expected the unchanged H.10D catalogue note and registry serialization")
    matches[0]["notes"] = CATALOGUE_NOTE
    return body | {"instructions": before + FIELDS + canonical_json(fields)}
