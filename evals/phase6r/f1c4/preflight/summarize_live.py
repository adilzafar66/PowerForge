"""Verify the restricted audit and export the frozen downstream scoring offline."""

import argparse
import json
import sqlite3
from decimal import Decimal
from pathlib import Path

from harness import HERE, digest, finalize, load, score, summary, wire


def export(directory):
    manifest = load("manifest.json")
    packets = {p["id"]: p for p in load("packets.json")}
    baselines = load("baseline.json")
    gold = load("gold.json")
    with sqlite3.connect(f"{(directory / 'ledger.sqlite').as_uri()}?mode=ro", uri=True) as db:
        manifest_hash = digest((HERE / "manifest.json").read_bytes())
        assert db.execute("SELECT digest FROM campaign").fetchall() == [(manifest_hash,)]
        dispatch = {
            row[0]: row[1:]
            for row in db.execute(
                "SELECT slot,unit,request_hash,wire_hash,reservation,state FROM dispatch"
            )
        }
        responses = {
            row[0]: row[1:]
            for row in db.execute(
                "SELECT slot,response_id,model,service_tier,diagnostics,usage "
                "FROM provider_response"
            )
        }
    results = []
    for spec in manifest["slots"]:
        slot = spec["slot"]
        entry = {"slot": slot, "cohort": spec["cohort"], "state": "unused"}
        if slot in dispatch:
            unit, source_hash, wire_hash, reservation, state = dispatch[slot]
            assert source_hash == spec["source_sha256"]
            assert wire_hash == spec["body_sha256"]
            request = directory / f"{slot}.request"
            if request.is_file():
                assert digest(request.read_bytes()) == wire_hash
            entry |= {"state": state, "body_sha256": wire_hash, "reserved_microusd": reservation}
        output = None
        if entry["state"] == "settled":
            record = json.loads((directory / f"{slot}.result").read_bytes())
            response_id, model, tier, diagnostics, usage = responses[slot]
            envelope = (directory / f"{slot}.envelope").read_bytes()
            transport = json.loads((directory / f"{slot}.transport").read_bytes())
            body = json.loads(envelope)
            assert transport["attempt"] == unit and transport["body_sha256"] == wire_hash
            assert transport["status"] == 200 and digest(envelope) == record["envelope_sha256"]
            assert body["id"] == response_id and model == manifest["model"]
            assert tier == manifest["service_tier"] and json.loads(diagnostics) == []
            assert json.loads(usage) == record["usage"] and record["body_sha256"] == wire_hash
            output_path = directory / f"{slot}.output"
            if output_path.is_file():
                output = output_path.read_bytes()
                assert record["output_sha256"] == digest(output)
                texts = [
                    p["text"].encode()
                    for m in body["output"]
                    if m["type"] == "message"
                    for p in m["content"]
                    if p["type"] == "output_text"
                ]
                assert texts == [output]
            else:
                assert record["output_sha256"] is None
            if record["state"] != "completed" or record["refusal"]:
                output = None
            entry |= {
                k: record[k]
                for k in (
                    "seconds",
                    "envelope_sha256",
                    "output_sha256",
                    "usage",
                    "estimated_cost_usd",
                )
            }
        final = finalize(packets[slot], output)
        scores = score(packets[slot], gold[slot], final)
        if entry["state"] == "settled":
            assert final == record["result"] and scores == record["scores"]
        entry |= {
            "final_sha256": digest(wire(final)),
            "semantic_status": final["semantic_status"],
            "physical": final["physical"],
            "configurations": final["configurations"],
            "admitted_actions": final["admitted_actions"],
            "provider_rejections": final["provider_rejections"],
            "scores": scores,
            "baseline_summary": baselines[slot]["summary"],
            "hybrid_summary": summary(scores),
        }
        results.append(entry)
    return {
        "manifest_sha256": manifest_hash,
        "known_estimated_usd": str(
            sum(
                Decimal(r["estimated_cost_usd"])
                for r in results
                if r.get("estimated_cost_usd") is not None
            )
        ),
        "slots": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    print(json.dumps(export(parser.parse_args().archive.resolve()), indent=2))
