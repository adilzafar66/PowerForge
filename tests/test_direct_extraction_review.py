"""Exercise read-time Direct review through production admission and revision-scoped APIs."""

import json
from dataclasses import replace
from uuid import UUID

import pymupdf
import pytest
from sqlalchemy import select

from documents_support import client, docs_url, make_revision
from powerforge_extraction.execution import execute_unit
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.stage_execution import FakeExtractionProvider
from test_direct_extraction import confirm, document_url
from test_extraction_operations import (
    admitted_page,
    advance,
    canonical_attribute,
    detail_operation,
    new_source,
    preparation,
    reviewed,
    start_operation,
    wait_for_availability,
)
from test_extraction_operations import operation_context as operation_context

pytestmark = pytest.mark.integration
VISUAL = {
    "region": {"x": "0.08", "y": "0.7", "width": "0.7", "height": "0.2"},
    "whole_page_basis": None,
}


def get(url, **params):
    response = client.get(url, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def rating(value, unit="V", **fields):
    return canonical_attribute(
        **(
            {
                "proposal": {"value": value, "unit": unit},
                "source": {"kind": "LITERAL", "expression": f"{value} {unit}"},
            }
            | fields
        )
    )


def calculated(input_value, *, uncertain=False):
    return rating(
        "750",
        "kVA",
        attribute_key="rated_apparent_power",
        source=None,
        origin="CALCULATED",
        rationale="Derived from the named input",
        inputs=[
            {
                "name": "Base",
                "value": input_value,
                "unit": "V",
                "origin": "EXTRACTED",
                "uncertain": uncertain,
                "evidence": [],
            }
        ],
    )


@pytest.fixture
def pending_direct_review(operation_context, request):
    ctx = operation_context
    with pymupdf.open() as pdf:
        for page in range(3):
            sheet = pdf.new_page(width=300, height=280)
            sheet.insert_text((44, 227), "Primary Voltage: 600 V")
            sheet.insert_text((44, 123), f"Transformer sheet {page + 1}")
        source = new_source(ctx, "review-schedule.pdf", pdf.tobytes())
    source["pages"] = [1, 2, 3]
    confirm(ctx, source, tag=getattr(request, "param", "Confirmed TX"))
    preparation(ctx, source)
    _, body = reviewed(ctx, [source])
    operation = start_operation(ctx, body)
    assert operation.status_code == 202, operation.text
    operation_id = operation.json()["id"]
    advance(ctx, operation_id)
    run_id = UUID(detail_operation(ctx, operation_id)["items"][0]["extraction"]["run_id"])
    proposals = {
        1: [
            rating("600"),
            rating("600", evidence=[VISUAL]),
            rating("650", condition="ANN"),
            rating("480", attribute_key="secondary_voltage", condition="ANN"),
            calculated("700"),
            calculated("900"),
            rating("750", "kVA", attribute_key="rated_apparent_power"),
        ],
        2: [
            rating("0.600", "kV"),
            rating("650", condition="ANN"),
            rating("660", condition="ANN", evidence=[None]),
            rating("600.0000000000001"),
            rating("600", owner_mode="UNCERTAIN"),
            rating("600", owner_mode="UNASSIGNED"),
            rating("bound", proposal=None),
            rating("600", attribute_key="secondary_voltage", condition="AFN"),
            rating(
                "720", attribute_key="secondary_voltage", condition="ANN", disposition="ALTERNATIVE"
            ),
            rating(
                "480", attribute_key="secondary_voltage", condition="ANN", disposition="PROVISIONAL"
            ),
            calculated("700"),
            calculated("700", uncertain=True),
        ],
        3: [],
    }
    with ctx["factory"]() as session:
        units = session.execute(
            select(
                ExtractionWorkUnit.id, ExtractionWorkUnit.page_numbers, ExtractionWorkUnit.stage
            ).where(ExtractionWorkUnit.run_id == run_id)
        ).all()
    assert len(units) == 3 and {row.stage for row in units} == {"ATTRIBUTE_EXTRACTION"}

    class Provider(FakeExtractionProvider):
        def execute(self, request):
            response = super().execute(request)
            ref = json.loads(request.text)["confirmed_equipment"]["local_ref"]
            page = int(request.unit_key.rsplit(":", 1)[-1])
            payload = {
                "equipment_tag": {
                    "tag": "TX-A" if page < 3 else "Tx-A",
                    "evidence": [VISUAL, None] if page == 2 else [VISUAL],
                },
                "assertions": [
                    item | {"owner_refs": [] if item["owner_mode"] == "UNASSIGNED" else [ref]}
                    for item in proposals[page]
                ],
                "discrepancies": [
                    {
                        "kind": "SECONDARY_EQUIPMENT",
                        "detail": "Separate auxiliary device",
                        "evidence": [VISUAL, None],
                    }
                ]
                if page == 2
                else [],
            }
            return replace(response, output_text=json.dumps(payload).encode())

    unit_for_page = {pages[0]: unit_id for unit_id, pages, _ in units}

    def publish(page):
        unit_id = unit_for_page[page]
        wait_for_availability(ctx, unit_id)
        assert execute_unit(
            unit_id,
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: Provider("empty"),
        )

    return ctx, source, document_url(ctx, source) + "/extraction", run_id, publish


@pytest.mark.parametrize("pending_direct_review", [None], indirect=True)
def test_direct_display_groups_exact_tags_during_partial_publication(pending_direct_review):
    _, _, base, run_id, publish = pending_direct_review
    url = base + f"/runs/{run_id}/sources"
    assert get(url)["direct_identity"]["status"] == "UNTAGGED"
    publish(2)
    identity = get(url)["direct_identity"]
    assert (identity["status"], identity["tag"]) == ("EXTRACTED", "TX-A")
    publish(1)
    (group,) = get(url)["direct_identity"]["tag_groups"]
    assert [item["page_number"] for item in group["observations"]] == [1, 2]
    assert group["observations"][1]["evidence"][1]["locator"] is None
    publish(3)
    identity = get(url)["direct_identity"]
    assert (identity["status"], identity["tag"]) == ("MULTIPLE_TAGS", None)
    assert [item["tag"] for item in identity["tag_groups"]] == ["TX-A", "Tx-A"]


@pytest.fixture
def direct_review_run(pending_direct_review):
    ctx, source, base, run_id, publish = pending_direct_review
    for page in (3, 2, 1):
        publish(page)
    assert get(base + f"/runs/{run_id}")["run"]["status"] == "COMPLETED"
    return ctx, source, base, run_id


@pytest.mark.parametrize("resource", ["attribute-groups", "review-issues"])
def test_review_cursor_after_earlier_page_publication(pending_direct_review, resource, monkeypatch):
    from powerforge_api.services import extraction_review

    _, _, base, run_id, publish = pending_direct_review
    path = f"{base}/runs/{run_id}/{resource}"
    publish(3)
    publish(2)
    first = get(path, limit=1)
    assert first["next_cursor"]
    second = get(path, limit=1, cursor=first["next_cursor"])
    assert second["previous_cursor"]

    published_units = extraction_review._published_units

    def publish_after_snapshot(reader, run_id):
        units = published_units(reader, run_id)
        publish(1)
        return units

    with monkeypatch.context() as patch:
        patch.setattr(extraction_review, "_published_units", publish_after_snapshot)
        concurrent = get(path, limit=1)
    assert concurrent == first
    for cursor in (first["next_cursor"], second["previous_cursor"]):
        response = client.get(path, params={"limit": 1, "cursor": cursor})
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "extraction_review_changed"

    refreshed = get(path, limit=1)
    assert refreshed["next_cursor"]
    assert get(path, limit=1, cursor=refreshed["next_cursor"])["total"] == refreshed["total"]


def test_clearing_standard_classification_warns_without_route_or_scope_change(operation_context):
    ctx = operation_context
    source = new_source(ctx, "cleared-confirmation.pdf")
    confirm(ctx, source, scope="UNKNOWN", document_type="SHOP_DRAWING")
    _, run_id, _ = admitted_page(ctx, source)
    url = document_url(ctx, source)
    path = f"{url}/extraction/runs/{run_id}"
    assert get(path)["classification_review"]["severity"] == "UNCHANGED"
    response = client.patch(
        url,
        json={
            "classification_decision": {
                "expected_decision_revision": 1,
                "decision": {
                    "document_type": "UNKNOWN",
                    "equipment": {"general": "UNKNOWN"},
                    "equipment_scope": "UNKNOWN",
                    "equipment_tag": None,
                },
            }
        },
    )
    assert response.status_code == 200, response.text
    comparison = get(path)["classification_review"]
    assert comparison["original_route"] == comparison["current_route"] == "STANDARD"
    assert comparison["original"]["scope"] == comparison["current"]["scope"] == "UNKNOWN"
    assert comparison["severity"] == "WARNING"
    assert "cleared" in comparison["explanation"]


def test_grouping_is_exact_filter_scoped_and_expandable(direct_review_run):
    _, _, base, run_id = direct_review_run
    path = f"{base}/runs/{run_id}/attribute-groups"
    groups = get(path)
    assert groups["assertion_count"] == 19
    assert groups["total"] == 16
    by_count = [item for item in groups["items"] if item["assertion_count"] > 1]
    assert {item["id"] for item in by_count} == {
        item["id"] for item in groups["items"] if item["page_numbers"] == [1, 2]
    }
    assert {(item["attribute_key"], item["condition"], item["origin"]) for item in by_count} == {
        ("primary_voltage", None, "EXTRACTED"),
        ("primary_voltage", "ANN", "EXTRACTED"),
        ("rated_apparent_power", None, "CALCULATED"),
    }
    target = next(
        item
        for item in by_count
        if item["attribute_key"] == "primary_voltage" and item["condition"] is None
    )
    assert target["canonical_value"] == {"value": "0.6", "unit": "kV", "value_type": "NUMBER"}
    assert any(
        item["canonical_value"] and item["canonical_value"]["value"] == "0.6000000000000001"
        for item in groups["items"]
    )
    assert sum(item["owner_id"] is None for item in groups["items"]) == 2
    assert sum(item["canonical_value"] is None for item in groups["items"]) == 1

    first = get(path, limit=1)
    second = get(path, limit=1, cursor=first["next_cursor"])
    assert (first["assertion_count"], first["total"]) == (
        second["assertion_count"],
        second["total"],
    )
    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert get(path, limit=1, cursor=second["previous_cursor"])["items"] == first["items"]
    assert (
        client.get(path, params={"origin": "EXTRACTED", "cursor": first["next_cursor"]}).status_code
        == 404
    )

    observations = path + f"/{target['id']}/observations"
    p1 = get(observations, limit=1)
    p2 = get(observations, limit=1, cursor=p1["next_cursor"])
    assert p1["total"] == p2["total"] == 2
    assert {item["proposal"]["unit"] for item in p1["items"] + p2["items"]} == {"V", "kV"}
    for item in p1["items"] + p2["items"]:
        assert item["locators"][0]["locator"]["whole_page_basis"]
        for fragment_id in item["evidence_ids"]:
            assert get(f"{base}/evidence/{fragment_id}")["candidate_id"] == item["id"]
    page_id = p2["items"][0]["page_id"]
    partial = get(path, page_id=page_id)
    assert partial["assertion_count"] == 12
    filtered = next(item for item in partial["items"] if item["id"] == target["id"])
    assert filtered["assertion_count"] == 1
    assert get(observations, page_id=page_id)["items"] == p2["items"]
    assert get(path, owner_mode="UNCERTAIN")["assertion_count"] == 1


def test_review_issues_keep_both_sources_and_distinguish_context(direct_review_run):
    _, _, base, run_id = direct_review_run
    path = f"{base}/runs/{run_id}/review-issues"
    issues = get(path)
    assert issues["total"] == 3
    first = get(path, limit=1)
    second = get(path, limit=1, cursor=first["next_cursor"])
    assert first["items"][0]["id"] != second["items"][0]["id"]
    reported = next(item for item in issues["items"] if item["category"] == "SECONDARY_EQUIPMENT")
    assert reported["page_number"] == 2
    assert reported["evidence"][0]["locator"]["region"] == VISUAL["region"]
    assert reported["evidence"][1]["issue"] is not None
    assert get(f"{base}/runs/{run_id}/sources/{reported['page_id']}/image")["page_image"]["url"]
    conflicts = {
        item["context"]: item
        for item in issues["items"]
        if item["category"] == "ATTRIBUTE_CONFLICT"
    }
    assert set(conflicts) == {"MATCHING_CONDITION", "INCOMPLETE_CONTEXT"}
    assert {item["attribute_key"] for item in conflicts.values()} == {"primary_voltage"}
    same = conflicts["MATCHING_CONDITION"]
    assert same["condition"] == "ANN" and same["assertion_count"] == 3
    observations = get(path + f"/{same['id']}/observations")
    assert {item["page_number"] for item in observations["items"]} == {1, 2}
    assert {item["canonical_value"]["value"] for item in observations["items"]} == {"0.65", "0.66"}
    assert any(item["locators"][0]["issue"] for item in observations["items"])


def test_classification_review_uses_original_snapshot_and_runs_remain_readable(direct_review_run):
    ctx, source, base, run_id = direct_review_run
    path = f"{base}/runs/{run_id}"
    group = get(path + "/attribute-groups")["items"][0]
    observations_path = f"{path}/attribute-groups/{group['id']}/observations"
    original = get(observations_path)
    assert get(path)["classification_review"]["severity"] == "UNCHANGED"
    confirm(ctx, source, revision=1)
    assert get(path)["classification_review"]["changed_fields"] == []
    confirm(ctx, source, revision=2, document_type="SHOP_DRAWING", tag="Changed tag")
    review = get(path)["classification_review"]
    assert review["severity"] == "INFORMATIONAL"
    assert review["original"]["tag"] == "Confirmed TX" and review["current"]["tag"] == "Changed tag"
    assert set(review["changed_fields"]) == {"tag", "document_type"}
    confirm(ctx, source, revision=3, scope="MULTIPLE")
    review = get(path)["classification_review"]
    assert review["severity"] == "WARNING"
    assert (review["original_route"], review["current_route"]) == ("DIRECT", "STANDARD")
    confirm(ctx, source, revision=4)
    _, request = reviewed(ctx, [source | {"pages": [1]}], mode="reextract")
    response = start_operation(ctx, request)
    assert response.status_code == 202, response.text
    advance(ctx, response.json()["id"])
    new_run = UUID(detail_operation(ctx, response.json()["id"])["items"][0]["extraction"]["run_id"])
    with ctx["factory"]() as session:
        unit = session.scalar(
            select(ExtractionWorkUnit.id).where(ExtractionWorkUnit.run_id == new_run)
        )
    wait_for_availability(ctx, unit)
    assert execute_unit(
        unit,
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: FakeExtractionProvider("invalid"),
    )
    assert get(base)["latest_result"]["id"] == str(run_id)
    assert get(path)["classification_review"]["severity"] == "UNCHANGED"
    assert get(observations_path) == original
    for item in original["items"]:
        for fragment in item["evidence_ids"]:
            assert get(f"{base}/evidence/{fragment}")["candidate_id"] == item["id"]


def test_standard_primary_changes_and_later_reuse_have_separate_context(operation_context):
    ctx = operation_context
    source = new_source(ctx, "standard-history.pdf")
    confirm(ctx, source, scope="MULTIPLE")
    _, run_id, units = admitted_page(ctx, source)
    for stage in ("EQUIPMENT_RECOGNITION", "ATTRIBUTE_EXTRACTION"):
        assert execute_unit(
            units[stage],
            ctx["factory"],
            ctx["storage"],
            ctx["settings"],
            lambda _: FakeExtractionProvider("empty"),
        )
    base = document_url(ctx, source) + "/extraction"
    path = f"{base}/runs/{run_id}"
    confirm(ctx, source, scope="MULTIPLE", registry_type="LV_BREAKER", revision=1)
    report = get(path)["classification_review"]
    assert report["severity"] == "INFORMATIONAL"
    assert report["changed_fields"] == ["registry_type"]
    assert report["original_route"] == report["current_route"] == "STANDARD"
    assert client.get(path + "/attribute-groups").status_code == 404
    assert client.get(path + "/review-issues").status_code == 404
    assert get(path + "/candidates")["total"] == 0

    child = make_revision(ctx["project_id"], "inherit-standard")
    assert child.status_code == 201, child.text
    child_id = child.json()["id"]
    scope = docs_url(ctx["project_id"], child_id).removesuffix("/documents")
    assert client.post(scope + "/activate").status_code == 200
    (association,) = get(scope + "/documents")["items"]
    child_ctx = ctx | {"revision_id": child_id, "operation_base": scope + "/extraction"}
    inherited = source | {"revision_document_id": association["id"]}
    review = get(f"{document_url(child_ctx, inherited)}/extraction/runs/{run_id}")
    assert review["classification_review"]["original"] is None
    assert review["classification_review"]["severity"] == "UNAVAILABLE"
    _, request = reviewed(child_ctx, [inherited])
    reply = start_operation(child_ctx, request)
    assert reply.status_code == 202, reply.text
    advance(child_ctx, reply.json()["id"])
    reused = get(f"{document_url(child_ctx, inherited)}/extraction/runs/{run_id}")
    assert reused["reviewed_reuse"]["classification"]["registry_type"] == "LV_BREAKER"
    assert reused["classification_review"]["original"] is None


def test_empty_direct_results_and_subtype_change(operation_context):
    ctx = operation_context
    source = new_source(ctx, "assembly.pdf")
    confirm(ctx, source, registry_type="BUS", subtype="SWITCHBOARD", tag=None)
    _, run_id, units = admitted_page(ctx, source)
    assert execute_unit(
        units["ATTRIBUTE_EXTRACTION"],
        ctx["factory"],
        ctx["storage"],
        ctx["settings"],
        lambda _: FakeExtractionProvider("empty"),
    )
    path = f"{document_url(ctx, source)}/extraction/runs/{run_id}"
    for resource in ("attribute-groups", "review-issues"):
        assert get(f"{path}/{resource}")["total"] == 0
    confirm(ctx, source, registry_type="BUS", subtype="PANELBOARD", revision=1, tag=None)
    report = get(path)
    assert report["confirmed_equipment"]["decision"]["subtype"] == "SWITCHBOARD"
    review = report["classification_review"]
    assert review["severity"] == "WARNING"
    assert review["changed_fields"] == ["subtype"]
    assert review["original_route"] == review["current_route"] == "DIRECT"
