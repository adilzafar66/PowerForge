"""One-shot evaluation dispatch guard. Production owns claims and settlement."""

import base64
import json
import re
import sqlite3
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import httpx2
import openai

from extraction_worker.openai_extraction import OpenAIExtractionProvider
from powerforge_document_processing.models import Document
from powerforge_extraction.audit_reader import read_audit
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.identities import identity_hash
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.provider_body import encoded_body
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_execution import StageResult, prerequisite_result, validate_plan

STAGE1 = "EQUIPMENT_RECOGNITION"


def digest(raw):
    return sha256(raw).hexdigest()


def response_metadata(response):
    """Read the actual provider envelope while leaving it available to the SDK."""
    try:
        body = json.loads(response.read())
    except (ValueError, UnicodeError):
        body = None
    body = body if isinstance(body, dict) else {}

    def safe(value):
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value):
            return value
        return None

    messages = body.get("output")
    parts = (
        [
            part.get("text")
            for message in messages
            if isinstance(message, dict)
            if isinstance(message.get("content"), list)
            for part in message["content"]
            if isinstance(part, dict) and part.get("type") == "output_text"
        ]
        if isinstance(messages, list)
        else []
    )
    try:
        output_hash = digest(parts[0].encode()) if len(parts) == 1 else None
    except (AttributeError, UnicodeError):
        output_hash = None
    usage = body.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    details = usage.get("input_tokens_details")
    details = details if isinstance(details, dict) else {}
    output_details = usage.get("output_tokens_details")
    output_details = output_details if isinstance(output_details, dict) else {}
    counts = {
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cache_read_tokens": details.get("cached_tokens"),
        "cache_write_tokens": details.get("cache_write_tokens"),
        "cache_write_duration_seconds": details.get("cache_write_duration_seconds"),
        "reasoning_tokens": output_details.get("reasoning_tokens"),
    }
    echoed = response.headers.get("x-client-request-id")
    return dict(
        response_id=safe(body.get("id")),
        model=safe(body.get("model")),
        service_tier=safe(body.get("service_tier")),
        provider_request_id=safe(response.headers.get("x-request-id")),
        correlation=(safe(echoed) or "invalid") if echoed is not None else None,
        output_hash=output_hash,
        usage={
            field: min(count, 10_000_000) if type(count) is int and count >= 0 else None
            for field, count in counts.items()
        },
    )


