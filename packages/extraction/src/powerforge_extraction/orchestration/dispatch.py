"""Document execution using the existing work-unit outbox, leases and usage records."""

import logging
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal
from time import monotonic
from uuid import uuid4

from sqlalchemy import Numeric, cast, column, func, insert, select, table, text, update

from powerforge_ai.transport.errors import DispatchLeaseExpired
from powerforge_ai.transport.providers import adapter, require_dispatch_window
from powerforge_document_processing.storage.base import StorageError
from powerforge_extraction.attributes.batching import (
    BatchRequest,
    rebuild_batch,
)
from powerforge_extraction.audit.receipts import _receipt_key, _save_response
from powerforge_extraction.audit.storage import (
    RetainedOutput,
)
from powerforge_extraction.configuration.profile import PROFILE
from powerforge_extraction.configuration.stage_models import (
    execution_provider,
    pinned_stage,
)
from powerforge_extraction.configuration.versions import BATCH_VERSION, WORKFLOW_VERSION
from powerforge_extraction.orchestration.authorization import now
from powerforge_extraction.orchestration.launch import (
    enqueue_attempt,
    still_in_scope,
    transport_policy,
)
from powerforge_extraction.orchestration.requests import (
    TransportLimits,
    build_attribute_request,
    build_recognition_request,
)
from powerforge_extraction.persistence.controls import (
    RunExecution,
    UnitExecution,
)
from powerforge_extraction.persistence.enums import AICallOutcome
from powerforge_extraction.persistence.enums import ExtractionRunStatus as RS
from powerforge_extraction.persistence.enums import WorkUnitStatus as US
from powerforge_extraction.persistence.models import (
    ExtractionAICall,
    ExtractionRun,
    ExtractionWorkUnit,
)
from powerforge_extraction.persistence.operations import (
    UNKNOWN_PROVIDER_OUTCOME,
    ExtractionOperation,
    OperationItem,
)
from powerforge_extraction.persistence.relations import (
    BATCHES,
    UNITS,
)
from powerforge_extraction.persistence.results import read_plan
from powerforge_extraction.persistence.workflow import (
    publish_result,
    read_recognition,
)
from powerforge_extraction.recognition.admission import SourceDescription
from powerforge_extraction.sources.cache import load_source
from powerforge_extraction.sources.document import digest

DISPATCH = table(
    "extraction_document_dispatch",
    *(
        column(name)
        for name in (
            "work_unit_id",
            "operation_id",
            "count_hash",
            "count_started_at",
            "count_deadline",
            "input_tokens",
            "reserved_usd",
            "settled_usd",
            "reconciliation",
            "response_sha256",
        )
    ),
)
ACTIVE = (RS.PENDING, RS.RUNNING)
UNIT_ACTIVE = (US.PENDING, US.RUNNING)
UNKNOWN = UNKNOWN_PROVIDER_OUTCOME
UNSENT_EXPIRED = "GENERATION_LEASE_EXPIRED_BEFORE_DISPATCH"
HOLD_CODES = {"INPUT_CAPACITY", "BUDGET_EXHAUSTED", "PROVIDER_RATE_CAPACITY", "CALL_LIMIT"}
logger = logging.getLogger(__name__)


def _admission_lock(session):
    # Share the admission lock with local source jobs. A reservation and its lease commit together.
    session.execute(text("SELECT pg_advisory_xact_lock(6006001)"))


def _dispatch_lock(session, unit_id, *, wait=False):
    key = (6006002, func.hashtext(str(unit_id)))
    if wait:
        session.execute(select(func.pg_advisory_xact_lock(*key)))
        return True
    return session.scalar(select(func.pg_try_advisory_xact_lock(*key)))


