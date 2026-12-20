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
from .requests import PAGE_ANALYSIS, Request, models_for, sample_context

Reply = Callable[[Request], dict | None]
FAILURES = {"refused", "incomplete", "timeout", "error", "missing", "invalid"}


def unique_keys(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return value


def read_json(path: Path):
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
    result = models_for(request.attribute_routing, request.evidence_routing)[
        request.stage
    ].model_validate(output)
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


def admission_state(attempt: dict) -> dict:
    return {
        "request_identity": attempt["request_identity"],
        "status": attempt["status"],
        "output": attempt["output"],
        "page_statuses": attempt.get("page_statuses", {}),
        "diagnostics": attempt.get("diagnostics", []),
        "diagnostic": attempt.get("diagnostic"),
    }


def admit(request: Request, output):
    if request.stage == PAGE_ANALYSIS:
        return admit_pages(
            output,
            request.pages,
            attribute_routing=request.attribute_routing,
            evidence_routing=request.evidence_routing,
        )
    return admit_consolidation(output, request.pages, attribute_routing=request.attribute_routing)


def verify_settlement(unit: Path, request: Request, attempt: dict) -> str:
    try:
        attempt_id = attempt["attempt_id"]
        if len(attempt_id) != 32 or any(char not in "0123456789abcdef" for char in attempt_id):
            raise ValueError("Invalid attempt ID")
        if attempt["request_identity"] != request.identity:
            raise ValueError("Request mismatch")
        if read_json(unit / f"attempt-{attempt_id}.json") != attempt:
            raise ValueError("Attempt record mismatch")
        state = admission_state(attempt)
        digest = identity_hash(state)
        if "admission_sha256" in attempt:
            if attempt["admission_sha256"] != digest:
                raise ValueError("Admission digest mismatch")
        elif attempt["status"] in {"completed", "partial"} or attempt["output"] is not None:
            # Old settlements hashed only the admitted output. Re-admit from the
            # archived input to verify recovery fields before granting authority.
            raw = read_json(unit / f"input-{attempt_id}.json")
            if (
                raw["status"] != "completed"
                or admission_state(
                    {"request_identity": request.identity} | admit(request, raw["output"])
                )
                != state
            ):
                raise ValueError("Archived input does not reproduce admission")
        elif attempt["status"] not in FAILURES or state["page_statuses"]:
            raise ValueError("Unverified legacy outcome")
        output = state["output"]
        if (identity_hash(output) if output is not None else None) != attempt["result_sha256"]:
            raise ValueError("Output digest mismatch")
        if attempt["status"] == "completed":
            validate_output(request, output)
        return digest
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise ValueError("Local settlement integrity check failed") from exc


def settle(directory: Path, request: Request, reply: Reply, retry_failed: bool) -> dict:
    inspect(directory, request)
    unit = directory / request.identity
    latest = unit / "latest.json"
    previous = None
    if latest.is_file():
        previous = read_json(latest)
        digest = verify_settlement(unit, request, previous)
        if previous["status"] == "completed" or not retry_failed:
            return previous | {"admission_sha256": digest}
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
                result = admit(request, raw["output"])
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
    attempt["admission_sha256"] = identity_hash(admission_state(attempt))
    publish(unit / f"attempt-{attempt['attempt_id']}.json", attempt)
    publish(latest, attempt)
    return attempt
