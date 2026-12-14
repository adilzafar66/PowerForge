"""Coordinate the two pinned runtimes using private, single-use campaign files."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep

from arms import ARMS, HERE, archive, environment, verify_arms
from eaton_continuation import (
    DISPOSITION,
    ORIGINAL_LEDGER_SHA256,
    prepare_eaton_ledger,
    verify_eaton_frame,
)

FILES = ("arm-pins.json", "historical-pages.json", "holdout-pages.json", "review-protocol.json")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    with path.open("x") as stream:
        json.dump(data, stream, sort_keys=True)


def pages():
    return [
        row
        for name in ("historical", "holdout")
        for row in read(HERE / f"{name}-pages.json")["pages"]
    ]


def matrix(rows, replay=False):
    slots = []
    for row in rows:
        common = {
            "page": row["page"],
            "pdf_sha256": row["pdf_sha256"],
            "image_sha256": row["provider_png_sha256"],
        }
        case = row["id"]
        slots.append(
            common
            | {
                "slot": case + "R",
                "stage": "EQUIPMENT_RECOGNITION",
                "recognition_body_sha256": row["recognition_body_sha256"],
            }
        )
        if not replay:
            slots.extend(
                common
                | {
                    "slot": case + arm,
                    "stage": "ATTRIBUTE_EXTRACTION",
                    "prerequisite": case + "R",
                }
                for arm in row["arm_order"]
            )
    return {
        "manifest_sha256": {name: digest((HERE / name).read_bytes()) for name in FILES},
        "slots": slots,
        "max_paid_admissions": len(slots),
        "max_context_tokens_per_call": 1_050_000,
        "max_output_tokens_per_call": 16_384,
        "model": "gpt-6-luna",
        "service_tier": "default",
        "tariff": {"reserved_per_call_usd": "0.537288", "proposed_hard_cap_usd": "30.65"},
    }


def wait(path, workers, seconds=3600):
    deadline = monotonic() + seconds
    while not path.exists():
        for arm, worker in workers.items():
            if worker.poll() is not None:
                raise RuntimeError(f"{arm} worker stopped. See its private log.")
        if monotonic() >= deadline:
            raise TimeoutError(path.name)
        sleep(0.1)
    return read(path)


def score_envelope(root, campaign, *, eaton=False):
    from sqlite3 import connect

    with connect(root / "dispatch.sqlite") as db:
        settled = db.execute("SELECT slot, state FROM dispatch ORDER BY rowid").fetchall()
    expected = [slot["slot"] for slot in campaign["slots"]]
    accepted = {slot: DISPOSITION if eaton and slot == "E02A" else "settled" for slot in expected}
    assert settled == [
        (slot, accepted[slot]) for slot in expected if (slot, accepted[slot]) in settled
    ]
    if eaton:
        assert ("E02A", DISPOSITION) in settled and ("E02B", "settled") in settled
        assert len(settled) <= 55
    for case in pages():
        assert (case["id"] + "R", "settled") in settled
    return {"pages": len(pages()), "settled_dispatches": sum(s == "settled" for _, s in settled)}


def verify_annotations(annotation_paths):
    for name, path in zip(("historical", "holdout"), annotation_paths, strict=True):
        manifest = read(HERE / f"{name}-pages.json")
        if digest(path.read_bytes()) != manifest["annotation_sha256"]:
            raise ValueError(f"{name} annotations differ from the frozen benchmark")


def resume_prefix(root, spec, *, live=None):
    from sqlite3 import connect

    if read(root / "matrix.json") != spec:
        raise ValueError("Cannot resume a different frozen matrix")
    with connect(f"{(root / 'dispatch.sqlite').as_uri()}?mode=ro", uri=True) as db:
        dispatch = db.execute(
            "SELECT slot, request_hash, state FROM dispatch ORDER BY rowid"
        ).fetchall()
        if live is not None:
            modes = db.execute("""
                SELECT response_id = ('resp_' || unit)
                FROM dispatch LEFT JOIN provider_response USING (slot)
            """).fetchall()
            if any(is_mock != (0 if live else 1) for (is_mock,) in modes):
                raise ValueError("The dispatch ledger belongs to a different provider mode")
    cases = [row["id"] for row in pages()]
    first = cases[: cases.index("D06")]
    expected = [x["slot"] for x in spec["slots"] if x["slot"][:-1] in first] + ["D06R"]
    if [slot for slot, _, _ in dispatch] != expected:
        raise ValueError("Continuation requires the exact settled D06 interruption prefix")
    for slot, receipt, state in dispatch:
        arm = "A" if slot.endswith("R") else slot[-1]
        archive = root / arm / "audit"
        pin = read(archive / f"{slot}.request-pin.json")
        result = read(archive / f"{slot}.settlement.json")
        if (
            state != "settled"
            or receipt != pin["body_sha256"]
            or result["status"] != "COMPLETED"
            or digest((archive / f"{slot}.output").read_bytes()) != result["audit_sha256"]
        ):
            raise ValueError("Continuation requires intact, verified original settlements")
    return len(first)


def run(root, source_dirs, annotations, live, rehearsal, resume=None, interrupt=False, eaton=None):
    os.umask(0o077)
    rows = pages()
    spec = matrix(rows)
    verify_annotations(annotations)
    if (eaton and (resume or interrupt)) or (interrupt and (live or resume)):
        raise ValueError("Only a new mock campaign can simulate an interruption")
    completed_pairs = resume_prefix(resume, spec, live=live) if resume else 0
    if eaton:
        completed_pairs = next(i for i, row in enumerate(rows) if row["id"] == "E02")
    if live:
        proof = read(rehearsal / "verified.json")
        assert proof["mode"] == "mock"
        assert proof["manifest_sha256"] == spec["manifest_sha256"]
        assert proof["adapter_sha256"] == adapter_identity()
        assert proof["audit_verified"] is True
        if eaton:
            assert proof["eaton_continuation"] and proof["new_dispatches"] == 17
            assert proof["source_ledger_sha256"] == ORIGINAL_LEDGER_SHA256
            assert os.environ["PF_E2_AUTHORIZATION"] == "E02B_19_MORE_ZERO_RETRIES"
        else:
            assert proof["profile_pairs"] == 16 and proof["settled_dispatches"] == 51
            if resume:
                assert proof["resumed_after_d06"] is True
            assert os.environ["PF_E2_AUTHORIZATION"] == "19_PAGES_57_CALLS_30_65_LUNA_STANDARD"
        assert os.environ["PF_E2_PROVIDER_KEY"]
    root.mkdir(mode=0o700, exist_ok=False)
    allowed = None
    if eaton:
        original, segment = eaton
        allowed = prepare_eaton_ledger(original, segment, root / "dispatch.sqlite", spec)
        write(
            root / "continuation.json",
            {
                "original_ledger_sha256": ORIGINAL_LEDGER_SHA256,
                "disposition": {
                    "slot": "E02A",
                    "state": DISPOSITION,
                    "reservation_microusd": 537288,
                },
                "allowed_new_slots": allowed,
            },
        )
    if live:
        marker = rehearsal.parent / "e2-live-started.json"
        if eaton:
            assert read(marker) == {"archive": str(original)}
            write(original.parent / "eaton-live-continuation-started.json", {"archive": str(root)})
        elif resume:
            assert read(marker) == {"archive": str(resume)}
            write(resume / "continuation-started.json", {"archive": str(root)})
        else:
            write(marker, {"archive": str(root)})
    pins = read(HERE / "arm-pins.json")
    verify_arms(pins)
    adapter = adapter_identity()
    replay = matrix(rows, replay=True)
    for name in FILES:
        (root / name).write_bytes((HERE / name).read_bytes())
    for name, data in (("matrix", spec), ("replay", replay)):
        write(root / f"{name}.json", data)
    workers = {}
    logs = []
    try:
        for arm, commit in ARMS.items():
            runtime = archive(commit, root / f"runtime-{arm}")
            env = environment(runtime) | {
                "PF_E2_DIR": str(root),
                "PF_E2_ARM": arm,
                "PF_E2_MODE": "live" if live else "mock",
                "PF_E2_SOURCES": json.dumps([str(path) for path in source_dirs]),
                "PF_E2_MATRIX_HASH": digest((root / "matrix.json").read_bytes()),
                "PF_E2_REPLAY_HASH": digest((root / "replay.json").read_bytes()),
                "DATABASE_URL": os.environ[f"PF_E2_DATABASE_URL_{arm}"],
                "PF_E2_CASES": json.dumps(
                    [row["id"] for row in rows[completed_pairs : (6 if interrupt else None)]]
                ),
            }
            if resume:
                env["PF_E2_RESUME"] = str(resume)
            if eaton:
                cases = [row["id"] for row in rows[completed_pairs:]]
                env.update(
                    PF_E2_EATON_SEGMENT=str(segment),
                    PF_E2_ALLOWED=json.dumps(allowed),
                    PF_E2_CASES=json.dumps(cases[1:] if arm == "A" else cases),
                )
            log = (root / f"{arm}.log").open("x")
            logs.append(log)
            workers[arm] = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-o",
                    "pythonpath=",
                    "-p",
                    "conftest",
                    "-p",
                    "no:cacheprovider",
                    "-qxs",
                    str(HERE / "test_full_matrix.py"),
                ],
                cwd=runtime,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        sequence = 0

        def command(arm, action, **args):
            nonlocal sequence
            sequence += 1
            target = root / arm / f"{sequence}.command"
            ready = target.with_suffix(".tmp")
            write(ready, {"action": action, **args})
            ready.rename(target)
            return wait(target.with_suffix(".result"), workers, seconds=300)

        for arm in ARMS:
            result = wait(root / arm / "ready.json", workers)
            assert result == {
                "pages": 6
                if interrupt
                else len(rows) - completed_pairs - int(bool(eaton) and arm == "A"),
                "audit_verified": True,
            }
        profile_pairs = completed_pairs
        for row in rows[completed_pairs:]:
            case = row["id"]
            if eaton and case == "E02":
                assert command("B", "replay_eaton", case=case)["outcome"] == "READY"
                frame = command("B", "prepare_attributes", case=case)
                verify_eaton_frame(frame)
                status = command("B", "attributes", case=case, **frame)
                print(case, "B", status["status"], flush=True)
                continue
            first = command("A", "recover" if resume and case == "D06" else "recognize", case=case)
            if first["outcome"] == "FAILED":
                print(case, "recognition failed; both attribute slots skipped", flush=True)
                continue
            mirror = command("B", "replay", case=case, **first)
            assert mirror == first
            if interrupt and case == "D06":
                break
            if first["outcome"] == "EMPTY":
                for arm in ARMS:
                    assert command(arm, "empty", case=case) == {"outcome": "EMPTY"}
                print(case, "no equipment; both Stage 2 skips published", flush=True)
                continue
            frames = {arm: command(arm, "prepare_attributes", case=case) for arm in ARMS}
            assert frames["A"]["masked_hash"] == frames["B"]["masked_hash"]
            assert frames["A"]["body_hash"] != frames["B"]["body_hash"]
            profile_pairs += 1
            for arm in row["arm_order"]:
                status = command(arm, "attributes", case=case, **frames[arm])
                print(case, arm, status["status"], flush=True)
        for arm in ARMS:
            command(arm, "stop")
        for arm, worker in workers.items():
            if worker.wait(timeout=60):
                raise RuntimeError(f"{arm} verification failed. See its private log.")
        if interrupt:
            assert resume_prefix(root, spec, live=False) == 5
            return
        totals = score_envelope(resume or root, spec, eaton=bool(eaton))
        assert adapter_identity() == adapter
        if eaton:
            assert digest((eaton[0] / "dispatch.sqlite").read_bytes()) == ORIGINAL_LEDGER_SHA256
            totals.update(
                new_dispatches=totals["settled_dispatches"] - 35,
                source_ledger_sha256=ORIGINAL_LEDGER_SHA256,
            )
            if not live:
                assert totals["new_dispatches"] == 17
        elif not live:
            assert totals["settled_dispatches"] == 51 and profile_pairs == 16
        write(
            root / "verified.json",
            totals
            | {
                "manifest_sha256": spec["manifest_sha256"],
                "adapter_sha256": adapter,
                "mode": "live" if live else "mock",
                "profile_pairs": profile_pairs,
                "audit_verified": True,
                "resumed_after_d06": resume is not None,
                "eaton_continuation": bool(eaton),
            },
        )
    finally:
        for worker in workers.values():
            if worker.poll() is None:
                worker.terminate()
        for log in logs:
            log.close()


def adapter_identity():
    return {
        path.name: digest(path.read_bytes())
        for path in (
            HERE / "matrix.py",
            HERE / "test_full_matrix.py",
            HERE.parent / "f1c5" / "screen_dispatch.py",
            HERE.parent / "f1c5" / "test_live_screen.py",
            HERE.parent / "f1b5" / "live_driver.py",
            HERE.parent / "f1b5" / "test_offline.py",
            HERE / "arms.py",
            HERE / "eaton_continuation.py",
        )
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("source_directories", type=Path, nargs="+")
    parser.add_argument("--annotations", nargs=2, type=Path, required=True)
    parser.add_argument("--verified-rehearsal", type=Path)
    parser.add_argument("--resume-from", type=lambda value: Path(value).resolve())
    parser.add_argument("--mock-interruption", action="store_true")
    parser.add_argument("--resume-eaton", type=lambda value: Path(value).resolve(), nargs=2)
    args = parser.parse_args()
    run(
        args.output.resolve(),
        [path.resolve() for path in args.source_directories],
        args.annotations,
        args.verified_rehearsal is not None,
        args.verified_rehearsal,
        args.resume_from,
        args.mock_interruption,
        args.resume_eaton,
    )