def _binding(session, unit_id, *, lock=False):
    stmt = (
        select(ExtractionWorkUnit, ExtractionRun, OperationItem, ExtractionOperation, UnitExecution)
        .join(ExtractionRun, ExtractionRun.id == ExtractionWorkUnit.run_id)
        .join(
            OperationItem,
            (OperationItem.extraction_run_id == ExtractionRun.id) & OperationItem.owns_extraction,
        )
        .join(ExtractionOperation, ExtractionOperation.id == OperationItem.operation_id)
        .join(UnitExecution, UnitExecution.work_unit_id == ExtractionWorkUnit.id)
        .where(
            ExtractionWorkUnit.id == unit_id,
            ExtractionOperation.policy["workflow"].astext == WORKFLOW_VERSION,
        )
    )
    if lock:
        stmt = stmt.with_for_update(of=(ExtractionOperation, ExtractionRun))
    return session.execute(stmt).one_or_none()


def _ledger(session, unit_id):
    return (
        session.execute(
            select(DISPATCH).where(
                DISPATCH.c.work_unit_id == unit_id,
            )
        )
        .mappings()
        .one_or_none()
    )


def _update_ledger(session, unit_id, **values):
    session.execute(update(DISPATCH).where(DISPATCH.c.work_unit_id == unit_id).values(**values))


def _fail(work, timestamp, reason, *, cancel=False):
    work.status = US.CANCELLED if cancel else US.FAILED
    work.finished_at, work.error_code = timestamp, reason


def _allowed(session, settings, binding):
    work, run, item, operation, _ = binding
    config = pinned_stage(operation.policy, work.stage)
    transport = transport_policy(settings)
    # The deployment timeout is a default for new authorizations only.
    transport["timeout_seconds"] = operation.policy["transport"]["timeout_seconds"]
    return (
        settings.extraction_enabled
        and not settings.enrichment_worker_only
        and run.status in ACTIVE
        and not operation.cancel_requested_at
        and not item.cancel_requested_at
        and ((run.provider == "fake") == settings.extraction_use_fake_provider)
        and (
            run.provider == "fake"
            or (settings.extraction_external_enabled and adapter(config.provider).ready(settings))
        )
        and operation.policy["profile_fingerprint"] == PROFILE.fingerprint
        and operation.policy["transport"] == transport
        and operation.policy.get("attribute_batching") == BATCH_VERSION
        and work.status in UNIT_ACTIVE
        and still_in_scope(session, operation, item)
    )


def _request(session, storage, binding):
    work, run, _, operation, _ = binding
    limits = TransportLimits(**operation.policy["transport"]["limits"])
    config = pinned_stage(operation.policy, work.stage)
    if work.stage == "EQUIPMENT_RECOGNITION":
        source = load_source(session, storage, run.id)
        return build_recognition_request(
            source, selection=tuple(work.page_numbers), limits=limits, configuration=config
        )
    batch = (
        session.execute(
            select(BATCHES).where(BATCHES.c.run_id == run.id, BATCHES.c.unit_key == work.unit_key)
        )
        .mappings()
        .one_or_none()
    )
    if batch is not None:
        if batch["pages"] != work.page_numbers:
            raise ValueError("Work pages differ from the sealed provider batch")
        source = load_source(session, storage, run.id, pages=tuple(batch["pages"]))
        recognition = read_recognition(session, run.id)
        controls = tuple(
            build_attribute_request(
                source, recognition, occurrence_ids=(unit_id,), limits=limits, configuration=config
            )
            for unit_id in batch["unit_ids"]
        )
        request = rebuild_batch(source, recognition, controls, limits)
        if (
            request.identity != batch["batch_id"]
            or request.request.body_sha256 != batch["request_hash"]
            or request.request.count_sha256 != batch["count_hash"]
        ):
            raise ValueError("Batch body or membership differs from the sealed request")
        return request
    selection, pages = session.execute(
        select(UNITS.c.member_ids, UNITS.c.pages).where(
            UNITS.c.run_id == run.id, UNITS.c.unit_key == work.unit_key
        )
    ).one()
    if list(pages) != work.page_numbers:
        raise ValueError("Work pages differ from the sealed extraction unit")
    source = load_source(session, storage, run.id, pages=tuple(pages))
    recognition = read_recognition(session, run.id)
    members = [row for row in recognition.occurrences if row.occurrence_id in selection]
    proof = next(
        (
            proof
            for proof in read_plan(session, run.id)["manifest"]["verified_configurations"]
            if proof["member_ids"] == selection
        ),
        None,
    )
    evidence = (
        tuple(SourceDescription(**loc) for loc in proof["evidence"])
        if proof
        else members[0].sources
        if members[0].kind == "group"
        else ()
    )
    return build_attribute_request(
        source,
        recognition,
        occurrence_ids=tuple(selection),
        common_selection=evidence,
        limits=limits,
        configuration=config,
    )


