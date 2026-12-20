import json
from dataclasses import replace

import pytest
from evals.phase65r.offline import OfflineRunner, preview_row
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
