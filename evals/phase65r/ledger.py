"""Content-bound local settlements. This module has no provider transport."""

import fcntl
import json
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from uuid import uuid4

from pydantic import ValidationError

from powerforge_extraction.identities import canonical_json, identity_hash

from .admission import admit_consolidation, admit_pages
from .contracts import DocumentConsolidation
from .requests import MODELS, PAGE_ANALYSIS, Request, sample_context

Reply = Callable[[Request], dict | None]
FAILURES = {"refused", "incomplete", "timeout", "error", "missing", "invalid"}


def read_json(path: Path):
    def unique_keys(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return value

    return json.loads(path.read_text(), object_pairs_hook=unique_keys)


def publish(path: Path, value) -> None:
    with NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as stream:
        temp = Path(stream.name)
        try:
            stream.write(canonical_json(value) + "\n")
            stream.flush()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def locked_run(directory: Path):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.stat().st_mode & 0o077:
        raise ValueError("Run directory must be private (chmod 700)")
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def validate_output(request: Request, output):
    result = MODELS[request.stage].model_validate(output)
    if isinstance(result, DocumentConsolidation):
        result.check_scope(request.pages)
    else:
        pages = [item.page for item in result.pages]
        if len(pages) != len(set(pages)) or set(pages) != set(request.pages):
            raise ValueError("Response must cover the exact batch once")
        result = result.model_copy(update={"pages": sorted(result.pages, key=lambda row: row.page)})
    return result


def inspect(directory: Path, request: Request) -> dict:
    meta = request.summary()
    target = directory / request.identity
    target.mkdir(mode=0o700, exist_ok=True)
    publish(target / "request.json", meta | {"redacted_body": sample_context(request)})
    return meta


def settle(directory: Path, request: Request, reply: Reply, retry_failed: bool) -> dict:
    inspect(directory, request)
    unit = directory / request.identity
    latest = unit / "latest.json"
    previous = None
    if latest.is_file():
        previous = read_json(latest)
        if previous["request_identity"] != request.identity:
            raise ValueError("Local attempt belongs to a different request")
        if previous["status"] == "completed":
            result = validate_output(request, previous["output"])
            if identity_hash(result.model_dump()) != previous["result_sha256"]:
                raise ValueError("Local settlement digest mismatch")
            return previous
        if not retry_failed:
            return previous
    attempt = {
        "attempt_id": uuid4().hex,
        "predecessor": previous["attempt_id"] if previous else None,
        "request_identity": request.identity,
        "status": "missing",
        "output": None,
        "result_sha256": None,
        "diagnostic": None,
    }
    started = monotonic()
    try:
        raw = reply(request)
        if raw is not None:
            if not isinstance(raw, dict):
                raise ValueError("Expected an offline response envelope")
            publish(unit / f"input-{attempt['attempt_id']}.json", raw)
            status = raw["status"]
            if status == "completed":
                admit = admit_pages if request.stage == PAGE_ANALYSIS else admit_consolidation
                result = admit(raw["output"], request.pages)
                data = result["output"]
                attempt.update(
                    result, result_sha256=identity_hash(data) if data is not None else None
                )
            elif status in FAILURES:
                attempt["status"] = status
            else:
                raise ValueError("Unknown offline response status")
    except TimeoutError:
        attempt["status"] = "timeout"
    except (ValidationError, TypeError, ValueError, KeyError, OSError) as exc:
        # Error text from a fixture can embed private source data.
        attempt.update(status="invalid", diagnostic=type(exc).__name__)
    attempt["offline_elapsed_ms"] = round((monotonic() - started) * 1000, 2)
    publish(unit / f"attempt-{attempt['attempt_id']}.json", attempt)
    publish(latest, attempt)
    return attempt
