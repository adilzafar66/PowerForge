"""Production-derived assertion contract with page-scoped textual locators."""

from functools import partial

from pydantic import Field, ValidationError, field_validator

from powerforge_extraction.extraction_profile import structured_schema
from powerforge_extraction.stage_contracts import MAX_ATTRIBUTE_ASSERTIONS, MAX_CITATIONS, Contract

from .stage4_contract import (
    MultiPageAssertion,
    MultiPageResponse,
    ProviderCalculationInput,
    _admit_output,
    admit_provider_response,
)
from .stage4_preview import PROMPT_PATH

SCHEMA_NAME = "stage4_text_attribute_assertions_v1"
EVIDENCE_PARAGRAPH = (
    "Identify evidence on each relevant supplied page. Use recognition, page associations and any "
    "upstream context as proposals that guide the search. Verify the principal equipment and "
    "any component, selection, configuration, operating point and conditions from the supplied "
    "source. For each locator, including calculation input evidence, give the original PDF page "
    "number, a precise anchor, the exact short source expression when text is present, and "
    "distinguishing context where useful. For depicted information, describe the visual feature "
    "and its location in words. Cite further pages or headings when needed for applicability. "
    "Omit unavailable evidence. A proposed relationship alone conveys no source authority."
)


def instructions():
    paragraphs = PROMPT_PATH.read_text().split("\n\n")
    if not paragraphs[10].startswith("Locate supporting evidence independently"):
        raise ValueError("Unexpected production-derived evidence paragraph")
    paragraphs[10] = EVIDENCE_PARAGRAPH
    return "\n\n".join(paragraphs)


class TextLocator(Contract):
    page: int = Field(ge=1)
    anchor: str = Field(min_length=1, max_length=350)
    source_expression: str | None = Field(max_length=350)
    context: str | None = Field(max_length=350)

    @field_validator("anchor", "source_expression", "context")
    @classmethod
    def nonblank(cls, value):
        if value is not None and not value.strip():
            raise ValueError("Evidence text must be nonblank")
        return value

    @field_validator("anchor")
    @classmethod
    def specific_anchor(cls, value):
        from .attribute_trial_admission import Citation

        return Citation.specific_anchor(value)


class TextInput(ProviderCalculationInput):
    evidence: tuple[TextLocator, ...] = Field(max_length=MAX_CITATIONS)


class TextAssertion(MultiPageAssertion):
    evidence: tuple[TextLocator, ...] = Field(max_length=MAX_CITATIONS)
    inputs: tuple[TextInput, ...] = Field(max_length=8)


class TextResponse(MultiPageResponse):
    assertions: tuple[TextAssertion, ...] = Field(max_length=MAX_ATTRIBUTE_ASSERTIONS)


def provider_schema():
    return structured_schema(TextResponse.model_json_schema(), attribute_constraints=True)


def _locations(raw, pages, path):
    bindings = []
    for index, item in enumerate(raw):
        try:
            location = TextLocator.model_validate(item)
        except ValidationError:
            status = "invalid_text_locator"
            reported = None
        else:
            status = "text_pending" if location.page in pages else "page_out_of_scope"
            reported = location.model_dump(mode="json")
        bindings.append(
            {
                "path": [*path, index],
                "page": reported["page"] if reported else None,
                "reported": reported,
                "status": status,
            }
        )
    return [None] * len(raw), bindings


def _project(raw, pages):
    if not isinstance(raw, dict):
        return raw, []
    row = dict(raw)
    bindings = []
    if isinstance(row.get("evidence"), list):
        row["evidence"], bindings = _locations(row["evidence"], pages, ("evidence",))
    if isinstance(row.get("inputs"), list):
        inputs = []
        for index, item in enumerate(row["inputs"]):
            if isinstance(item, dict) and isinstance(item.get("evidence"), list):
                locations, input_bindings = _locations(
                    item["evidence"], pages, ("inputs", index, "evidence")
                )
                bindings.extend(input_bindings)
                item = item | {"evidence": locations}
            inputs.append(item)
        row["inputs"] = inputs
    return row, bindings


def admit_output(raw, occurrence, pages):
    return _admit_output(raw, occurrence, pages, _project, {"text_pending"})


admit_response = partial(admit_provider_response, output_admission=admit_output)
