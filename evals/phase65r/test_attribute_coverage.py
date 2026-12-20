import json

import pytest
from evals.phase65r import direct_review
from evals.phase65r.attribute_coverage import (
    Claim,
    EvidencePath,
    Locator,
    Occurrence,
    Reference,
    classify,
    freeze_reference,
    load_reference,
    match_subjects,
    minimum_recovery,
    registry_fingerprint,
    reopen_admission,
    score,
)
from evals.phase65r.attribute_trial_preview import build_preview, prepare_previews
from evals.phase65r.direct_review import admit_response, preflight_profile, save_preflight
from evals.phase65r.ledger import publish, read_json
from evals.phase65r.requests import sha
from evals.phase65r.test_direct_review import proposal, receipt, subject
from evals.phase65r.test_offline import pdf_path
from jsonschema import Draft202012Validator

from powerforge_engineering_model.registry import get_equipment_definition
from powerforge_extraction.identities import canonical_json, identity_hash


def locator(page):
    return Locator(page=page, anchor=f"Decisive mark on {page}")


def route(page, *prerequisites, basis="explicit"):
    return EvidencePath(
        basis=basis,
        facts=[locator(page)],
        prerequisites=[locator(n) for n in prerequisites],
        rationale="Source and selected variant support the same field.",
    )


def claim(*paths, key="catalog_number"):
    return Claim(
        key=key,
        value="REF_ONLY_001",
        unit=None,
        condition="Selected option only",
        paths=list(paths),
        incomplete_evidence=[locator(3)],
    )


def occurrence(key, *claims):
    supported = {item.key for item in claims}
    keys = {item.key for item in get_equipment_definition("LV_BREAKER").attributes}
    return Occurrence(
        id=key,
        equipment_type="LV_BREAKER",
        identity=f"Reference {key}",
        attributes=list(claims),
        project_anchors=[locator(4)],
        unresolved={key: "Not established by source" for key in sorted(keys - supported)},
    )


def reference(*occurrences, source="pdf", benchmark="gold", review=None):
    return Reference(
        source_sha256=source,
        benchmark_sha256=benchmark,
        page_count=4,
        review_input_sha256=review,
        registry_sha256=registry_fingerprint(["LV_BREAKER"]),
        occurrences=list(occurrences),
    )


@pytest.mark.parametrize(
    ("pages", "status"),
    [
        ({2}, "ambiguous"),
        ({1}, "missing"),
        ({3}, "ambiguous"),
        ({1, 2}, "recoverable"),
        ({1, 2, 4}, "explicit"),
    ],
)
def test_selected_variant_requires_fact_and_context(pages, status):
    field = claim(route(2, 4), route(2, 1, basis="recoverable"))
    assert classify(field, pages)["status"] == status


def test_recovery_optimizes_across_claims_without_giving_up_ties():
    claims = [
        claim(route(1), route(2, 3), route(2, 4)),
        claim(route(3, 2), route(4, 2), route(4, 1, 3)),
    ]
    assert minimum_recovery(claims, set()) == [[2, 3], [2, 4]]
    assert minimum_recovery(claims, {2, 3}) == [[]]


def test_equivalent_evidence_does_not_restore_project_anchor_or_lend_other_subject_pages():
    first = occurrence("A", claim(route(2, 1, basis="recoverable"), route(2, 4)))
    other = occurrence("B", claim(route(2)))
    a = subject("a", [2])
    a["supporting_pages"] = []
    b = subject("b", [4])
    rows = score(reference(first, other), {"A": a, "B": b})
    assert rows["A"]["A"]["counts"]["ambiguous"] == 1
    assert rows["A"]["C"]["counts"]["recoverable"] == 1
    assert rows["A"]["C"]["unavailable_project_anchors"] == [locator(4).model_dump()]
    assert rows["B"]["C"]["counts"]["missing"] == 1


def test_frozen_reference_binds_source_registry_and_independent_review(monkeypatch, tmp_path):
    monkeypatch.setattr(direct_review, "PRIVATE_ROOT", tmp_path)
    pdf = pdf_path(tmp_path, 4)
    source_digest = sha(pdf.read_bytes())
    benchmark, review, draft = [
        tmp_path / name for name in ("gold.json", "review.json", "draft.json")
    ]
    group = {"id": "A", "type": "LV_BREAKER", "identity": "Reference A"}
    publish(
        benchmark, {"documents": [{"source_sha256": source_digest, "extraction_groups": [group]}]}
    )
    publish(review, {"review": "binding only"})
    item = occurrence("A", claim(route(2)))
    ref = reference(
        item,
        source=source_digest,
        benchmark=sha(benchmark.read_bytes()),
        review=sha(review.read_bytes()),
    )
    publish(draft, ref.model_dump())
    destination = tmp_path / "frozen"
    frozen = freeze_reference(draft, destination, pdf, benchmark, review)
    assert load_reference(frozen, pdf, benchmark, review) == ref
    with pytest.raises(ValueError, match="already frozen"):
        freeze_reference(draft, destination, pdf, benchmark, review)
    with pytest.raises(ValueError, match="registry binding"):
        changed = ref.model_copy(update={"registry_sha256": "stale"})
        publish(draft, changed.model_dump())
        freeze_reference(draft, tmp_path / "stale", pdf, benchmark, review)
    review.write_text("{}")
    with pytest.raises(ValueError, match="independent review binding"):
        load_reference(frozen, pdf, benchmark, review)
    payload = read_json(frozen)
    payload["reference"]["occurrences"][0]["attributes"][0]["value"] = "tampered"
    publish(frozen, payload)
    with pytest.raises(ValueError, match="integrity mismatch"):
        load_reference(frozen, pdf, benchmark, review)