def exposure(session, operation_id):
    rows = session.execute(
        select(DISPATCH.c.reserved_usd, DISPATCH.c.settled_usd).where(
            DISPATCH.c.operation_id == operation_id,
        )
    )
    spent, outstanding = Decimal(0), Decimal(0)
    for reserved, settled in rows:
        if settled is not None:
            spent += settled
        elif reserved is not None:
            outstanding += reserved
    return spent, outstanding


def ready_provider_delivery_ids(session, settings, ready, timestamp, limit):
    """Screen queue wake-ups without changing the worker's authoritative admission checks."""
    # Serialize queue selection across control consumers, without blocking provider settlement.
    if not session.scalar(select(func.pg_try_advisory_xact_lock(6006003))):
        return []

    def with_operation(query):
        return (
            query.join(
                OperationItem,
                (OperationItem.extraction_run_id == ExtractionRun.id)
                & OperationItem.owns_extraction,
            )
            .join(ExtractionOperation, ExtractionOperation.id == OperationItem.operation_id)
            .outerjoin(DISPATCH, DISPATCH.c.work_unit_id == ExtractionWorkUnit.id)
            .where(
                ExtractionRun.execution_purpose == "EXTRACTION",
                ExtractionOperation.policy["workflow"].astext == WORKFLOW_VERSION,
            )
        )

    busy = session.execute(
        with_operation(
            select(
                ExtractionRun.document_id,
                ExtractionWorkUnit.stage,
                ExtractionWorkUnit.status,
                ExtractionOperation,
                DISPATCH.c.input_tokens,
            )
            .select_from(UnitExecution)
            .join(ExtractionWorkUnit, ExtractionWorkUnit.id == UnitExecution.work_unit_id)
            .join(ExtractionRun, ExtractionRun.id == UnitExecution.run_id)
        ).where(
            ExtractionRun.status.in_(ACTIVE),
            (ExtractionWorkUnit.status == US.RUNNING)
            | (
                (ExtractionWorkUnit.status == US.PENDING)
                & (
                    (
                        UnitExecution.dispatched_at.is_not(None)
                        & (UnitExecution.dispatch_after > timestamp)
                    )
                    | (DISPATCH.c.input_tokens.is_(None) & (DISPATCH.c.count_deadline > timestamp))
                )
            ),
        )
    ).all()
    slots = min(limit, settings.extraction_max_concurrent_global - len(busy))
    if slots <= 0:
        return []
    by_document = Counter(row.document_id for row in busy)
    queued_reservations = defaultdict(Decimal)
    for _, stage, status, operation, tokens in busy:
        if status == US.PENDING and tokens is not None:
            queued_reservations[operation.id] += pinned_stage(operation.policy, stage).reserve(
                tokens
            )

    exposure_by_operation = {}
    selected = []
    candidates = with_operation(
        ready.add_columns(
            ExtractionRun.document_id,
            ExtractionWorkUnit.stage,
            ExtractionOperation,
            DISPATCH.c.input_tokens,
        )
    ).where((DISPATCH.c.count_deadline.is_(None)) | DISPATCH.c.input_tokens.is_not(None))
    for delivery, document_id, stage, operation, tokens in session.execute(candidates):
        if by_document[document_id] >= settings.extraction_max_concurrent_per_run:
            continue
        if tokens is not None and not operation.cancel_requested_at:
            if operation.id not in exposure_by_operation:
                exposure_by_operation[operation.id] = exposure(session, operation.id)
            spent, outstanding = exposure_by_operation[operation.id]
            amount = pinned_stage(operation.policy, stage).reserve(tokens)
            spendable = Decimal(operation.policy["ceiling_usd"]) - spent
            if amount <= spendable:
                if amount + outstanding + queued_reservations[operation.id] > spendable:
                    continue
                queued_reservations[operation.id] += amount
            # Permanently unaffordable jobs still need the normal terminal budget hold.
        selected.append(delivery.work_unit_id)
        by_document[document_id] += 1
        if len(selected) == slots:
            break
    return selected


