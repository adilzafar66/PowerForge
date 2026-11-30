"""Reconstruct Stage 2 projections from frozen pages and recognition audits without network."""

import argparse
import json
import platform
import re
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

import pymupdf
from evaluate_sources import (
    native_words,
    prepare_arm,
    prepared_words,
    representations,
    settings_for,
)
from ocr_experiments import SWEEP, ExperimentOCR
from source_metrics import GLYPHS, Word, contains_center, find_words, reading_order

from extraction_worker.spatial_evaluation import MeteredStorage, derive, measure
from extraction_worker.tesseract import TesseractProvider
from powerforge_document_model.profile import DEFAULT_PROFILE
from powerforge_document_processing.native_spatial import extract_native
from powerforge_document_processing.rendering import open_rendered_pages
from powerforge_extraction.compact_context import reading_rows
from powerforge_extraction.enrichment_prepare import sha
from powerforge_extraction.enrichment_profiles import preparation_profile
from powerforge_extraction.extraction_profile import STAGES, extraction_profile
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.pinned_sources import load_bound
from powerforge_extraction.provider_body import encoded_body, responses_body
from powerforge_extraction.readable_context import reading_blocks
from powerforge_extraction.recognition import ImageRecognitionResult
from powerforge_extraction.stage_contracts import contract_hash
from powerforge_extraction.stage_execution import _build_request, project_page
from powerforge_shared.config import Settings

HERE = Path(__file__).resolve().parent
B5 = HERE.parent / "f1b5"


def read(path):
    return json.loads(path.read_bytes())


def literals(page):
    if "readings" in page:
        for ref, text, modality, alternates, issues, *box in reading_rows(page["readings"]):
            yield ref, text, modality, alternates, issues, box
    else:
        for block in reading_blocks(page):
            for line in block["lines"]:
                for ref, text, *boxes in line:
                    note = page.get("notes", {}).get(ref, {})
                    yield (
                        ref,
                        text,
                        "PREFERRED",
                        [v for _, v in note.get("alternatives", [])],
                        note.get("issues", []),
                        boxes[0] if boxes else [None] * 4,
                    )


def box_bounds(box):
    if any(v is None for v in box):
        return None
    x, y, width, height = map(float, box)
    return x, y, x + width, y + height


def positioned_only(payload):
    page = payload["page"]
    # Keep original reading IDs and exact coordinates, plus disagreements and issues.
    # This serializer is an offline size and coverage probe, with no paired prompt.
    return payload | {
        "page": {
            "positioned": [
                [
                    ref,
                    text,
                    box,
                    *(
                        [{"alternates": alternates, "issues": issues}]
                        if alternates or issues
                        else []
                    ),
                ]
                for ref, text, _, alternates, issues, box in literals(page)
            ]
        }
    }


def contains_literal(view, target):
    if find_words([view], target, True):
        return True
    # Native/OCR tokens may carry attached punctuation or several source literals.
    # Retain the literal spelling and require boundaries to avoid numeric substrings.
    phrase = r"\s*".join(re.escape(word) for word in target.translate(GLYPHS).split())
    stream = " ".join(word.text.translate(GLYPHS) for word in view)
    prefix = r"(?<![\w.])" if target[0].isdigit() else r"(?<!\w)"
    suffix = r"(?!\w|\.\d)" if target[-1].isdigit() else r"(?!\w)"
    return bool(re.search(prefix + phrase + suffix, stream))


def witnesses(probes, words, alternate_views=()):
    results = {}
    for probe, _, box, targets in probes:
        views = [
            reading_order([w for w in view if contains_center(box, w.box)])
            for view in (words, *alternate_views)
        ]
        results[probe] = [
            "PREFERRED"
            if contains_literal(views[0], target)
            else "ALTERNATE"
            if any(contains_literal(view, target) for view in views[1:])
            else "NO_LOCALIZED_MATCH"
            for target in targets
        ]
    return results


def packing_views(payload, context):
    rows = list(literals(payload.get("page", {})))
    if "positioned" in payload.get("page", {}):
        actual = [
            (r[0], r[1], r[2], r[3].get("alternates", []) if r[3:] else [])
            for r in payload["page"]["positioned"]
        ]
    else:
        actual = [(ref, text, box, alternates) for ref, text, _, alternates, _, box in rows]
    before = {
        reading.reading_ref: (reading, location)
        for reading, location in zip(context.readings, context.layout.readings, strict=True)
    }
    words, views = [], {}
    for ref, text, box, alternatives in actual:
        reading, location = before[ref]
        expected_box = (
            [location.region.model_dump(mode="json")[k] for k in ("x", "y", "width", "height")]
            if location.region
            else [None] * 4
        )
        assert (text, box, tuple(alternatives)) == (
            reading.text,
            expected_box,
            reading.alternate_texts,
        )
        geometry = box_bounds(box)
        words.append(Word(ref, text, geometry, reading.modality))
        for member, alternate in zip(
            (m for m in location.members if m != location.preferred),
            alternatives,
            strict=True,
        ):
            views.setdefault(member.representation_ref, []).append(
                Word(ref, alternate, geometry, member.representation_ref)
            )
        views.setdefault(location.preferred.representation_ref, []).append(words[-1])
    if "page" in payload:
        assert len(words) == len(before)
        assert {w.ref for w in words} == before.keys()
    return words, list(views.values())


