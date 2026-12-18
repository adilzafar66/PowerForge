"""Read the unified page candidates and sign exact, revision-scoped evidence."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import Integer, Text, case, cast, exists, func, literal, or_, select, tuple_
from sqlalchemy.dialects.postgresql import aggregate_order_by, array
from sqlalchemy.orm import aliased

from powerforge_api.exceptions import RevisionDocumentNotFound, StorageDownloadFailed
from powerforge_api.schemas.extraction_publication import (
    AttributeCandidate,
    AttributeObservation,
    BrowserPage,
    CandidateItem,
    DirectDisplayIdentity,
    DirectTagGroup,
    DirectTagObservation,
    EquipmentCandidate,
    Group,
    GroupsPage,
    MembersPage,
    PageDiscrepancy,
    ParentEquipment,
    PinnedPageImage,
    PinnedRunPage,
    ProposedOwner,
    ReportedPageEvidence,
    RunSources,
    SignedArtifact,
    UnresolvedEvidence,
    VisualEvidence,
)
from powerforge_api.services.extraction_cursor import decode_cursor, encode_cursor
from powerforge_document_processing.models import DocumentPage
from powerforge_document_processing.storage import StorageError
from powerforge_engineering_model.registry import list_equipment_definitions
from powerforge_extraction.dependencies import latest_units
from powerforge_extraction.direct_ownership import DirectRunOwner
from powerforge_extraction.enrichment_execution import read_exact
from powerforge_extraction.enrichment_models import RunSourceEnrichmentBinding as Binding
from powerforge_extraction.identities import canonical_json, identity_hash
from powerforge_extraction.models import ExtractionWorkUnit
from powerforge_extraction.pinned_sources import selected_snapshot
from powerforge_extraction.publication_records import (
    AttributeOwner,
    Candidate,
    DirectAttributeOwner,
    Fragment,
)
from powerforge_extraction.response_audit import ResponseAudit
from powerforge_extraction.stage_contracts import (
    CalculationInput,
    DirectAttributeResult,
    PageAttributeResult,
    contract_hash,
)
from powerforge_extraction.stage_execution import StageResult

UNASSIGNED_KEY = UUID(int=0)
EQUIPMENT_NAMES = {e.key: e.display_name for e in list_equipment_definitions()}
ATTRIBUTE_NAMES = {
    (equipment.key, attribute.key): attribute.display_name
    for equipment in list_equipment_definitions()
    for attribute in equipment.attributes
}


def _equipment_order(run_id):
    return (
        select(
            Candidate.id,
            func.row_number()
            .over(
                partition_by=Candidate.registry_type,
                order_by=(DocumentPage.page_number, Candidate.ordinal, Candidate.id),
            )
            .label("occurrence"),
        )
        .join(DocumentPage, DocumentPage.id == Candidate.document_page_id)
        .where(Candidate.run_id == run_id, Candidate.kind == "EQUIPMENT")
        .subquery()
    )


def _equipment_name(tag, registry_type, occurrence):
    if tag is not None:
        return tag
    return f"{EQUIPMENT_NAMES[registry_type]} {occurrence}"


def _candidate(row, evidence_ids, occurrence, assertion, members, **assembly):
    common = dict(
        id=row.id,
        page_id=row.document_page_id,
        attempt_id=row.work_unit_id,
        evidence_ids=evidence_ids,
    )
    if row.kind == "EQUIPMENT":
        return EquipmentCandidate(
            **common,
            display_name=_equipment_name(row.tag, row.registry_type, occurrence),
            registry_type=row.registry_type,
            registry_display_name=EQUIPMENT_NAMES[row.registry_type],
            tag=row.tag,
            **assembly,
        )
    labels = {
        ATTRIBUTE_NAMES[(definition.equipment_type, assertion.attribute_key)]
        for definition in assertion.definitions
    }
    return AttributeCandidate(
        **common,
        attribute_display_name=next(iter(labels)) if len(labels) == 1 else assertion.attribute_key,
        proposed_owners=members,
        inputs=[
            CalculationInput.model_validate(item.model_dump(exclude={"evidence"}))
            for item in assertion.inputs
        ],
        **assertion.model_dump(
            exclude={"evidence", "inputs", "ordinal", "local_ref", "owner_refs", "definitions"}
        ),
    )


def _group(
    owner_id,
    tag,
    registry_type,
    occurrence,
    page_numbers,
    total,
    attribute_count,
    *,
    identification_label=None,
    confirmed=False,
):
    return Group(
        kind="EQUIPMENT" if owner_id else "UNASSIGNED",
        group_id=owner_id if owner_id else "unassigned",
        label=(identification_label or _equipment_name(tag, registry_type, occurrence))
        if owner_id
        else "Ungrouped observations",
        tag=tag,
        registry_type=registry_type,
        page_numbers=page_numbers,
        matching_candidate_count=total,
        matching_attribute_count=attribute_count,
        matching_identification_count=total - attribute_count,
        confirmed=confirmed,
    )


def _matching_group_expression():
    return case(
        (Candidate.kind == "EQUIPMENT", Candidate.id),
        (
            Candidate.owner_mode.in_(("INDIVIDUAL", "SHARED")),
            func.coalesce(AttributeOwner.equipment_id, DirectAttributeOwner.equipment_id),
        ),
    )


def _candidate_rows(run_id, query, term):
    owner = aliased(Candidate)
    direct = DirectRunOwner.snapshot["decision"]
    owner_type = func.coalesce(
        Candidate.registry_type, owner.registry_type, direct["registry_type"].astext
    )
    group_id = _matching_group_expression()
    stmt = (
        select(
            Candidate.id.label("candidate_id"),
            group_id.label("group_id"),
            Candidate.kind,
            DocumentPage.page_number,
        )
        .select_from(Candidate)
        .join(DocumentPage, DocumentPage.id == Candidate.document_page_id)
        .outerjoin(AttributeOwner, AttributeOwner.candidate_id == Candidate.id)
        .outerjoin(DirectAttributeOwner, DirectAttributeOwner.candidate_id == Candidate.id)
        .outerjoin(DirectRunOwner, DirectRunOwner.id == DirectAttributeOwner.equipment_id)
        .outerjoin(owner, owner.id == AttributeOwner.equipment_id)
        .where(Candidate.run_id == run_id)
        .distinct()
    )
    if term:
        positions = _equipment_order(run_id)
        stmt = stmt.outerjoin(positions, positions.c.id == func.coalesce(owner.id, Candidate.id))
        tag = func.coalesce(Candidate.tag, owner.tag, direct["tag"].astext)
        display_name = case(
            (tag.is_not(None), tag),
            else_=func.concat(
                case(
                    EQUIPMENT_NAMES,
                    value=owner_type,
                    else_="",
                ),
                " ",
                positions.c.occurrence,
            ),
        )
        # strpos treats percent, underscores and backslashes as literal characters.
        terms = func.unnest(
            func.array_cat(Candidate.search_terms, owner.search_terms)
        ).column_valued("search_term")
        normalized = func.concat_ws(
            " ",
            func.coalesce(
                Candidate.value_text,
                cast(Candidate.value_number, Text),
                cast(Candidate.value_integer, Text),
                cast(Candidate.value_boolean, Text),
            ),
            Candidate.normalized_unit,
        )
        stmt = stmt.where(
            or_(
                exists(select(1).where(func.strpos(terms, term) > 0)),
                func.strpos(func.lower(display_name), term) > 0,
                func.strpos(func.lower(normalized), term) > 0,
            )
        )
    for column, value in (
        (Candidate.kind, query.kind),
        (Candidate.normalization, query.normalization),
        (Candidate.attribute_origin, query.origin),
        (Candidate.owner_mode, query.owner_mode),
        (Candidate.reconciliation_eligibility, "REVIEW_ONLY" if query.review_only else None),
        (Candidate.document_page_id, query.page_id),
        (owner_type, query.equipment_type),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
    return stmt


def _page(session, query, scope, limit, stmt, *, identifier=UUID, snapshot=None):
    anchor = (
        decode_cursor(query.cursor, scope, (int, identifier), snapshot=snapshot)
        if query.cursor
        else None
    )
    rows = stmt.subquery()
    keys = (rows.c.sort_page, rows.c.sort_id)
    ordering = keys
    page = select(rows)
    backwards = bool(anchor and anchor[0] == "previous")
    if anchor:
        boundary = tuple_(*keys)
        if backwards:
            page = page.where(boundary < tuple_(*anchor[1]))
            ordering = tuple(key.desc() for key in keys)
        else:
            page = page.where(boundary > tuple_(*anchor[1]))
    batch = session.execute(page.order_by(*ordering).limit(limit + 1)).all()
    extra = len(batch) > limit
    batch = batch[:limit]
    if backwards:
        batch.reverse()
    next_cursor = previous_cursor = None
    if batch:
        if backwards or extra:
            next_cursor = encode_cursor(
                scope, "next", (batch[-1].sort_page, batch[-1].sort_id), snapshot=snapshot
            )
        if (backwards and extra) or (anchor and not backwards):
            previous_cursor = encode_cursor(
                scope, "previous", (batch[0].sort_page, batch[0].sort_id), snapshot=snapshot
            )
    return batch, {"next_cursor": next_cursor, "previous_cursor": previous_cursor}


def candidates(reader, run_id, query):
    run = reader._run(run_id)
    direct_row = reader.session.get(DirectRunOwner, run_id)
    confirmed = direct_row.equipment() if direct_row is not None else None
    if (
        (query.view == "members") != (query.group_id is not None)
        or query.view != "members"
        and query.candidate_id is not None
        or query.view != "flat"
        and query.equipment_id is not None
    ):
        raise RevisionDocumentNotFound("Candidate view, group or selection not found")
    session = reader.session
    term = (query.search or "").strip().casefold()
    scope = identity_hash(
        dict(
            run=str(run_id),
            project=str(reader.project_id),
            revision=str(reader.revision_id),
            document=str(reader.revision_document_id),
            query={
                **query.model_dump(mode="json", exclude={"cursor", "limit", "search"}),
                "search": term,
            },
        )
    )
    limit = query.limit or (25 if query.view == "groups" else 20)
    # Text selects observations. Explicit filters select the assertions available
    # inside each observation. Unassigned assertions have no observation to expand.
    member_term = "" if query.view == "members" and query.group_id != "unassigned" else term
    eligible = _candidate_rows(run_id, query, member_term if query.view != "groups" else "")
    matching = eligible.subquery()
    if query.view == "groups" and term:
        search_scope = query.model_copy(
            update={
                "normalization": None,
                "origin": None,
                "owner_mode": None,
                "review_only": None,
                "kind": None,
            }
        )
        hits = _candidate_rows(run_id, search_scope, term).cte("text_hits")
        matching = (
            select(matching)
            .where(
                exists(select(1).where(hits.c.group_id == matching.c.group_id))
                | (
                    matching.c.group_id.is_(None)
                    & exists(
                        select(1).where(
                            hits.c.group_id.is_(None),
                            hits.c.candidate_id == matching.c.candidate_id,
                        )
                    )
                )
            )
            .subquery()
        )

    if query.view == "groups":
        owner = aliased(Candidate)
        summary = select(
            matching.c.group_id,
            func.array_agg(
                aggregate_order_by(matching.c.page_number.distinct(), matching.c.page_number)
            ).label("pages"),
            func.count().label("size"),
            func.count().filter(matching.c.kind == "ATTRIBUTE").label("attributes"),
            func.min(matching.c.page_number).label("first_page"),
        ).group_by(matching.c.group_id)
        include_owner = (
            confirmed is not None
            and query.kind != "ATTRIBUTE"
            and not (query.origin or query.owner_mode or query.normalization or query.review_only)
            and query.equipment_type in (None, confirmed.decision.registry_type)
            and (
                not term
                or term in (confirmed.decision.tag or "").casefold()
                or term in EQUIPMENT_NAMES[confirmed.decision.registry_type].casefold()
            )
        )
        if include_owner:
            source_pages = select(DocumentPage.page_number).where(
                DocumentPage.document_id == run.document_id,
                DocumentPage.page_number.in_(run.selected_pages),
            )
            if query.page_id is not None:
                source_pages = source_pages.where(DocumentPage.id == query.page_id)
            pages = list(session.scalars(source_pages.order_by(DocumentPage.page_number)))
            if pages:
                summary = summary.union_all(
                    select(
                        literal(confirmed.id),
                        array(pages),
                        literal(0).cast(Integer),
                        literal(0).cast(Integer),
                        literal(pages[0]),
                    ).where(~exists(select(1).where(matching.c.group_id == confirmed.id)))
                )
        counts = summary.subquery()
        positions = _equipment_order(run_id)
        stmt = (
            select(
                counts.c.group_id,
                func.coalesce(owner.tag, DirectRunOwner.snapshot["decision"]["tag"].astext),
                func.coalesce(
                    owner.registry_type, DirectRunOwner.snapshot["decision"]["registry_type"].astext
                ),
                func.coalesce(positions.c.occurrence, literal(1)),
                counts.c.pages,
                counts.c.size,
                counts.c.attributes,
                case((counts.c.group_id.is_(None), 2**31 - 1), else_=counts.c.first_page).label(
                    "sort_page"
                ),
                func.coalesce(counts.c.group_id, literal(UNASSIGNED_KEY)).label("sort_id"),
            )
            .select_from(counts)
            .outerjoin(owner, owner.id == counts.c.group_id)
            .outerjoin(DirectRunOwner, DirectRunOwner.id == counts.c.group_id)
            .outerjoin(positions, positions.c.id == owner.id)
        )
        total = session.scalar(select(func.count()).select_from(counts))
        batch, cursors = _page(session, query, scope, limit, stmt)
        equipment_total = session.scalar(
            select(func.count(Candidate.id)).where(
                Candidate.run_id == run_id, Candidate.kind == "EQUIPMENT"
            )
        )
        matching_equipment, matching_attributes = session.execute(
            select(
                func.count(matching.c.group_id.distinct()),
                func.count(matching.c.candidate_id.distinct()).filter(
                    matching.c.kind == "ATTRIBUTE"
                ),
            )
        ).one()
        matching_equipment_by_type = dict(
            session.execute(
                select(owner.registry_type, func.count())
                .select_from(counts)
                .join(owner, owner.id == counts.c.group_id)
                .where(owner.registry_type.is_not(None))
                .group_by(owner.registry_type)
            ).all()
        )
        if confirmed:
            equipment_total += 1
            owner_matches = session.scalar(
                select(exists().where(counts.c.group_id == confirmed.id))
            )
            if owner_matches:
                matching_equipment_by_type[confirmed.decision.registry_type] = 1
                matching_equipment = 1
        return GroupsPage(
            items=[
                _group(
                    *row[:7],
                    confirmed=confirmed is not None and row.group_id == confirmed.id,
                    identification_label=EQUIPMENT_NAMES[confirmed.decision.registry_type]
                    if confirmed is not None and row.group_id == confirmed.id and not row[1]
                    else None,
                )
                for row in batch
            ],
            total=total,
            equipment_total=equipment_total,
            matching_equipment_total=matching_equipment,
            matching_attribute_total=matching_attributes,
            matching_equipment_by_type=matching_equipment_by_type,
            **cursors,
        )

    stmt = select(
        matching.c.candidate_id,
        matching.c.page_number.label("sort_page"),
        matching.c.candidate_id.label("sort_id"),
    )
    group_matches = None
    if query.view == "members":
        group_id = query.group_id if query.group_id != "unassigned" else None
        if group_id is None:
            group_exists = session.scalar(
                select(
                    exists().where(
                        Candidate.run_id == run_id,
                        Candidate.kind == "ATTRIBUTE",
                        Candidate.owner_mode.in_(("UNASSIGNED", "UNCERTAIN")),
                    )
                )
            )
            if not group_exists:
                raise RevisionDocumentNotFound("Candidate group not found")
            owner = None
        elif confirmed is not None and confirmed.id == group_id:
            owner = None
        else:
            owner = session.scalar(
                select(Candidate).where(
                    Candidate.run_id == run_id,
                    Candidate.id == group_id,
                    Candidate.kind == "EQUIPMENT",
                )
            )
            if owner is None:
                raise RevisionDocumentNotFound("Candidate group not found")
        group_matches = matching.c.group_id == group_id
        stmt = stmt.where(group_matches)
        if query.candidate_id is not None:
            selected = session.scalar(
                select(
                    exists(
                        _candidate_rows(
                            run_id,
                            query.model_copy(
                                update={
                                    "search": None,
                                    "origin": None,
                                    "owner_mode": None,
                                    "review_only": None,
                                    "normalization": None,
                                    "kind": None,
                                    "page_id": None,
                                    "equipment_type": None,
                                }
                            ),
                            "",
                        ).where(
                            Candidate.id == query.candidate_id,
                            _matching_group_expression() == group_id,
                        )
                    )
                )
            )
            if not selected:
                raise RevisionDocumentNotFound("Candidate not found in group")
            stmt = stmt.where(matching.c.candidate_id == query.candidate_id)
    elif query.equipment_id is not None:
        stmt = stmt.where(
            or_(
                matching.c.group_id == query.equipment_id,
                exists(
                    select(1).where(
                        AttributeOwner.candidate_id == matching.c.candidate_id,
                        AttributeOwner.equipment_id == query.equipment_id,
                    )
                ),
                exists(
                    select(1).where(
                        DirectAttributeOwner.candidate_id == matching.c.candidate_id,
                        DirectAttributeOwner.equipment_id == query.equipment_id,
                    )
                ),
            )
        )

    stmt = stmt.distinct()
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    batch, cursors = _page(session, query, scope, limit, stmt)
    items = _load_items(session, run_id, [row.candidate_id for row in batch])
    if group_matches is None:
        return BrowserPage[CandidateItem](items=items, total=total, **cursors)
    pages = session.execute(
        select(
            matching.c.page_number,
            func.count(),
            func.count().filter(matching.c.kind == "ATTRIBUTE"),
        )
        .where(group_matches)
        .group_by(matching.c.page_number)
        .order_by(matching.c.page_number)
    ).all()
    identification = _load_items(session, run_id, [owner.id])[0] if owner else None
    if confirmed is not None and query.group_id == confirmed.id:
        decision = confirmed.decision
        group = _group(
            confirmed.id,
            decision.tag,
            decision.registry_type,
            None,
            [page for page, _, _ in pages] or run.selected_pages,
            sum(count for _, count, _ in pages),
            sum(count for _, _, count in pages),
            identification_label=decision.tag or EQUIPMENT_NAMES[decision.registry_type],
            confirmed=True,
        )
        return MembersPage(items=items, group=group, identification=None, total=total, **cursors)
    group = _group(
        owner.id if owner else None,
        owner.tag if owner else None,
        owner.registry_type if owner else None,
        None,
        [page for page, _, _ in pages],
        sum(count for _, count, _ in pages),
        sum(count for _, _, count in pages),
        identification_label=identification.display_name if identification else None,
    )
    return MembersPage(
        items=items, group=group, identification=identification, total=total, **cursors
    )


def _load_items(session, run_id, ids, *, observation_pages=None):
    if not ids:
        return []
    positions = _equipment_order(run_id)
    parent = aliased(Candidate)
    result_occurrence = StageResult.payload["equipment"][Candidate.ordinal]
    rows = {
        row.id: (row, occurrence, parent_row, parent_tag)
        for row, occurrence, parent_row, parent_tag in session.execute(
            select(
                Candidate, positions.c.occurrence, parent, result_occurrence["parent_tag"].astext
            )
            .outerjoin(positions, positions.c.id == Candidate.id)
            .outerjoin(
                StageResult,
                (StageResult.work_unit_id == Candidate.work_unit_id)
                & (Candidate.kind == "EQUIPMENT"),
            )
            .outerjoin(
                parent,
                (parent.work_unit_id == Candidate.work_unit_id)
                & (parent.run_id == Candidate.run_id)
                & (parent.document_page_id == Candidate.document_page_id)
                & (parent.kind == "EQUIPMENT")
                & (parent.local_ref == result_occurrence["parent_ref"].astext),
            )
            .where(Candidate.run_id == run_id, Candidate.id.in_(ids))
        )
    }
    stage_ids = {row.work_unit_id for row, *_ in rows.values() if row.kind == "ATTRIBUTE"}
    stages = {}
    for stage in session.scalars(
        select(StageResult).where(StageResult.work_unit_id.in_(stage_ids))
    ):
        result = _attribute_result(stage)
        stages[stage.work_unit_id] = result
    members = defaultdict(list)
    for attribute_id, equipment_id, ref in session.execute(
        select(AttributeOwner.candidate_id, AttributeOwner.equipment_id, Candidate.local_ref)
        .join(Candidate, Candidate.id == AttributeOwner.equipment_id)
        .where(AttributeOwner.run_id == run_id, AttributeOwner.candidate_id.in_(ids))
        .order_by(AttributeOwner.candidate_id, AttributeOwner.ordinal)
    ):
        members[attribute_id].append(ProposedOwner(equipment_id=equipment_id, local_ref=ref))
    for attribute_id, equipment_id in session.execute(
        select(DirectAttributeOwner.candidate_id, DirectAttributeOwner.equipment_id).where(
            DirectAttributeOwner.run_id == run_id, DirectAttributeOwner.candidate_id.in_(ids)
        )
    ):
        members[attribute_id].append(
            ProposedOwner(equipment_id=equipment_id, local_ref=str(equipment_id))
        )
    evidence = defaultdict(list)
    parent_evidence = defaultdict(list)
    for owner_id, evidence_id, role in session.execute(
        select(Fragment.candidate_id, Fragment.id, Fragment.role)
        .where(Fragment.run_id == run_id, Fragment.candidate_id.in_(ids))
        .order_by(Fragment.candidate_id, Fragment.ordinal)
    ):
        evidence[owner_id].append(evidence_id)
        if role == "PARENT":
            parent_evidence[owner_id].append(evidence_id)
    items = []
    for id in ids:
        row, occurrence, parent_row, parent_tag = rows[id]
        assertion = (
            stages[row.work_unit_id].assertions[row.ordinal] if row.kind == "ATTRIBUTE" else None
        )
        assembly = {}
        if row.kind == "EQUIPMENT":
            assembly.update(
                parent_equipment=ParentEquipment(
                    id=parent_row.id,
                    registry_display_name=EQUIPMENT_NAMES[parent_row.registry_type],
                    tag=parent_row.tag,
                )
                if parent_row
                else None,
                parent_tag=parent_tag,
                parent_evidence_ids=parent_evidence[id],
            )
        candidate = _candidate(row, evidence[id], occurrence, assertion, members[id], **assembly)
        if observation_pages is not None:
            candidate = AttributeObservation(
                **dict(candidate),
                page_number=observation_pages[id],
                locators=assertion.evidence,
                calculation_input_locators=tuple(item.evidence for item in assertion.inputs),
            )
        items.append(candidate)
    return items


def _attribute_result(stage):
    model = DirectAttributeResult if stage.direct_owner_id is not None else PageAttributeResult
    result = model.model_validate_json(canonical_json(stage.payload))
    if contract_hash(result) != stage.result_hash:
        raise ValueError("Stored attribute result identity differs")
    return result


def _direct_display_identity(session, run_id):
    owner_row = session.get(DirectRunOwner, run_id)
    if owner_row is None:
        return None
    owner = owner_row.equipment()
    groups = {}
    reliable = set()
    for stage, number in session.execute(
        select(StageResult, DocumentPage.page_number)
        .join(DocumentPage, DocumentPage.id == StageResult.document_page_id)
        .where(
            StageResult.run_id == run_id,
            StageResult.direct_owner_id == owner.id,
            StageResult.payload.has_key("equipment_tag"),
        )
        .order_by(DocumentPage.page_number)
    ):
        observation = _attribute_result(stage).equipment_tag
        if observation is None:
            continue
        groups.setdefault(observation.tag, []).append(
            DirectTagObservation(
                page_id=stage.document_page_id, page_number=number, evidence=observation.evidence
            )
        )
        if any(entry.locator and entry.locator.region for entry in observation.evidence):
            reliable.add(observation.tag)
    tag = owner.decision.tag
    if tag is not None:
        status = "CONFIRMED"
    elif len(reliable) == 1:
        status = "EXTRACTED"
        tag = next(iter(reliable))
    elif reliable:
        status = "MULTIPLE_TAGS"
    else:
        status = "UNTAGGED"
    return DirectDisplayIdentity(
        owner_id=owner.id,
        registry_type=owner.decision.registry_type,
        status=status,
        tag=tag,
        tag_groups=[
            DirectTagGroup(tag=value, observations=groups[value]) for value in sorted(groups)
        ],
    )


def sources(reader, run_id):
    run = reader._run(run_id)
    direct = run.profile_version == "phase-65-direct-v1"
    discrepancies = []
    if direct:
        for records, page_id, number in reader.session.execute(
            select(
                StageResult.payload["discrepancies"],
                StageResult.document_page_id,
                DocumentPage.page_number,
            )
            .join(DocumentPage, DocumentPage.id == StageResult.document_page_id)
            .where(StageResult.run_id == run_id, StageResult.direct_owner_id.is_not(None))
            .order_by(DocumentPage.page_number)
        ):
            discrepancies.extend(
                PageDiscrepancy.model_validate_json(
                    canonical_json({**item, "page_id": str(page_id), "page_number": number})
                )
                for item in records
            )
    rows = reader.session.execute(
        select(Binding, DocumentPage.page_number, StageResult.page_context_hash)
        .join(DocumentPage, DocumentPage.id == Binding.document_page_id)
        .outerjoin(
            StageResult,
            (StageResult.run_id == Binding.run_id)
            & (StageResult.document_page_id == Binding.document_page_id)
            & (
                StageResult.stage == ("ATTRIBUTE_EXTRACTION" if direct else "EQUIPMENT_RECOGNITION")
            ),
        )
        .where(Binding.run_id == run_id)
        .order_by(DocumentPage.page_number)
    )
    counts = {
        page_id: dict(
            received=received,
            accepted=accepted,
            quarantined=quarantined,
        )
        for page_id, received, accepted, quarantined in reader.session.execute(
            select(
                ResponseAudit.document_page_id,
                ResponseAudit.received,
                ResponseAudit.accepted,
                ResponseAudit.quarantined,
            )
            .join(StageResult, StageResult.work_unit_id == ResponseAudit.work_unit_id)
            .where(
                ResponseAudit.run_id == run_id,
                ResponseAudit.stage == "ATTRIBUTE_EXTRACTION",
            )
        )
    }
    units = latest_units(
        reader.session.scalars(
            select(ExtractionWorkUnit).where(ExtractionWorkUnit.run_id == run_id)
        ).all()
    ).values()
    results = dict(
        reader.session.execute(
            select(StageResult.work_unit_id, StageResult.outcome).where(
                StageResult.run_id == run_id, StageResult.stage == "ATTRIBUTE_EXTRACTION"
            )
        ).all()
    )
    states = {}
    for unit in units:
        if unit.stage != "ATTRIBUTE_EXTRACTION":
            continue
        outcome = results.get(unit.id)
        states[unit.page_numbers[0]] = (
            "NO_EQUIPMENT"
            if outcome == "NO_ELIGIBLE_ATTRIBUTES"
            else "EXTRACTED"
            if outcome == "RESULT"
            else unit.status
            if unit.status in ("FAILED", "CANCELLED")
            else "NOT_COMPLETED"
        )
    pages = []
    for binding, number, context_hash in rows:
        snapshot = _snapshot(reader.session, binding)
        producer = reader.session.get(
            ExtractionWorkUnit, snapshot.prepared.manifest.producer_work_unit_id
        )
        pages.append(
            PinnedRunPage(
                document_id=binding.document_id,
                page_id=binding.document_page_id,
                page_number=number,
                page_image_id=snapshot.image.id,
                processing_run_id=binding.processing_run_id,
                prepared_result_id=binding.prepared_result_id,
                spatial_result_id=binding.spatial_result_id,
                prepared_manifest_hash=binding.manifest_hash,
                spatial_manifest_hash=binding.spatial_manifest_hash,
                force_ocr=producer.execution_metadata.get("force_ocr") is True,
                preparation_producer_run_id=snapshot.prepared.manifest.producer_run_id,
                layout_producer_run_id=snapshot.layout.producer_run_id,
                text_coverage=snapshot.prepared.manifest.text_coverage,
                page_context_hash=context_hash,
                assertion_counts=counts.get(binding.document_page_id),
                extraction_state=states.get(number, "NOT_COMPLETED"),
            )
        )
    return RunSources(
        items=pages,
        route="DIRECT" if direct else "STANDARD",
        discrepancies=discrepancies,
        direct_identity=_direct_display_identity(reader.session, run_id) if direct else None,
    )


def _snapshot(session, binding):
    try:
        snapshot = selected_snapshot(session, binding.prepared_result_id, binding.spatial_result_id)
        if (
            snapshot.layout.owner.document_page_id != binding.document_page_id
            or snapshot.layout.owner.document_id != binding.document_id
            or snapshot.layout.owner.processing_run_id != binding.processing_run_id
            or snapshot.layout.identity_hash != binding.spatial_manifest_hash
            or snapshot.prepared.manifest.identity_hash != binding.manifest_hash
        ):
            raise ValueError("Binding identity differs")
    except ValueError:
        raise StorageDownloadFailed("Pinned page unavailable") from None
    return snapshot


def _signed_page(snapshot, storage, expires):
    ref, key = snapshot.image, snapshot.image_key
    try:
        read_exact(storage, key, ref.size_bytes, ref.sha256)
        url = storage.create_download_url(key, str(ref.id), "image/png", "inline", expires)
    except (StorageError, ValueError):
        raise StorageDownloadFailed("Pinned evidence source unavailable") from None
    return PinnedPageImage(
        page_image=SignedArtifact(id=ref.id, sha256=ref.sha256, url=url, expires_seconds=expires),
        page_image_width=ref.width_px,
        page_image_height=ref.height_px,
    )


def run_page_image(reader, run_id, page_id, storage, expires):
    reader._run(run_id)
    binding = reader.session.scalar(
        select(Binding).where(Binding.run_id == run_id, Binding.document_page_id == page_id)
    )
    if binding is None:
        raise RevisionDocumentNotFound("Pinned page not found")
    return _signed_page(_snapshot(reader.session, binding), storage, expires)


def evidence(reader, evidence_id, storage, expires):
    session = reader.session
    scope = reader._runs().subquery()
    statement = (
        select(Fragment, Binding, Candidate.kind, Candidate.source_support)
        .join(scope, scope.c.id == Fragment.run_id)
        .join(Candidate, Candidate.id == Fragment.candidate_id)
        .join(
            Binding,
            (Binding.run_id == Fragment.run_id)
            & (Binding.document_page_id == Fragment.document_page_id),
        )
        .where(Fragment.id == evidence_id)
    )
    match = session.execute(statement).one_or_none()
    if match is None:
        raise RevisionDocumentNotFound("Evidence not found")
    row, binding, kind, value_source_support = match
    snapshot = _snapshot(session, binding)
    if snapshot.image.id != row.page_image_id:
        raise StorageDownloadFailed("Pinned evidence source unavailable")

    image = _signed_page(snapshot, storage, expires)
    common = dict(
        id=row.id,
        candidate_id=row.candidate_id,
        role=row.role,
        input_ordinal=row.input_ordinal,
        page_id=row.document_page_id,
        page_image_id=row.page_image_id,
        **image.model_dump(),
        candidate_source_support=(value_source_support or "UNVERIFIED")
        if kind == "ATTRIBUTE"
        else None,
    )
    if row.localization == "VISUAL_REPORTED":
        from powerforge_extraction.recognition import RecognitionRegion

        return VisualEvidence(**common, region=RecognitionRegion.model_validate(row.region))
    if row.localization == "PAGE_REPORTED":
        return ReportedPageEvidence(**common, page_basis=row.page_basis)
    return UnresolvedEvidence(**common, reason_code=row.reason_code)