def _count_start(session, settings, unit_id, request):
    _admission_lock(session)
    binding = _binding(session, unit_id, lock=True)
    if not binding or binding[0].status != US.PENDING:
        return False
    work, _, _, operation, delivery = binding
    if not _allowed(session, settings, binding):
        _fail(work, now(session), "AUTHORIZATION_UNAVAILABLE", cancel=True)
        return False
    if _ledger(session, unit_id) is not None:
        return False
    timestamp = now(session)
    count_in_flight = session.scalar(
        select(func.count())
        .select_from(DISPATCH)
        .join(
            ExtractionWorkUnit,
            ExtractionWorkUnit.id == DISPATCH.c.work_unit_id,
        )
        .where(
            DISPATCH.c.input_tokens.is_(None),
            DISPATCH.c.count_deadline > timestamp,
            ExtractionWorkUnit.status == US.PENDING,
        )
    )
    if count_in_flight >= settings.extraction_max_concurrent_global:
        # A completion can publish this work as soon as a slot frees.
        delivery.dispatch_after = timestamp
        return False
    counts_this_minute = session.scalar(
        select(func.count())
        .select_from(DISPATCH)
        .where(DISPATCH.c.count_started_at > timestamp - timedelta(minutes=1))
    )
    if counts_this_minute >= settings.extraction_requests_per_minute:
        return False
    session.execute(
        insert(DISPATCH).values(
            work_unit_id=unit_id,
            operation_id=operation.id,
            count_hash=request.count_sha256,
            count_started_at=timestamp,
            count_deadline=timestamp + timedelta(seconds=request.model_config.timeout_seconds + 10),
        )
    )
    return True


def _count_finish(session, settings, unit_id, request, tokens):
    binding = _binding(session, unit_id, lock=True)
    if not binding or binding[0].status != US.PENDING:
        return
    work, run, _, operation, _ = binding
    record = _ledger(session, unit_id)
    timestamp = now(session)
    if not _allowed(session, settings, binding):
        _fail(work, timestamp, "AUTHORIZATION_UNAVAILABLE", cancel=True)
    elif not record or record["count_deadline"] <= timestamp or tokens is None:
        _fail(work, timestamp, "INPUT_COUNT_UNAVAILABLE")
    else:
        limits = TransportLimits(**operation.policy["transport"]["limits"])
        if type(tokens) is int and 0 < tokens <= 2**31 - 1:
            _update_ledger(session, unit_id, input_tokens=tokens)
        try:
            request.check_exact_input(tokens, limits)
        except ValueError:
            _fail(work, timestamp, "INPUT_CAPACITY")
            if type(tokens) is int and request.input_limit < tokens <= 2**31 - 1:
                # A failed free count is the only runtime route back to the original controls.
                batch_members = session.scalar(
                    select(BATCHES.c.unit_ids).where(
                        BATCHES.c.run_id == run.id, BATCHES.c.unit_key == work.unit_key
                    )
                )
                if batch_members:
                    session.flush()
                    for member in batch_members:
                        enqueue_attempt(session, run, member)
                    run.units_total += len(batch_members) - 1


