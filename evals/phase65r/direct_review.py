"""Build and admit whole-document review requests offline. This module has no API transport."""

import argparse
import base64
import io
import json
import os
from dataclasses import asdict, dataclass
from decimal import Decimal
from functools import cache
from math import ceil, isfinite
from pathlib import Path
from typing import Literal

import pymupdf
from PIL import Image
from pydantic import ValidationError

from powerforge_engineering_model.registry import list_equipment_definitions
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.stage_contracts import equipment_catalog

from .direct_review_contract import DirectReview, verify_review
from .ledger import locked_run, publish, read_json, unique_keys
from .requests import estimate_text, sha

PRIVATE_ROOT = Path(__file__).resolve().parent / "private"
PROMPT = Path(__file__).with_name("prompts") / "direct_engineering_review.txt"
REVIEW_SCHEMA_NAME = "direct_engineering_review"
ASTRA = "gpt-6.3-astra"
LUNA = "gpt-6-luna"
MINI = "gpt-5.4-mini-2026-03-17"
MODELS = (LUNA, ASTRA, MINI)
REPRESENTATIONS = ("hybrid", "images", "text", "pdf")
IMAGE_LIMIT = 1500
BODY_LIMIT = 512_000_000
FILE_LIMIT = 50_000_000
LONG_CONTEXT_THRESHOLD = 272_000
LUNA_SPENDING_CEILING = Decimal("0.25")
LUNA_OUTPUT_LIMIT = 32_768
LUNA_RESERVATION_INPUT_LIMIT = 1_050_000 - LUNA_OUTPUT_LIMIT


@dataclass(frozen=True)
class TokenRates:
    input: float
    output: float
    cached_input: float
    cache_write_30m: float
    cache_write_12h: float


# USD per million, Standard. The long rate applies to the full request.
STANDARD_RATES = {
    LUNA: (TokenRates(0.10, 0.50, 0.01, 0.125, 0.25), TokenRates(0.20, 0.75, 0.02, 0.25, 0.50)),
    ASTRA: (TokenRates(8, 40, 0.40, 10, 20), TokenRates(16, 60, 0.80, 20, 40)),
    MINI: (TokenRates(0.75, 4.50, 0.075, 0.75, 0.75),),
}

USER_TASK = (
    "Review the complete document and return the engineering review proposal in the requested "
    "structured format. Cite original one-based PDF positions, not drawing or printed page numbers."
)


@dataclass(frozen=True)
class ReviewProfile:
    model: str = ASTRA
    representation: Literal["hybrid", "images", "text", "pdf"] = "hybrid"
    long_edge: int = 2688
    reasoning: str = "high"
    output_limit: int = 32768
    reservation_input_limit: int = 900_000

    def __post_init__(self):
        if self.representation not in REPRESENTATIONS:
            raise ValueError("Unknown document representation")
        if self.model not in MODELS or self.reasoning not in ("high", "xhigh"):
            raise ValueError("Unknown direct-review model or reasoning profile")
        if not 1 <= self.long_edge <= 6000 or not 1 <= self.output_limit <= 128_000:
            raise ValueError("Invalid image dimension or output bound")
        if not 1 <= self.reservation_input_limit <= self.input_limit:
            raise ValueError("Input reservation exceeds the model capacity")

    @property
    def context_limit(self):
        return 400_000 if self.model == MINI else 1_050_000

    @property
    def input_limit(self):
        return 922_000 if self.model == ASTRA else self.context_limit - self.output_limit

    @property
    def context_gate(self):
        return min(
            self.input_limit, self.context_limit - self.output_limit, self.reservation_input_limit
        )

    @property
    def patch_limit(self):
        # The vision guide does not publish a GPT-6 Luna model-specific limit.
        return {ASTRA: 30_000, MINI: 10_000, LUNA: None}[self.model]

    @property
    def image_token_multiplier(self):
        return {ASTRA: 1.2, MINI: 1.2, LUNA: None}[self.model]

    def pricing_tier(self, input_tokens):
        if self.model == MINI:
            return "standard"
        return "long" if input_tokens > LONG_CONTEXT_THRESHOLD else "short"

    def cost(
        self,
        input_tokens,
        output_tokens,
        *,
        cached_input=0,
        cache_write_30m=0,
        cache_write_12h=0,
    ):
        counts = (input_tokens, output_tokens, cached_input, cache_write_30m, cache_write_12h)
        if any(type(count) is not int or count < 0 for count in counts):
            raise ValueError("Token counts must be nonnegative integers")
        uncached = input_tokens - cached_input - cache_write_30m - cache_write_12h
        if uncached < 0:
            raise ValueError("Cache token counts exceed total input")
        rates = STANDARD_RATES[self.model][int(self.pricing_tier(input_tokens) == "long")]
        usd = (
            sum(
                count * Decimal(str(rate))
                for count, rate in zip(
                    (uncached, output_tokens, cached_input, cache_write_30m, cache_write_12h),
                    (
                        rates.input,
                        rates.output,
                        rates.cached_input,
                        rates.cache_write_30m,
                        rates.cache_write_12h,
                    ),
                    strict=True,
                )
            )
            / 1_000_000
        )
        return float(usd) if self.model == LUNA else round(float(usd), 6)


