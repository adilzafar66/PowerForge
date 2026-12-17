"""Read-only Direct assertion groups and review issues over immutable results."""

from sqlalchemy import (
    ARRAY,
    Integer,
    Text,
    Uuid,
    and_,
    case,
    cast,
    column,
    func,
    literal,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH, aggregate_order_by, array

from powerforge_api.exceptions import RevisionDocumentNotFound
from powerforge_api.schemas.extraction_publication import (
    AssertionGroup,
    AssertionGroupsPage,
    AttributeConflictIssue,
    AttributeObservation,
    BrowserPage,
    CandidateFilters,
    ReportedReviewIssue,
    ReviewIssue,
)
from powerforge_api.services.extraction_publication import _candidate_rows, _load_items, _page
from powerforge_document_processing.models import DocumentPage
from powerforge_extraction.extraction_profile import DIRECT_VERSION
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.publication_records import Candidate, DirectAttributeOwner
from powerforge_extraction.stage_execution import StageResult


def _published_units(reader, run_id):
    if reader._run(run_id).profile_version != DIRECT_VERSION:
        raise RevisionDocumentNotFound("Direct extraction review not found")
    # A stage result and its projections commit together. Use these immutable
    # IDs in every query so publication during a request cannot change its view.
    return tuple(
        reader.session.scalars(
            select(StageResult.work_unit_id)
            .where(StageResult.run_id == run_id, StageResult.direct_owner_id.is_not(None))
            .order_by(StageResult.work_unit_id)
        )
    )


def _snapshot_id(units):
    return identity_hash([str(unit_id) for unit_id in units])


def _scope(reader, run_id, resource, query, key=None):
    return identity_hash(
        [
            str(reader.project_id),
            str(reader.revision_id),
            str(reader.revision_document_id),
            str(run_id),
            resource,
            key,
            query.model_dump(mode="json", exclude={"cursor", "limit"}),
        ]
    )


def _digest(*values):
    return func.encode(func.digest(cast(func.jsonb_build_array(*values), Text), "sha256"), "hex")


def _assertions(run_id, filters, published):
    matching = _candidate_rows(
        run_id, filters, (filters.search or "").strip().casefold()
    ).subquery()
    # The projection ordinal indexes the admitted assertions, including when provider
    # ordinals have holes due to quarantine.
    assertion = StageResult.payload["assertions"][Candidate.ordinal]
    value = case(
        (
            Candidate.normalized_type == "NUMBER",
            cast(func.trim_scale(Candidate.value_number), Text),
        ),
        else_=assertion["canonical_value"]["value"].astext,
    )
    return (
        select(
            Candidate.id.label("candidate_id"),
            matching.c.page_number,
            case(
                (Candidate.owner_mode == "INDIVIDUAL", DirectAttributeOwner.equipment_id),
            ).label("owner_id"),
            Candidate.attribute_key,
            Candidate.normalized_type,
            Candidate.normalized_unit,
            Candidate.disposition,
            Candidate.attribute_origin.label("origin"),
            Candidate.source_support,
            Candidate.reconciliation_eligibility,
            assertion.label("assertion"),
            assertion["condition"].astext.label("condition"),
            value.label("value"),
        )
        .join(Candidate, Candidate.id == matching.c.candidate_id)
        .join(StageResult, StageResult.work_unit_id == Candidate.work_unit_id)
        .outerjoin(DirectAttributeOwner, DirectAttributeOwner.candidate_id == Candidate.id)
        .where(Candidate.kind == "ATTRIBUTE", StageResult.work_unit_id.in_(published))
        .cte("direct_assertions")
    )


def _group_members(run_id, filters, published):
    rows = _assertions(run_id, filters, published)
    a = rows.c.assertion
    inputs = func.jsonb_array_elements(a["inputs"]).table_valued(
        column("value", JSONB), with_ordinality="ordinality"
    )
    # Source-local locator coordinates and witness IDs differ between observations.
    # The engineering input fields, support status and rationale carry comparability.
    calculation = (
        select(
            func.jsonb_agg(
                aggregate_order_by(
                    func.jsonb_build_array(
                        inputs.c.value.op("-")("evidence"),
                        func.jsonb_array_length(inputs.c.value["evidence"]) > 0,
                    ),
                    inputs.c.ordinality,
                )
            )
        )
        .select_from(inputs)
        .correlate(rows)
        .scalar_subquery()
    )
    eligible = and_(
        rows.c.owner_id.is_not(None),
        rows.c.normalized_type.is_not(None),
        a["definition_compatibility"].astext == "APPLICABLE",
        rows.c.source_support != "TEXT_MISMATCH",
        a["locator_overflow"].astext == "false",
        ~a["review_reasons"].has_any(
            array(
                [
                    "COMPETING_CLAIM",
                    "INSUFFICIENT_LOCATOR",
                    "SUPPORT_BUDGET_EXHAUSTED",
                ]
            )
        ),
        ~func.jsonb_path_exists(a, cast("$.inputs[*] ? (@.uncertain == true)", JSONPATH)),
        ~func.jsonb_path_exists(a, cast("$.evidence[*] ? (@.locator == null)", JSONPATH)),
        ~func.jsonb_path_exists(a, cast("$.inputs[*].evidence[*] ? (@.locator == null)", JSONPATH)),
    )
    signature = _digest(
        "direct-assertion-group-v1",
        rows.c.owner_id,
        rows.c.attribute_key,
        rows.c.normalized_type,
        rows.c.normalized_unit,
        rows.c.value,
        rows.c.condition,
        rows.c.origin,
        rows.c.disposition,
        a["source"]["kind"].astext,
        rows.c.source_support,
        rows.c.reconciliation_eligibility,
        a["review_reasons"],
        func.jsonb_path_exists(a, cast("$.evidence[*] ? (@.locator.region != null)", JSONPATH)),
        func.jsonb_path_exists(
            a, cast("$.evidence[*] ? (@.locator.whole_page_basis != null)", JSONPATH)
        ),
        case((rows.c.origin != "EXTRACTED", a["rationale"].astext)),
        case((rows.c.origin == "CALCULATED", calculation)),
    )
    return select(
        rows,
        case(
            (eligible, signature), else_=_digest("direct-singleton-v1", rows.c.candidate_id)
        ).label("group_id"),
    ).cte("group_members")


def _pages(number):
    return func.array_agg(aggregate_order_by(number.distinct(), number)).label("page_numbers")


def groups(reader, run_id, query):
    published = _published_units(reader, run_id)
    members = _group_members(run_id, query, published)
    m = members.c
    summary = select(
        m.group_id.label("sort_id"),
        func.min(m.page_number).label("sort_page"),
        m.owner_id,
        m.attribute_key,
        m.normalized_type,
        m.normalized_unit,
        m.value,
        m.condition,
        m.origin,
        m.disposition,
        func.count().label("assertion_count"),
        _pages(m.page_number),
    ).group_by(
        m.group_id,
        m.owner_id,
        m.attribute_key,
        m.normalized_type,
        m.normalized_unit,
        m.value,
        m.condition,
        m.origin,
        m.disposition,
    )
    scope = _scope(reader, run_id, "attribute-groups", query)
    batch, cursors = _page(
        reader.session,
        query,
        scope,
        query.limit or 25,
        summary,
        identifier=str,
        snapshot=_snapshot_id(published),
    )
    total, assertions = reader.session.execute(
        select(func.count(), func.coalesce(func.sum(summary.subquery().c.assertion_count), 0))
    ).one()
    items = []
    for row in batch:
        value = row.value
        if row.normalized_type == "INTEGER":
            value = int(value)
        elif row.normalized_type == "BOOLEAN":
            value = value == "true"
        items.append(
            AssertionGroup(
                id=row.sort_id,
                owner_id=row.owner_id,
                attribute_key=row.attribute_key,
                canonical_value=(
                    {"value_type": row.normalized_type, "unit": row.normalized_unit, "value": value}
                    if row.normalized_type
                    else None
                ),
                condition=row.condition,
                origin=row.origin,
                disposition=row.disposition,
                assertion_count=row.assertion_count,
                page_numbers=row.page_numbers,
            )
        )
    return AssertionGroupsPage(items=items, total=total, assertion_count=assertions, **cursors)


def group_observations(reader, run_id, group_id, query):
    published = _published_units(reader, run_id)
    members = _group_members(run_id, query, published)
    return _observations(
        reader,
        run_id,
        query,
        members,
        "attribute-group",
        members.c.group_id,
        group_id,
        _snapshot_id(published),
    )


def _observations(reader, run_id, query, members, resource, id_column, key, snapshot):
    stmt = select(
        members.c.page_number.label("sort_page"), members.c.candidate_id.label("sort_id")
    ).where(id_column == key)
    scope = _scope(reader, run_id, resource, query, key)
    batch, cursors = _page(reader.session, query, scope, query.limit or 25, stmt, snapshot=snapshot)
    total = reader.session.scalar(select(func.count()).select_from(stmt.subquery()))
    if not total:
        raise RevisionDocumentNotFound("Extraction review observations not found")
    pages = {row.sort_id: row.sort_page for row in batch}
    items = _load_items(reader.session, run_id, list(pages), observation_pages=pages)
    return BrowserPage[AttributeObservation](items=items, total=total, **cursors)


def _conflict_members(run_id, published):
    rows = _assertions(run_id, CandidateFilters(), published)
    m = rows.c
    partition = (m.owner_id, m.attribute_key, m.disposition, m.normalized_type, m.normalized_unit)
    stats = (
        select(
            rows,
            func.min(m.value).over(partition_by=(*partition, m.condition)).label("condition_min"),
            func.max(m.value).over(partition_by=(*partition, m.condition)).label("condition_max"),
            func.min(m.value).over(partition_by=partition).label("any_min"),
            func.max(m.value).over(partition_by=partition).label("any_max"),
            func.min(m.value)
            .filter(m.condition.is_(None))
            .over(partition_by=partition)
            .label("unknown_min"),
            func.max(m.value)
            .filter(m.condition.is_(None))
            .over(partition_by=partition)
            .label("unknown_max"),
        )
        .where(
            m.owner_id.is_not(None),
            m.normalized_type.is_not(None),
            m.disposition.in_(("SPECIFIED", "PROVISIONAL")),
        )
        .cte("conflict_context")
    )
    c = stats.c

    def membership(context, condition, predicate):
        return select(
            c.candidate_id,
            c.page_number,
            c.owner_id,
            c.attribute_key,
            c.disposition,
            condition.label("condition"),
            literal(context).label("context"),
            _digest(
                "direct-attribute-conflict-v1",
                c.owner_id,
                c.attribute_key,
                c.disposition,
                c.normalized_type,
                c.normalized_unit,
                context,
                condition,
            ).label("issue_id"),
        ).where(predicate)

    return (
        membership(
            "MATCHING_CONDITION",
            c.condition,
            and_(c.condition.is_not(None), c.condition_min != c.condition_max),
        )
        .union_all(
            membership(
                "INCOMPLETE_CONTEXT",
                literal(None, Text),
                and_(
                    c.unknown_min.is_not(None),
                    c.any_min != c.any_max,
                    or_(c.condition.is_(None), c.value != c.unknown_min, c.value != c.unknown_max),
                ),
            )
        )
        .cte("conflict_members")
    )


def review_issues(reader, run_id, query):
    published = _published_units(reader, run_id)
    c = _conflict_members(run_id, published).c
    conflicts = select(
        c.issue_id.label("sort_id"),
        func.min(c.page_number).label("sort_page"),
        c.owner_id,
        c.attribute_key,
        c.disposition,
        c.condition,
        c.context,
        func.count().label("assertion_count"),
        _pages(c.page_number),
        literal(None, JSONB).label("reported"),
        literal(None, Uuid).label("page_id"),
    ).group_by(c.issue_id, c.owner_id, c.attribute_key, c.disposition, c.condition, c.context)
    reports = (
        func.jsonb_array_elements(StageResult.payload["discrepancies"])
        .table_valued(column("value", JSONB), with_ordinality="ordinality")
        .lateral()
    )
    reported = (
        select(
            _digest("direct-reported-issue-v1", StageResult.work_unit_id, reports.c.ordinality),
            DocumentPage.page_number,
            StageResult.direct_owner_id,
            literal(None, Text),
            literal(None, Text),
            literal(None, Text),
            literal(None, Text),
            literal(0),
            literal(None, ARRAY(Integer)),
            reports.c.value,
            StageResult.document_page_id,
        )
        .select_from(StageResult)
        .join(DocumentPage, DocumentPage.id == StageResult.document_page_id)
        .join(reports, true())
        .where(StageResult.work_unit_id.in_(published))
    )
    summary = conflicts.union_all(reported)
    scope = _scope(reader, run_id, "review-issues", query)
    batch, cursors = _page(
        reader.session,
        query,
        scope,
        query.limit,
        summary,
        identifier=str,
        snapshot=_snapshot_id(published),
    )
    total = reader.session.scalar(select(func.count()).select_from(summary.subquery()))
    items = [
        ReportedReviewIssue.model_validate_json(
            canonical_json(
                {
                    "id": row.sort_id,
                    "category": row.reported["kind"],
                    "owner_id": str(row.owner_id),
                    "detail": row.reported["detail"],
                    "page_id": str(row.page_id),
                    "page_number": row.sort_page,
                    "evidence": row.reported["evidence"],
                }
            )
        )
        if row.reported is not None
        else AttributeConflictIssue(
            id=row.sort_id,
            owner_id=row.owner_id,
            attribute_key=row.attribute_key,
            disposition=row.disposition,
            condition=row.condition,
            context=row.context,
            assertion_count=row.assertion_count,
            page_numbers=row.page_numbers,
        )
        for row in batch
    ]
    return BrowserPage[ReviewIssue](items=items, total=total, **cursors)


def issue_observations(reader, run_id, issue_id, query):
    published = _published_units(reader, run_id)
    members = _conflict_members(run_id, published)
    return _observations(
        reader,
        run_id,
        query,
        members,
        "attribute-conflict",
        members.c.issue_id,
        issue_id,
        _snapshot_id(published),
    )
