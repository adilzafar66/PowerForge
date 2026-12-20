from copy import deepcopy
from dataclasses import replace

import pytest
from evals.phase65r.attribute_diagnostics import load_trace, trace_pages
from evals.phase65r.ledger import publish, read_json
from evals.phase65r.offline import OfflineRunner, preview_row
from evals.phase65r.requests import DOCUMENT_CONSOLIDATION, PAGE_ANALYSIS, Profile
from evals.phase65r.test_attribute_routing import candidate, cue
from evals.phase65r.test_offline import pdf_path, proposal, use


def test_trace_distinguishes_stage_omission_quarantine_and_local_review(tmp_path):
    def reply(request):
        if request.stage == PAGE_ANALYSIS:
            return {
                "status": "completed",
                "output": {
                    "pages": [
                        preview_row(page, attribute_routing=True)
                        | {
                            "attribute_evidence": []
                            if page in {1, 8}
                            else [cue("selection_dependent" if page == 3 else "direct")]
                        }
                        for page in request.pages
                    ]
                },
            }
        if len(request.pages) == 8:
            return proposal(
                attribute_candidates=[
                    candidate(4),
                    candidate(5),
                    candidate(6) | {"hint": 3},
                    candidate(7),
                ],
                uses=[use(4, 4, ["review"])],
            )
        return proposal(
            attribute_candidates=[candidate(3, selection=2), candidate(4)]
            if request.pages[0] == 1
            else [candidate(5), candidate(7), candidate(8, selection=8)],
        )

    folder = tmp_path / "archive"
    runner = OfflineRunner(replace(Profile(attribute_routing=True), window_pages=4))
    summary, result = runner.run(pdf_path(tmp_path, 8), folder, reply)
    plan = read_json(folder / "plan.json")
    rows = read_json(folder / "page-analysis.json")["pages"]
    gold = {
        "engineer_selected_pages": list(range(1, 7)),
        "extraction_groups": [{"id": "equipment", "pages": list(range(1, 7))}],
        "pages": [{"page": page} for page in range(1, 9)],
    }
    stage_zero, stage_one = load_trace(
        folder, plan, rows, summary | {"requests": read_json(folder / "summary.json")["requests"]}
    )
    audit = trace_pages(gold, rows, plan, stage_zero, stage_one)
    assert result["attribute_selection"]["pages"] == [5, 7]
    keys = audit["stage_metrics"]
    assert (
        keys["stage_zero_applicable_union"]["matched"],
        keys["stage_zero_applicable_union"]["proposed"],
    ) == (5, 6)
    assert keys["window_raw_proposals"]["proposed"] == 5
    assert keys["window_admitted_proposals"]["proposed"] == 4
    assert keys["final_raw_proposals"]["matched_pages"] == [4, 5, 6]
    assert keys["final_admitted_proposals"]["matched_pages"] == [4, 5]
    assert keys["final_shortlist"]["additional_pages"] == [7]
    assert audit["earliest_observable_misses"] == {
        "stage_zero_applicable_hint_missing": 1,
        "no_window_or_final_attribute_proposal": 1,
        "window_proposal_omitted_at_reduction": 1,
        "local_admission_blocked": 1,
        "final_proposal_quarantined": 1,
    }
    assert audit["traces"][5]["stage_one"][-1]["quarantine"][0]["pages"] == [6]

    forged = deepcopy(plan)
    forged["attribute_selection"]["pages"].append(4)
    forged["attribute_selection"]["proposals"][0]["decision"] = "candidate"
    forged["pages"][3]["uses"].append("attribute_candidate")
    with pytest.raises(ValueError, match="reconstructed local admission"):
        trace_pages(gold, rows, forged, stage_zero, stage_one)

    archived_window = next(item for item in stage_one if item["scope"] == [1, 4])
    unit = folder / "units" / archived_window["request_identity"]
    settled = read_json(unit / "latest.json")
    (unit / f"input-{settled['attempt_id']}.json").unlink()
    saved = read_json(folder / "summary.json")
    raw_zero, raw_missing = load_trace(folder, plan, rows, saved)
    missing_audit = trace_pages(gold, rows, plan, raw_zero, raw_missing)
    assert missing_audit["stage_metrics"]["window_raw_proposals"] is None
    assert missing_audit["stage_metrics"]["final_shortlist"] == keys["final_shortlist"]
    assert missing_audit["earliest_observable_misses"]["window_response_unavailable"] == 1
    assert (
        "no_window_or_final_attribute_proposal" not in missing_audit["earliest_observable_misses"]
    )

    request = next(x for x in summary["requests"] if x["stage"] == DOCUMENT_CONSOLIDATION)
    inspection_path = folder / "units" / request["identity"] / "request.json"
    inspection = read_json(inspection_path)
    inspection["redacted_body"]["instructions"] += " Changed."
    publish(inspection_path, inspection)
    with pytest.raises(ValueError, match="Stage 1 body mismatch"):
        load_trace(folder, plan, rows, read_json(folder / "summary.json"))
