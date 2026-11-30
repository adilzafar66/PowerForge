"""One-shot isolated screen for the approved Responses endpoint."""

import argparse
import fcntl
import json
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
from pathlib import Path
from uuid import uuid4

import httpx2
from check_examples import verify_scalar
from live_driver import response_metadata
from preflight import HERE, body, check_references, digest, encoded, freeze, frozen_sources, read

from powerforge_engineering_model.errors import EngineeringModelError
from powerforge_engineering_model.registry import get_attribute_definition
from powerforge_extraction.response_diagnostics import read_response_json

ENDPOINT = "https://api.openai.com/v1/responses"
MAX_ENVELOPE = 8 * 1024 * 1024
MAX_OUTPUT = 2 * 1024 * 1024


def validate(value, schema):
    if "anyOf" in schema:
        return any(validate(value, alt) for alt in schema["anyOf"])
    types = schema["type"]
    if isinstance(types, str):
        types = [types]
    kind = {
        dict: "object",
        list: "array",
        str: "string",
        int: "integer",
        bool: "boolean",
        type(None): "null",
    }.get(type(value))
    if kind not in types or ("enum" in schema and value not in schema["enum"]):
        return False
    if kind == "object":
        fields = schema["properties"]
        return value.keys() == fields.keys() and all(
            validate(v, fields[k]) for k, v in value.items()
        )
    if kind == "array":
        return len(value) <= 1024 and all(validate(v, schema["items"]) for v in value)
    return not isinstance(value, str) or len(value) <= 4096


def admit(raw, contract, pages, parent):
    response = read_response_json(raw)
    if not isinstance(response, dict) or response.keys() != contract["properties"].keys():
        raise ValueError("Invalid envelope")
    stage_schema = contract["properties"]
    equipment = response.get("equipment", [])
    if "equipment" in stage_schema and (
        not validate(equipment, stage_schema["equipment"])
        or len(equipment) > 128 * len(pages)
        or any(
            row["tag"] is not None
            and (
                not row["tag"]
                or row["tag"] != row["tag"].strip()
                or len(row["tag"]) > 128
                or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in row["tag"])
            )
            for row in equipment
        )
    ):
        raise ValueError("Invalid equipment identities")
    identities = check_references({"equipment": equipment}, pages, parent)
    if equipment:
        normalized = [
            dict(row, ref=authoritative)
            for row, authoritative in zip(equipment, identities.values(), strict=True)
        ]
    else:
        normalized = []
    by_ref = {
        **{row["ref"]: row["type"] for row in parent},
        **{ref: row["type"] for ref, row in zip(identities, equipment, strict=True)},
    }
    attributes = response.get("assertions", [])
    if not isinstance(attributes, list) or len(attributes) > 512 * len(pages):
        raise ValueError("Invalid assertion collection")
    accepted, rejected = [], []
    for i, row in enumerate(attributes):
        try:
            if not validate(row, stage_schema["assertions"]["items"]):
                raise ValueError("Assertion shape")
            refs = row["owner_refs"]
            original_owners = [dict(ref=k, type=v) for k, v in by_ref.items()]
            check_references({"assertions": [row]}, pages, original_owners)
            choices = {by_ref[k] for k in refs} if refs else set(by_ref.values())
            supported = set()
            for typ in choices:
                try:
                    get_attribute_definition(typ, row["attribute"])
                except EngineeringModelError:
                    continue
                supported.add(typ)
            if not supported or (refs and choices != supported):
                raise ValueError("Registry applicability")
            if row["origin"] == "EXTRACTED":
                if not row["source"] or not row["source"]["expression"].strip():
                    raise ValueError("Missing source")
            elif (
                not row["rationale"]
                or row["proposal"] is None
                or (row["origin"] == "CALCULATED" and not row["inputs"])
            ):
                raise ValueError("Missing derivation")
            proposal = row["proposal"]
            checks = (
                [verify_scalar(typ, row["attribute"], proposal) for typ in sorted(supported)]
                if proposal
                else []
            )
            if checks and (
                any(c[0] == "REJECT" for c in checks)
                if refs
                else all(c[0] == "REJECT" for c in checks)
            ):
                raise ValueError("Registry value invalid")
            canonical = checks[0][2] if len(checks) == 1 else None
            accepted.append(
                row
                | {
                    "assertion_ref": f"attr-{i + 1}",
                    "owner_refs": [identities.get(x, x) for x in refs],
                    "normalized": canonical,
                    "source_verified": False,
                }
            )
        except (ValueError, TypeError, KeyError, ArithmeticError):
            rejected.append(i)
    return {"equipment": normalized, "assertions": accepted, "quarantined_indices": rejected}


