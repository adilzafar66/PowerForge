import base64
import json
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pymupdf
import pytest
from evals.phase65r.contracts import (
    AnalysisPage,
    DocumentConsolidation,
    PageAnalysis,
    TypeHint,
    provider_schema,
)
from evals.phase65r.ledger import read_json, validate_output
from evals.phase65r.offline import OfflineRunner, preview_row
from evals.phase65r.requests import (
    DOCUMENT_CONSOLIDATION,
    PAGE_ANALYSIS,
    Profile,
    RenderedPage,
    UnavailablePage,
    analysis_batches,
    analysis_request,
    sha,
)
from evals.phase65r.scoring import score
from jsonschema import Draft202012Validator

FIXTURES = Path(__file__).parent / "fixtures"


def pdf_path(tmp_path, count=3):
    path = tmp_path / "synthetic.pdf"
    with pymupdf.open() as pdf:
        for page in range(1, count + 1):
            sheet = pdf.new_page(width=612, height=792)
            sheet.insert_text((50, 50), f"Synthetic page {page} GEN-X")
            if page == 2:
                sheet.add_highlight_annot(sheet.search_for("GEN-X"))
                sheet.set_rotation(90)
        pdf.save(path)
    return path


def run_fixture(request):
    filename = "analysis.json" if request.stage == PAGE_ANALYSIS else "consolidation.json"
    return read_json(FIXTURES / filename)


def proposal(document_type="SHOP_DRAWING", **overrides):
    return {
        "status": "completed",
        "output": {
            "document_type": document_type,
            "equipment": [],
            "sections": [],
            "relationships": [],
            "uses": [],
            "unresolved": [],
        }
        | overrides,
    }


def use(first, last, uses, reason="Fixture reason"):
    return {"pages": [{"first": first, "last": last}], "uses": uses, "reason": reason}


def test_fixture_produces_valid_outputs_and_exact_rendition_request(tmp_path):
    pdf = pdf_path(tmp_path)
    directory = tmp_path / "run"
    called = {}

    def reply(request):
        called[request.stage] = request
        return run_fixture(request)

    summary, plan = OfflineRunner().run(pdf, directory, reply)
    analysis = called[PAGE_ANALYSIS]
    assert summary["analysis_requests"] == summary["consolidation_requests"] == 1
    assert plan["status"] == "completed"
    assert [item["uses"] for item in plan["pages"]] == [
        ["recognition", "support"],
        ["support"],
        ["exclusion"],
    ]
    assert [item["retained"] for item in plan["pages"]] == [True, True, False]
    assert plan["anchor_candidates"][0]["pages"] == [1, 2]
    assert plan["whole_document_result"]["relationships"][0]["target"] == 2
    assert sha(analysis.body) == analysis.body_sha256
    body = json.loads(analysis.body)
    assert body["reasoning"] == {"effort": "none"}
    assert body["model"] == "gpt-5.4-mini-2026-03-17"
    assert body["max_output_tokens"] == 4096
    assert body["store"] is False
    parts = body["input"][0]["content"]
    assert [item["text"] for item in parts[::2]] == ["PDF page 1", "PDF page 2", "PDF page 3"]
    assert analysis.rendition[1]["pdf_rotation"] == 90
    assert max(analysis.rendition[1]["width"], analysis.rendition[1]["height"]) == 1200
    for item, rendition in zip(parts[1::2], analysis.rendition, strict=True):
        assert item["detail"] == "high"
        data = base64.b64decode(item["image_url"].split(",", 1)[1])
        assert sha(data) == rendition["image_sha256"]
    # Confirm the annotation materially affects the rotated image.
    with pymupdf.open(pdf) as doc:
        sheet = doc[1]
        pixmap = sheet.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), annots=False)
        assert (
            pixmap.samples != sheet.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), annots=True).samples
        )
    stage_one = json.loads(called[DOCUMENT_CONSOLIDATION].body)
    stage_one_content = stage_one["input"][0]["content"]
    assert stage_one["reasoning"] == {"effort": "low"}
    assert stage_one["max_output_tokens"] == 6144
    assert len(stage_one_content) == 1
    context = json.loads(stage_one_content[0]["text"])
    assert [row[0] for row in context["page_rows"]] == [1, 2, 3]
    assert called[DOCUMENT_CONSOLIDATION].upstream
    for request, schema in (
        (analysis, PageAnalysis),
        (called[DOCUMENT_CONSOLIDATION], DocumentConsolidation),
    ):
        contract = json.loads(request.body)["text"]["format"]["schema"]
        assert contract == provider_schema(schema)
        Draft202012Validator.check_schema(contract)
        Draft202012Validator(contract).validate(run_fixture(request)["output"])
        for definition in (contract, *contract["$defs"].values()):
            for variant in definition.get("anyOf", [definition]):
                assert variant["additionalProperties"] is False
                assert set(variant["required"]) == set(variant["properties"])


