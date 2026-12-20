import json
from dataclasses import replace

import pytest
from evals.phase65r.offline import OfflineRunner, preview_attribute_window, preview_row
from evals.phase65r.requests import PAGE_ANALYSIS, Profile
from evals.phase65r.test_offline import pdf_path, proposal, use
from jsonschema import Draft202012Validator


def cue(basis):
    return {
        "basis": basis,
        "equipment_type": "LV_BREAKER",
        "field_family": "protection",
        "anchor": "Marked rating row",
    }


def candidate(page, *, selection=None):
    return {
        "page": page,
        "hint": 1,
        "selection_page": selection,
        "reason": "Applicable marked rating row",
    }


def response_rows(request, rows):
    contract = json.loads(request.body)["text"]["format"]["schema"]
    Draft202012Validator.check_schema(contract)
    Draft202012Validator(contract).validate({"pages": rows})
    return {"status": "completed", "output": {"pages": rows}}


def test_cross_window_attribute_candidate_preserves_other_uses(tmp_path):
    profile = replace(Profile(attribute_routing=True), page_batch=2, window_pages=2)
    link = {
        "source": 1,
        "target": 3,
        "kind": "selection_to_reference",
        "reason": "Marked configuration identifies the applicable rating row",
    }
    by_page = {
        1: {"roles": ["identification"], "attribute_evidence": []},
        2: {"roles": ["topology"], "attribute_evidence": []},
        3: {"roles": ["support"], "attribute_evidence": [cue("selection_dependent")]},
        4: {"roles": ["support", "study"], "attribute_evidence": [cue("direct")]},
    }
    windows = []

    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            return response_rows(
                request,
                [
                    preview_row(page, attribute_routing=True) | by_page[page]
                    for page in request.pages
                ],
            )
        body = json.loads(request.body)
        context = json.loads(body["input"][0]["content"][0]["text"])
        if len(request.pages) == 4:
            assert context["attribute_index_columns"][:3] == ["page", "hint", "basis"]
            assert [row[:3] for row in context["attribute_index"]] == [
                [3, 1, "selection_dependent"],
                [4, 1, "direct"],
            ]
            assert all("reference_sha256" not in window for window in context["windows"])
            result = proposal(
                attribute_candidates=[candidate(3, selection=1), candidate(4)],
                relationships=[link],
            )
        else:
            assert context["page_columns"][-1] == "attribute_evidence"
            windows.append(request.pages)
            result = proposal(attribute_candidates=[candidate(4)] if 4 in request.pages else [])
        Draft202012Validator(body["text"]["format"]["schema"]).validate(result["output"])
        return result

    source = pdf_path(tmp_path, 4)
    runner = OfflineRunner(profile)
    _, plan = runner.run(source, tmp_path / "run", reply)
    assert sorted(windows) == [(1, 2), (3, 4)]
    assert plan["attribute_selection"]["pages"] == [3, 4]
    assert [page["uses"] for page in plan["pages"]] == [
        ["recognition"],
        ["topology"],
        ["attribute_candidate", "support"],
        ["attribute_candidate", "study", "support"],
    ]
    # Cache verification uses the trial schema and retains the independent routes.
    _, reused = runner.run(
        source, tmp_path / "run", lambda _: pytest.fail("unexpected fixture call")
    )
    assert reused["attribute_selection"] == plan["attribute_selection"]


@pytest.mark.parametrize(
    "basis, selection, expected",
    [
        ("corroborating", None, "no_applicable_attribute_hint"),
        ("selection_dependent", None, "selection_dependency_unresolved"),
        ("selection_dependent", 1, "selection_dependency_unresolved"),
        ("direct", 1, "unexpected_selection_dependency"),
        ("uncertain", None, "candidate_page_requires_review"),
    ],
)
def test_unproven_candidate_preserves_support(tmp_path, basis, selection, expected):
    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            return response_rows(
                request,
                [
                    preview_row(page, attribute_routing=True)
                    | {
                        "attribute_evidence": [cue(basis)] if page == 2 else [],
                    }
                    for page in request.pages
                ],
            )
        return proposal(attribute_candidates=[candidate(2, selection=selection)])

    _, plan = OfflineRunner(Profile(attribute_routing=True)).run(
        pdf_path(tmp_path),
        tmp_path / "run",
        reply,
    )
    assert plan["attribute_selection"]["pages"] == []
    assert plan["attribute_selection"]["proposals"][0]["decision"] == expected
    assert plan["pages"][1]["uses"] == ["review", "support"]