def _reserve(session, settings, unit_id, request):
    payload = request.request if isinstance(request, BatchRequest) else request
    _admission_lock(session)
    binding = _binding(session, unit_id, lock=True)
    if not binding or binding[0].status != US.PENDING:
        return None
    work, run, _, operation, delivery = binding
    timestamp = now(session)
    if not _allowed(session, settings, binding):
        _fail(work, timestamp, "AUTHORIZATION_UNAVAILABLE", cancel=True)
        return None
    record = _ledger(session, unit_id)
    if not record or not record["input_tokens"] or record["reserved_usd"] is not None:
        return None
    if (
        record["count_hash"] != payload.count_sha256
        or work.execution_metadata["document_request_identity"] != request.identity
    ):
        _fail(work, timestamp, "REQUEST_BINDING_CHANGED")
        return None
    tokens = record["input_tokens"]
    try:
        payload.check_exact_input(
            tokens, TransportLimits(**operation.policy["transport"]["limits"])
        )
    except ValueError:
        _fail(work, timestamp, "INPUT_CAPACITY")
        return None
    config = payload.model_config
    amount = config.reserve(tokens)
    spent, outstanding = exposure(session, operation.id)
    ceiling = Decimal(operation.policy["ceiling_usd"])
    if spent + amount > ceiling:
        _fail(work, timestamp, "BUDGET_EXHAUSTED")
        return None
    if spent + outstanding + amount > ceiling:
        delivery.dispatch_after = timestamp
        return None
    if tokens + config.max_output_tokens > settings.extraction_tokens_per_minute:
        _fail(work, timestamp, "PROVIDER_RATE_CAPACITY")
        return None
    running = list(
        session.execute(
            select(ExtractionWorkUnit.document_id)
            .join(ExtractionRun, ExtractionRun.id == ExtractionWorkUnit.run_id)
            .where(
                ExtractionRun.execution_purpose == "EXTRACTION",
                ExtractionWorkUnit.status == US.RUNNING,
            )
        ).scalars()
    )
    if (
        len(running) >= settings.extraction_max_concurrent_global
        or running.count(run.document_id) >= settings.extraction_max_concurrent_per_run
    ):
        delivery.dispatch_after = timestamp
        return None
    rpm, tpm = session.execute(
        select(
            func.count(),
            func.coalesce(
                func.sum(
                    cast(DISPATCH.c.input_tokens, Numeric)
                    + func.coalesce(
                        cast(
                            func.jsonb_extract_path_text(
                                ExtractionOperation.policy,
                                "stages",
                                ExtractionWorkUnit.stage,
                                "configuration",
                                "max_output_tokens",
                            ),
                            Numeric,
                        ),
                        PROFILE.max_output_tokens,
                    )
                ),
                0,
            ),
        )
        .select_from(DISPATCH)
        .join(ExtractionOperation, ExtractionOperation.id == DISPATCH.c.operation_id)
        .join(UnitExecution, UnitExecution.work_unit_id == DISPATCH.c.work_unit_id)
        .join(ExtractionWorkUnit, ExtractionWorkUnit.id == DISPATCH.c.work_unit_id)
        .where(
            DISPATCH.c.reserved_usd.is_not(None),
            (UnitExecution.provider_started_at > timestamp - timedelta(minutes=1))
            | (
                UnitExecution.provider_started_at.is_(None)
                & (ExtractionWorkUnit.status == US.RUNNING)
            ),
        )
    ).one()
    if (
        rpm >= settings.extraction_requests_per_minute
        or tpm + tokens + config.max_output_tokens > settings.extraction_tokens_per_minute
    ):
        return None
    control = session.get(RunExecution, run.id)
    if control.calls_admitted >= control.configuration["max_calls"]:
        _fail(work, timestamp, "CALL_LIMIT")
        return None
    control.calls_admitted += 1
    _update_ledger(session, unit_id, reserved_usd=amount)
    if run.status == RS.PENDING:
        run.status, run.started_at = RS.RUNNING, timestamp
    token = uuid4()
    deadline = timestamp + timedelta(seconds=config.timeout_seconds + 15)
    work.status, work.started_at, work.heartbeat_at = US.RUNNING, timestamp, timestamp
    work.lease_expires_at = deadline
    delivery.token, delivery.hard_deadline_at = token, deadline
    return token


def _close_unsent(session, work, timestamp, reason, *, cancel=False):
    _fail(work, timestamp, reason, cancel=cancel)
    _update_ledger(
        session, work.id, settled_usd=Decimal(0), reconciliation="Generation was never sent"
    )