@pytest.mark.parametrize("numbers", [[1, 1, 3], [1, 3], [1, 2, 4], [True, 2, 3]])
def test_bad_analysis_index_cannot_be_committed(numbers):
    profile = Profile()
    request = analysis_request(
        "source",
        [RenderedPage(page, b"a", 1, {}) for page in (1, 2, 3)],
        profile,
        profile.material(),
    )
    with pytest.raises(ValueError):
        validate_output(request, {"pages": [preview_row(page) for page in numbers]})


def test_out_of_order_rows_are_admitted_in_source_order():
    profile = Profile()
    request = analysis_request(
        "source",
        [RenderedPage(page, b"a", 1, {}) for page in (1, 2, 3)],
        profile,
        profile.material(),
    )
    result = validate_output(request, {"pages": [preview_row(page) for page in [3, 1, 2]]})
    assert [row.page for row in result.pages] == [1, 2, 3]


@pytest.mark.parametrize("status", ["incomplete", "refused", "timeout", "missing", "invalid"])
def test_failure_retained_and_retry_preserves_attempt_history(tmp_path, status):
    directory = tmp_path / "run"
    pdf = pdf_path(tmp_path)

    def failed(request):
        if request.stage != PAGE_ANALYSIS:
            return run_fixture(request)
        if status == "timeout":
            raise TimeoutError
        if status == "missing":
            return None
        if status == "invalid":
            return {"status": "completed", "output": {"pages": [preview_row(1)]}}
        return {"status": status, "output": {"pages": [preview_row(1)]}}

    runner = OfflineRunner()
    summary, plan = runner.run(pdf, directory, failed)
    assert summary["page_statuses"] == {status: 3}
    assert plan["status"] == "partial"
    assert all(row["retained"] and "review" in row["uses"] for row in plan["pages"])
    analysis = next(slot for slot in summary["requests"] if slot["stage"] == PAGE_ANALYSIS)
    location = directory / "units" / analysis["identity"]
    first = read_json(location / "latest.json")
    assert first["output"] is None
    reused, _ = runner.run(pdf, directory, run_fixture)
    assert reused["page_statuses"] == {status: 3}
    recovered, new_plan = runner.run(pdf, directory, run_fixture, retry_failed=True)
    assert recovered["page_statuses"] == {"completed": 3}
    second = read_json(location / "latest.json")
    assert second["predecessor"] == first["attempt_id"]
    assert len(list(location.glob("attempt-*.json"))) == 2
    assert (
        plan["completed_windows"][0]["request_identity"]
        != (new_plan["completed_windows"][0]["request_identity"])
    )


def test_batches_split_for_capacity_and_keep_failed_page_visible():
    source_pages = [
        RenderedPage(1, b"x" * 3200, 500, {}),
        RenderedPage(2, b"x" * 3200, 500, {}),
        RenderedPage(3, b"x" * 9500, 500, {}),
        UnavailablePage(4, "render_failed"),
        RenderedPage(5, b"x" * 3200, 500, {}),
    ]
    profile = Profile()
    single = analysis_request("s", source_pages[:1], profile, profile.material())
    profile = replace(profile, body_bytes=len(single.body) + 100)
    planned = list(analysis_batches(source_pages, "s", profile, profile.material()))
    assert [item.page if isinstance(item, UnavailablePage) else item.pages for item in planned] == [
        (1,),
        (2,),
        3,
        4,
        (5,),
    ]
    assert planned[2].reason == "page_analysis_input_limit"


