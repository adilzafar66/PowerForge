"""Local PDF renditions, exact Responses bodies, and bounded request estimates."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from math import ceil
from pathlib import Path

import pymupdf
from PIL import Image, features

from powerforge_extraction.identities import canonical_json, identity_hash

from .contracts import (
    AttributeConsolidation,
    AttributePageAnalysis,
    DocumentConsolidation,
    EvidencePageAnalysis,
    PageAnalysis,
    provider_schema,
)
from .registry_guidance import registry_guidance

PROMPTS = Path(__file__).parent / "prompts"
PAGE_ANALYSIS = "page_analysis"
DOCUMENT_CONSOLIDATION = "document_consolidation"
MODELS = {PAGE_ANALYSIS: PageAnalysis, DOCUMENT_CONSOLIDATION: DocumentConsolidation}
ATTRIBUTE_MODELS = {
    PAGE_ANALYSIS: AttributePageAnalysis,
    DOCUMENT_CONSOLIDATION: AttributeConsolidation,
}


def models_for(attribute_routing: bool, evidence_routing: bool = False):
    if evidence_routing:
        return MODELS | {PAGE_ANALYSIS: EvidencePageAnalysis}
    return ATTRIBUTE_MODELS if attribute_routing else MODELS


def prompt_path(stage: str, attribute_routing: bool, evidence_routing: bool = False) -> Path:
    suffix = "_evidence" if evidence_routing else "_attributes" if attribute_routing else ""
    return PROMPTS / f"{stage}{suffix}.txt"


def request_instructions(stage: str, profile: Profile) -> str:
    prompt = prompt_path(stage, profile.attribute_routing, profile.evidence_routing)
    text = prompt.read_text().rstrip("\n")
    return (
        text + "\n\n" + registry_guidance()
        if (profile.evidence_routing and stage == PAGE_ANALYSIS)
        else text
    )


@dataclass(frozen=True)
class Profile:
    model: str = "gpt-5.4-mini-2026-03-17"
    detail: str = "high"
    long_edge: int = 1200
    analysis_reasoning: str = "none"
    consolidation_reasoning: str = "low"
    page_batch: int = 20
    window_pages: int = 120
    body_bytes: int = 8 * 1024**2
    analysis_input: int = 32_000
    consolidation_input: int = 16_000
    analysis_output: int = 4096
    consolidation_output: int = 6144
    per_document: int = 2
    global_slots: int = 4
    timeout_seconds: int = 120
    input_usd_per_million: float = 0.75
    output_usd_per_million: float = 4.50
    max_pdf_bytes: int = 250 * 1024**2
    attribute_routing: bool = False
    attribute_reduction_input: int = 22_000
    evidence_routing: bool = False

    def __post_init__(self):
        if self.detail != "high" or not 1 <= self.long_edge <= 1200:
            raise ValueError("Image token estimate is pinned to high detail at at most 1200 px")
        if not 1 <= self.page_batch <= 20 or not 1 <= self.window_pages <= 120:
            raise ValueError("Page or window limit exceeds the experiment contract")
        if not 1 <= self.per_document <= self.global_slots:
            raise ValueError("Invalid slot configuration")
        if self.attribute_routing and self.evidence_routing:
            raise ValueError("Select a single experimental profile")

    def material(self):
        settings = asdict(self)
        if not self.evidence_routing:
            del settings["evidence_routing"]
        if not self.attribute_routing:
            # Keep historical profile and request identities byte-for-byte reproducible.
            del settings["attribute_routing"]
            if not self.evidence_routing:
                del settings["attribute_reduction_input"]
        return {
            **settings,
            "renderer": {
                "pymupdf": pymupdf.VersionBind,
                "pillow": Image.__version__,
                "webp": features.version("webp"),
                "color": "RGB",
                "alpha": False,
                "annotations": True,
                "format": "lossless_webp",
            },
            "contracts": {
                stage: {
                    "prompt_sha256": (
                        sha(request_instructions(stage, self).encode())
                        if self.evidence_routing
                        else sha(prompt_path(stage, self.attribute_routing).read_bytes())
                    ),
                    "schema_sha256": identity_hash(provider_schema(schema)),
                }
                for stage, schema in models_for(
                    self.attribute_routing, self.evidence_routing
                ).items()
            },
        }


def evidence_profile() -> Profile:
    return Profile(evidence_routing=True, page_batch=18, analysis_output=6144)


@dataclass(frozen=True)
class RenderedPage:
    page: int
    data: bytes
    image_tokens: int
    provenance: dict


@dataclass(frozen=True)
class UnavailablePage:
    page: int
    reason: str


@dataclass(frozen=True)
class Request:
    stage: str
    pages: tuple[int, ...]
    identity: str
    body_sha256: str
    body: bytes
    image_tokens: int
    estimated_input: int
    output_cap: int
    rendition: tuple[dict, ...]
    upstream: tuple[str, ...]
    attribute_routing: bool = False
    evidence_routing: bool = False

    def summary(self) -> dict:
        return {
            "stage": self.stage,
            "pages": self.pages,
            "identity": self.identity,
            "body_sha256": self.body_sha256,
            "bytes": len(self.body),
            "image_tokens": self.image_tokens,
            "estimated_input_tokens": self.estimated_input,
            "max_output_tokens": self.output_cap,
            "renditions": self.rendition,
            "upstream": self.upstream,
        }


class RequestLimit(ValueError):
    pass


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_bytes(path: Path, profile: Profile) -> bytes:
    with path.open("rb") as stream:
        content = stream.read(profile.max_pdf_bytes + 1)
    if len(content) > profile.max_pdf_bytes:
        raise ValueError("Source exceeds the local PDF byte bound")
    return content


def render_pages(pdf: pymupdf.Document, profile: Profile) -> Iterator:
    if not features.check("webp"):
        raise ValueError("The local Pillow build cannot write WebP")
    for index in range(len(pdf)):
        ordinal = index + 1
        try:
            page = pdf[index]
            scale = profile.long_edge / max(page.rect.width, page.rect.height)
            raster = page.get_pixmap(
                matrix=pymupdf.Matrix(scale, scale),
                colorspace=pymupdf.csRGB,
                annots=True,
                alpha=False,
            )
            if max(raster.width, raster.height) > profile.long_edge:
                # Page origins can introduce a pixel of padding when MuPDF rounds the bounds.
                scale *= (profile.long_edge - 1) / max(raster.width, raster.height)
                raster = page.get_pixmap(
                    matrix=pymupdf.Matrix(scale, scale),
                    colorspace=pymupdf.csRGB,
                    annots=True,
                    alpha=False,
                )
            with Image.frombytes("RGB", (raster.width, raster.height), raster.samples) as image:
                buffer = io.BytesIO()
                image.save(buffer, format="WEBP", lossless=True)
            data = buffer.getvalue()
            patches = ceil(raster.width / 32) * ceil(raster.height / 32)
            provenance = {
                "page": ordinal,
                "image_sha256": sha(data),
                "width": raster.width,
                "height": raster.height,
                "source_cropbox": list(page.cropbox),
                "pdf_rotation": page.rotation,
                "source_to_display": list(page.rotation_matrix),
                "display_to_raster_scale": scale,
                "raster_origin": [raster.x, raster.y],
            }
        except (RuntimeError, ValueError, OSError, ZeroDivisionError) as exc:
            yield UnavailablePage(ordinal, f"render_failed:{type(exc).__name__}")
        else:
            yield RenderedPage(ordinal, data, ceil(patches * 1.2), provenance)


def estimate_text(data: bytes) -> int:
    """Use a conservative estimate for text/JSON, with no network tokenizer dependency."""
    ascii_bytes = sum(char < 128 for char in data)
    return ceil(ascii_bytes / 2) + len(data) - ascii_bytes + 256


def analysis_request(
    source: str, images: list[RenderedPage], profile: Profile, material: dict
) -> Request:
    if not 1 <= len(images) <= profile.page_batch:
        raise RequestLimit("Page Analysis page count")
    if sum(4 * ceil(len(item.data) / 3) for item in images) > profile.body_bytes:
        raise RequestLimit("Page Analysis encoded image bytes")
    numbers = tuple(item.page for item in images)
    if numbers != tuple(range(numbers[0], numbers[-1] + 1)):
        raise ValueError("Page Analysis batch must be contiguous")
    content = []
    for item in images:
        content.extend(
            (
                {"type": "input_text", "text": f"PDF page {item.page}"},
                {
                    "type": "input_image",
                    "detail": profile.detail,
                    "image_url": "data:image/webp;base64," + base64.b64encode(item.data).decode(),
                },
            )
        )
    return build_request(
        source,
        PAGE_ANALYSIS,
        numbers,
        content,
        profile,
        material,
        image_tokens=sum(item.image_tokens for item in images),
        rendition=tuple(item.provenance for item in images),
    )


def consolidation_request(
    source: str,
    pages: tuple[int, ...],
    context: dict,
    upstream: tuple[str, ...],
    profile: Profile,
    material: dict,
    *,
    final_reduction: bool = False,
) -> Request:
    return build_request(
        source,
        DOCUMENT_CONSOLIDATION,
        pages,
        [{"type": "input_text", "text": canonical_json(context)}],
        profile,
        material,
        upstream=upstream,
        input_limit=(
            profile.attribute_reduction_input
            if (profile.attribute_routing or profile.evidence_routing) and final_reduction
            else None
        ),
    )


def build_request(
    source: str,
    stage: str,
    pages: tuple[int, ...],
    content: list[dict],
    profile: Profile,
    material: dict,
    *,
    image_tokens: int = 0,
    rendition: tuple[dict, ...] = (),
    upstream: tuple[str, ...] = (),
    input_limit: int | None = None,
) -> Request:
    analysis = stage == PAGE_ANALYSIS
    input_cap = profile.analysis_input if analysis else profile.consolidation_input
    if input_limit is not None:
        input_cap = input_limit
    output_cap = profile.analysis_output if analysis else profile.consolidation_output
    body = {
        "model": profile.model,
        "instructions": request_instructions(stage, profile),
        "input": [{"role": "user", "content": content}],
        "text": {
            "format": {
                "type": "json_schema",
                "name": stage,
                "strict": True,
                "schema": provider_schema(
                    models_for(profile.attribute_routing, profile.evidence_routing)[stage]
                ),
            }
        },
        "max_output_tokens": output_cap,
        "reasoning": {
            "effort": (profile.analysis_reasoning if analysis else profile.consolidation_reasoning)
        },
        "service_tier": "default",
        "store": False,
    }
    wire = canonical_json(body).encode()
    if len(wire) > profile.body_bytes:
        raise RequestLimit("JSON body bytes")
    visible_text = "\n".join(
        [
            body["instructions"],
            canonical_json(body["text"]),
            *(item["text"] for item in content if item["type"] == "input_text"),
        ]
    )
    estimate = estimate_text(visible_text.encode()) + image_tokens
    if estimate > input_cap:
        raise RequestLimit("Estimated input tokens")
    digest = sha(wire)
    identity = identity_hash(
        {
            "stage": stage,
            "source_sha256": source,
            "pages": pages,
            "profile": material,
            "body_sha256": digest,
            "renditions": rendition,
            "upstream": upstream,
        }
    )
    return Request(
        stage,
        pages,
        identity,
        digest,
        wire,
        image_tokens,
        estimate,
        output_cap,
        rendition,
        upstream,
        attribute_routing=profile.attribute_routing,
        evidence_routing=profile.evidence_routing,
    )


def analysis_batches(
    pages: Iterable[RenderedPage | UnavailablePage], source: str, profile: Profile, material: dict
) -> Iterator[Request | UnavailablePage]:
    def fit(items: list[RenderedPage]):
        try:
            yield analysis_request(source, items, profile, material)
        except RequestLimit:
            if len(items) == 1:
                yield UnavailablePage(items[0].page, "page_analysis_input_limit")
                return
            pivot = len(items) // 2
            yield from fit(items[:pivot])
            yield from fit(items[pivot:])

    batch = []
    # Include row/output headroom even when a caller chooses a smaller output cap.
    limit = min(profile.page_batch, max(1, (profile.analysis_output - 256) // 190))
    for page in pages:
        if isinstance(page, UnavailablePage):
            if batch:
                yield from fit(batch)
                batch = []
            yield page
            continue
        batch.append(page)
        if len(batch) == limit:
            yield from fit(batch)
            batch = []
    if batch:
        yield from fit(batch)


def reserve_usd(input_tokens: int, output_cap: int, profile: Profile) -> float:
    return (
        input_tokens * profile.input_usd_per_million + output_cap * profile.output_usd_per_million
    ) / 1_000_000


def sample_context(request: Request) -> dict:
    """Make an inspectable annotated view without redistributing image data."""
    body = json.loads(request.body)
    for part in body["input"][0]["content"]:
        if part["type"] == "input_image":
            part["image_url"] = "data:image/webp;base64,<lossless page bytes>"
    return body
