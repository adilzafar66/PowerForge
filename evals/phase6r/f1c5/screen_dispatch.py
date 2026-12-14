"""Isolated F1-C5 evaluation dispatch through the canonical worker entry point."""

import base64
import json
from contextlib import closing
from functools import partial
from pathlib import Path

import httpx2
import openai
from live_driver import Campaign, digest, response_metadata

from extraction_worker.openai_extraction import OpenAIExtractionProvider
from powerforge_extraction.controls import UnitExecution
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.provider_body import encoded_body, responses_body
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_execution import StageResult, prerequisite_result

LIVE_ENDPOINT = "https://api.openai.com/v1/responses"
OFFLINE_ENDPOINT = "https://offline.invalid/v1/responses"
RECOGNITION = "EQUIPMENT_RECOGNITION"
ATTRIBUTES = "ATTRIBUTE_EXTRACTION"
PROFILE = "e96dae01a207aae2a1b0cf5815e09094892dd0d9d45c0559ba29046a6de1d79b"


class Screen:
    def __init__(self, campaign: Campaign, ctx, archive: Path, *, expected_profile=PROFILE):
        self.campaign = campaign
        self.ctx = ctx
        self.archive = archive
        self.expected_profile = expected_profile

    def execute(
        self,
        slot,
        unit_id,
        *,
        transport=None,
        offline_store=None,
        api_key=None,
        audit_reader=None,
        expected_body_sha256=None,
        prerequisite_campaign=None,
    ):
        if isinstance(transport, httpx2.MockTransport):
            if api_key or (offline_store is None) == (audit_reader is None):
                raise ValueError("Offline rehearsal requires isolated mock-only settings")
            endpoint = OFFLINE_ENDPOINT
            api_key = "offline-fixture"
        elif transport is None and offline_store is None and api_key and audit_reader:
            endpoint = LIVE_ENDPOINT
        else:
            raise ValueError("Dispatch requires either a mock or a verified live audit reader")

        campaign = self.campaign
        if (
            slot not in campaign.approved
            or campaign.db.execute(
                "SELECT 1 FROM dispatch WHERE state='reserved' OR slot=?", (slot,)
            ).fetchone()
        ):
            raise ValueError("Unapproved, consumed or stopped slot")
        spec = campaign.slots[slot]
        stage = spec["stage"]
        if stage not in (RECOGNITION, ATTRIBUTES):
            raise ValueError("Unexpected stage")
        parent_hash = None
        factory = self.ctx["factory"]
        with factory() as session:
            from powerforge_document_processing.models import Document

            unit = session.get(ExtractionWorkUnit, unit_id)
            if (
                unit is None
                or unit.page_numbers != [spec["page"]]
                or unit.attempt_number != 1
                or unit.stage != stage
                or session.get(Document, unit.document_id).sha256 != spec["pdf_sha256"]
            ):
                raise ValueError("Unbound page, stage, source or attempt")
            if stage == ATTRIBUTES:
                parent = prerequisite_result(session, unit)
                owner = prerequisite_campaign or campaign
                entry = owner.db.execute(
                    "SELECT unit, request_hash FROM dispatch WHERE slot=? AND state='settled'",
                    (spec["prerequisite"],),
                ).fetchone()
                if not parent or not entry or str(parent.work_unit_id) != entry[0]:
                    raise ValueError("Missing exact settled recognition prerequisite")
                if (
                    prerequisite_campaign
                    and entry[1] != campaign.slots[spec["prerequisite"]]["recognition_body_sha256"]
                ):
                    raise ValueError("Replayed recognition request differs from the frozen input")
                if not parent.payload["equipment"]:
                    raise ValueError("Empty recognition has no provider slot")
                parent_hash = parent.result_hash

        received = None
        exact_body = None

        def sent(request):
            if (
                str(request.url) != endpoint
                or request.method != "POST"
                or request.headers.get("X-Client-Request-Id") != str(unit_id)
                or exact_body is None
                or request.content != exact_body
            ):
                raise ValueError("Provider transport differs from bound request")
            wire = digest(request.content)
            with factory() as session:
                receipt = session.get(UnitExecution, unit_id).provider_request_hash
            if receipt != wire:
                raise ValueError("Provider body differs from the production dispatch receipt")
            campaign.reserve(slot, unit_id, receipt, wire)

        def received_response(response):
            nonlocal received
            if str(response.request.url) != endpoint:
                raise ValueError("Unexpected provider response origin")
            received = response_metadata(response)

        class BoundProvider(OpenAIExtractionProvider):
            def execute(self, request):
                nonlocal exact_body
                body = responses_body(request, request.response_model)
                content = body["input"][0]["content"]
                expected_types = (
                    ["input_image"] if stage == RECOGNITION else ["input_text", "input_image"]
                )
                png = base64.b64decode(content[-1]["image_url"].split(",", 1)[1], validate=True)
                if (
                    request.stage != stage
                    or request.work_unit_id != unit_id
                    or request.attempt_number != 1
                    or [item["type"] for item in content] != expected_types
                    or content[-1]["detail"] != "high"
                    or digest(png) != spec["image_sha256"]
                    or body["model"] != "gpt-6-luna"
                    or body["service_tier"] != "default"
                    or body["store"] is not False
                    or body["max_output_tokens"] != 16384
                    or body.get("reasoning")
                    != (None if stage == RECOGNITION else {"effort": "medium"})
                ):
                    raise ValueError("Source or provider parameters changed")
                exact_body = encoded_body(body)
                wire_hash = digest(exact_body)
                if expected_body_sha256 is not None and wire_hash != expected_body_sha256:
                    raise ValueError("Bound request body differs from the paired preflight")
                if stage == RECOGNITION and wire_hash != spec["recognition_body_sha256"]:
                    raise ValueError("Frozen recognition body changed")
                if stage == ATTRIBUTES:
                    with factory() as session:
                        unit = session.get(ExtractionWorkUnit, unit_id)
                        current = prerequisite_result(session, unit)
                        if current is None or current.result_hash != parent_hash:
                            raise ValueError("Recognition prerequisite changed")
                with (archive / f"{slot}.request-pin.json").open("x") as stream:
                    json.dump(
                        {"body_sha256": wire_hash, "prerequisite_sha256": parent_hash}, stream
                    )
                return super().execute(request)

        def provider(claim, sdk):
            if (
                claim.profile.identity_hash != self.expected_profile
                or claim.profile.max_attempts != 1
                or claim.profile.timeout_seconds != 100
            ):
                raise ValueError("Production claim differs from the frozen execution profile")
            return BoundProvider(self.ctx["settings"], claim.profile, sdk)

        archive = self.archive
        with httpx2.Client(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            event_hooks={"request": [sent], "response": [received_response]},
        ) as http:
            sdk = openai.OpenAI(
                api_key=api_key,
                max_retries=0,
                http_client=http,
                base_url=endpoint.removesuffix("/responses"),
            )
            execute_unit(
                unit_id,
                factory,
                self.ctx["storage"],
                self.ctx["settings"],
                partial(provider, sdk=sdk),
                audit_storage=offline_store,
            )

        with factory() as session:
            entry = campaign.db.execute(
                "SELECT request_hash FROM dispatch WHERE slot=?", (slot,)
            ).fetchone()
            audit = session.get(ResponseAudit, unit_id)
            if not entry or received is None or audit is None or audit.request_hash != entry[0]:
                raise RuntimeError("No verifiable dispatch and audit settlement")
            if audit_reader is None:
                with closing(offline_store.get(audit.object_key)) as stream:
                    raw = stream.read(audit.output_bytes + 1)
            else:
                raw = audit_reader(unit_id)
            audited = digest(raw)
            if len(raw) != audit.output_bytes or audited != audit.output_sha256:
                raise RuntimeError("Audit integrity mismatch")
            campaign.verify_response(slot, unit_id, received, audited)
            result = session.get(StageResult, unit_id)
            if result is None and not audit.fatal_diagnostics:
                raise RuntimeError("No published result or fatal admission diagnostics")
            payload = result.payload if result else None
            from sqlalchemy import select

            from powerforge_extraction.publication_records import (
                AttributeOwner,
                Candidate,
                Fragment,
            )

            attempt = session.get(ExtractionWorkUnit, unit_id)
            record = {
                "stage": stage,
                "status": str(attempt.status),
                "error": attempt.error_code,
                "performance": attempt.performance,
                "result": payload,
                "audit_sha256": audited,
                "received": audit.received,
                "accepted": audit.accepted,
                "quarantined": audit.quarantined,
                "diagnostics": audit.fatal_diagnostics,
                "rejections": audit.rejections,
                "usage": received["usage"],
            }
            candidates = list(
                session.execute(
                    select(Candidate.__table__)
                    .where(Candidate.work_unit_id == unit_id)
                    .order_by(Candidate.ordinal)
                ).mappings()
            )
            ids = [row["id"] for row in candidates]
            record["candidates"] = [dict(row) for row in candidates]
            for relation in (AttributeOwner, Fragment):
                rows = session.execute(
                    select(relation.__table__)
                    .where(relation.candidate_id.in_(ids))
                    .order_by(relation.ordinal)
                ).mappings()
                record[relation.__tablename__] = [dict(row) for row in rows]
            with (archive / f"{slot}.output").open("xb") as stream:
                stream.write(raw)
            with (archive / f"{slot}.settlement.json").open("x") as stream:
                json.dump(record, stream, default=str)
        campaign.finish(slot)
        return record
