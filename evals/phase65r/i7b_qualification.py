"""Freeze and verify the I.7B paired comparison, or replay its private receipts."""

import argparse
import json
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path

import httpx
from dotenv import dotenv_values

from powerforge_extraction.identities import identity_hash
from powerforge_extraction.unified.admission import admit_attributes
from powerforge_extraction.unified.batching import (
    LEGACY_BATCH_VERSION,
    BatchRequest,
    _build_batch,
    admit_batch,
)
from powerforge_extraction.unified.launch import limits
from powerforge_extraction.unified.profile import PROFILE
from powerforge_extraction.unified.provider import generation_usage, reserve_cost
from powerforge_extraction.unified.requests import UnifiedRequest
from powerforge_extraction.unified.source import digest
from powerforge_shared.config import Settings

from .direct_review import private_destination
from .h6_batch import run_batch
from .h6_scoring import verify_receipts
from .i7a_batching_replay import archived_plan
from .ledger import locked_run, publish, read_json

CALL_LIMIT = 15
INPUT_LIMIT = 60_000
OUTPUT_LIMIT = 32_768
CEILING = Decimal("3.36")
CASES = (
    ("identical", "r13h9f", "mixed_drawings_eaton_2", (7, 8, 9, 10), "LV_BREAKER"),
    ("overlap", "r13h9f", "dist_drawings_schneider", (8, 9, 10, 11), "LV_BREAKER"),
    ("bus", "r13h11b", "mixed_drawings_schneider", (37, 38, 39, 40), "BUS"),
)


@dataclass(frozen=True)
class Trial:
    key: str
    arm: str
    entry: dict
    request: UnifiedRequest
    batch: BatchRequest | None = None

    @property
    def wire(self):
        return self.request.wire

    @property
    def count_wire(self):
        return self.request.count_wire

    def reserve(self, count):
        return reserve_cost(count)


def frozen_batch(source, recognition, plan, ordinals):
    """Reconstruct explicit historical case membership, without running a legacy planner."""
    rows = {row.occurrence_id: row for row in recognition.occurrences}
    controls = {
        rows[item.unit.unit_id].ordinal: item
        for item in plan.requests
        if item.unit.kind == "individual"
    }
    return _build_batch(
        source,
        recognition,
        rows,
        tuple(controls[index] for index in ordinals),
        plan.limits,
        {},
        version=LEGACY_BATCH_VERSION,
    )


def trials(sources, archive):
    requests = []
    transport = limits(Settings(_env_file=None))
    for case, cohort, document, ordinals, equipment_type in CASES:
        live = archive / cohort / "live"
        receipt = next(item for item in read_json(live / "results.json") if item["key"] == document)
        source, recognition, plan = archived_plan(sources, live, cohort, receipt, transport)
        rows = {row.occurrence_id: row for row in recognition.occurrences}
        batch = frozen_batch(source, recognition, plan, ordinals)
        members = []
        for member in batch.members:
            control = member.control
            row = rows[control.unit.unit_id]
            if row.equipment_type != equipment_type:
                raise ValueError("Unexpected equipment type")
            members.append(
                {
                    "equipment_id": member.equipment_id,
                    "ordinal": row.ordinal,
                    "tag": row.tag,
                    "position": row.position,
                    "pages": list(control.pages),
                    "control_identity": control.identity,
                }
            )
        common = {
            "case": case,
            "document": document,
            "equipment_type": equipment_type,
            "source_sha256": source.binding.source_sha256,
            "recognition_response_sha256": receipt["response_sha256"],
        }
        for row, member in zip(members, batch.members, strict=True):
            requests.append(
                Trial(
                    f"{case}-{row['equipment_id']}",
                    "individual",
                    common | {"members": [row], "identity": member.control.identity},
                    member.control,
                )
            )
        requests.append(
            Trial(
                f"{case}-batch",
                "batch",
                common | {"members": members, "identity": batch.identity},
                batch.request,
                batch,
            )
        )
    if len(requests) != CALL_LIMIT or sum(item.reserve(INPUT_LIMIT) for item in requests) > CEILING:
        raise ValueError("Trial differs from the authorized call count or worst-case reservation")
    for item in requests:
        envelope = PROFILE.generation_envelope()
        body = json.loads(item.wire)
        if any(body[k] != v for k, v in envelope.items()) or (
            body["model"],
            body["reasoning"],
            body["max_output_tokens"],
            item.request.input_limit,
        ) != ("gpt-6.1-terra", {"effort": "low"}, OUTPUT_LIMIT, INPUT_LIMIT):
            raise ValueError("Generation settings do not match the approved profile")
    return requests