class Screen:
    def __init__(self, matrix, destination, images, transport=None, key=None, *, mode="new"):
        if (
            destination.is_symlink()
            or not destination.is_dir()
            or destination.stat().st_mode & 0o077
        ):
            raise ValueError("Expected a restricted new campaign directory")
        if mode not in {"new", "recover", "resume"}:
            raise ValueError("Invalid campaign mode")
        self.directory_fd = os.open(destination, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(self.directory_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(self.directory_fd)
            raise
        if (mode == "new" and any(destination.iterdir())) or (
            mode != "new" and not (destination / "ledger.sqlite").is_file()
        ):
            os.close(self.directory_fd)
            raise ValueError("Unexpected campaign directory contents")
        self.mode = mode
        if transport is not None and not isinstance(transport, httpx2.MockTransport):
            raise ValueError("Offline rehearsal must use a mock transport")
        self.directory, self.matrix, self.images = destination, matrix, images
        self.transport, self.key = transport, key
        self.lock = threading.RLock()
        self.halted = threading.Event()
        self.db = sqlite3.connect(destination / "ledger.sqlite", check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS slots (slot INTEGER PRIMARY KEY, state TEXT, receipt TEXT, "
            "reservation INTEGER, parent_hash TEXT, response_id TEXT UNIQUE, "
            "provider_id TEXT UNIQUE)"
        )
        self.db.commit()
        if mode == "resume":
            try:
                self.verify_continuation()
            except BaseException:
                self.close()
                raise

    def close(self):
        self.db.close()
        if self.directory_fd is not None:
            os.close(self.directory_fd)
            self.directory_fd = None

    def verify_continuation(self):
        rows = self.db.execute(
            "SELECT slot,state,receipt,reservation,parent_hash,response_id,provider_id FROM slots"
        ).fetchall()
        if {s for s, state, *_ in rows if state == "recovered"} != {1, 3}:
            raise ValueError("Expected both recovered slots")
        for row in rows:
            if row[1] == "reserved":
                raise ValueError("Unresolved reservation blocks continuation")
            slot, state, receipt, reserved, *_ = row
            if not 1 <= slot <= len(self.matrix["slots"]):
                raise ValueError("Foreign slot in ledger")
            spec = self.matrix["slots"][slot - 1]
            if state == "skipped":
                if spec["task"] != "attributes" or reserved != 0 or receipt is not None:
                    raise ValueError("Invalid skipped slot")
                continue
            if state not in {"settled", "recovered"} or reserved != spec["reservation_microusd"]:
                raise ValueError("Invalid consumed slot")
            self.load_result(spec, row)
        if sum(row[3] for row in rows) > 17_000_000:
            raise ValueError("Campaign cap exceeded")

    def load_result(self, spec, row=None):
        slot = spec["slot"]
        if row is None:
            with self.lock:
                row = self.db.execute(
                    "SELECT slot,state,receipt,reservation,parent_hash,response_id,provider_id "
                    "FROM slots WHERE slot=?",
                    (slot,),
                ).fetchone()
        if row is None or row[1] not in {"settled", "recovered"}:
            raise ValueError("Prerequisite did not settle")
        request = (self.directory / f"{slot:02}.request").read_bytes()
        saved = read(self.directory / f"{slot:02}.json")
        if (
            digest(request) != row[2]
            or saved["body_sha256"] != row[2]
            or saved["parent_hash"] != row[4]
            or (spec["binding"] == "EXACT" and row[2] != spec["body_sha256"])
        ):
            raise ValueError("Stored request binding differs")
        if saved["output_sha256"] is not None:
            raw = (self.directory / f"{slot:02}.response").read_bytes()
            if digest(raw) != saved["output_sha256"]:
                raise ValueError("Stored output audit differs")
        if row[1] == "recovered":
            pin = self.recovery_pins()[slot]
            envelope = (self.directory / f"{slot:02}.envelope").read_bytes()
            if (
                digest(envelope) != pin["envelope_sha256"]
                or saved["output_sha256"] != pin["output_sha256"]
                or digest(row[5].encode()) != pin["response_id_sha256"]
                or row[6] is not None
            ):
                raise ValueError("Recovered audit differs")
            verified = self.recovered_record(spec, row, pin)[1]
            if saved != verified:
                raise ValueError("Recovered result differs from audited admission")
        return saved["result"]

    @staticmethod
    def recovery_pins():
        report = read(HERE / "p2-interruption.json")
        return {row["slot"]: row for row in report["results"]}

    def recovered_record(self, spec, row, pin):
        slot = spec["slot"]
        if (
            (spec["task"], spec["binding"], spec["pages"])
            != (
                "recognition",
                "EXACT",
                pin["pages"],
            )
            or row[3] != spec["reservation_microusd"]
            or row[4] is not None
        ):
            raise ValueError("Unexpected interrupted slot")
        request = (self.directory / f"{slot:02}.request").read_bytes()
        expected = encoded(body("recognition", spec["pages"], self.images))
        request_hash = digest(request)
        if (
            request != expected
            or not request_hash == row[2] == spec["body_sha256"] == pin["request_sha256"]
        ):
            raise ValueError("Interrupted request differs from frozen receipt")
        envelope = (self.directory / f"{slot:02}.envelope").read_bytes()
        if len(envelope) > MAX_ENVELOPE or digest(envelope) != pin["envelope_sha256"]:
            raise ValueError("Interrupted response envelope differs")
        payload = read_response_json(envelope)
        metadata = response_metadata(httpx2.Response(200, content=envelope))
        response_id = metadata["response_id"]
        if (
            not response_id
            or digest(response_id.encode()) != pin["response_id_sha256"]
            or metadata["model"] != self.matrix["model"]
            or metadata["service_tier"] != "default"
            or payload.get("status") != "completed"
            or payload.get("usage") != pin["usage"]
            or (metadata["usage"]["input_tokens"] or 0) > 1_050_000
            or (metadata["usage"]["output_tokens"] or 0) > spec["max_output_tokens"]
        ):
            raise ValueError("Interrupted response identity, tier or usage differs")
        (output,) = [
            part["text"]
            for message in payload["output"]
            if message.get("type") == "message"
            for part in message["content"]
            if part.get("type") == "output_text"
        ]
        raw = output.encode()
        if (
            len(raw) > MAX_OUTPUT
            or not digest(raw) == pin["output_sha256"] == metadata["output_hash"]
        ):
            raise ValueError("Interrupted output digest differs")
        result = admit(raw, json.loads(request)["text"]["format"]["schema"], spec["pages"], [])
        record = {
            "slot": slot,
            "body_sha256": request_hash,
            "parent_hash": None,
            "start": None,
            "duration_ms": None,
            "usage": metadata["usage"],
            "output_sha256": digest(raw),
            "result": result,
            "stage_status": "completed",
            "recovery": {
                "envelope_sha256": digest(envelope),
                "response_id_sha256": digest(response_id.encode()),
                "correlation_headers": None,
                "original_settlement": None,
            },
        }
        return raw, record, response_id

    def recover(self):
        if self.mode != "recover":
            raise ValueError("Offline recovery mode required")
        pins = self.recovery_pins()
        rows = self.db.execute(
            "SELECT slot,state,receipt,reservation,parent_hash,response_id,provider_id FROM slots"
        ).fetchall()
        if {row[0] for row in rows} != {1, 3} or set(pins) != {1, 3}:
            raise ValueError("Unexpected interrupted ledger")
        prepared = []
        for row in rows:
            slot = row[0]
            if row[1] not in {"reserved", "recovered"} or row[6] is not None:
                raise ValueError("Unexpected interrupted slot state")
            raw, record, response_id = self.recovered_record(
                self.matrix["slots"][slot - 1], row, pins[slot]
            )
            if row[5] not in {None, response_id}:
                raise ValueError("Interrupted response identity differs")
            prepared.append((slot, raw, record, response_id))
        if len({item[3] for item in prepared}) != len(prepared):
            raise ValueError("Interrupted responses reuse an identity")
        with self.db:
            for slot, raw, record, response_id in prepared:
                for suffix, content in (("response", raw), ("json", encoded(record))):
                    name = f"{slot:02}.{suffix}"
                    path = self.directory / name
                    if path.exists():
                        if path.read_bytes() != content:
                            raise ValueError("Partial recovery artifact differs")
                    else:
                        self.write(name, content)
                self.db.execute(
                    "UPDATE slots SET state='recovered',response_id=? WHERE slot=?",
                    (response_id, slot),
                )
        return [record for _, _, record, _ in prepared]

    def write(self, name, content):
        with (self.directory / name).open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())

    def dispatch(self, spec, parent=None):
        if self.mode == "recover":
            raise ValueError("Offline recovery cannot dispatch")
        slot = spec["slot"]
        if not 1 <= slot <= len(self.matrix["slots"]) or self.matrix["slots"][slot - 1] != spec:
            raise ValueError("Unapproved slot")
        task = spec["task"]
        if task == "attributes" and not parent:
            prerequisite = self.matrix["slots"][slot - 2]
            committed = self.load_result(prerequisite)
            if committed and committed["equipment"]:
                raise ValueError("Cannot skip a slot with a committed parent")
            with self.lock, self.db:
                self.db.execute(
                    "INSERT INTO slots(slot,state,reservation) VALUES (?,'skipped',0)", (slot,)
                )
            return None
        request = body(task, spec["pages"], self.images, parent)
        raw = encoded(request)
        body_hash = digest(raw)
        if spec["binding"] == "EXACT" and body_hash != spec["body_sha256"]:
            raise ValueError("Exact request mismatch")
        if request["max_output_tokens"] != spec["max_output_tokens"] or len(raw) > 4 * 1024 * 1024:
            raise ValueError("Request budget exceeded")
        parent_hash = digest(encoded(parent)) if parent is not None else None
        if task == "attributes":
            prerequisite = self.matrix["slots"][slot - 2]
            if (
                prerequisite["task"] != "recognition"
                or prerequisite["arm"] != spec["arm"]
                or prerequisite["workload"] != spec["workload"]
                or prerequisite["pages"] != spec["pages"]
            ):
                raise ValueError("Foreign prerequisite slot")
            saved = self.load_result(prerequisite)
            if not saved or digest(encoded(saved["equipment"])) != parent_hash:
                raise ValueError("Prerequisite audit differs")
        with self.lock, self.db:
            if self.halted.is_set():
                raise RuntimeError("Campaign stopped")
            spent = self.db.execute("SELECT coalesce(sum(reservation),0) FROM slots").fetchone()[0]
            if spent + spec["reservation_microusd"] > 17_000_000:
                raise ValueError("Campaign cap exceeded")
            self.db.execute(
                "INSERT INTO slots VALUES (?,'reserved',?,?,?,NULL,NULL)",
                (slot, body_hash, spec["reservation_microusd"], parent_hash),
            )
            self.write(f"{slot:02}.request", raw)
        client_id = str(uuid4())
        start = time.time()
        try:
            with httpx2.Client(
                transport=self.transport,
                trust_env=False,
                follow_redirects=False,
                timeout=self.matrix["timeout_seconds"],
            ) as client:
                with client.stream(
                    "POST",
                    ENDPOINT,
                    content=raw,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {self.key}",
                        "X-Client-Request-Id": client_id,
                    },
                ) as response:
                    if digest(response.request.content) != body_hash:
                        raise ValueError("Dispatched bytes differ")
                    envelope = bytearray()
                    for chunk in response.iter_bytes():
                        envelope.extend(chunk)
                        if len(envelope) > MAX_ENVELOPE:
                            raise ValueError("Response exceeds audit bound")
                    status, headers = response.status_code, response.headers
            duration = int((time.time() - start) * 1000)
            self.write(f"{slot:02}.envelope", bytes(envelope))
            # iter_bytes already removed transport encoding. Forward correlation headers
            # only, so the metadata parser receives exactly the retained decoded bytes.
            identifiers = {
                name: headers[name]
                for name in ("x-request-id", "x-client-request-id")
                if name in headers
            }
            self.write(
                f"{slot:02}.transport.json",
                encoded(
                    {
                        "status": status,
                        "client_request_id": client_id,
                        "ids": identifiers,
                        "duration_ms": duration,
                        "envelope_sha256": digest(bytes(envelope)),
                    }
                ),
            )
            metadata = response_metadata(
                httpx2.Response(status, content=bytes(envelope), headers=identifiers)
            )
            if status != 200:
                raise ValueError(f"Provider HTTP {status}")
            if (
                not metadata["response_id"]
                or metadata["model"] != "gpt-6-luna"
                or metadata["service_tier"] != "default"
            ):
                raise ValueError("Provider identity or tier mismatch")
            if metadata["correlation"] not in (None, client_id):
                raise ValueError("Response correlation mismatch")
            usage = metadata["usage"]
            if (usage["input_tokens"] or 0) > 1_050_000 or (usage["output_tokens"] or 0) > spec[
                "max_output_tokens"
            ]:
                raise ValueError("Response usage exceeds reservation")
            payload = json.loads(envelope)
            parts = [
                p["text"]
                for item in payload.get("output", [])
                if item.get("type") == "message"
                for p in item.get("content", [])
                if p.get("type") == "output_text"
            ]
            output = parts[0].encode() if len(parts) == 1 else None
            if output is not None:
                if len(output) > MAX_OUTPUT or digest(output) != metadata["output_hash"]:
                    raise ValueError("Output audit mismatch")
                self.write(f"{slot:02}.response", output)
                if (
                    digest((self.directory / f"{slot:02}.response").read_bytes())
                    != metadata["output_hash"]
                ):
                    raise ValueError("Output readback mismatch")
            result = None
            if output is not None and payload.get("status") == "completed":
                try:
                    result = admit(
                        output, request["text"]["format"]["schema"], spec["pages"], parent or []
                    )
                except (ValueError, RecursionError):
                    pass
            record = {
                "slot": slot,
                "body_sha256": body_hash,
                "parent_hash": parent_hash,
                "start": start,
                "duration_ms": duration,
                "usage": usage,
                "output_sha256": metadata["output_hash"],
                "result": result,
                "stage_status": payload.get("status"),
            }
            with self.lock, self.db:
                self.write(f"{slot:02}.json", encoded(record))
                self.db.execute(
                    "UPDATE slots SET state='settled',response_id=?,provider_id=? WHERE slot=?",
                    (metadata["response_id"], metadata["provider_request_id"], slot),
                )
            return result
        except BaseException:
            self.halted.set()
            raise

    def run(self):
        def chain(batch):
            parent = None
            for spec in batch:
                if self.halted.is_set():
                    return
                with self.lock:
                    row = self.db.execute(
                        "SELECT state FROM slots WHERE slot=?",
                        (spec["slot"],),
                    ).fetchone()
                if row:
                    if row[0] == "skipped":
                        continue
                    result = self.load_result(spec)
                else:
                    result = self.dispatch(spec, parent)
                parent = result["equipment"] if result else None

        for _, specs in groupby(self.matrix["slots"], key=lambda s: (s["workload"], s["arm"])):
            batches = [list(g) for _, g in groupby(specs, key=lambda s: tuple(s["pages"]))]
            batch_slots = [s["slot"] for batch in batches for s in batch]
            previously_consumed = set(
                row[0] for row in self.db.execute("SELECT slot FROM slots")
            ) & set(batch_slots)
            if previously_consumed == set(batch_slots):
                continue
            started = time.time()
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(chain, batches))
            first = batches[0][0]
            label = f"{first['workload']}-{first['arm']}"
            if previously_consumed:
                self.write(
                    f"{label}.continuation.json",
                    encoded(
                        {
                            "prior_slots": sorted(previously_consumed),
                            "continuation_seconds": time.time() - started,
                            "comparable_end_to_end": False,
                        }
                    ),
                )
            else:
                self.write(f"{label}.time", str(time.time() - started).encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("private", "archive", "destination"):
        parser.add_argument(name, type=Path)
    parser.add_argument("source_dirs", nargs="+", type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--recover", action="store_true")
    modes.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    mode = "recover" if args.recover else "resume"
    key = None
    matrix_path = HERE / "preflight.json"
    if args.resume:
        if os.getenv("F1C4_AUTHORIZATION") != "APPROVED_CONTINUATION_28_STANDARD_17":
            raise SystemExit("Live continuation authorization required")
        if digest(matrix_path.read_bytes()) != os.environ["F1C4_APPROVED_MATRIX_SHA"]:
            raise SystemExit("Unapproved matrix")
        key = os.environ["F1C4_OPENAI_API_KEY"]
    matrix = read(matrix_path)
    if freeze(args.private, args.archive, args.source_dirs) != matrix:
        raise SystemExit("Frozen preflight differs")
    _, _, images, _, _ = frozen_sources(args.private, args.archive, args.source_dirs)
    screen = Screen(matrix, args.destination, images, key=key, mode=mode)
    try:
        if args.recover:
            screen.recover()
        else:
            screen.run()
    finally:
        screen.close()