def test_hierarchy_retains_cross_window_anchors_singletons_and_conflicts(tmp_path):
    path = pdf_path(tmp_path, 5)
    runner = OfflineRunner(replace(Profile(), page_batch=2, window_pages=2))
    barrier = Barrier(2, timeout=5)
    final = []

    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            if request.pages[-1] < 5:
                barrier.wait()
            rows = [preview_row(page) for page in request.pages]
            for row in rows:
                row["references"] = [{"kind": "drawing", "text": "COMMON"}]
                if row["page"] == 5:
                    row["equipment"] = [
                        {
                            "type": "FUSE",
                            "other_label": None,
                            "subtype": None,
                            "context": "supply_candidate",
                        }
                    ]
            return {"status": "completed", "output": {"pages": rows}}
        if len(request.pages) <= 2:
            return proposal(uses=[use(request.pages[0], request.pages[-1], ["support"])])
        final.append(json.loads(json.loads(request.body)["input"][0]["content"][0]["text"]))
        return proposal(
            uses=[use(5, 5, ["exclusion"])],
            relationships=[
                {
                    "source": 1,
                    "target": 5,
                    "kind": "shared_identifier",
                    "reason": "Matching drawing.",
                }
            ],
        )

    summary, plan = runner.run(path, tmp_path / "run", reply)
    assert summary["analysis_requests"] == 3
    assert summary["consolidation_requests"] == 4
    assert summary["peak_offline_overlap_per_document"] == 2
    assert [item["scope"] for item in final[0]["windows"]] == [[1, 2], [3, 4], [5, 5]]
    assert final[0]["repeated_source_anchors"] == [
        {"anchor": "common", "kind": "drawing", "pages": [1, 2, 3, 4, 5]}
    ]
    assert final[0]["minority_equipment"] == [
        {
            "equipment": {
                "type": "FUSE",
                "context": "supply_candidate",
                "other_label": None,
                "subtype": None,
            },
            "pages": [5],
        }
    ]
    fifth = plan["pages"][4]
    assert fifth["retained"] and fifth["uses"] == ["recognition", "review", "support"]
    assert fifth["advisory_equipment"][0]["type"] == "FUSE"


@pytest.mark.parametrize(
    "page_group",
    [
        [use(1, 4, ["support"])],
        [use(2, 1, ["review"])],
        [
            {
                "pages": [{"first": 1, "last": 2}, {"first": 2, "last": 3}],
                "uses": ["support"],
                "reason": "Overlap",
            }
        ],
        [use(2, 2, ["support", "exclusion"])],
    ],
)
def test_invalid_consolidation_ranges_and_conflicts_are_visible(tmp_path, page_group):
    def reply(request):
        return run_fixture(request) if request.stage == PAGE_ANALYSIS else proposal(uses=page_group)

    _, plan = OfflineRunner().run(pdf_path(tmp_path), tmp_path / "run", reply)
    assert plan["document_type"] == "SHOP_DRAWING"
    assert plan["whole_document_result"]["uses"] == []
    assert plan["status"] == "partial"
    assert plan["consolidation_diagnostics"][0]["path"] == ["uses", 0]
    assert all(row["retained"] for row in plan["pages"])