def preflight_profile(model=LUNA, representation="hybrid", long_edge=None):
    """The CLI prefers Luna while the archived model defaults remain reproducible."""
    edge, reservation = {
        LUNA: (1152, LUNA_RESERVATION_INPUT_LIMIT),
        ASTRA: (2688, 900_000),
        MINI: (1500, 360_000),
    }[model]
    return ReviewProfile(
        model=model,
        representation=representation,
        long_edge=edge if long_edge is None else long_edge,
        reservation_input_limit=reservation,
    )


@cache
def registry_guide():
    descriptions = {model.key: model.description for model in equipment_catalog()}
    return [
        {
            "type": definition.key.value,
            "description": descriptions[definition.key],
            "attributes": [field.key for field in definition.attributes],
        }
        for definition in list_equipment_definitions()
    ]


@cache
def review_schema():
    return DirectReview.model_json_schema()


def inline(mime, data):
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def render(page, profile):
    scale = profile.long_edge / max(page.rect.width, page.rect.height)
    pixmap = page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False, annots=True
    )
    patches = ceil(pixmap.width / 32) * ceil(pixmap.height / 32)
    if profile.patch_limit is not None and patches > profile.patch_limit:
        raise ValueError("A complete page exceeds the original-detail patch limit")
    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    stream = io.BytesIO()
    image.save(stream, format="WEBP", lossless=True)
    tokens = (
        ceil(patches * profile.image_token_multiplier)
        if profile.image_token_multiplier is not None
        else None
    )
    return stream.getvalue(), pixmap.width, pixmap.height, tokens


