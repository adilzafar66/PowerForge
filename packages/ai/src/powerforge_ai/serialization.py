"""Canonical JSON serialization and bounded provider response decoding."""

import hashlib
import json


def canonical_json(value: object) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def identity_hash(value: object) -> str:
    return content_hash(canonical_json(value))


class ResponseNestingLimit(ValueError):
    pass


def read_response_json(raw: bytes):
    """Decode bounded provider JSON with unique object members."""

    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("Duplicate JSON object member")
            obj[key] = value
        return obj

    def reject_constant(_):
        raise ValueError("Non-finite JSON constant")

    value = json.loads(
        raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant
    )
    pending = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if depth > 24:
            raise ResponseNestingLimit("Response nesting exceeds the contract")
        if isinstance(item, dict):
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
    return value
