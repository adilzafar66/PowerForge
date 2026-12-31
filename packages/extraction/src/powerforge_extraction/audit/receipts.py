"""Read and retain immutable provider receipts for document recovery."""

from contextlib import closing
from io import BytesIO

from powerforge_ai.transport.providers import MAX_RESPONSE_BYTES
from powerforge_document_processing.storage.base import ObjectAlreadyExists
from powerforge_extraction.audit.storage import (
    audit_prefix,
)


def _receipt_key(work, operation):
    days = operation.policy["transport"]["retention_days"]
    return f"{audit_prefix(days, work.stage)}{work.id}/response.json"


def _save_response(storage, key, raw):
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Response exceeds the restricted audit cap")
    try:
        storage.put(key, BytesIO(raw), len(raw), "application/json")
    except ObjectAlreadyExists:
        if _load_response(storage, key) != raw:
            raise ValueError("A different response is already retained for this attempt") from None


def _load_response(storage, key):
    with closing(storage.get(key)) as stream:
        raw = stream.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Response exceeds the restricted audit cap")
    return raw