def document_content(pdf_bytes, profile):
    representation = profile.representation
    images = representation in {"images", "hybrid"}
    text = representation in {"text", "hybrid"}
    direction = {
        "images": "Each numbered heading identifies the lossless page image immediately after it.",
        "hybrid": "Each numbered block gives native text followed by its lossless page image.",
        "text": "Each numbered block gives native PDF text only. Visual marks can be unavailable.",
        "pdf": "The inline file contains the complete PDF. Number pages from 1 in file order.",
    }[representation]
    content = [{"type": "input_text", "text": f"{USER_TASK}\n\n{direction}"}]
    pages = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as document:
        if not len(document) or document.needs_pass:
            raise ValueError("Expected a complete, nonempty readable PDF")
        if images and len(document) > IMAGE_LIMIT:
            raise ValueError("Complete document exceeds the image count limit")
        for ordinal, page in enumerate(document, 1):
            # Source order avoids view-dependent padding on densely drawn sheets.
            native = page.get_text("text", sort=False)
            encoded_text = native.encode()
            entry = {
                "page": ordinal,
                "rotation": page.rotation,
                "native_text_bytes": len(encoded_text),
                "native_text_empty": not native.strip(),
                "native_text_sha256": sha(encoded_text),
            }
            if text or images:
                block = f"Original PDF page {ordinal} of {len(document)}."
                if text:
                    block += "\nNative PDF text follows:\n" + native
                content.append({"type": "input_text", "text": block})
            if images:
                image, width, height, tokens = render(page, profile)
                content.append(
                    {
                        "type": "input_image",
                        "image_url": inline("image/webp", image),
                        "detail": "original",
                    }
                )
                entry.update(
                    width=width,
                    height=height,
                    image_sha256=sha(image),
                    image_bytes=len(image),
                    estimated_image_tokens=tokens,
                )
                if profile.model == LUNA:
                    entry["reference_32px_patches"] = ceil(width / 32) * ceil(height / 32)
            pages.append(entry)
    if representation == "pdf":
        if len(pdf_bytes) >= FILE_LIMIT:
            raise ValueError("Complete PDF exceeds the inline file size limit")
        content.append(
            {
                "type": "input_file",
                "filename": "document.pdf",
                "detail": "high",
                "file_data": inline("application/pdf", pdf_bytes),
            }
        )
    return content, pages


def luna_estimates(profile, content, pages, instructions, response_format, text_tokens):
    """Keep unknown vision accounting separate from illustrative cost scenarios."""
    native = b"".join(
        part["text"].partition("\nNative PDF text follows:\n")[2].encode()
        for part in content
        if part["type"] == "input_text"
    )
    # estimate_text adds one 256-token margin. Put that margin in framing only.
    native_tokens, instructions_tokens, schema_tokens = (
        estimate_text(data) - estimate_text(b"")
        for data in (native, instructions.encode(), canonical_json(response_format).encode())
    )
    reference_patches = [
        page["reference_32px_patches"] for page in pages if "reference_32px_patches" in page
    ]
    scenarios = []
    for factor in (1, 2) if reference_patches else ():
        image = sum(ceil(patches * factor) for patches in reference_patches)
        total = text_tokens + image
        scenarios.append(
            {
                "hypothetical_tokens_per_reference_patch": factor,
                "image_tokens": image,
                "input_tokens": total,
                "pricing_tier": profile.pricing_tier(total),
                "fits_model_context_reservation": total <= profile.context_gate,
                "cost_at_output_cap_usd": profile.cost(total, profile.output_limit),
            }
        )
    reserved = profile.cost(profile.context_gate, profile.output_limit)
    return {
        "max_output_tokens": profile.output_limit,
        "estimated_native_text_tokens": native_tokens if profile.representation != "pdf" else None,
        "estimated_instruction_tokens": instructions_tokens,
        "estimated_schema_and_format_tokens": schema_tokens,
        "estimated_text_framing_tokens": (
            text_tokens - native_tokens - instructions_tokens - schema_tokens
        ),
        "long_context_threshold_input_tokens": LONG_CONTEXT_THRESHOLD,
        "short_tier_image_token_allowance_using_text_estimate": (
            LONG_CONTEXT_THRESHOLD - text_tokens if reference_patches else None
        ),
        "reference_grid_32px_patch_count": sum(reference_patches) if reference_patches else None,
        "requested_image_detail": "original" if reference_patches else None,
        "image_accounting_verified": False if reference_patches else None,
        "vision_sensitivity_scenarios": scenarios,
        "proposed_spending_ceiling_usd": float(LUNA_SPENDING_CEILING),
        "reservation_fits_spending_ceiling": Decimal(str(reserved)) <= LUNA_SPENDING_CEILING,
    }


