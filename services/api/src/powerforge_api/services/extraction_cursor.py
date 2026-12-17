"""Bound keyset cursors for scoped extraction reads."""

import base64
import json

from powerforge_api.exceptions import ExtractionReviewChanged, RevisionDocumentNotFound


def encode_cursor(scope, direction, values, *, snapshot=None):
    payload = [scope, direction, *map(str, values)]
    if snapshot is not None:
        payload.append(snapshot)
    encoded = json.dumps(payload, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(encoded).decode().rstrip("=")


def decode_cursor(cursor, scope, converters, *, snapshot=None):
    try:
        payload = json.loads(
            base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        )
        if not isinstance(payload, list) or len(payload) < 2:
            raise ValueError
        owner, direction, *values = payload
        if (
            owner != scope
            or direction not in ("next", "previous")
            or not all(isinstance(value, str) for value in values)
        ):
            raise ValueError
        recorded_snapshot = None
        if snapshot is not None and len(values) == len(converters) + 1:
            recorded_snapshot = values.pop()
        anchor = tuple(convert(value) for convert, value in zip(converters, values, strict=True))
    except (TypeError, ValueError, AttributeError, OverflowError):
        raise RevisionDocumentNotFound("Extraction cursor not found") from None
    if snapshot is not None and recorded_snapshot != snapshot:
        raise ExtractionReviewChanged()
    return direction, anchor