def _begin_generation(session, settings, unit_id, request, token):
    _admission_lock(session)
    binding = _binding(session, unit_id, lock=True)
    if not binding:
        return None
    work, _, _, _, delivery = binding
    record = _ledger(session, unit_id)
    if (
        work.status != US.RUNNING
        or delivery.token != token
        or delivery.provider_started_at is not None
        or record is None
        or record["reserved_usd"] is None
        or record["settled_usd"] is not None
    ):
        return None
    if not _allowed(session, settings, binding):
        _close_unsent(session, work, now(session), "AUTHORIZATION_UNAVAILABLE", cancel=True)
        return None
    # Anchor the local cutoff before reading the database clock to account for query time.
    tick = monotonic()
    timestamp = now(session)
    expires = min(work.lease_expires_at, delivery.hard_deadline_at)
    if expires <= timestamp:
        _close_unsent(session, work, timestamp, UNSENT_EXPIRED)
        return None
    delivery.provider_started_at, delivery.provider_request_hash = timestamp, request.body_sha256
    return tick + (expires - timestamp).total_seconds()


def _settlement(raw, record, config):
    exact_input = record["input_tokens"]
    usage = adapter(config.provider).usage(raw, exact_input, config)
    cost = usage.cost(config, exact_input)
    if cost > record["reserved_usd"]:
        raise ValueError("Response exceeds the pinned financial reservation")
    return usage, cost


def _settle(session, settings, unit_id, request, raw, token):
    payload = request.request if isinstance(request, BatchRequest) else request
    _admission_lock(session)
    binding = _binding(session, unit_id, lock=True)
    work, run, _, operation, delivery = binding
    record = _ledger(session, unit_id)
    if record["settled_usd"] is not None or delivery.token != token:
        return
    if delivery.provider_request_hash != payload.body_sha256:
        raise ValueError("Response cannot bind to the dispatched request")
    config = payload.model_config
    usage, cost = _settlement(raw, record, config)
    timestamp = now(session)
    usable = (
        work.status == US.RUNNING
        and work.lease_expires_at > timestamp
        and _allowed(session, settings, binding)
    )
    if usable:
        # A backward wall-clock step can make elapsed time negative. Bound the
        # recorded finish without changing the clock used for the lease check.
        finished_at = max(timestamp, work.started_at)
        session.execute(
            text("SELECT set_config('powerforge.extraction_lease_token',:token,true)"),
            {"token": str(token)},
        )
        audit = RetainedOutput(
            _receipt_key(work, operation),
            digest(raw),
            len(raw),
            delivery.provider_started_at
            + timedelta(days=operation.policy["transport"]["retention_days"]),
        )
        publish_result(
            session,
            work,
            request,
            raw,
            audit,
            finished_at=finished_at,
            telemetry=ExtractionAICall(
                run_id=run.id,
                document_id=run.document_id,
                processing_run_id=run.processing_run_id,
                work_unit_id=work.id,
                provider=execution_provider(operation.policy, config),
                model=config.model,
                prompt_version=(
                    PROFILE.recognition_prompt_version
                    if payload.stage == "recognition"
                    else PROFILE.attribute_prompt_version
                ),
                prompt_hash=payload.body_sha256,
                schema_version=request.version
                if isinstance(request, BatchRequest)
                else PROFILE.key,
                outcome=AICallOutcome.SUCCEEDED,
                started_at=work.started_at,
                finished_at=finished_at,
                duration_ms=int((finished_at - work.started_at).total_seconds() * 1000),
                input_tokens=usage.input_tokens,
                cached_input_tokens=usage.cached_tokens,
                output_tokens=usage.output_tokens,
                estimated_cost_usd=cost,
                pricing_basis=config.definition.pricing_basis,
            ),
        )
    elif work.status == US.RUNNING:
        _fail(work, timestamp, "RETAINED_RESPONSE_NOT_PUBLISHED")
    _update_ledger(
        session,
        unit_id,
        settled_usd=cost,
        response_sha256=digest(raw),
        reconciliation=None if usable else "Retained response settled without publication",
    )


def _record_transport_failure(factory, unit_id, token, raw=None):
    with factory.begin() as session:
        _admission_lock(session)
        binding = _binding(session, unit_id, lock=True)
        if not binding:
            return
        work, _, _, operation, delivery = binding
        record = _ledger(session, unit_id)
        if delivery.token != token or record["settled_usd"] is not None:
            return
        reason = UNKNOWN
        if raw is not None:
            try:
                _, cost = _settlement(raw, record, pinned_stage(operation.policy, work.stage))
            except (ValueError, RecursionError):
                pass
            else:
                _update_ledger(
                    session,
                    unit_id,
                    settled_usd=cost,
                    reconciliation="Usage known, response audit unavailable",
                )
                reason = "RESPONSE_AUDIT_UNAVAILABLE"
        if work.status == US.RUNNING:
            _fail(work, now(session), reason)