def build_preflight(pdf_path, profile):
    """Return the exact single request (or a blocked capacity record), with no benchmark input."""
    pdf = pdf_path.read_bytes()
    content, pages = document_content(pdf, profile)
    instructions = (
        PROMPT.read_text().rstrip("\n")
        + "\n\nRegistry guidance:\n"
        + canonical_json(registry_guide())
    )
    schema = review_schema()
    body = {
        "model": profile.model,
        "reasoning": {"effort": profile.reasoning},
        "instructions": instructions,
        "input": [{"role": "user", "content": content}],
        "text": {
            "format": {
                "type": "json_schema",
                "name": REVIEW_SCHEMA_NAME,
                "strict": True,
                "schema": schema,
            }
        },
        "max_output_tokens": profile.output_limit,
        "store": False,
        "truncation": "disabled",
        "service_tier": "default",
        **(
            {"prompt_cache_options": {"mode": "explicit"}} if profile.model in (ASTRA, LUNA) else {}
        ),
    }
    wire = canonical_json(body).encode()
    if len(wire) > BODY_LIMIT:
        raise ValueError("Complete document exceeds the request payload limit")
    visible = "\n".join(
        [
            instructions,
            canonical_json(body["text"]),
            *(part["text"] for part in content if part["type"] == "input_text"),
        ]
    )
    estimated_text = estimate_text(visible.encode()) + 32 * len(content)
    image_estimates = [page.get("estimated_image_tokens", 0) for page in pages]
    image_tokens = None if None in image_estimates else sum(image_estimates)
    estimated_input = (
        None
        if profile.representation == "pdf" or image_tokens is None
        else estimated_text + image_tokens
    )
    fit = (
        False
        if estimated_text > profile.context_gate
        else None
        if estimated_input is None
        else estimated_input <= profile.context_gate
    )
    binding = {
        "source_sha256": sha(pdf),
        "source_bytes": len(pdf),
        "page_count": len(pages),
        "body_sha256": sha(wire),
        "profile": asdict(profile),
        "pages": pages,
    }
    return wire, binding | {
        "request_identity": identity_hash(binding),
        "exact_body_bytes": len(wire),
        "estimated_input_tokens": estimated_input,
        "estimated_image_tokens": image_tokens if profile.representation != "pdf" else None,
        "estimated_text_and_framing_tokens": estimated_text,
        "fits_estimated_context": fit,
        "context_gate": profile.context_gate,
        "estimated_cost_at_output_cap_usd": (
            profile.cost(estimated_input, profile.output_limit)
            if estimated_input is not None
            else None
        ),
        "reservation_at_caps_usd": profile.cost(profile.context_gate, profile.output_limit),
        "system_instruction_sha256": sha(instructions.encode()),
        "schema_identity": identity_hash(schema),
        **(
            luna_estimates(profile, content, pages, instructions, body["text"], estimated_text)
            if profile.model == LUNA
            else {}
        ),
    }


def verify_preflight(directory):
    manifest = read_json(directory / "manifest.json")
    wire = (directory / "request.json").read_bytes()
    fields = ("source_sha256", "source_bytes", "page_count", "body_sha256", "profile", "pages")
    binding = {key: manifest[key] for key in fields}
    if (
        sha(wire) != binding["body_sha256"]
        or identity_hash(binding) != manifest["request_identity"]
    ):
        raise ValueError("Whole-document request binding mismatch")
    if [page["page"] for page in manifest["pages"]] != list(range(1, manifest["page_count"] + 1)):
        raise ValueError("Original PDF page index is incomplete")
    return manifest