def test_quarantined_attribute_evidence_and_scope_keep_safe_independent_work(tmp_path):
    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            return {
                "status": "completed",
                "output": {
                    "pages": [
                        preview_row(1, attribute_routing=True)
                        | {"attribute_evidence": [cue("direct")]},
                        preview_row(2, attribute_routing=True)
                        | {
                            "attribute_evidence": [cue("direct") | {"anchor": ""}],
                        },
                        preview_row(3, attribute_routing=True)
                        | {
                            "attribute_evidence": [],
                            "relevance": "irrelevant",
                            "roles": ["irrelevant"],
                        },
                    ]
                },
            }
        return proposal(
            attribute_candidates=[candidate(1), candidate(2), candidate(4)],
            uses=[use(3, 3, ["exclusion"])],
        )

    _, plan = OfflineRunner(Profile(attribute_routing=True)).run(
        pdf_path(tmp_path),
        tmp_path / "run",
        reply,
    )
    # A foreign target has unknown scope, so all candidate pages require recovery.
    assert plan["status"] == "partial"
    assert plan["attribute_selection"]["pages"] == []
    assert plan["consolidation_diagnostics"][0]["path"] == ["attribute_candidates", 2]
    assert plan["pages"][1]["analysis"]["roles"] == ["support"]
    assert plan["pages"][1]["status"] == "partial"
    assert all(row["retained"] for row in plan["pages"])


@pytest.mark.parametrize("candidates", [None, [{"page": 4, "hint": 1}]])
def test_unavailable_final_candidate_component_is_not_an_empty_selection(tmp_path, candidates):
    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            return response_rows(
                request, [preview_row(page, attribute_routing=True) for page in request.pages]
            )
        return proposal() if candidates is None else proposal(attribute_candidates=candidates)

    _, plan = OfflineRunner(Profile(attribute_routing=True)).run(
        pdf_path(tmp_path),
        tmp_path / "run",
        reply,
    )
    assert plan["status"] == "partial"
    assert plan["attribute_selection"] is None
    assert plan["consolidation_diagnostics"][0]["path"][0] == "attribute_candidates"


def test_recovery_on_one_candidate_keeps_independent_supported_candidate(tmp_path):
    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            return response_rows(
                request,
                [
                    preview_row(page, attribute_routing=True)
                    | {"attribute_evidence": [cue("direct")]}
                    for page in request.pages
                ],
            )
        return proposal(
            attribute_candidates=[
                candidate(1),
                candidate(2) | {"hint": 3},
                candidate(3),
            ]
        )

    _, plan = OfflineRunner(Profile(attribute_routing=True)).run(
        pdf_path(tmp_path),
        tmp_path / "run",
        reply,
    )
    assert plan["status"] == "partial"
    assert plan["attribute_selection"]["pages"] == [1, 3]
    assert plan["consolidation_diagnostics"][0]["pages"] == [2]
    assert plan["pages"][1]["uses"] == ["review", "support"]


@pytest.mark.parametrize(
    "issue, reverse, kind, expected",
    [
        ("provisional", False, "selection_to_reference", [3]),
        ("genuine", False, "selection_to_reference", []),
        ("final", False, "selection_to_reference", []),
        ("quarantine", False, "selection_to_reference", []),
        ("stage_zero", False, "selection_to_reference", []),
        ("no_final_proposal", False, "selection_to_reference", []),
        ("different_hint", False, "selection_to_reference", []),
        ("provisional", True, "selection_to_reference", []),
        (None, True, "selection_to_reference", []),
        (None, True, "shared_identifier", [3]),
    ],
)
def test_cross_window_review_and_relationship_direction(tmp_path, issue, reverse, kind, expected):
    source, target = (3, 1) if reverse else (1, 3)
    link = {"source": source, "target": target, "kind": kind, "reason": "Same marked frame"}
    unresolved = {
        "pages": [{"first": 3, "last": 3}],
        "reason": "Applicability remains unresolved",
        "awaiting_selection_hint": {"genuine": None, "different_hint": 2}.get(issue, 1),
    }

    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            rows = [
                preview_row(page, attribute_routing=True)
                | {
                    "attribute_evidence": [cue("selection_dependent")] if page == 3 else [],
                    "roles": ["identification" if page == 1 else "support"],
                }
                for page in request.pages
            ]
            if issue == "quarantine" and 1 in request.pages:
                rows[0]["attribute_evidence"] = [cue("direct") | {"anchor": ""}]
            if issue == "stage_zero" and 3 in request.pages:
                rows[request.pages.index(3)]["uncertainty_reasons"] = ["Two competing marked rows"]
            return {"status": "completed", "output": {"pages": rows}}
        if len(request.pages) == 4:
            return proposal(
                attribute_candidates=[]
                if issue == "no_final_proposal"
                else [candidate(3, selection=1)],
                relationships=[link],
                unresolved=[unresolved] if issue == "final" else [],
            )
        return proposal(
            attribute_candidates=[],
            unresolved=[unresolved]
            if issue
            in {
                "provisional",
                "genuine",
                "quarantine",
                "stage_zero",
                "no_final_proposal",
                "different_hint",
            }
            and 3 in request.pages
            else [],
        )

    profile = replace(Profile(attribute_routing=True), window_pages=2)
    _, plan = OfflineRunner(profile).run(pdf_path(tmp_path, 4), tmp_path / "run", reply)
    assert plan["attribute_selection"]["pages"] == expected
    assert plan["pages"][2]["retained"]
    assert ("review" in plan["pages"][2]["uses"]) == (not expected)
    if issue == "provisional" and expected:
        assert plan["completed_windows"][1]["proposal"]["unresolved"] == [unresolved]