def test_maximum_shape_is_bounded_and_accounted(tmp_path):
    def reply(request):
        assert len(request.body) < 8 * 1024**2
        if request.stage == DOCUMENT_CONSOLIDATION:
            assert request.estimated_input <= 16_000
            return proposal()
        assert request.estimated_input <= 32_000
        rows = [preview_row(page) for page in request.pages]
        for row in rows:
            row.update(
                relevance="uncertain",
                roles=["uncertain"],
                references=[{"kind": "drawing", "text": f"{i}" * 48} for i in range(8)],
                equipment=[
                    {
                        "type": "OTHER",
                        "other_label": chr(945 + i) * 48,
                        "context": "reference",
                        "subtype": None,
                    }
                    for i in range(6)
                ],
                section_hint="s" * 48,
                continuation_hint="c" * 48,
                relevance_reason="x" * 112,
                uncertainty_reasons=["u" * 112] * 3,
            )
            AnalysisPage.model_validate(row)
        return {"status": "completed", "output": {"pages": rows}}

    summary, plan = OfflineRunner().run(pdf_path(tmp_path, 21), tmp_path / "run", reply)
    assert summary["consolidation_requests"] > 1
    assert [row["page"] for row in plan["pages"]] == list(range(1, 22))
    assert all(row["retained"] and "review" in row["uses"] for row in plan["pages"])


def test_scoring_distinguishes_failure_retention_from_role_correctness(tmp_path):
    pdf = pdf_path(tmp_path)
    summary, plan = OfflineRunner().run(pdf, tmp_path / "run", lambda _: None)
    plan = summary | plan
    expected = [
        {
            "page": page,
            "relevance": relevance,
            "roles": roles,
            "section": section,
            "critical": page == 1,
            "reason": "Synthetic review",
        }
        for page, relevance, roles, section in [
            (1, "relevant", ["equipment_identification"], "BOM"),
            (2, "relevant", ["supporting_engineering"], "Technical"),
            (3, "irrelevant", ["irrelevant"], "Terms"),
        ]
    ]
    reference = {
        "status": "provisional",
        "documents": [
            {
                "source_sha256": summary["source_sha256"],
                "page_count": 3,
                "document_type": "SHOP_DRAWING",
                "engineering_review_alternatives": [],
                "pages": expected,
            }
        ],
    }
    evaluation = score(plan, reference)
    assert evaluation["accounting"]["complete_ordered"]
    assert evaluation["retention"]["relevant_recall"] == 1
    assert evaluation["verified_role_recall"] == {"recognition": 0, "support": 0}
    assert evaluation["relationships"] is None
    assert "critical_retention_or_routing_miss" in evaluation["pages"][0]["flags"]
    assert "irrelevant_page_retained" in evaluation["pages"][2]["flags"]


@pytest.mark.parametrize(
    "link_in_window, exclusion_in_window",
    [
        (False, False),
        (True, False),
        (False, True),
    ],
)
def test_relationship_blocks_conflicting_exclusion(tmp_path, link_in_window, exclusion_in_window):
    runner = OfflineRunner(replace(Profile(), window_pages=3))
    link = {
        "source": 1,
        "target": 2,
        "kind": "selection_to_reference",
        "reason": "The second page can continue the first page's selection evidence.",
    }

    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            return {
                "status": "completed",
                "output": {
                    "pages": [
                        preview_row(page)
                        | {
                            "roles": ["irrelevant"],
                            "relevance": "irrelevant",
                            "equipment": [],
                        }
                        for page in request.pages
                    ]
                },
            }
        if request.pages[0] != 1:
            return proposal()
        window = len(request.pages) == 3
        uses = [use(1, 2, ["exclusion"])] if exclusion_in_window == window else []
        if not window:
            uses.append(use(3, 3, ["exclusion"]))
        return proposal(uses=uses, relationships=[link] if link_in_window == window else [])

    _, plan = runner.run(pdf_path(tmp_path, 4), tmp_path / "run", reply)
    for row in plan["pages"][:2]:
        assert row["retained"]
        assert "review" in row["uses"]
        assert "exclusion_conflicts_with_relationship" in row["review_reasons"]
        assert "exclusion" not in row["uses"]
        assert row["proposed_exclusions"]
    assert plan["pages"][2]["retained"] == (not link_in_window and not exclusion_in_window)
    assert all(
        not row.get("review_reasons")
        or "exclusion_conflicts_with_relationship" not in row["review_reasons"]
        for row in plan["pages"][2:]
    )