class Campaign:
    def __init__(self, matrix_path, ledger_path, approved_digest, approved_slots):
        matrix_path = Path(matrix_path)
        raw = matrix_path.read_bytes()
        if digest(raw) != approved_digest:
            raise ValueError("Unapproved matrix")
        self.matrix = json.loads(raw)
        for name, expected in self.matrix["manifest_sha256"].items():
            if digest(matrix_path.with_name(name).read_bytes()) != expected:
                raise ValueError("Source manifest changed")
        self.slots = {slot["slot"]: slot for slot in self.matrix["slots"]}
        self.order = tuple(self.slots) if self.matrix.get("strict_order") else ()
        if not set(approved_slots) <= self.slots.keys():
            raise ValueError("Unrecognized slot approval")
        self.approved = frozenset(approved_slots)
        self.db = sqlite3.connect(ledger_path, isolation_level=None)
        self.db.execute("CREATE TABLE IF NOT EXISTS campaign (digest TEXT PRIMARY KEY)")
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS dispatch (
                slot TEXT PRIMARY KEY, unit TEXT UNIQUE, request_hash TEXT, wire_hash TEXT,
                reservation INTEGER, state TEXT)"""
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS provider_response (
                slot TEXT PRIMARY KEY, response_id TEXT, provider_request_id TEXT,
                model TEXT, service_tier TEXT, correlation TEXT, diagnostics TEXT,
                usage TEXT)"""
        )
        self.db.execute("BEGIN IMMEDIATE")
        try:
            hashes = self.db.execute("SELECT digest FROM campaign").fetchall()
            if hashes and hashes != [(approved_digest,)]:
                raise ValueError("Ledger belongs to a different matrix")
            if not hashes:
                self.db.execute("INSERT INTO campaign VALUES (?)", (approved_digest,))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def reserve(self, slot, unit_id, receipt, wire_hash):
        if slot not in self.approved:
            raise ValueError("Slot lacks explicit approval")
        tariff = self.matrix["tariff"]
        reservation = int(Decimal(tariff["reserved_per_call_usd"]) * 1_000_000)
        budget = int(Decimal(tariff["proposed_hard_cap_usd"]) * 1_000_000)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            count, spent, outstanding = self.db.execute(
                """SELECT count(*), coalesce(sum(reservation), 0),
                          count(*) FILTER (WHERE state='reserved') FROM dispatch"""
            ).fetchone()
            if outstanding or count >= self.matrix["max_paid_admissions"]:
                raise ValueError("Campaign stopped or exhausted")
            if self.order and slot != self.order[count]:
                raise ValueError("Slot is outside the frozen dispatch order")
            if spent + reservation > budget:
                raise ValueError("Campaign budget exhausted")
            self.db.execute(
                "INSERT INTO dispatch VALUES (?, ?, ?, ?, ?, 'reserved')",
                (slot, str(unit_id), receipt, wire_hash, reservation),
            )
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def finish(self, slot):
        self.db.execute("UPDATE dispatch SET state='settled' WHERE slot=?", (slot,))

    def verify_response(self, slot, unit_id, metadata, audited_hash):
        issues = []
        if metadata["model"] != self.matrix["model"]:
            issues.append("model_missing_or_unexpected")
        if metadata["service_tier"] != self.matrix["service_tier"]:
            issues.append("tier_missing_or_unexpected")
        if metadata["correlation"] not in (None, str(unit_id)):
            issues.append("client_correlation_mismatch")
        if metadata["output_hash"] != audited_hash or audited_hash is None:
            issues.append("response_audit_mismatch")
        usage = metadata["usage"]
        if any(
            usage.get(field) is not None and usage[field] > self.matrix[limit]
            for field, limit in (
                ("input_tokens", "max_context_tokens_per_call"),
                ("output_tokens", "max_output_tokens_per_call"),
            )
        ):
            issues.append("reported_usage_exceeds_reservation")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for key in ("response_id", "provider_request_id"):
                value = metadata[key]
                if (
                    value
                    and self.db.execute(
                        f"SELECT 1 FROM provider_response WHERE {key}=?", (value,)
                    ).fetchone()
                ):
                    issues.append(f"{key}_reused")
            if not metadata["response_id"]:
                issues.append("response_id_missing")
            self.db.execute(
                "INSERT INTO provider_response VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    slot,
                    *(
                        metadata[k]
                        for k in (
                            "response_id",
                            "provider_request_id",
                            "model",
                            "service_tier",
                            "correlation",
                        )
                    ),
                    json.dumps(issues),
                    json.dumps(usage),
                ),
            )
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        if issues:
            raise RuntimeError("Provider response verification failed: " + ", ".join(issues))

    def execute(
        self,
        slot,
        unit_id,
        factory,
        storage,
        settings,
        audit_store,
        *,
        api_key,
        transport=None,
        audit_reader=None,
        audit_database=None,
        verified_billing_basis=None,
    ):
        if transport is not None and not isinstance(transport, httpx2.MockTransport):
            raise ValueError("Offline dispatch requires a mock transport")
        if transport is None and (
            verified_billing_basis != self.matrix["tariff"]["basis"]
            or audit_reader is None
            or audit_database is None
            or audit_store is not None
        ):
            raise ValueError("Live dispatch requires verified billing and separate audit readback")
        if self.db.execute(
            "SELECT 1 FROM dispatch WHERE state='reserved' OR slot=?", (slot,)
        ).fetchone():
            raise ValueError("Campaign stopped or slot already used")
        if slot not in self.approved:
            raise ValueError("Slot lacks explicit approval")
        spec = self.slots[slot]
        recognition = spec["stage"] == STAGE1
        source_slot = spec if recognition else self.slots[spec["prerequisite_slot"]]
        upstream = None
        with factory() as session:
            unit = session.get(ExtractionWorkUnit, unit_id)
            if unit is None or unit.stage != spec["stage"] or unit.attempt_number != 1:
                raise ValueError("Wrong stage or attempt")
            if session.get(Document, unit.document_id).sha256 != source_slot["source_pin"]:
                raise ValueError("Source PDF changed")
            if not recognition:
                entry = self.db.execute(
                    "SELECT unit FROM dispatch WHERE slot=? AND state='settled'",
                    (spec["prerequisite_slot"],),
                ).fetchone()
                parent = prerequisite_result(session, unit)
                if not entry or parent is None or str(parent.work_unit_id) != entry[0]:
                    raise ValueError("Stage 2 requires the selected committed parent")
                upstream = parent.result_hash
        endpoint = (
            self.matrix["endpoint"]
            if transport is None
            else ("https://offline.invalid/v1/responses")
        )

        returned = None

        def after_receive(response):
            nonlocal returned
            if str(response.request.url) == endpoint:
                returned = response_metadata(response)

        def before_send(req):
            if str(req.url) != endpoint or req.method != "POST":
                raise ValueError("Unexpected provider endpoint")
            if req.headers.get("X-Client-Request-Id") != str(unit_id):
                raise ValueError("Request is bound to another work unit")
            body = json.loads(req.content)
            if (
                body["model"] != self.matrix["model"]
                or body["store"] is not False
                or body["service_tier"] != self.matrix["service_tier"]
                or body["max_output_tokens"] != self.matrix["max_output_tokens_per_call"]
                or body.get("reasoning") != (None if recognition else {"effort": "medium"})
            ):
                raise ValueError("Provider settings changed")
            content = body["input"][0]["content"]
            expected_types = ["input_image"] if recognition else ["input_text", "input_image"]
            if [item["type"] for item in content] != expected_types:
                raise ValueError("Source representation changed")
            img = content[-1]
            png = base64.b64decode(img["image_url"].split(",", 1)[1], validate=True)
            if img["detail"] != "high" or digest(png) != source_slot["image_pin"]:
                raise ValueError("Source image changed")
            wire_hash = digest(req.content)
            if recognition and (
                wire_hash != spec["body_pin"] or req.content != encoded_body(body, recognition=True)
            ):
                raise ValueError("Recognition wire pin changed")
            from powerforge_extraction.controls import UnitExecution

            with factory() as session:
                receipt = session.get(UnitExecution, unit_id).provider_request_hash
            if receipt != identity_hash(body):
                raise ValueError("Wire differs from the production dispatch receipt")
            self.reserve(slot, unit_id, receipt, wire_hash)

        def provider(claim):
            profile_hash = spec.get(
                "execution_profile_sha256", self.matrix["execution_profile_sha256"]
            )
            if (
                claim.profile.identity_hash != profile_hash
                or claim.profile.max_attempts != 1
                or claim.profile.timeout_seconds != self.matrix["timeout_seconds"]
            ):
                raise ValueError("Profile changed")
            if not recognition:
                with factory() as session:
                    unit = session.get(ExtractionWorkUnit, unit_id)
                    validate_plan(session, unit, claim.profile)
                    if prerequisite_result(session, unit).result_hash != upstream:
                        raise ValueError("Prerequisite changed")
            return OpenAIExtractionProvider(settings, claim.profile, sdk)

        with httpx2.Client(
            transport=transport,
            event_hooks={"request": [before_send], "response": [after_receive]},
            follow_redirects=False,
            trust_env=False,
        ) as http:
            sdk = openai.OpenAI(
                api_key=api_key,
                max_retries=0,
                http_client=http,
                base_url=endpoint.removesuffix("/responses"),
            )
            execute_unit(unit_id, factory, storage, settings, provider, audit_storage=audit_store)
        with factory() as session:
            audit = session.get(ResponseAudit, unit_id)
            entry = self.db.execute(
                "SELECT request_hash FROM dispatch WHERE slot=?", (slot,)
            ).fetchone()
            if not entry:
                raise RuntimeError("Dispatch could not be verified against its retained audit")
            if returned is None:
                raise RuntimeError("Dispatch has no actual provider response or retained audit")
            raw = None
            audited_hash = None
            try:
                if audit is not None and audit.request_hash == entry[0]:
                    if audit_database is not None:
                        raw = read_audit(audit_database, audit_reader, unit_id)
                    else:
                        with closing(audit_store.get(audit.object_key)) as stream:
                            raw = stream.read(audit.output_bytes + 1)
                    if len(raw) == audit.output_bytes and digest(raw) == audit.output_sha256:
                        audited_hash = audit.output_sha256
            finally:
                self.verify_response(slot, unit_id, returned, audited_hash)
            if session.get(StageResult, unit_id) is None and not audit.fatal_diagnostics:
                raise RuntimeError("Response has neither a canonical result nor fatal diagnostics")
        self.finish(slot)
        return raw
