"""Experimental multi-page adapter for the production attribute assertion contract."""

from typing import Literal

from pydantic import Field, ValidationError

from powerforge_engineering_model.enums import EquipmentType
from powerforge_extraction.attribute_admission import (
    AssertionRejected,
    PageAttributeEnvelope,
    _admit_claim,
)
from powerforge_extraction.extraction_profile import structured_schema
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.response_diagnostics import read_response_json, validation_issues
from powerforge_extraction.stage_contracts import (
    MAX_ATTRIBUTE_ASSERTIONS,
    MAX_CITATIONS,
    MAX_RESPONSE_BYTES,
    AttributeProviderAssertion,
    ClaimLocator,
    PageAttributeProviderResponse,
    ProviderCalculationInput,
    _transport_branches,
)

from .requests import sha


class PageLocator(ClaimLocator):
    page: int = Field(ge=1)


class PageCalculationInput(ProviderCalculationInput):
    evidence: tuple[PageLocator, ...] = Field(max_length=MAX_CITATIONS)


def _single_occurrence_branches(schema):
    _transport_branches(schema, direct=True)


class MultiPageAssertion(AttributeProviderAssertion):
    model_config = {"json_schema_extra": _single_occurrence_branches}
    owner_mode: Literal["INDIVIDUAL", "UNCERTAIN", "UNASSIGNED"]
    evidence: tuple[PageLocator, ...] = Field(max_length=MAX_CITATIONS)
    inputs: tuple[PageCalculationInput, ...] = Field(max_length=8)


class MultiPageResponse(PageAttributeProviderResponse):
    assertions: tuple[MultiPageAssertion, ...] = Field(max_length=MAX_ATTRIBUTE_ASSERTIONS)


def provider_schema():
    return structured_schema(MultiPageResponse.model_json_schema(), attribute_constraints=True)


def _project_locators(entries, pages, path):
    projected, bindings = [], []
    for index, item in enumerate(entries):
        try:
            locator = PageLocator.model_validate(item)
        except ValidationError:
            reason = "invalid_page_locator"
        else:
            reason = None if locator.page in pages else "page_out_of_scope"
        # Preserve the production locator ordinal on failures. Its own locator
        # validator rejects the null placeholder; the original item stays in raw.
        projected.append(None if reason else locator.model_dump(exclude={"page"}, mode="json"))
        bindings.append(
            {
                "path": [*path, index],
                "page": item["page"]
                if isinstance(item, dict) and type(item.get("page")) is int
                else None,
                "status": reason or "bound",
            }
        )
    return projected, bindings


def _project_assertion(raw, pages):
    if not isinstance(raw, dict):
        return raw, []
    content, bindings = dict(raw), []
    if isinstance(content.get("evidence"), list):
        content["evidence"], bindings = _project_locators(content["evidence"], pages, ("evidence",))
    if isinstance(content.get("inputs"), list):
        inputs = []
        for i, entry in enumerate(content["inputs"]):
            if isinstance(entry, dict) and isinstance(entry.get("evidence"), list):
                locators, decisions = _project_locators(
                    entry["evidence"], pages, ("inputs", i, "evidence")
                )
                bindings.extend(decisions)
                entry = entry | {"evidence": locators}
            inputs.append(entry)
        content["inputs"] = inputs
    return content, bindings


def admit_output(raw, occurrence, pages):
    """Reuse Standard claim admission with page-aware, occurrence-bound evidence."""
    return _admit_output(raw, occurrence, pages, _project_assertion, {"bound"})


def _admit_output(raw, occurrence, pages, projector, admissible):
    identity = {
        "output_sha256": sha(raw),
        "accepted": [],
        "rejected": [],
        "value_proposals": [],
        "occurrence_identity": identity_hash(occurrence),
        "pages": sorted(pages),
    }
    if len(raw) > MAX_RESPONSE_BYTES:
        return identity | {"status": "invalid", "fatal": "output_capacity"}
    try:
        envelope = PageAttributeEnvelope.model_validate(read_response_json(raw))
    except (ValueError, RecursionError):
        return identity | {"status": "invalid", "fatal": "invalid_output_envelope"}
    equipment = {occurrence["subject_id"]: EquipmentType(occurrence["equipment_type"])}
    for index, raw_assertion in enumerate(envelope.assertions):
        proposal = raw_assertion.get("proposal") if isinstance(raw_assertion, dict) else None
        if isinstance(proposal, dict) and proposal.get("value") is not None:
            try:
                signature = identity_hash(raw_assertion)
            except ValueError:
                signature = f"invalid-proposal-{index}"
            identity["value_proposals"].append({"index": index, "identity": signature})
        try:
            assertion, binding = projector(raw_assertion, pages)
            # The production primitive assigns definitions, resolves unit aliases,
            # checks origin/ownership, and retains source observations for review.
            admitted = _admit_claim(assertion, index + 1, equipment, direct=True)
        except AssertionRejected as error:
            issues = (error.issue,)
        except ValidationError as error:
            issues = validation_issues(error)
        except (ValueError, OverflowError):
            issues = ()
        else:
            decisions = (
                *admitted.evidence,
                *(d for entry in admitted.inputs for d in entry.evidence),
            )
            if admitted.locator_overflow:
                for entry in binding:
                    if entry["status"] in admissible:
                        entry["status"] = "locator_overflow"
            else:
                for entry, decision in zip(binding, decisions, strict=True):
                    if entry["status"] == "bound" and decision.locator is None:
                        entry["status"] = "invalid_production_locator"
            identity["accepted"].append(
                {
                    "index": index,
                    "assertion": admitted.model_dump(mode="json"),
                    "locators": binding,
                }
            )
            continue
        identity["rejected"].append(
            {
                "index": index,
                "reason": "invalid_assertion",
                "issues": [issue.model_dump(mode="json") for issue in issues],
            }
        )
    loss = bool(identity["rejected"]) or any(
        loc["status"] not in admissible for row in identity["accepted"] for loc in row["locators"]
    )
    status = "completed" if not loss else ("partial" if identity["accepted"] else "invalid")
    return identity | {"status": status, "fatal": None}


def admit_provider_response(response, model, occurrence, pages, *, output_admission=admit_output):
    identity = {
        "status": "unavailable",
        "accepted": [],
        "rejected": [],
        "value_proposals": [],
        "occurrence_identity": identity_hash(occurrence),
        "pages": sorted(pages),
    }
    if not isinstance(response, dict) or response.get("model") != model:
        return identity | {"fatal": "unexpected_provider_response"}
    if response.get("status") != "completed":
        return identity | {"fatal": "provider_response_not_completed"}
    try:
        parts = []
        for item in response["output"]:
            if item["type"] != "message":
                continue
            if item.get("role") != "assistant" or item.get("status") != "completed":
                return identity | {"fatal": "invalid_provider_message"}
            parts.extend(item["content"])
        if any(part["type"] == "refusal" for part in parts):
            return identity | {"fatal": "refusal"}
        texts = [part["text"] for part in parts if part["type"] == "output_text"]
    except (KeyError, TypeError):
        return identity | {"fatal": "invalid_provider_output"}
    if len(texts) != 1 or not isinstance(texts[0], str):
        return identity | {"fatal": "invalid_provider_output"}
    return output_admission(texts[0].encode(), occurrence, pages)
