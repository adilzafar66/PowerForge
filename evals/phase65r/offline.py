"""Command line for request preflight, offline execution, and reference scoring."""

import argparse
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock
from time import monotonic

import pymupdf

from powerforge_extraction.identities import identity_hash

from .contracts import provider_schema
from .ledger import inspect, locked_run, publish, read_json, settle, verify_settlement
from .planning import consolidate
from .requests import (
    DOCUMENT_CONSOLIDATION,
    PAGE_ANALYSIS,
    Profile,
    UnavailablePage,
    analysis_batches,
    models_for,
    render_pages,
    reserve_usd,
    sha,
    source_bytes,
)
from .scoring import score


class OfflineRunner:
    """Schedule fixture work within a shared process-wide slot budget."""

    def __init__(self, profile: Profile | None = None):
        self.profile = profile or Profile()
        self.material = self.profile.material()
        self.slots = BoundedSemaphore(self.profile.global_slots)

    def run(
        self,
        pdf_path,
        directory,
        reply=None,
        *,
        retry_failed=False,
        stage_one_preview=None,
        dense_preview=False,
        verification_source=None,
    ):
        if verification_source is not None and (reply is not None or stage_one_preview is not None):
            raise ValueError("Trial verification requires archived settlements")
        started = monotonic()
        pdf_bytes = source_bytes(pdf_path, self.profile)
        source = sha(pdf_bytes)
        with locked_run(directory), pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
            if not len(pdf) or pdf.needs_pass:
                raise ValueError("Source must be a nonempty readable PDF")
            units = directory / "units"
            units.mkdir(mode=0o700, exist_ok=True)
            binding = {"source_sha256": source, "page_count": len(pdf), "profile": self.material}
            if verification_source is not None and (
                read_json(verification_source / "manifest.json") != binding
                or directory.resolve() == verification_source.resolve()
            ):
                raise ValueError("Trial archive must match the source and current profile")
            manifest = directory / "manifest.json"
            if manifest.is_file() and read_json(manifest) != binding:
                raise ValueError("Run directory is already bound to a different source or profile")
            publish(manifest, binding)
            requests = []
            rows = []
            active = peak = 0
            lock = Lock()

            def execute(request, transport=reply):
                nonlocal active, peak
                if verification_source is not None:
                    archived = verification_source / "units" / request.identity
                    attempt = read_json(archived / "latest.json")
                    digest = verify_settlement(archived, request, attempt)
                    result = attempt | {"admission_sha256": digest}
                elif transport is None:
                    result = None
                    inspect(units, request)
                else:
                    with self.slots:
                        with lock:
                            active += 1
                            peak = max(active, peak)
                        try:
                            result = settle(units, request, transport, retry_failed)
                        finally:
                            with lock:
                                active -= 1
                with lock:
                    requests.append(request.summary())
                return result

            analysis_started = monotonic()
            batches = analysis_batches(
                render_pages(pdf, self.profile), source, self.profile, self.material
            )
            with ThreadPoolExecutor(self.profile.per_document) as pool:
                for group in batched(batches, self.profile.per_document):
                    admitted = [
                        request for request in group if not isinstance(request, UnavailablePage)
                    ]
                    attempts = iter(pool.map(execute, admitted))
                    for batch in group:
                        if isinstance(batch, UnavailablePage):
                            rows.append(
                                {
                                    "page": batch.page,
                                    "status": batch.reason,
                                    "analysis": None,
                                    "settlement_identity": identity_hash(
                                        {
                                            "source": source,
                                            "page": batch.page,
                                            "status": batch.reason,
                                        }
                                    ),
                                    "rendition": None,
                                }
                            )
                            continue
                        attempt = next(attempts)
                        data = (attempt or {}).get("output") or {}
                        output = {page["page"]: page for page in data.get("pages", [])}
                        status = attempt["status"] if attempt else "prepared"
                        page_statuses = (attempt or {}).get("page_statuses", {})
                        diagnostics = (attempt or {}).get("diagnostics", [])
                        upstream = (
                            attempt["admission_sha256"]
                            if attempt
                            else identity_hash(
                                {
                                    "request_identity": batch.identity,
                                    "status": status,
                                }
                            )
                        )
                        rows.extend(
                            {
                                "page": page,
                                "status": page_statuses.get(str(page), status),
                                "analysis": output.get(page),
                                "admission_diagnostics": [
                                    issue for issue in diagnostics if page in issue["pages"]
                                ],
                                "settlement_identity": upstream,
                                "rendition": rendition,
                            }
                            for page, rendition in zip(batch.pages, batch.rendition, strict=True)
                        )
            if [row["page"] for row in rows] != list(range(1, len(pdf) + 1)):
                raise ValueError("Missing or repeated page in the local index")
            analysis_ms = round((monotonic() - analysis_started) * 1000, 2)
            result = None
            if reply is not None or verification_source is not None:
                result = consolidate(source, rows, self.profile, self.material, execute)
                publish(directory / "plan.json", binding | result)
            if stage_one_preview is not None:
                # Synthetic compact rows exercise actual Stage 1 request planning without
                # creating purported analysis or an accuracy result for a private source.
                preview_rows = [
                    row
                    | {"analysis": stage_one_preview(row["page"])}
                    | ({"status": "completed"} if self.profile.attribute_routing else {})
                    if row["status"] == "prepared"
                    else row
                    for row in rows
                ]

                def preview(request):
                    execute(request, None)
                    if self.profile.attribute_routing:
                        output = preview_attribute_window(request.pages, dense=dense_preview)
                        return {
                            "status": "completed",
                            "result_sha256": identity_hash(output),
                            "output": output,
                        }
                    return {"status": "preview_only", "result_sha256": None, "output": None}

                consolidate(source, preview_rows, self.profile, self.material, preview)
            publish(directory / "page-analysis.json", binding | {"pages": rows})
            requests.sort(
                key=lambda item: (
                    item["stage"] != PAGE_ANALYSIS,
                    len(item["pages"]),
                    item["pages"][0],
                )
            )
            summary = binding | {
                "mode": "offline_replay" if reply is not None else "preflight",
                "page_statuses": dict(Counter(row["status"] for row in rows)),
                "requests": requests,
                "analysis_requests": sum(item["stage"] == PAGE_ANALYSIS for item in requests),
                "consolidation_requests": sum(
                    item["stage"] == DOCUMENT_CONSOLIDATION for item in requests
                ),
                "preview_consolidation_uses_synthetic_rows": stage_one_preview is not None,
                "estimated_input_total": sum(item["estimated_input_tokens"] for item in requests),
                "max_output_total": sum(item["max_output_tokens"] for item in requests),
                "estimated_request_reservation_usd": round(
                    sum(
                        reserve_usd(
                            item["estimated_input_tokens"], item["max_output_tokens"], self.profile
                        )
                        for item in requests
                    ),
                    6,
                ),
                "peak_offline_overlap_per_document": peak,
                "offline_analysis_ms": analysis_ms,
                "offline_wall_ms": round((monotonic() - started) * 1000, 2),
            }
            publish(directory / "summary.json", summary)
            return summary, result