def test_scoring_requires_successful_analysis_for_verified_routing(tmp_path):
    runner = OfflineRunner(replace(Profile(), page_batch=1))

    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            if request.pages == (1,):
                return {"status": "incomplete"}
            row = preview_row(request.pages[0])
            if row["page"] == 3:
                row.update(
                    relevance="uncertain",
                    roles=["support", "uncertain"],
                    uncertainty_reasons=["Unreadable model suffix"],
                )
            return {"status": "completed", "output": {"pages": [row]}}
        return proposal(uses=[use(1, 3, ["support"])])

    summary, plan = runner.run(pdf_path(tmp_path), tmp_path / "run", reply)
    reference = {
        "status": "synthetic",
        "documents": [
            {
                "source_sha256": summary["source_sha256"],
                "page_count": 3,
                "document_type": "SHOP_DRAWING",
                "engineering_review_alternatives": [],
                "pages": [
                    {
                        "page": page,
                        "relevance": "relevant",
                        "section": "Electrical",
                        "roles": ["supporting_engineering"],
                        "critical": True,
                        "reason": "Synthetic",
                    }
                    for page in (1, 2, 3)
                ],
            }
        ],
    }
    evaluation = score(summary | plan, reference)
    assert evaluation["retention"]["retained"] == 3
    assert evaluation["retention"]["relevant_recall"] == 1
    assert evaluation["verified_role_recall"] == {"support": 1 / 3}
    assert evaluation["analysis_coverage"] == {"completed": 2, "total": 3, "coverage": 2 / 3}
    assert evaluation["recovery_pages"] == [1]
    assert evaluation["unresolved_pages"] == [3]
    assert evaluation["critical_review_pages"] == [1, 3]
    assert evaluation["pages"][0]["verified_uses"] == []
    assert evaluation["pages"][1]["verified_uses"] == ["support"]
    assert evaluation["pages"][2]["verified_uses"] == []


@pytest.mark.parametrize("has_final", [True, False])
def test_scoring_uses_only_final_document_structure_and_links(tmp_path, has_final):
    runner = OfflineRunner(replace(Profile(), window_pages=2))
    window_link = {"source": 3, "target": 4, "kind": "continuation", "reason": "Local guess"}
    final_link = {"source": 1, "target": 2, "kind": "continuation", "reason": "Final link"}

    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            return {
                "status": "completed",
                "output": {
                    "pages": [preview_row(page) for page in request.pages],
                },
            }
        if len(request.pages) == 4 and not has_final:
            return {"status": "incomplete"}
        start = request.pages[0]
        output = proposal(
            sections=[
                {
                    "section_id": "A",
                    "label": "Electrical",
                    "type": "TECHNICAL_DATASHEET",
                    "pages": [{"first": start, "last": request.pages[-1]}],
                }
            ]
        )
        if len(request.pages) == 4:
            output["output"]["relationships"] = [final_link]
        elif start == 3:
            output["output"]["relationships"] = [window_link]
        return output

    summary, plan = runner.run(pdf_path(tmp_path, 4), tmp_path / "run", reply)
    reference = {
        "status": "synthetic",
        "documents": [
            {
                "source_sha256": summary["source_sha256"],
                "page_count": 4,
                "document_type": "SHOP_DRAWING",
                "engineering_review_alternatives": [],
                "scorable_relationships": [["continuation", 1, 2]],
                "pages": [
                    {
                        "page": page,
                        "section": "Electrical",
                        "relevance": "relevant",
                        "roles": ["supporting_engineering"],
                        "critical": page == 1,
                        "reason": "Synthetic",
                    }
                    for page in (1, 2, 3, 4)
                ],
            }
        ],
    }
    evaluation = score(summary | plan, reference)
    assert evaluation["section_boundaries"]["proposed"] == 0
    assert evaluation["relationships"]["proposed"] == int(has_final)
    assert evaluation["relationships"]["matched"] == int(has_final)
    assert evaluation["final_relationships"] == ([final_link] if has_final else [])
    assert any(
        item["proposal"]["relationships"] == [window_link]
        for item in evaluation["intermediate_windows"]
    )
    assert evaluation["recovery_pages"] == ([] if has_final else [1, 2, 3, 4])
    assert evaluation["analysis_coverage"]["coverage"] == 1
    assert evaluation["verified_role_recall"]["support"] == int(has_final)


