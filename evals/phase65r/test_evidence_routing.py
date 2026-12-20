import json
from dataclasses import replace

import pytest
from evals.phase65r.evidence_routing import CATEGORICAL_CUE_COLUMNS, compact_cue
from evals.phase65r.ledger import read_json
from evals.phase65r.offline import OfflineRunner, preview_evidence_row
from evals.phase65r.requests import PAGE_ANALYSIS, evidence_profile
from evals.phase65r.test_offline import pdf_path, proposal, use
from jsonschema import Draft202012Validator

from powerforge_engineering_model.registry import list_equipment_definitions


@pytest.mark.parametrize("bounded", [False, True])
def test_handoff_survives_window_omission_and_final_capacity_limit(tmp_path, bounded):
    profile = replace(evidence_profile(), window_pages=2)
    if bounded:
        profile = replace(profile, attribute_reduction_input=1)
    first_only = preview_evidence_row(1)
    first_only["engineering_evidence"] = first_only["engineering_evidence"][:1]
    first_only["engineering_evidence"][0]["identifier"] = "UNIQUE-ID-KEEP-SUFFIX"
    first_only["references"] = [{"kind": "model", "text": "UNIQUE-ID-KEEP-SUFFIX"}]
    last = preview_evidence_row(4)
    last["engineering_evidence"][1]["dependency"] = "UNIQUE-ID-KEEP-SUFFIX"
    reduced = []

    def reply(request):
        body = json.loads(request.body)
        wire = body["text"]["format"]["schema"]
        Draft202012Validator.check_schema(wire)
        if request.stage == PAGE_ANALYSIS:
            instructions = body["instructions"]
            assert {"short-circuit", "coordination", "arc flash"} <= {
                name
                for name in ("short-circuit", "coordination", "arc flash")
                if name in instructions.casefold()
            }
            for equipment in list_equipment_definitions():
                guide = next(
                    line
                    for line in instructions.splitlines()
                    if line.startswith(f"{equipment.key}: ")
                )
                assert set(guide.split(": ")[1].split(", ")) <= {
                    attribute.key for attribute in equipment.attributes
                }
            output = {
                "status": "completed",
                "output": {
                    "pages": [
                        {1: first_only, 4: last}.get(page, preview_evidence_row(page))
                        for page in request.pages
                    ]
                },
            }
        else:
            context = json.loads(body["input"][0]["content"][0]["text"])
            if context["whole_document"]:
                reduced.append(context["engineering_index"])
                output = proposal(
                    relationships=[
                        {
                            "source": 1,
                            "target": 4,
                            "kind": "selection_to_reference",
                            "reason": "Literal identifier matches the requested selection",
                        }
                    ]
                )
            else:
                output = proposal(uses=[use(1, 1, ["exclusion"])] if 1 in request.pages else [])
        Draft202012Validator(wire).validate(output["output"])
        return output

    source = pdf_path(tmp_path, 4)
    directory = tmp_path / "run"
    runner = OfflineRunner(profile)
    summary, plan = runner.run(source, directory, reply)
    assert "attribute_selection" not in plan
    assert all(row["retained"] for row in plan["pages"])
    handoff = plan["evidence_handoff"]
    assert handoff["exact_references"][0] == [1, "model", "UNIQUE-ID-KEEP-SUFFIX"]
    assert handoff["cue_index"][0] == [1, 1, compact_cue(first_only["engineering_evidence"][0])]
    assert handoff["cue_index"][-1] == [4, 2, compact_cue(last["engineering_evidence"][1])]
    assert "recognition" in plan["pages"][0]["uses"]
    assert handoff["document_consolidation_available"] is not bounded
    assert summary["consolidation_requests"] == (2 if bounded else 3)
    if bounded:
        assert not reduced and plan["status"] == "partial"
        assert any(
            item["reason"] == "whole_document_consolidation_unavailable"
            for item in plan["failed_scopes"]
        )
    else:
        index = reduced[0]
        labels = index.pop("cue_category_labels")
        assert labels
        for _, _, cue in index["cue_index"]:
            cue[:CATEGORICAL_CUE_COLUMNS] = [
                labels[value] if type(value) is int else value
                for value in cue[:CATEGORICAL_CUE_COLUMNS]
            ]
        assert index == json.loads(json.dumps({key: handoff[key] for key in index}))
    _, cached = runner.run(
        source, directory, lambda _: pytest.fail("called fixture after settlement")
    )
    assert cached["evidence_handoff"] == handoff


def test_quarantined_engineering_cue_preserves_original_ordinals_and_recovery(tmp_path):
    profile = evidence_profile()

    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            rows = [preview_evidence_row(page, dense=True) for page in request.pages]
            rows[0]["engineering_evidence"][1]["anchor"] = ""
            rows[0]["evidence_overflow"] = True
            return {"status": "completed", "output": {"pages": rows}}
        return proposal(attribute_candidates=[])

    folder = tmp_path / "run"
    _, plan = OfflineRunner(profile).run(pdf_path(tmp_path), folder, reply)
    assert "attribute_selection" not in plan
    row = plan["pages"][0]
    assert row["status"] == "partial"
    assert "engineering_evidence_overflow" in row["review_reasons"]
    cues = plan["evidence_handoff"]["cue_index"][:5]
    assert len(cues) == 5
    assert cues[1] == [1, 2, None]
    assert cues[2][:2] == [1, 3] and cues[2][2][5] == "Marked catalogue row 3 on sheet 001"
    assert "attribute_candidates" not in plan["whole_document_result"]
    assert plan["consolidation_diagnostics"][0]["path"] == ["attribute_candidates"]
    assert read_json(folder / "page-analysis.json")["pages"][0]["admission_diagnostics"][0][
        "path"
    ] == ["pages", 0, "engineering_evidence", 1, "anchor"]