def verify_trial_plan(source_pdf: Path, plan_path: Path) -> dict:
    """Rebuild the trial from its bound requests and archived admissions before scoring."""
    try:
        trial = read_json(plan_path)
        if not isinstance(trial, dict) or not isinstance(trial.get("profile"), dict):
            raise ValueError("Expected a plan with a bound request profile")
        settings = {
            key: value
            for key, value in trial["profile"].items()
            if key not in {"renderer", "contracts"}
        }
        if settings.get("attribute_routing") is not True:
            raise ValueError("Expected the dedicated attribute-routing profile")
        with TemporaryDirectory(prefix="phase65r-trial-") as scratch:
            OfflineRunner(Profile(**settings)).run(
                source_pdf, Path(scratch), verification_source=plan_path.parent
            )
            verified = read_json(Path(scratch) / "plan.json")
        timing = "offline_consolidation_ms"
        if identity_hash({key: value for key, value in trial.items() if key != timing}) != (
            identity_hash({key: value for key, value in verified.items() if key != timing})
        ):
            raise ValueError("Stored plan differs from the archived admissions")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise ValueError(f"Inconsistent trial plan or archive. {exc}") from exc
    return verified


def preview_row(page: int, *, attribute_routing: bool = False, dense: bool = False) -> dict:
    """A synthetic normal-density shape with no corpus-dependent cues."""
    row = {
        "page": page,
        "page_type": "TECHNICAL_DATASHEET",
        "relevance": "relevant",
        "roles": ["support"],
        "relevance_reason": "Operating limits for a referenced generator.",
        "equipment": [
            {
                "type": "SYNCHRONOUS_GENERATOR",
                "context": "reference",
                "subtype": None,
                "other_label": None,
            }
        ],
        "references": [{"kind": "drawing", "text": f"A-{page:04}"}],
        "section_hint": "Equipment data",
        "continuation_hint": None,
        "uncertainty_reasons": [],
    }
    if attribute_routing:
        row["attribute_evidence"] = [
            {
                "basis": "selection_dependent",
                "equipment_type": "LV_BREAKER",
                "field_family": "rating",
                "anchor": "Marked frame and voltage row",
            },
            {
                "basis": "corroborating",
                "equipment_type": "LV_BREAKER",
                "field_family": "protection",
                "anchor": "Trip curves for available options",
            },
        ]
        if dense:
            row["attribute_evidence"][0]["anchor"] = (
                f"Frame designation and marked rating row {page:03}"
            )
            row["attribute_evidence"][1].update(
                basis="direct", anchor=f"Protection curve marked operating point {page:03}"
            )
    return row