def test_equipment_schema_and_local_validation_agree_exhaustively():
    from itertools import product
    from typing import get_args

    from evals.phase65r.contracts import RegistryType

    type_schema = TypeHint.model_json_schema()
    subtypes = type_schema["properties"]["subtype"]["anyOf"][0]["enum"]
    stage_zero = Draft202012Validator(provider_schema(PageAnalysis))
    stage_one = Draft202012Validator(provider_schema(DocumentConsolidation))
    for kind, label, subtype, context in product(
        get_args(RegistryType),
        [None, "Auxiliary control", "", "   ", 1, "x" * 49],
        [None, *subtypes, "GENERATOR"],
        ["supply_candidate", "reference", "catalogue_alternative"],
    ):
        hint = dict(type=kind, other_label=label, subtype=subtype, context=context)
        try:
            TypeHint.model_validate(hint)
        except ValueError:
            valid = False
        else:
            valid = True
        row = preview_row(1) | {"equipment": [hint]}
        response = proposal(equipment=[{"equipment": hint, "pages": [{"first": 1, "last": 1}]}])
        assert stage_zero.is_valid({"pages": [row]}) == valid
        assert stage_one.is_valid(response["output"]) == valid


@pytest.mark.parametrize(
    "relevance, roles, uncertain, provider_valid, local_valid",
    [
        ("relevant", ["support"], [], True, True),
        ("relevant", ["navigation"], [], True, False),
        ("relevant", ["irrelevant"], [], False, False),
        ("irrelevant", ["support"], [], False, False),
        ("irrelevant", ["navigation"], ["ambiguous"], False, False),
        ("irrelevant", ["navigation"], [], True, True),
        ("uncertain", ["support"], [], False, False),
        ("uncertain", ["uncertain"], ["Unclear source"], True, True),
        ("relevant", ["support", "uncertain"], [], True, False),
        ("relevant", ["support", "support"], [], True, False),
    ],
)
def test_relevance_schema_keeps_remaining_semantics_local(
    relevance, roles, uncertain, provider_valid, local_valid
):
    row = preview_row(1) | {
        "relevance": relevance,
        "roles": roles,
        "uncertainty_reasons": uncertain,
    }
    assert Draft202012Validator(provider_schema(PageAnalysis)).is_valid({"pages": [row]}) == (
        provider_valid
    )
    if local_valid:
        AnalysisPage.model_validate(row)
    else:
        with pytest.raises(ValueError):
            AnalysisPage.model_validate(row)


@pytest.mark.parametrize("invalid_hints", [False, True])
def test_bad_page_and_bad_hint_leave_other_records_intact(tmp_path, invalid_hints):
    pages = [preview_row(page) for page in range(1, 21)]
    pages[1]["roles"] = ["navigation"]
    if invalid_hints:
        pages[2]["equipment"].extend(
            [
                {"type": "OTHER", "other_label": None, "subtype": None, "context": "reference"},
                {
                    "type": "FUSE",
                    "other_label": None,
                    "subtype": "PANELBOARD",
                    "context": "reference",
                },
            ]
        )
    raw = {"status": "completed", "output": {"pages": pages}}

    def reply(request):
        return raw if request.stage == PAGE_ANALYSIS else proposal()

    directory = tmp_path / "run"
    summary, plan = OfflineRunner().run(pdf_path(tmp_path, 20), directory, reply)
    expected = (
        {"completed": 18, "invalid": 1, "partial": 1}
        if invalid_hints
        else {
            "completed": 19,
            "invalid": 1,
        }
    )
    assert summary["page_statuses"] == expected
    assert sum(row["analysis"] is not None for row in plan["pages"]) == 19
    assert plan["pages"][1]["retained"] and plan["pages"][1]["analysis"] is None
    third = plan["pages"][2]
    assert third["analysis"]["equipment"] == pages[2]["equipment"][:1]
    assert third["uses"] == (["review", "support"] if invalid_hints else ["support"])
    assert [issue["path"] for issue in third["admission_diagnostics"]] == (
        [["pages", 2, "equipment", 1], ["pages", 2, "equipment", 2]] if invalid_hints else []
    )
    request = next(row for row in summary["requests"] if row["stage"] == PAGE_ANALYSIS)
    (input_path,) = (directory / "units" / request["identity"]).glob("input-*.json")
    assert read_json(input_path) == raw