def body_record(wire, request, payload, probes, context, raw_dir, name):
    text = canonical_json(payload)
    transport = request.model_copy(update={"text": text})
    body = responses_body(transport, transport.response_model)
    raw = encoded_body(body)
    if raw_dir:
        (raw_dir / f"{name}.json").write_bytes(raw)
    page = payload.get("page", {})
    words, views = packing_views(payload, context)
    return {
        "body_sha256": sha(raw),
        "body_bytes": len(raw),
        "user_text_bytes": len(text.encode()),
        "source_page_bytes": len(canonical_json(page).encode()) if page else 0,
        "source_reading_count": len(words),
        "text_token_proxy_bytes_div_4": round(len((request.instructions + text).encode()) / 4),
        "instructions_bytes": len(request.instructions.encode()),
        "prompt_sha256": sha(request.instructions.encode()),
        "schema_sha256": identity_hash(body["text"]["format"]["schema"]),
        "catalog_sha256": identity_hash(payload["attribute_catalog"]),
        "provider_prerequisite_sha256": identity_hash(payload["upstream"]),
        "section_bytes": {key: len(canonical_json(value).encode()) for key, value in page.items()},
        "layout_section_bytes": {
            k: len(canonical_json(v).encode()) for k, v in page.get("layout", {}).items()
        },
        "witnesses": witnesses(probes, words, views) if words else None,
        "page_context_sha256": wire.page_context_hash,
    }