def preview_attribute_window(pages: tuple[int, ...], *, dense: bool = False) -> dict:
    """Populate reduction previews with synthetic window proposals, not source findings."""
    first, last = pages[0], pages[-1]
    span = [{"first": first, "last": last}]
    targets = pages[1:33] if dense else pages[1::3][:32]
    return {
        "document_type": "MIXED_DOCUMENT",
        "equipment": [],
        "sections": [
            {
                "section_id": "window",
                "label": "Illustrative equipment data",
                "type": "TECHNICAL_DATASHEET",
                "pages": span,
            }
        ],
        "relationships": [
            {
                "source": first,
                "target": page,
                "kind": "selection_to_reference",
                "reason": (
                    "Model selection identifies the applicable marked configuration "
                    f"on source page {page:03}"
                    if dense
                    else "Illustrative selection to rating-table relationship"
                ),
            }
            for page in targets
        ],
        "uses": [{"pages": span, "uses": ["support"], "reason": "Illustrative reference data"}],
        "unresolved": [],
        "attribute_candidates": [
            {
                "page": page,
                "hint": hint,
                "selection_page": first if hint == 1 else None,
                "reason": (
                    f"Marked applicability on engineering selection row {page:03} cue {hint}"
                    if dense
                    else "Illustrative selected rating row that needs a second page"
                ),
            }
            for page in (pages[1:21] if dense else targets)
            for hint in ((1, 2) if dense else (1,))
        ],
    }


def main() -> None:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preflight = commands.add_parser("preflight", help="Render and build local requests")
    replay = commands.add_parser("replay", help="Settle exact requests using local JSON fixtures")
    for command in (preflight, replay):
        command.add_argument("source", type=Path)
        command.add_argument("directory", type=Path)
        command.add_argument("--attribute-routing", action="store_true")
    preflight.add_argument("--preview-consolidation", action="store_true")
    preflight.add_argument("--dense-preview", action="store_true")
    replay.add_argument("replies", type=Path, help="Local <request identity>.json envelopes")
    replay.add_argument("--retry-failed", action="store_true", help="Re-read failed local fixtures")
    schemas = commands.add_parser("schemas", help="Export the exact provider schemas locally")
    schemas.add_argument("directory", type=Path)
    schemas.add_argument("--attribute-routing", action="store_true")
    evaluation = commands.add_parser("score", help="Compare a local plan to private reference data")
    evaluation.add_argument("plan", type=Path)
    evaluation.add_argument("reference", type=Path)
    evaluation.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "schemas":
        args.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        for stage, schema in models_for(args.attribute_routing).items():
            publish(args.directory / f"{stage}.schema.json", provider_schema(schema))
        print("Structured Output schemas written.")
        return
    if args.command == "score":
        report = score(read_json(args.plan), read_json(args.reference))
        publish(args.output, report)
        print("Local score written.")
        return
    reply = None
    if args.command == "replay":

        def reply(request):
            path = args.replies / f"{request.identity}.json"
            return read_json(path) if path.is_file() else None

    # The attribute schema needs more input headroom on large image batches.
    profile = Profile(
        attribute_routing=args.attribute_routing,
        page_batch=19 if args.attribute_routing else 20,
    )
    dense_preview = getattr(args, "dense_preview", False)
    if dense_preview and not (profile.attribute_routing and args.preview_consolidation):
        parser.error("--dense-preview requires --attribute-routing and --preview-consolidation")
    preview = None
    if getattr(args, "preview_consolidation", False):

        def preview(page):
            return preview_row(
                page, attribute_routing=profile.attribute_routing, dense=dense_preview
            )

    summary, _ = OfflineRunner(profile).run(
        args.source,
        args.directory,
        reply,
        retry_failed=getattr(args, "retry_failed", False),
        stage_one_preview=preview,
        dense_preview=dense_preview,
    )
    print(
        f"{summary['analysis_requests']} Page Analysis, "
        f"{summary['consolidation_requests']} Document Consolidation requests prepared offline."
    )


if __name__ == "__main__":
    main()