@pytest.mark.parametrize("numbers", [[1, 1, 3], [1, 3], [1, 2, 4], [True, 2, 3]])
def test_page_correspondence_failure_fences_entire_batch(numbers):
    from evals.phase65r.admission import admit_pages

    result = admit_pages({"pages": [preview_row(page) for page in numbers]}, (1, 2, 3))
    assert result["status"] == "invalid"
    assert result["output"] is None
    assert result["diagnostics"][0]["code"] == "page_correspondence"


def test_invalid_equipment_preserves_stage_one_components_and_blocks_exclusion(tmp_path):
    raw = read_json(FIXTURES / "consolidation.json")
    raw["output"]["equipment"][0]["equipment"]["other_label"] = "Generator"
    raw["output"]["relationships"].append(
        {"source": 1, "target": 4, "kind": "continuation", "reason": "Out of scope"}
    )

    def reply(request):
        if request.stage == DOCUMENT_CONSOLIDATION:
            return raw
        return run_fixture(request)

    _, plan = OfflineRunner().run(pdf_path(tmp_path), tmp_path / "run", reply)
    final = plan["whole_document_result"]
    assert plan["status"] == "partial"
    assert final["document_type"] == "MIXED_DOCUMENT"
    assert final["equipment"] == []
    assert final["sections"] == raw["output"]["sections"]
    assert final["relationships"] == raw["output"]["relationships"][:1]
    assert plan["pages"][2]["retained"] and "review" in plan["pages"][2]["uses"]
    assert {tuple(issue["path"]) for issue in plan["consolidation_diagnostics"]} == {
        ("equipment", 0, "equipment"),
        ("relationships", 1),
    }


def test_duplicate_sections_and_missing_classification_leave_independent_components():
    from evals.phase65r.admission import admit_consolidation

    section = {
        "section_id": "A",
        "label": "Schedule",
        "type": "EQUIPMENT_SCHEDULE",
        "pages": [{"first": 1, "last": 2}],
    }
    raw = proposal(
        sections=[section, section, section | {"section_id": "B"}],
        uses=[use(2, 2, ["support"]), use(2, 2, ["exclusion"])],
    )["output"]
    del raw["document_type"]
    result = admit_consolidation(raw, (1, 2))
    assert result["status"] == "partial"
    assert result["output"]["document_type"] is None
    assert result["output"]["sections"] == [section | {"section_id": "B"}]
    assert [issue["code"] for issue in result["diagnostics"]] == [
        "literal_error",
        "duplicate_component",
        "duplicate_component",
        "exclusion_dependency_conflict",
    ]


def test_uncertain_consolidation_cannot_authorize_exclusion(tmp_path):
    def reply(request):
        result = run_fixture(request)
        if request.stage == DOCUMENT_CONSOLIDATION:
            result["output"]["unresolved"] = [
                {
                    "pages": [{"first": 2, "last": 2}],
                    "reason": "Applicability unclear",
                }
            ]
        return result

    _, plan = OfflineRunner().run(pdf_path(tmp_path), tmp_path / "run", reply)
    assert all(row["retained"] for row in plan["pages"])
    assert plan["pages"][2]["proposed_exclusions"]


