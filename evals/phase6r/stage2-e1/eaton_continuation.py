"""Authorize only the unused E2 suffix of the verified Eaton interruption."""

import hashlib
import json
import sqlite3
from contextlib import closing

ORIGINAL_LEDGER_SHA256 = "657bad512628425122d791833c495f3ba9aa35976e8cef5c3c75a41afeb4a2c6"
EATON_BASELINE_BODY = "4c39d2f13c2649caf09c3c3f4842c621533d92c2817287bbd6ea0d03a57e03eb"
EATON_BASELINE_OUTPUT = "a9d76c38a60ec2f67aa9d8a9c706592e3db5fbe6cd53510a4900c7cb13475a40"
EATON_PEER_BODY = "60f090ab31c14e3c0efb6b5728a316fe5940ec428df442c82fdb7c9ffc7d07d5"
EATON_MASKED_BODY = "57c364c17690ed1c5114600f70ff1ed3c676e260b33789fbac098f9343504aba"
EATON_RECOGNITION_OUTPUT = "61cdb911ddb2938846b2f7c5d033e6aa95d150003151e81db975103f47f1249a"
SKIPPED = {"H04A", "H04B"}
DISPOSITION = "consumed_unsettled"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def archived_slot(original, segment, slot):
    arm = "A" if slot.endswith("R") else slot[-1]
    for root in (original, segment):
        archive = root / arm / "audit"
        if (archive / f"{slot}.request-pin.json").is_file():
            return archive
    raise ValueError(f"Missing archived request for {slot}")


def prepare_eaton_ledger(original, segment, target, spec):
    """Back up the live prefix without opening the original ledger for writes."""
    ledger = original / "dispatch.sqlite"
    if sha(ledger) != ORIGINAL_LEDGER_SHA256 or read(original / "matrix.json") != spec:
        raise ValueError("The approved Eaton ledger or matrix has changed")
    archive_recovery = original.parent / "eaton-offline-recovery"
    recovery = read(archive_recovery / "E02A.offline-summary.json")
    ordered = [row["slot"] for row in spec["slots"] if row["slot"] not in SKIPPED]
    split = ordered.index("E02B")
    with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as source:
        rows = source.execute("""
            SELECT d.slot, d.state, d.request_hash, d.wire_hash, d.reservation, p.response_id
            FROM dispatch d LEFT JOIN provider_response p USING(slot) ORDER BY d.rowid
        """).fetchall()
        if (
            source.execute("SELECT digest FROM campaign").fetchall()
            != [(sha(original / "matrix.json"),)]
            or [row[0] for row in rows] != ordered[:split]
            or len(rows) != 36
        ):
            raise ValueError("The ledger is outside the approved continuation prefix")
        for slot, state, receipt, wire, reservation, response_id in rows:
            evidence = archived_slot(original, segment, slot)
            pin = read(evidence / f"{slot}.request-pin.json")
            if receipt != wire or receipt != pin["body_sha256"] or reservation != 537288:
                raise ValueError(f"Invalid dispatch binding for {slot}")
            if slot == "E02A":
                if (
                    state != "reserved"
                    or response_id is not None
                    or receipt != EATON_BASELINE_BODY
                    or recovery["request_sha256"] != receipt
                    or recovery["prerequisite_sha256"] != pin["prerequisite_sha256"]
                    or recovery["ledger_sha256_before_and_after"] != ORIGINAL_LEDGER_SHA256
                    or recovery["response_sha256"] != EATON_BASELINE_OUTPUT
                    or sha(archive_recovery / "E02A.retained-output.json") != EATON_BASELINE_OUTPUT
                ):
                    raise ValueError("The unsettled Eaton attempt differs from the reviewed record")
                continue
            result = read(evidence / f"{slot}.settlement.json")
            if (
                state != "settled"
                or not response_id
                or result["status"] != "COMPLETED"
                or sha(evidence / f"{slot}.output") != result["audit_sha256"]
                or (slot == "E02R" and result["audit_sha256"] != EATON_RECOGNITION_OUTPUT)
            ):
                raise ValueError(f"Invalid archived settlement for {slot}")
        allowed = ordered[split:]
        if len(allowed) != 19 or (len(rows) + len(allowed)) * 537288 != 29550840:
            raise ValueError("The Eaton continuation exceeds its authorized reservation")
        with closing(sqlite3.connect(target)) as copy:
            source.backup(copy)
            changed = copy.execute(
                "UPDATE dispatch SET state=? WHERE slot='E02A' AND state='reserved'",
                (DISPOSITION,),
            ).rowcount
            if changed != 1:
                raise ValueError("The copied ledger lacks the exact outstanding slot")
            copy.commit()
    if sha(ledger) != ORIGINAL_LEDGER_SHA256:
        raise ValueError("The original ledger changed while preparing the continuation")
    return allowed


def verify_eaton_frame(frame):
    if frame != {"body_hash": EATON_PEER_BODY, "masked_hash": EATON_MASKED_BODY}:
        raise ValueError("The Eaton refined request changed from the verified preflight")
