"""Export sanitized measurements from the restricted G2 ledger and audits."""

import json
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

from g2_preflight import HERE
from preflight import digest, encoded, read

from powerforge_extraction.response_diagnostics import read_response_json


def export(directory):
    path = HERE / "g2_preflight.json"
    matrix = read(path)
    ledger = directory / "ledger.sqlite"
    with sqlite3.connect(f"{ledger.as_uri()}?mode=ro", uri=True) as db:
        assert db.execute("SELECT digest FROM campaign").fetchall() == [
            (digest(path.read_bytes()),)
        ]
        dispatched = {
            row[0]: row[1:]
            for row in db.execute(
                "SELECT slot, unit, request_hash, wire_hash, reservation, state FROM dispatch"
            )
        }
        provider = {
            row[0]: row[1:]
            for row in db.execute(
                "SELECT slot, response_id, model, service_tier, diagnostics, usage "
                "FROM provider_response"
            )
        }
    entries = []
    for i, spec in enumerate(matrix["slots"], 1):
        slot = spec["slot"]
        entry = {k: spec[k] for k in ("slot", "document", "arm", "pages", "body_bytes")}
        row = dispatched.get(slot)
        entry["state"] = row[-1] if row else "unused"
        if row:
            unit, manifest, wire_hash, reservation, state = row
            prefix = directory / f"{i:02}"
            assert manifest == spec["manifest_sha256"]
            assert (
                wire_hash
                == spec["body_sha256"]
                == digest(prefix.with_suffix(".request").read_bytes())
            )
            entry.update(body_sha256=wire_hash, reserved_microusd=reservation)
            transport_path = prefix.with_suffix(".transport")
            if transport_path.is_file():
                transport = read(transport_path)
                envelope = prefix.with_suffix(".envelope").read_bytes()
                assert transport["body_sha256"] == wire_hash
                assert transport["envelope_sha256"] == digest(envelope)
                assert transport["correlation"] == unit
                entry.update(
                    http_status=transport["status"],
                    seconds=transport["seconds"],
                    envelope_sha256=transport["envelope_sha256"],
                )
            if state == "settled":
                record = read(prefix.with_suffix(".result"))
                response_id, model, tier, issues, usage = provider[slot]
                assert model == matrix["model"] and tier == matrix["service_tier"]
                assert json.loads(issues) == [] and json.loads(usage) == record["usage"]
                assert record["response_id_sha256"] == digest(response_id.encode())
                assert record["slot"] == slot and record["attempt"] == unit
                assert record["body_sha256"] == wire_hash
                assert record["envelope_sha256"] == entry["envelope_sha256"]
                payload = read_response_json(envelope)
                assert payload["id"] == response_id
                parts = [
                    part["text"].encode()
                    for msg in payload.get("output", [])
                    if msg.get("type") == "message"
                    for part in msg.get("content", [])
                    if part.get("type") == "output_text"
                ]
                if record["output_sha256"]:
                    output = prefix.with_suffix(".output").read_bytes()
                    assert parts == [output] and record["output_sha256"] == digest(output)
                else:
                    assert not parts
                result = record["result"]
                equipment = result["equipment"] if result else []
                entry.update(
                    {
                        k: record[k]
                        for k in (
                            "output_sha256",
                            "response_id_sha256",
                            "issue",
                            "usage",
                            "estimated_cost_usd",
                        )
                    }
                )
                entry.update(
                    result_sha256=digest(encoded(result)),
                    admitted=result is not None,
                    equipment=len(equipment),
                    edges=sum(len(e["relevant_pages"]) for e in equipment),
                    no_usable_type_locator=sum(not e["type_locations"] for e in equipment),
                    tagged_no_usable_tag_locator=sum(
                        e["tag"] is not None and not e["tag_locations"] for e in equipment
                    ),
                    locator_diagnostics=len(result["diagnostics"]) if result else 0,
                )
        entries.append(entry)
    return {
        "version": "f1-c4-g2-results-v1",
        "matrix_sha256": digest(path.read_bytes()),
        "known_cost_usd": str(
            sum(Decimal(e["estimated_cost_usd"]) for e in entries if e.get("estimated_cost_usd"))
        ),
        "slots": entries,
    }


if __name__ == "__main__":
    print(json.dumps(export(Path(sys.argv[1]).resolve()), indent=2))