def test_diagnostic_shortlist_includes_supply_candidate_promotions(tmp_path):
    from evals.phase65r.diagnostic_replay import stage_zero_metrics

    def reply(request):
        result = run_fixture(request)
        if request.stage == PAGE_ANALYSIS:
            result["output"]["pages"][0]["roles"] = ["support"]
        return result

    directory = tmp_path / "run"
    _, plan = OfflineRunner().run(pdf_path(tmp_path), directory, reply)
    rows = read_json(directory / "page-analysis.json")["pages"]
    gold = {
        "pages": [
            {
                "page": row["page"],
                "roles": ["equipment_identification", "supporting_engineering"],
                "relevance": "relevant",
            }
            for row in rows
        ]
    }
    metrics = stage_zero_metrics(rows, gold)
    recognition = [row["page"] for row in plan["pages"] if "recognition" in row["uses"]]
    assert recognition == [1]
    assert metrics["proposed_uses"] == {"support": 2}
    assert metrics.get("effective_uses", metrics["proposed_uses"]) == {
        "recognition": len(recognition),
        "support": 2,
    }
    assert metrics["supply_candidate_promotions"] == [1]


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("tamper", ["page_statuses", "status", "diagnostics", "output"])
def test_reuse_rejects_modified_partial_settlement(tmp_path, tamper, legacy):
    from evals.phase65r.ledger import publish

    def reply(request):
        result = run_fixture(request)
        if request.stage == PAGE_ANALYSIS:
            result["output"]["pages"][0]["equipment"].append(
                {
                    "type": "OTHER",
                    "other_label": None,
                    "subtype": None,
                    "context": "reference",
                }
            )
        return result

    source = pdf_path(tmp_path)
    directory = tmp_path / "run"
    runner = OfflineRunner()
    summary, plan = runner.run(source, directory, reply)
    batch = next(row for row in summary["requests"] if row["stage"] == PAGE_ANALYSIS)
    unit = directory / "units" / batch["identity"]
    previous = read_json(unit / "latest.json")
    assert previous["status"] == "partial"
    assert previous["page_statuses"]["1"] == "partial"
    assert plan["pages"][2]["retained"]
    if legacy:
        del previous["admission_sha256"]
        publish(unit / "latest.json", previous)
        publish(unit / f"attempt-{previous['attempt_id']}.json", previous)
    reused, replayed = runner.run(source, directory, lambda _: pytest.fail("Unexpected dispatch"))
    assert reused["page_statuses"]["partial"] == 1
    assert replayed["pages"][2]["retained"]

    if tamper == "page_statuses":
        previous["page_statuses"]["1"] = "completed"
    elif tamper == "status":
        previous["status"] = "completed"
    elif tamper == "diagnostics":
        previous["diagnostics"] = []
    else:
        previous["output"]["pages"][0]["roles"] = ["navigation", "support"]
    # Simulate a modified settlement even if both local copies were changed.
    publish(unit / "latest.json", previous)
    publish(unit / f"attempt-{previous['attempt_id']}.json", previous)
    with pytest.raises(ValueError, match="settlement.*integrity"):
        runner.run(source, directory, lambda _: pytest.fail("Unexpected dispatch"))
    assert read_json(directory / "plan.json")["pages"][2]["retained"]


def test_partial_consolidation_cannot_regain_exclusion_authority(tmp_path):
    from evals.phase65r.ledger import publish

    def reply(request):
        result = run_fixture(request)
        if request.stage == DOCUMENT_CONSOLIDATION:
            result["output"]["equipment"][0]["equipment"]["other_label"] = "Generator"
        return result

    source = pdf_path(tmp_path)
    directory = tmp_path / "run"
    runner = OfflineRunner()
    summary, plan = runner.run(source, directory, reply)
    assert plan["status"] == "partial" and plan["pages"][2]["retained"]
    batch = next(row for row in summary["requests"] if row["stage"] == DOCUMENT_CONSOLIDATION)
    unit = directory / "units" / batch["identity"]
    attempt = read_json(unit / "latest.json")
    attempt["status"] = "completed"
    attempt["diagnostics"] = []
    publish(unit / "latest.json", attempt)
    publish(unit / f"attempt-{attempt['attempt_id']}.json", attempt)
    with pytest.raises(ValueError, match="settlement.*integrity"):
        runner.run(source, directory, lambda _: pytest.fail("Unexpected dispatch"))
    assert read_json(directory / "plan.json")["pages"][2]["retained"]