def admit_response(manifest, receipt):
    """Admit a locally recorded provider envelope bound to the preflight request."""
    request_id = manifest["request_identity"]
    if receipt is None:
        return {"request_identity": request_id, "status": "missing", "proposal": None}
    if receipt["request_identity"] != request_id:
        raise ValueError("Response receipt is for a different request")
    raw = receipt["response"]
    if not isinstance(raw, dict):
        raise ValueError("Expected a recorded provider response object")
    latency = receipt.get("latency_ms")
    if latency is not None and (
        type(latency) not in (int, float) or not isfinite(latency) or latency < 0
    ):
        raise ValueError("Invalid recorded latency")
    status = raw.get("status")
    type_approved = raw.get("model") == manifest["profile"]["model"]
    proposal = None
    problem = None
    if status == "completed" and type_approved:
        try:
            parts = [
                part
                for item in raw.get("output", [])
                if item["type"] == "message"
                for part in item["content"]
            ]
            texts = [part.get("text") for part in parts if part["type"] == "output_text"]
            if any(part["type"] == "refusal" for part in parts):
                status = "refused"
            else:
                if len(texts) != 1 or not isinstance(texts[0], str):
                    raise ValueError("Expected one structured review response")
                result = DirectReview.model_validate(
                    json.loads(texts[0], object_pairs_hook=unique_keys)
                )
                verify_review(result, manifest["page_count"])
                proposal = result.model_dump()
        except ValidationError as exc:
            status = "invalid"
            problem = exc.errors(include_input=False, include_context=False, include_url=False)
        except (TypeError, KeyError):
            status, problem = "invalid", "Malformed response message or content"
        except ValueError as exc:
            status, problem = "invalid", str(exc)
    elif status == "completed":
        status, problem = "invalid", "Unexpected model"
    elif status not in {"incomplete", "failed", "cancelled", "refused"}:
        status = "unavailable"

    usage = raw["usage"] if isinstance(raw.get("usage"), dict) else {}
    token_fields = (usage.get("input_tokens"), usage.get("output_tokens"))
    cost = None
    if type_approved and all(type(n) is int and n >= 0 for n in token_fields):
        cost = ReviewProfile(**manifest["profile"]).cost(*token_fields)
    return {
        "request_identity": request_id,
        "status": status,
        "problem": problem,
        "incomplete_details": raw.get("incomplete_details"),
        "provider_model": raw.get("model"),
        "usage": usage,
        "uncached_cost_estimate_usd": cost,
        "latency_ms": latency,
        "proposal": proposal,
    }


def private_destination(path):
    target = path.resolve()
    if PRIVATE_ROOT not in target.parents:
        raise ValueError("Choose an output under the restricted Phase 6.5R private directory")
    return target


def save_preflight(pdf, directory, profile):
    wire, manifest = build_preflight(pdf, profile)
    with locked_run(directory):
        if any(item.name != ".lock" for item in directory.iterdir()):
            raise ValueError("Preflight directory already contains artifacts")
        body = json.loads(wire)
        (directory / "request.json").write_bytes(wire)
        (directory / "instructions.txt").write_text(body["instructions"])
        (directory / "user-instructions.txt").write_text(body["input"][0]["content"][0]["text"])
        publish(directory / "registry-guidance.json", registry_guide())
        publish(directory / "response.schema.json", review_schema())
        publish(directory / "manifest.json", manifest)
    return manifest


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    preflight = modes.add_parser("preflight")
    preflight.add_argument("pdf", type=Path)
    preflight.add_argument("directory", type=Path)
    preflight.add_argument("--model", choices=MODELS, default=LUNA)
    preflight.add_argument("--representation", choices=REPRESENTATIONS, default="hybrid")
    preflight.add_argument("--long-edge", type=int)
    replay = modes.add_parser("admit")
    replay.add_argument("preflight", type=Path)
    replay.add_argument("receipt", type=Path)
    replay.add_argument("directory", type=Path)
    args = parser.parse_args()
    directory = private_destination(args.directory)
    if args.mode == "preflight":
        profile = preflight_profile(args.model, args.representation, args.long_edge)
        manifest = save_preflight(args.pdf, directory, profile)
        print(
            f"Prepared {manifest['page_count']} complete PDF pages offline. "
            f"Estimated context fit: {manifest['fits_estimated_context']}."
        )
    else:
        manifest = verify_preflight(args.preflight)
        receipt = read_json(args.receipt)
        admission = admit_response(manifest, receipt)
        with locked_run(directory):
            if any(item.name != ".lock" for item in directory.iterdir()):
                raise ValueError("Admission directory already contains artifacts")
            publish(directory / "receipt.json", receipt)
            publish(directory / "admission.json", admission)
        print(f"Recorded engineering review status: {admission['status']}.")


if __name__ == "__main__":
    main()
