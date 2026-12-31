"""Store and reload the exact source blocks bound to a document request."""

from contextlib import closing
from io import BytesIO

from sqlalchemy import select

from powerforge_document_processing.storage.base import (
    ObjectAlreadyExists,
    ObjectNotFound,
)
from powerforge_extraction.errors import ExtractionError
from powerforge_extraction.persistence.relations import WORKFLOWS
from powerforge_extraction.sources.document import (
    PreparedPage,
    PreparedSource,
    SourceBinding,
    digest,
    ordered_positions,
)


def _read(storage, key, bound):
    with closing(storage.get(key)) as stream:
        data = bytearray()
        while chunk := stream.read(min(1024 * 1024, bound + 1 - len(data))):
            data.extend(chunk)
            if len(data) > bound:
                raise ExtractionError("Source exceeds the authorized byte limit.")
        return bytes(data)


def _cache_key(identity, sha, role):
    return f"extraction-prepared/{identity}/{sha}.{role}"


def _cache(storage, source):
    for page in source.pages:
        for sha, role, data, mime in (
            (page.text_sha256, "txt", page.native_text.encode(), "text/plain"),
            (page.image_sha256, "webp", page.webp, "image/webp"),
        ):
            try:
                storage.put(_cache_key(source.identity, sha, role), BytesIO(data), len(data), mime)
            except ObjectAlreadyExists:
                # Every subsequent read validates the exact hashes through the request builder.
                pass


def load_source(session, storage, run_id, *, pages=None, allow_missing=False):
    workflow = (
        session.execute(select(WORKFLOWS).where(WORKFLOWS.c.run_id == run_id)).mappings().one()
    )
    manifest = workflow["manifest"]
    binding = SourceBinding(
        **{
            key: manifest[key]
            for key in (
                "project_id",
                "revision_id",
                "revision_document_id",
                "processing_run_id",
                "source_sha256",
            )
        },
        page_ids=tuple(manifest["page_ids"]),
    )
    identity = workflow["source_identity"]
    rows = manifest["blocks"]
    if pages is not None:
        positions = ordered_positions(len(binding.page_ids), pages)
        by_page = {row["page"]: row for row in rows}
        if any(page not in by_page for page in positions):
            raise ExtractionError("Requested pages are outside the prepared source manifest.")
        rows = [by_page[page] for page in positions]
    blocks = []
    for row in rows:
        try:
            text = _read(storage, _cache_key(identity, row["text_sha256"], "txt"), 32_000_000)
            image = _read(storage, _cache_key(identity, row["image_sha256"], "webp"), 32_000_000)
        except ObjectNotFound:
            if not allow_missing:
                raise
            continue
        if digest(text) != row["text_sha256"] or digest(image) != row["image_sha256"]:
            if allow_missing:
                continue
            raise ExtractionError("A prepared source block differs from its manifest.")
        blocks.append(
            PreparedPage(
                row["page"],
                binding.page_ids[row["page"] - 1],
                manifest["page_count"],
                text.decode(),
                image,
                row["width"],
                row["height"],
                row["rotation"],
                row["text_sha256"],
                row["image_sha256"],
            )
        )
    return PreparedSource(
        binding,
        tuple(blocks),
        manifest["format"],
        tuple(manifest["renderer"].items()),
    )