def test_crosswalk_checks_proposal_and_rejects_group_mapping():
    ref = reference(occurrence("A", claim(route(2))))
    actual = subject("breaker", [2])
    crosswalk = dict(
        request_identity="req",
        source_sha256="pdf",
        reference_sha256="gold",
        subject_matches={"breaker": "A"},
    )
    admitted = {"request_identity": "req", "proposal": proposal(actual)}
    crosswalk["proposal_sha256"] = identity_hash(admitted["proposal"])
    assert match_subjects(ref, admitted, crosswalk) == {"A": actual}
    actual["granularity"] = "group"
    with pytest.raises(ValueError, match="does not bind"):
        match_subjects(ref, admitted, crosswalk)
    crosswalk["proposal_sha256"] = identity_hash(admitted["proposal"])
    with pytest.raises(ValueError, match="in-scope occurrence"):
        match_subjects(ref, admitted, crosswalk)


def test_archive_rejects_stored_admission_and_receipt_edits(monkeypatch, tmp_path):
    monkeypatch.setattr(direct_review, "PRIVATE_ROOT", tmp_path)
    preflight, archive = (tmp_path / part for part in ("preflight", "archive"))
    archive.mkdir(mode=0o700)
    manifest = save_preflight(pdf_path(tmp_path, 4), preflight, preflight_profile())
    raw = receipt(manifest, proposal(subject("breaker", [2])), model=direct_review.LUNA)
    raw_path = archive / "receipt.json"
    publish(raw_path, raw)
    admitted = admit_response(manifest, raw)
    publish(archive / "admission.json", admitted)
    publish(
        archive / "attempt.json",
        {
            "state": "recorded",
            "request_identity": manifest["request_identity"],
            "body_sha256": manifest["body_sha256"],
            "receipt_sha256": sha(raw_path.read_bytes()),
        },
    )
    assert reopen_admission(preflight, archive)[1] == admitted
    output = prepare_previews(
        preflight, archive, ["breaker"], {"breaker": [4]}, tmp_path / "previews"
    )
    for i, plan in enumerate(output["requests"], 1):
        request = tmp_path / "previews" / f"request-{i:02}.json"
        assert sha(request.read_bytes()) == plan["body_sha256"]
    admitted["proposal"]["subjects"][0]["primary_pages"][0]["page"] = 3
    publish(archive / "admission.json", admitted)
    with pytest.raises(ValueError, match="independently admitted"):
        reopen_admission(preflight, archive)
    publish(raw_path, raw | {"latency_ms": 124})
    with pytest.raises(ValueError, match="receipt or request digest"):
        reopen_admission(preflight, archive)


def test_preview_reuses_only_chosen_original_pages_and_registry(tmp_path):
    source = pdf_path(tmp_path, 4)
    preflight = tmp_path / "preflight"
    manifest = save_preflight(source, preflight, preflight_profile())
    original = read_json(preflight / "request.json")
    actual = subject("breaker", [2])
    actual["model"] = "Admitted identity"
    actual["review_only_expected_value"] = "REF_ONLY_001"
    body, estimate = build_preview(original, manifest, actual, {2, 4})
    wire = canonical_json(body).encode()
    assert b"REF_ONLY_001" not in wire
    assert b"Admitted identity" in wire
    assert b"interrupting_rating" in wire
    assert b"Synthetic page 1" not in wire
    parts = original["input"][0]["content"]
    assert body["input"][0]["content"][1:] == parts[3:5] + parts[7:9]
    assert estimate["body_sha256"] == sha(wire)
    assert estimate["requires_verified_input_gate"]
    schema = body["text"]["format"]["schema"]
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate({"assertions": []})
    with pytest.raises(ValueError, match="Invalid request page scope"):
        build_preview(original, manifest, actual, {5})
    changed = json.loads(canonical_json(original))
    changed["input"][0]["content"][3]["text"] = "Wrong page heading"
    with pytest.raises(ValueError, match="out of order"):
        build_preview(changed, manifest, actual, {2})
