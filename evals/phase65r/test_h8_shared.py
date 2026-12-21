from copy import deepcopy

import pymupdf
import pytest
from evals.phase65r.h7d_evidence import verify_chain
from evals.phase65r.h8_comparison import adjudicate, production_projection
from evals.phase65r.multidocument_scoring import ExpectedOccurrence
from evals.phase65r.requests import sha
from evals.phase65r.test_shared_applicability import example

from powerforge_extraction.identities import identity_hash


def admission_for(arm, case_assertion):
    if arm == "B":
        return {"status": "completed", "accepted": [{"index": 0, "assertion": case_assertion}]}
    standard = arm == "A"
    return {
        "status": "completed",
        "page": 2 if standard else None,
        "accepted": [
            {
                "index": 0,
                "assertion": {
                    "attribute_key": "rated_speed",
                    "proposal": {"value": "1800", "unit": "rpm"},
                    "canonical_value": {"value": "1800", "unit": "rpm"},
                    "origin": "EXTRACTED",
                    "condition": None,
                    "owner_mode": "INDIVIDUAL",
                    "disposition": "SPECIFIED",
                    "inputs": [],
                    "evidence": [{"ordinal": 1, "locator": {"whole_page_basis": "Base table"}}]
                    if standard
                    else [],
                },
                "locators": []
                if standard
                else [
                    {
                        "path": ["evidence", 0],
                        "status": "text_pending",
                        "page": 2,
                        "reported": {"anchor": "Base speed"},
                    }
                ],
            }
        ],
    }


@pytest.mark.parametrize("arm", tuple("ABCD"))
def test_common_shared_scoring_uses_unchanged_admission_and_bound_source(tmp_path, arm):
    link, fact, case_assertion, binding = example()
    case_assertion |= {"unit": "rpm", "conditions": None}
    source = tmp_path / "pdf.pdf"
    with pymupdf.open() as document:
        for line in binding["page_text"].values():
            document.new_page().insert_text((72, 72), line)
        document.save(source)
    binding["source_sha256"] = sha(source.read_bytes())
    admission = admission_for(arm, case_assertion)
    original = admission["accepted"][0]
    projected = (
        original["assertion"]
        if arm == "B"
        else production_projection(original, page=admission.get("page"))
    )
    link = link.model_copy(update={"source_sha256": binding["source_sha256"]})
    fact = fact.model_copy(
        update={
            "source_sha256": binding["source_sha256"],
            "link_sha256": identity_hash(link.model_dump(mode="json")),
            "assertion_sha256": identity_hash(projected),
            "expressions": [
                fact.expressions[0].model_copy(
                    update={"anchor": projected["evidence"][0]["anchor"]}
                )
            ],
        }
    )
    loc = {"page": 2, "anchor": "Technical data speed"}
    prereq = {"page": 1, "anchor": "Project selection"}
    expected = ExpectedOccurrence.model_validate(
        {
            "id": "g",
            "equipment_type": "SYNCHRONOUS_GENERATOR",
            "tag": None,
            "model": None,
            "parent_id": None,
            "identification": [prereq],
            "primary": [loc],
            "selection": [prereq],
            "fields": [
                {
                    "key": "rated_speed",
                    "value": 1800,
                    "unit": "rpm",
                    "condition": "",
                    "paths": [
                        {
                            "basis": "explicit",
                            "facts": [loc],
                            "prerequisites": [prereq],
                            "rationale": "Verified selection",
                        }
                    ],
                    "incomplete_evidence": [],
                    "origin": "EXTRACTED",
                }
            ],
            "unresolved": {},
        }
    )
    chain = verify_chain(link, fact, projected, [], **binding)
    assert chain is not None
    path = {
        "assertion_sha256": identity_hash(projected),
        "chain_sha256": identity_hash(chain),
        "path_sha256": identity_hash(expected.fields[0].paths[0].model_dump(mode="json")),
        "facts": [
            {
                "locator": loc,
                "source_role": "local",
                "witness_sha256": identity_hash(chain["witnesses"]["local"][0]),
                "rationale": "Speed",
            }
        ],
        "prerequisites": [
            {
                "locator": prereq,
                "source_role": "selection",
                "witness_sha256": identity_hash(chain["witnesses"]["selection"][0]),
                "rationale": "Order",
            }
        ],
    }
    shared = {
        "subject": binding["subject"],
        "source": source,
        "source_sha256": binding["source_sha256"],
        "review_response_sha256": "review",
        "requests": {
            arm: {
                "paths": {"0": path},
                "evidence": {
                    "component_kind": "alternator",
                    "links": [link.model_dump(mode="json")],
                    "facts": {"0": fact.model_dump(mode="json")},
                },
            }
        },
    }
    review = {
        arm: {
            "admission_sha256": identity_hash(admission),
            "assertions": [
                {
                    "index": 0,
                    "assertion_sha256": identity_hash(original["assertion"]),
                    "field_index": 0,
                    "evidence": "valid",
                    "conditions_correct": True,
                    "rationale": "Exact technical row",
                }
            ],
        }
    }
    original_admission = deepcopy(admission)
    receipts = {arm: {"request_sha256": "request", "response_sha256": "response"}}
    off = adjudicate(expected, {arm: admission}, review, {1, 2})
    on = adjudicate(
        expected, {arm: admission}, review, {1, 2}, shared=shared, witness_bindings=receipts
    )
    assert off["fields"] == ["evidence_failure"] and on["fields"] == ["supported"]
    assert on["shared_support"]["independently_reviewed_recovery_assertions"] == 1
    assert on["shared_support"]["automatic_shared_support_assertions"] == 0
    assert off["field_hits"] == on["field_hits"]
    assert admission == original_admission
    receipts[arm]["response_sha256"] = "modified-response"
    invalid = adjudicate(
        expected, {arm: admission}, review, {1, 2}, shared=shared, witness_bindings=receipts
    )
    assert invalid["fields"] == off["fields"]


def test_h8_stops_complete_batch_when_any_exact_input_exceeds_gate(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from evals.phase65r import h6_batch
    from evals.phase65r.h8_live import run_h8

    monkeypatch.setattr(h6_batch, "private_destination", lambda path: path)
    requests = [
        SimpleNamespace(
            key=str(i),
            arm="A",
            entry={},
            wire=f"request {i}".encode(),
            count_wire=b"count",
            reserve=lambda _: 0,
        )
        for i in (1, 2)
    ]
    counted = iter([b'{"input_tokens":48000}', b'{"input_tokens":48001}'])
    with pytest.raises(ValueError, match="frozen input exceeds"):
        run_h8(
            requests, tmp_path, lambda _: next(counted), lambda _: pytest.fail("must not generate")
        )
    assert not list(tmp_path.glob("*/provider-response.bin"))