def reconstruct(private, directories, raw_dir=None):
    if raw_dir is not None and (
        not raw_dir.is_dir() or raw_dir.is_symlink() or raw_dir.stat().st_mode & 0o077
    ):
        raise ValueError("Use an existing owner-only directory for image-bearing bodies")
    dev = read(B5 / "development-results.json")["rows"]
    pages = {
        f"D{i:02}": row for i, row in enumerate((x for x in dev if x["scenario"] == "success"), 1)
    }
    pages.update({x["id"]: x for x in read(B5 / "holdout-preflight.json")["pages"]})
    config = Settings(_env_file=None)
    engine = TesseractProvider(
        config.enrichment_tesseract_binary, config.enrichment_tessdata_directory
    )
    probes_path = HERE / "probes.json"
    audit_pins = read(HERE.parent / "f1c1" / "adjudication.json")["recognition_sha256"]
    rows = {}
    for case_id, probes in read(probes_path)["probes"].items():
        row = pages[case_id]
        slot = case_id if case_id.startswith("D") else f"{case_id}-A"
        archive = read(private / f"{slot}.json")
        if (
            sha((private / f"{slot}.response").read_bytes()) != audit_pins[slot]
            or archive["audit_sha256"] != audit_pins[slot]
        ):
            raise ValueError(f"Historical recognition audit differs for {slot}")
        parent = ImageRecognitionResult.model_validate_json(json.dumps(archive["result"]))
        path = next(d / row["pdf"] for d in directories if (d / row["pdf"]).is_file())
        data = path.read_bytes()
        assert sha(data) == row["pdf_sha256"]
        number = row["page"]
        timing = {}
        with measure(timing, "render"):
            with open_rendered_pages(path, ".pdf", DEFAULT_PROFILE, 600_000_000, 1000) as document:
                rendered = next(page for page in document if page.page_number == number)
        image_pin = sha(rendered.analysis_png)
        if image_pin != (row.get("image_sha256") or row["analysis_image_sha256"]):
            raise ValueError(f"Renderer image does not match frozen source for {case_id}")
        native = extract_native(data, number)
        result = rows[case_id] = {
            "pdf": path.name,
            "page": number,
            "pdf_sha256": sha(data),
            "image_sha256": image_pin,
            "image_bytes": len(rendered.analysis_png),
            "image_pixels": [rendered.width_px, rendered.height_px],
            "historical_parent_audit_sha256": archive["audit_sha256"],
            "historical_parent_result_sha256": contract_hash(parent),
            "recognition_occurrences": len(parent.equipment),
            "visual_probe_review": "ALL_PROBE_LITERALS_LEGIBLE_IN_LOCAL_RASTER_CROPS",
            "render": timing["render"],
            "render_profile_sha256": DEFAULT_PROFILE.profile_hash,
            "native_extraction_witnesses": witnesses(probes, native_words(native)),
            "preparation": {},
        }
        for arm in ("existing", "native_only", "full_ocr", "hybrid"):
            provider = (
                ExperimentOCR(engine, SWEEP["remove_lines"])
                if case_id == "D04" and arm in {"full_ocr", "hybrid"}
                else engine
            )
            settings = settings_for(provider)
            settings.extraction_max_attempts = 1
            settings.extraction_backoff_seconds = 0
            profile = extraction_profile(settings)
            preparation = preparation_profile(settings)
            case = SimpleNamespace(
                page=number,
                sha256=sha(data),
                size_bytes=len(data),
                force_ocr=arm in {"full_ocr", "hybrid"},
            )
            storage = MeteredStorage(None)
            timings = {}
            ids = (
                uuid5(NAMESPACE_URL, f"powerforge:f1-c2:{case_id}:{arm}:{i}") for i in range(100)
            )
            with (
                patch("extraction_worker.spatial_evaluation.uuid4", side_effect=ids.__next__),
                patch("powerforge_extraction.enrichment_prepare.uuid4", side_effect=ids.__next__),
            ):
                with measure(timings, "prepare"):
                    output, snapshot, base = prepare_arm(
                        case, path, data, rendered, storage, preparation, provider, arm, native
                    )
                with measure(timings, "layout"):
                    bound = derive(snapshot, output, base, storage)
            identity = SimpleNamespace(
                run_id=next(ids), id=next(ids), unit_key="f1-c2-offline", stage=STAGES[1]
            )
            pinned = load_bound(bound, storage, identity, profile)
            context = project_page(pinned)
            # Rebind the exact archived occurrences to the reconstructed context.
            # This is a new experimental parent and never a historical request.
            rebound = parent.model_copy(update={"page_context_hash": contract_hash(context)})
            prerequisite = SimpleNamespace(
                stage=STAGES[0],
                outcome="RESULT",
                page_context_hash=rebound.page_context_hash,
                result_hash=contract_hash(rebound),
                payload=rebound.model_dump(mode="json"),
            )
            claim = SimpleNamespace(
                profile=profile, unit_id=identity.id, unit_key=identity.unit_key, attempt_number=1
            )
            with measure(timings, "pack"):
                wire, request, _ = _build_request(
                    SimpleNamespace(stage=STAGES[1]), prerequisite, context.owner, pinned, claim
                )
            modes = {"compact": (wire, request, json.loads(request.text))}
            if arm in {"existing", "hybrid"}:
                modes["positioned_probe"] = (wire, request, positioned_only(modes["compact"][2]))
            if arm == "existing":
                for version in ("image-only-v1", "readable-hybrid-v1", "compact-page-v2"):
                    variant = extraction_profile(
                        settings.model_copy(
                            update={
                                "extraction_attribute_input_version": version,
                            }
                        )
                    )
                    alternative = SimpleNamespace(**(vars(claim) | {"profile": variant}))
                    other, transport, _ = _build_request(
                        SimpleNamespace(stage=STAGES[1]),
                        prerequisite,
                        context.owner,
                        pinned,
                        alternative,
                    )
                    modes[version] = (other, transport, json.loads(transport.text))
            bodies = representations(output)
            words = prepared_words(bodies)
            per_engine = {m: [w for w in words if w.stream == m] for m in {w.stream for w in words}}
            result["preparation"][arm] = {
                "timings": timings,
                "profile_sha256": profile.identity_hash,
                "preparation_profile_sha256": preparation.identity_hash,
                "prepared_sha256": context.preparation_sha256,
                "layout_sha256": context.layout_sha256,
                "ocr_recipe": asdict(provider.recipe)
                if isinstance(provider, ExperimentOCR)
                else None,
                "ocr_reason": output.manifest.ocr_reason,
                "limitations": list(output.manifest.limitations),
                "reconstructed_parent_sha256": prerequisite.result_hash,
                "tokens_by_producer": dict(sorted(Counter(w.stream for w in words).items())),
                "reading_count": len(context.readings),
                "alternate_count": sum(len(r.alternate_texts) for r in context.readings),
                "identical_alternates": sum(
                    t == r.text for r in context.readings for t in r.alternate_texts
                ),
                "layout_tables": len(context.layout.tables),
                "layout_edges": len(context.layout.order),
                "prepared_witnesses": witnesses(probes, words, list(per_engine.values())),
                "projections": {
                    name: body_record(
                        w, t, payload, probes, context, raw_dir, f"{case_id}-{arm}-{name}"
                    )
                    for name, (w, t, payload) in modes.items()
                },
            }
    return {
        "version": "f1-c2-offline-reconstruction-v1",
        "probes_sha256": sha(probes_path.read_bytes()),
        "renderer": {"platform": platform.system(), "pymupdf": pymupdf.__version__},
        "pages": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_recognition", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("sources", nargs="+", type=Path)
    parser.add_argument("--private-bodies", type=Path)
    args = parser.parse_args()
    args.output.write_text(
        json.dumps(
            reconstruct(args.private_recognition, args.sources, args.private_bodies),
            indent=2,
            default=str,
        )
        + "\n"
    )