def freeze_or_verify(requests, target, reference, *, freeze=False):
    entries = [
        item.entry
        | {
            "key": item.key,
            "arm": item.arm,
            "body_sha256": digest(item.wire),
            "count_sha256": digest(item.count_wire),
        }
        for item in requests
    ]
    reference_hash = digest(reference.read_bytes())
    data = {"entries": entries, "reference_sha256": reference_hash}
    data["binding"] = identity_hash(data)
    with locked_run(target):
        if freeze:
            if (target / "manifest.json").exists():
                raise ValueError("Frozen trial already exists")
            for item in requests:
                (target / f"{item.key}.json").write_bytes(item.wire)
                (target / f"{item.key}-count.json").write_bytes(item.count_wire)
            publish(target / "manifest.json", data)
        elif read_json(target / "manifest.json") != data or any(
            (target / f"{item.key}.json").read_bytes() != item.wire
            or (target / f"{item.key}-count.json").read_bytes() != item.count_wire
            for item in requests
        ):
            raise ValueError(
                "Rebuilt requests or engineering reference differ from the frozen trial"
            )
    return data["binding"]


def _assertions(admission):
    return {
        "status": admission.status,
        "assertions": [
            {
                "ordinal": row.ordinal,
                "submitted": row.submitted,
                "canonical_value": row.canonical_value,
                "canonical_unit": row.canonical_unit,
            }
            for row in admission.assertions
        ],
        "diagnostics": [asdict(row) for row in admission.diagnostics],
    }


def settle(item, raw, exact_input):
    usage = generation_usage(raw, exact_input)
    envelope = json.loads(raw)
    receipt = envelope["usage"]
    if item.batch:
        result = admit_batch(item.batch, raw)
        admission = {
            "status": result.status,
            "diagnostics": [asdict(row) for row in result.diagnostics],
            "owners": {
                row.equipment_id: _assertions(row.admission) | {"response_position": row.ordinal}
                for row in result.results
            },
        }
    else:
        result = admit_attributes(item.request, raw)
        admission = {
            "status": result.status,
            "diagnostics": [],
            "owners": {item.entry["members"][0]["equipment_id"]: _assertions(result)},
        }
    admission["incomplete_details"] = envelope.get("incomplete_details")
    return receipt, usage.cost, admission


def execute(requests, live):
    import os

    credential = os.getenv("OPENAI_API_KEY") or dotenv_values(".env").get("OPENAI_API_KEY")
    if not credential:
        raise SystemExit("Local provider credential unavailable")
    with httpx.Client(
        base_url="https://api.openai.com",
        timeout=httpx.Timeout(600, connect=30),
        headers={"Authorization": f"Bearer {credential}", "Content-Type": "application/json"},
        follow_redirects=False,
        trust_env=False,
        transport=httpx.HTTPTransport(retries=0, trust_env=False),
    ) as client:
        return run_batch(
            requests,
            live,
            lambda wire: client.post("/v1/responses/input_tokens", content=wire).content,
            lambda wire: client.post("/v1/responses", content=wire).content,
            limits={"individual": (12, OUTPUT_LIMIT), "batch": (3, OUTPUT_LIMIT)},
            count_limit=CALL_LIMIT,
            input_limit=INPUT_LIMIT,
            ceiling=CEILING,
            all_within_capacity=True,
            settle=settle,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "verify", "execute", "replay"))
    parser.add_argument("sources", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--binding")
    args = parser.parse_args()
    target = private_destination(args.target)
    requests = trials(args.sources, args.archive)
    binding = freeze_or_verify(
        requests, target / "frozen", target / "reference.json", freeze=args.mode == "freeze"
    )
    print(f"Verified {len(requests)} request pairs. Binding {binding}", flush=True)
    if args.mode == "execute":
        if args.binding != binding:
            raise SystemExit("Execution requires the verified frozen manifest binding")
        execute(requests, target / "live")
    if args.mode in {"execute", "replay"}:
        results, admissions = verify_receipts(
            requests,
            target / "live",
            input_limit=INPUT_LIMIT,
            ceiling=CEILING,
            settle=settle,
        )
        print(json.dumps({"receipts": results, "admissions": admissions}, sort_keys=True))


if __name__ == "__main__":
    main()