def execute_unit(unit_id, factory, storage, settings, provider_factory, audit_factory):
    """One queue notification. Count once, reserve, then check the send lease."""
    with factory() as session:
        binding = _binding(session, unit_id)
        if not binding or binding[0].status != US.PENDING:
            return
        permitted = _allowed(session, settings, binding)
        stage = binding[0].stage
        key = _receipt_key(binding[0], binding[3])
        if permitted:
            loading = monotonic()
            try:
                request = _request(session, storage, binding)
            except (ValueError, StorageError, OSError, RuntimeError):
                request = None
            logger.info(
                "extraction request rebuilt",
                extra={
                    "work_unit_id": unit_id,
                    "stage": stage,
                    "request_preparation_ms": round((monotonic() - loading) * 1000),
                },
            )
        else:
            request = None
    if request is None:
        with factory.begin() as session:
            binding = _binding(session, unit_id, lock=True)
            if binding and binding[0].status == US.PENDING:
                _fail(
                    binding[0],
                    now(session),
                    "SOURCE_UNAVAILABLE" if permitted else "AUTHORIZATION_UNAVAILABLE",
                    cancel=not permitted,
                )
        return

    payload = request.request if isinstance(request, BatchRequest) else request
    # Verify audit storage and construct the transport before authorizing a generation.
    try:
        audit = audit_factory(stage, settings.extraction_response_audit_retention_days)
        provider = provider_factory(payload.model_config)
    except Exception:
        with factory.begin() as session:
            binding = _binding(session, unit_id, lock=True)
            if binding and binding[0].status == US.PENDING:
                _fail(binding[0], now(session), "PROVIDER_OR_AUDIT_UNAVAILABLE")
        return
    with factory.begin() as session:
        count = _count_start(session, settings, unit_id, payload)
    if count:
        counting = monotonic()
        try:
            exact = provider.count(payload.count_wire)
        except Exception:
            exact = None
        logger.info(
            "extraction exact count returned",
            extra={
                "work_unit_id": unit_id,
                "stage": stage,
                "provider_count_ms": round((monotonic() - counting) * 1000),
            },
        )
        with factory.begin() as session:
            _count_finish(session, settings, unit_id, payload, exact)
    with factory.begin() as session:
        token = _reserve(session, settings, unit_id, request)
    if token is None:
        return
    # Only the attempt-specific guard spans transport. Recovery can still process other jobs.
    with factory.begin() as guard:
        _dispatch_lock(guard, unit_id, wait=True)
        with factory.begin() as session:
            deadline = _begin_generation(session, settings, unit_id, payload, token)
        if deadline is None:
            return
        generating = monotonic()
        try:
            require_dispatch_window(deadline)
            raw = provider.generate(payload.wire, deadline=deadline)
        except DispatchLeaseExpired:
            with factory.begin() as session:
                _admission_lock(session)
                work, _, _, _, delivery = _binding(session, unit_id, lock=True)
                if work.status == US.RUNNING and delivery.token == token:
                    _close_unsent(session, work, now(session), UNSENT_EXPIRED)
            return
        except Exception:
            _record_transport_failure(factory, unit_id, token)
            return
        finally:
            logger.info(
                "extraction provider execution ended",
                extra={
                    "work_unit_id": unit_id,
                    "stage": stage,
                    "provider_generation_ms": round((monotonic() - generating) * 1000),
                },
            )
        try:
            _save_response(audit, key, raw)
        except (StorageError, ValueError):
            _record_transport_failure(factory, unit_id, token, raw)
            return
        try:
            with factory.begin() as session:
                _settle(session, settings, unit_id, request, raw, token)
        except (ValueError, RecursionError):
            _record_transport_failure(factory, unit_id, token)
        # A failed transaction leaves the fixed receipt for recovery.
