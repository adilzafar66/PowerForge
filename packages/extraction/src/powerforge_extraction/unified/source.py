"""Original-page inputs for the unified workflow. No storage or OCR dependencies."""

import base64
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO

import PIL
import pymupdf
from PIL import Image, ImageOps, features

from powerforge_extraction.identities import identity_hash

LONG_EDGE = 1152
REPRESENTATION = "numbered-native-text-lossless-webp-v1"
IMAGE_URL_PREFIX = "data:image/webp;base64,"


def image_part(url: str) -> dict[str, str]:
    return {"type": "input_image", "detail": "original", "image_url": url}


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def renderer_versions() -> dict[str, str | None]:
    return {
        "pymupdf": pymupdf.VersionBind,
        "mupdf": pymupdf.VersionFitz,
        "pillow": PIL.__version__,
        "webp": features.version("webp"),
    }


@dataclass(frozen=True, slots=True, kw_only=True)
class SourceBinding:
    project_id: str
    revision_id: str
    revision_document_id: str
    processing_run_id: str
    source_sha256: str
    page_ids: tuple[str, ...]

    def __post_init__(self):
        identifiers = (
            self.project_id,
            self.revision_id,
            self.revision_document_id,
            self.processing_run_id,
        )
        if any(not isinstance(value, str) or not value.strip() for value in identifiers):
            raise ValueError("Source requires complete project and processing bindings")
        if (
            not self.page_ids
            or not isinstance(self.page_ids, tuple)
            or any(not isinstance(value, str) or not value.strip() for value in self.page_ids)
            or len(set(self.page_ids)) != len(self.page_ids)
        ):
            raise ValueError("Source requires distinct original page IDs")
        if len(self.source_sha256) != 64 or any(
            character not in "0123456789abcdef" for character in self.source_sha256
        ):
            raise ValueError("Source requires an original byte digest")


@dataclass(frozen=True, slots=True)
class PreparedPage:
    number: int
    page_id: str
    document_page_count: int
    native_text: str
    webp: bytes
    width: int
    height: int
    rotation: int
    text_sha256: str
    image_sha256: str

    def text_part(self) -> dict[str, str]:
        return {
            "type": "input_text",
            "text": f"Original PDF page {self.number} of {self.document_page_count}.\n"
            f"Native PDF text follows:\n{self.native_text}",
        }

    def parts(self) -> tuple[dict[str, str], dict[str, str]]:
        if (
            digest(self.native_text.encode("utf-8")) != self.text_sha256
            or digest(self.webp) != self.image_sha256
        ):
            raise ValueError("Prepared source block digest differs")
        return (
            self.text_part(),
            image_part(IMAGE_URL_PREFIX + base64.b64encode(self.webp).decode("ascii")),
        )


def ordered_positions(count: int, selection: tuple[int, ...] | None) -> tuple[int, ...]:
    if selection is None:
        return tuple(range(1, count + 1))
    positions = tuple(selection)
    if (
        not positions
        or any(type(n) is not int or not 1 <= n <= count for n in positions)
        or positions != tuple(sorted(set(positions)))
    ):
        raise ValueError("Select distinct valid original positions in source order")
    return positions


@dataclass(frozen=True, slots=True)
class PreparedSource:
    binding: SourceBinding
    pages: tuple[PreparedPage, ...]
    format: str
    versions: tuple[tuple[str, str | None], ...]

    @property
    def document_page_count(self) -> int:
        return len(self.binding.page_ids)

    @property
    def identity(self) -> str:
        binding = self.binding
        return identity_hash(
            {
                "document": [binding.project_id, binding.revision_id, binding.revision_document_id],
                "processing_run": binding.processing_run_id,
                "original": binding.source_sha256,
                "page_ids": binding.page_ids,
                "format": self.format,
                "representation": REPRESENTATION,
                "renderer": dict(self.versions),
            }
        )

    def select(self, numbers: tuple[int, ...]) -> tuple[PreparedPage, ...]:
        positions = ordered_positions(self.document_page_count, numbers)
        by_number = {page.number: page for page in self.pages}
        if (
            len(by_number) != len(self.pages)
            or tuple(by_number) != tuple(sorted(by_number))
            or not all(n in by_number for n in positions)
        ):
            raise ValueError("Requested original pages are not prepared in source order")
        selected = tuple(by_number[n] for n in positions)
        if any(
            page.page_id != self.binding.page_ids[page.number - 1]
            or page.document_page_count != self.document_page_count
            for page in selected
        ):
            raise ValueError("Prepared pages differ from original membership")
        return selected


def _encode(image: Image.Image) -> bytes:
    with BytesIO() as buffer:
        image.save(buffer, format="WEBP", lossless=True)
        return buffer.getvalue()


def _pdf_pages(raw: bytes, count: int, positions: tuple[int, ...]):
    try:
        document = pymupdf.open(stream=raw, filetype="pdf")
    except (RuntimeError, ValueError):
        raise ValueError("Original PDF is unreadable") from None
    with document:
        if not document.is_pdf or document.needs_pass or document.page_count != count:
            raise ValueError("PDF does not match the readable original page membership")
        for number in positions:
            page = document[number - 1]
            scale = LONG_EDGE / max(page.rect.width, page.rect.height)
            pixmap = page.get_pixmap(
                matrix=pymupdf.Matrix(scale, scale),
                colorspace=pymupdf.csRGB,
                alpha=False,
                annots=True,
            )
            text = page.get_text("text", sort=False)
            yield (
                text,
                Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples),
                (page.rotation),
            )


_IMAGE_FORMATS = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "tif": "TIFF", "tiff": "TIFF"}


def _image_pages(raw: bytes, format_name: str, count: int, positions: tuple[int, ...]):
    with Image.open(BytesIO(raw), formats=[_IMAGE_FORMATS[format_name]]) as original:
        if original.n_frames != count:
            raise ValueError("Image source does not match original frame membership")
        for number in positions:
            original.seek(number - 1)
            angle = {3: 180, 6: 90, 8: 270}.get(original.getexif().get(274), 0)
            oriented = ImageOps.exif_transpose(original).convert("RGBA")
            scale = LONG_EDGE / max(oriented.size)
            size = tuple(max(1, round(dimension * scale)) for dimension in oriented.size)
            oriented = oriented.resize(size, Image.Resampling.LANCZOS)
            rgb = Image.new("RGB", size, "white")
            rgb.paste(oriented, mask=oriented.getchannel("A"))
            yield "", rgb, angle


def prepare_source(
    raw: bytes,
    binding: SourceBinding,
    *,
    extension: str = "pdf",
    selection: tuple[int, ...] | None = None,
) -> PreparedSource:
    """Prepare whole or selected source blocks once from verified original bytes."""
    if digest(raw) != binding.source_sha256:
        raise ValueError("Original source bytes differ from the source binding")
    count = len(binding.page_ids)
    positions = ordered_positions(count, selection)
    format_name = extension.lower().lstrip(".")
    if format_name == "pdf":
        material = _pdf_pages(raw, count, positions)
    elif format_name in _IMAGE_FORMATS:
        material = _image_pages(raw, format_name, count, positions)
    else:
        raise ValueError("Unsupported unified extraction source format")
    pages = []
    for number, (text, image, rotation) in zip(positions, material, strict=True):
        webp = _encode(image)
        pages.append(
            PreparedPage(
                number,
                binding.page_ids[number - 1],
                count,
                text,
                webp,
                *image.size,
                rotation,
                digest(text.encode("utf-8")),
                digest(webp),
            )
        )
    return PreparedSource(binding, tuple(pages), format_name, tuple(renderer_versions().items()))