def test_attribute_reduction_capacity_at_two_applicable_hints_per_page(tmp_path):
    profile = replace(Profile(attribute_routing=True), page_batch=19)

    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            return response_rows(
                request,
                [preview_row(page, attribute_routing=True, dense=True) for page in request.pages],
            )
        context = json.loads(json.loads(request.body)["input"][0]["content"][0]["text"])
        if "windows" in context:
            assert len(context["attribute_index"]) == 214
            assert len(context["windows"]) == 2
            assert context["attribute_equipment_types"] == ["LV_BREAKER"]
            assert context["attribute_index"][0] == [
                1,
                1,
                "selection_dependent",
                0,
                "rating",
                "Frame designation and marked rating row 001",
            ]
            assert context["attribute_index"][-1] == [
                107,
                2,
                "direct",
                0,
                "protection",
                "Protection curve marked operating point 107",
            ]
            assert len(request.upstream) == 2
            for window in context["windows"]:
                first, last = window["scope"]
                expected = preview_attribute_window(tuple(range(first, last + 1)), dense=True)
                decoded = {
                    key: [
                        dict(zip(context["window_columns"][key], row, strict=True)) for row in rows
                    ]
                    if key in context["window_columns"]
                    else rows
                    for key, rows in window["summary"].items()
                }
                assert decoded == expected
            return proposal(attribute_candidates=[])
        return {
            "status": "completed",
            "output": preview_attribute_window(request.pages, dense=True),
        }

    summary, plan = OfflineRunner(profile).run(pdf_path(tmp_path, 107), tmp_path / "run", reply)
    assert summary["analysis_requests"] == 6
    assert summary["consolidation_requests"] == 3
    assert summary["estimated_request_reservation_usd"] <= 0.38
    windows, reduction = summary["requests"][6:-1], summary["requests"][-1]
    assert all(item["estimated_input_tokens"] <= profile.consolidation_input for item in windows)
    assert profile.consolidation_input < reduction["estimated_input_tokens"]
    assert reduction["estimated_input_tokens"] <= profile.attribute_reduction_input
    assert plan["status"] == "completed"
    assert plan["attribute_selection"] == {"pages": [], "proposals": []}


@pytest.mark.parametrize(
    "scenario, expected",
    [
        ("cycle", []),
        ("chain", [3, 4]),
        ("quarantined_chain", []),
        ("unidentified_root", []),
        ("direct_root", [3, 4]),
    ],
)
def test_selection_dependencies_require_a_grounded_chain(tmp_path, scenario, expected):
    root = 4 if scenario == "cycle" else 1
    unresolved = {
        "pages": [{"first": 3, "last": 3}],
        "reason": "Generator model selection is outside the window",
        "awaiting_selection_hint": 1,
    }

    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            rows = [
                preview_row(page, attribute_routing=True) | {"attribute_evidence": []}
                for page in request.pages
            ]
            for row in rows:
                match row["page"]:
                    case 1:
                        if scenario == "direct_root":
                            row["attribute_evidence"] = [cue("direct")]
                        elif scenario != "unidentified_root":
                            row["roles"] = ["identification"]
                    case 3:
                        row["attribute_evidence"] = [cue("selection_dependent")]
                        if scenario == "quarantined_chain":
                            row["attribute_evidence"].append(cue("direct") | {"anchor": ""})
                    case 4:
                        row["attribute_evidence"] = [cue("selection_dependent")]
                if scenario == "cycle" and row["page"] in {3, 4}:
                    row["roles"] = ["identification"]
            return {"status": "completed", "output": {"pages": rows}}
        if len(request.pages) == 4:
            return proposal(
                # The last link in the chain comes first in the returned proposal.
                attribute_candidates=[candidate(4, selection=3), candidate(3, selection=root)],
                relationships=[
                    {
                        "source": source,
                        "target": target,
                        "kind": "selection_to_reference",
                        "reason": "Selection matches the reference identifier",
                    }
                    for source, target in ((3, 4), (root, 3))
                ],
            )
        return proposal(
            attribute_candidates=[],
            unresolved=[unresolved] if scenario != "cycle" and 3 in request.pages else [],
        )

    profile = replace(Profile(attribute_routing=True), window_pages=2)
    _, plan = OfflineRunner(profile).run(pdf_path(tmp_path, 4), tmp_path / "run", reply)
    assert plan["attribute_selection"]["pages"] == expected
    assert plan["completed_windows"][1]["proposal"]["unresolved"] == (
        [] if scenario == "cycle" else [unresolved]
    )
    assert all(row["retained"] for row in plan["pages"])
    assert all(
        ("review" in row["uses"]) == (row["page"] not in expected) for row in plan["pages"][2:]
    )
