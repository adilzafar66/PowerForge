"""Build and admit whole-document review requests offline. This module has no API transport."""

import argparse
import base64
import io
import json
import os
from dataclasses import asdict, dataclass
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
MINI = "gpt-5.4-mini-2026-03-17"
REPRESENTATIONS = ("hybrid", "images", "text", "pdf")
IMAGE_LIMIT = 1500
BODY_LIMIT = 512_000_000
FILE_LIMIT = 50_000_000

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
        if self.model not in (ASTRA, MINI) or self.reasoning not in ("high", "xhigh"):
            raise ValueError("Unknown direct-review model or reasoning profile")
        if not 1 <= self.long_edge <= 6000 or not 1 <= self.output_limit <= 128_000:
            raise ValueError("Invalid image dimension or output bound")
        if not 1 <= self.reservation_input_limit <= self.input_limit:
            raise ValueError("Input reservation exceeds the model capacity")

    @property
    def context_limit(self):
        return 1_050_000 if self.model == ASTRA else 400_000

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
        return 30_000 if self.model == ASTRA else 10_000

    def cost(self, input_tokens, output_tokens):
        rates = (
            (0.75, 4.50)
            if self.model == MINI
            else ((16, 60) if input_tokens > 272_000 else (8, 40))
        )
        return round((input_tokens * rates[0] + output_tokens * rates[1]) / 1_000_000, 6)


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
    if patches > profile.patch_limit:
        raise ValueError("A complete page exceeds the original-detail patch limit")
    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    stream = io.BytesIO()
    image.save(stream, format="WEBP", lossless=True)
    return stream.getvalue(), pixmap.width, pixmap.height, ceil(patches * 1.2)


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
        **({"prompt_cache_options": {"mode": "explicit"}} if profile.model == ASTRA else {}),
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
    image_tokens = sum(page.get("estimated_image_tokens", 0) for page in pages)
    estimated_input = None if profile.representation == "pdf" else estimated_text + image_tokens
    fit = None if estimated_input is None else estimated_input <= profile.context_gate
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
    preflight.add_argument("--model", choices=(ASTRA, MINI), default=ASTRA)
    preflight.add_argument("--representation", choices=REPRESENTATIONS, default="hybrid")
    preflight.add_argument("--long-edge", type=int)
    replay = modes.add_parser("admit")
    replay.add_argument("preflight", type=Path)
    replay.add_argument("receipt", type=Path)
    replay.add_argument("directory", type=Path)
    args = parser.parse_args()
    directory = private_destination(args.directory)
    if args.mode == "preflight":
        mini = args.model == MINI
        profile = ReviewProfile(
            model=args.model,
            representation=args.representation,
            long_edge=args.long_edge if args.long_edge is not None else 1500 if mini else 2688,
            reservation_input_limit=360_000 if mini else 900_000,
        )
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
