"""Document execution using the existing work-unit outbox, leases and usage records."""

from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from time import monotonic
from uuid import uuid4

from sqlalchemy import Numeric, cast, column, func, insert, select, table, text, update
from sqlalchemy.exc import SQLAlchemyError

from powerforge_ai.extraction import ProviderFailure
from powerforge_document_processing.models import Document, RevisionDocument
from powerforge_document_processing.storage.base import ObjectAlreadyExists, StorageError
from powerforge_extraction.controls import RunExecution, UnitExecution
from powerforge_extraction.enums import AICallOutcome
from powerforge_extraction.enums import ExtractionRunStatus as RS
from powerforge_extraction.enums import WorkUnitStatus as US
from powerforge_extraction.models import ExtractionAICall, ExtractionRun, ExtractionWorkUnit
from powerforge_extraction.operation_models import (
    UNKNOWN_PROVIDER_OUTCOME,
    ExtractionOperation,
    OperationItem,
)
from powerforge_extraction.operations import now
from powerforge_extraction.response_audit import RetainedOutput, audit_prefix
from powerforge_extraction.unified.limits import MAX_RESPONSE_BYTES

from .admission import SourceDescription
from .batching import BATCH_VERSION, BatchRequest, rebuild_batch
from .launch import MODE, enqueue_attempt, load_source, still_in_scope, transport_policy
from .models import ATTRIBUTES, execution_provider, pinned_stage
from .persistence import (
    BATCH_OWNERS,
    BATCHES,
    UNITS,
    publish_result,
    read_plan,
    read_recognition,
    seal_plan,
)
from .profile import PROFILE
from .provider import DispatchLeaseExpired, adapter, require_dispatch_window
from .requests import TransportLimits, build_attribute_request, build_recognition_request
from .source import digest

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


def _admission_lock(session):
    # Same lock as the page coordinator. A reservation and its lease commit together.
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
            ExtractionWorkUnit.id == unit_id, ExtractionOperation.policy["workflow"].astext == MODE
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
    # The legacy timeout is now a default for new authorizations only.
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


def _count_start(session, settings, unit_id, request):
    _admission_lock(session)
    binding = _binding(session, unit_id, lock=True)
    if not binding or binding[0].status != US.PENDING:
        return False
    work, _, _, operation, _ = binding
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
        return False
    counts_this_minute = session.scalar(
        select(func.count())
        .select_from(DISPATCH)
        .where(DISPATCH.c.count_started_at > timestamp - timedelta(minutes=1))
    )
    if counts_this_minute >= settings.extraction_unified_requests_per_minute:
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
        return None
    if tokens + config.max_output_tokens > settings.extraction_unified_tokens_per_minute:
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
        rpm >= settings.extraction_unified_requests_per_minute
        or tpm + tokens + config.max_output_tokens > settings.extraction_unified_tokens_per_minute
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


def _receipt_key(work, operation):
    days = operation.policy["transport"]["retention_days"]
    return f"{audit_prefix(days, work.stage)}{work.id}/response.json"


def _save_response(storage, key, raw):
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Response exceeds the restricted audit cap")
    try:
        storage.put(key, BytesIO(raw), len(raw), "application/json")
    except ObjectAlreadyExists:
        if _load_response(storage, key) != raw:
            raise ValueError("A different response is already retained for this attempt") from None


def _load_response(storage, key):
    with closing(storage.get(key)) as stream:
        raw = stream.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Response exceeds the restricted audit cap")
    return raw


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
            finished_at=timestamp,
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
                finished_at=timestamp,
                duration_ms=int((timestamp - work.started_at).total_seconds() * 1000),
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
        if permitted:
            key = _receipt_key(binding[0], binding[3])
            stage = binding[0].stage
            try:
                request = _request(session, storage, binding)
            except (ValueError, StorageError, OSError, RuntimeError):
                request = None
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
        try:
            exact = provider.count(payload.count_wire)
        except Exception:
            exact = None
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


def _recover_unit(factory, storage, settings, audit_factory, unit_id):
    with factory() as session:
        binding = _binding(session, unit_id)
        work, _, _, operation, delivery = binding
        record = _ledger(session, unit_id)
        if work.status == US.PENDING:
            expired_count = (
                record
                and record["input_tokens"] is None
                and record["count_deadline"] <= now(session)
            )
            if not expired_count:
                return
        elif (
            not record
            or record["reserved_usd"] is None
            or record["settled_usd"] is not None
            or (work.status not in (US.RUNNING, US.FAILED, US.CANCELLED))
        ):
            return
        else:
            expired_count = False
            raw, request = None, None
            token = delivery.token
            if delivery.provider_started_at is not None:
                days = operation.policy["transport"]["retention_days"]
                try:
                    # Billing recovery requires no original source or rerendering.
                    raw = _load_response(
                        audit_factory(work.stage, days), _receipt_key(work, operation)
                    )
                except (ProviderFailure, StorageError, ValueError, OSError, RuntimeError):
                    # Keep the reservation until a receipt or independent settlement is available.
                    pass
            elif work.lease_expires_at > now(session):
                return
            if (
                raw is not None
                and work.status == US.RUNNING
                and work.lease_expires_at > now(session)
                and _allowed(session, settings, binding)
            ):
                try:
                    request = _request(session, storage, binding)
                except (StorageError, ValueError, OSError, RuntimeError):
                    pass
    with factory.begin() as session:
        if not _dispatch_lock(session, unit_id):
            return
        _admission_lock(session)
        binding = _binding(session, unit_id, lock=True)
        work, _, _, operation, delivery = binding
        record = _ledger(session, unit_id)
        timestamp = now(session)
        if expired_count:
            if work.status == US.PENDING and record["input_tokens"] is None:
                _fail(work, timestamp, "INPUT_COUNT_INTERRUPTED")
            return
        if not record or record["settled_usd"] is not None or not record["reserved_usd"]:
            return
        if raw is not None:
            try:
                _, cost = _settlement(raw, record, pinned_stage(operation.policy, work.stage))
            except (ValueError, RecursionError):
                if work.status == US.RUNNING:
                    _fail(work, timestamp, UNKNOWN)
                return
            if request is not None:
                _settle(session, settings, unit_id, request, raw, token)
            else:
                _update_ledger(
                    session,
                    unit_id,
                    settled_usd=cost,
                    response_sha256=digest(raw),
                    reconciliation="Late retained response settled without publication",
                )
                if work.status == US.RUNNING:
                    _fail(work, timestamp, "RETAINED_RESPONSE_NOT_PUBLISHED")
        elif work.status == US.RUNNING and work.lease_expires_at <= timestamp:
            if delivery.provider_started_at is None:
                _close_unsent(session, work, timestamp, UNSENT_EXPIRED)
            else:
                _fail(work, timestamp, UNKNOWN)


def reconcile_charge(
    session, operation_id, work_unit_id, *, verified_cost: Decimal, reference: str
):
    """Settle a terminal attempt from a verified final billing receipt."""
    if not _dispatch_lock(session, work_unit_id):
        raise ValueError("Cannot reconcile an active transport")
    _admission_lock(session)
    binding = _binding(session, work_unit_id, lock=True)
    if binding is None or binding[3].id != operation_id or binding[0].status != US.FAILED:
        raise ValueError("Reconciliation requires the operation's terminal attempt")
    entry = _ledger(session, work_unit_id)
    if (
        entry is None
        or entry["reserved_usd"] is None
        or not verified_cost.is_finite()
        or not 0 <= verified_cost <= entry["reserved_usd"]
        or not reference.strip()
    ):
        raise ValueError("Billing receipt does not fit the pinned exposure")
    if entry["settled_usd"] is not None:
        if entry["settled_usd"] != verified_cost or entry["reconciliation"] != reference:
            raise ValueError("Conflicting billing reconciliation")
        return
    _update_ledger(session, work_unit_id, settled_usd=verified_cost, reconciliation=reference)
    binding[3].next_check_at = now(session)


def _items(session, operation_id):
    return list(
        session.scalars(
            select(OperationItem)
            .where(OperationItem.operation_id == operation_id)
            .order_by(OperationItem.revision_document_id)
        )
    )


def _units(session, run_id):
    return list(
        session.scalars(
            select(ExtractionWorkUnit)
            .where(ExtractionWorkUnit.run_id == run_id)
            .order_by(ExtractionWorkUnit.id)
        )
    )


def current_provider_jobs(manifest, jobs):
    """Omit free count-only batch attempts replaced by the sealed individual requests."""
    batches = manifest.get("batches", ())
    if not batches:
        return jobs
    keys = {job.unit_key for job in jobs}
    controls = {
        row["unit"]["unit_id"]: "ATTRIBUTE_EXTRACTION:" + row["request_identity"]
        for row in manifest.get("units", ())
    }
    replaced = {
        batch["unit_key"]
        for batch in batches
        if all(controls[unit_id] in keys for unit_id in batch["unit_ids"])
    }
    return [job for job in jobs if job.unit_key not in replaced]


def _equipment_outcomes(session, run_id, manifest, jobs):
    batches = {row["unit_key"]: row for row in manifest.get("batches", ())}
    admissions = (
        dict(
            session.execute(
                select(BATCH_OWNERS.c.unit_id, BATCH_OWNERS.c.status).where(
                    BATCH_OWNERS.c.run_id == run_id
                )
            ).all()
        )
        if batches
        else {}
    )
    outcomes = []
    for job in jobs:
        batch = batches.get(job.unit_key)
        if batch is None:
            outcomes.append((job.status, job.error_code))
        elif job.status == US.COMPLETED:
            outcomes.extend(
                (US.COMPLETED, None)
                if admissions.get(member) in {"completed", "partial"}
                else (US.FAILED, "INVALID_BATCH_OWNER")
                for member in batch["unit_ids"]
            )
        else:
            outcomes.extend((job.status, job.error_code) for _ in batch["unit_ids"])
    return outcomes


def _progress(session, storage, settings, operation, item):
    if item.extraction_run_id is None:
        return
    run = session.get(ExtractionRun, item.extraction_run_id, with_for_update=True)
    if run.status not in ACTIVE:
        return
    units = _units(session, run.id)
    if (
        operation.policy["profile_fingerprint"] != PROFILE.fingerprint
        or not still_in_scope(session, operation, item)
        or operation.policy.get("attribute_batching") != BATCH_VERSION
    ):
        item.cancel_requested_at = item.cancel_requested_at or now(session)
    cancelled = operation.cancel_requested_at or item.cancel_requested_at
    if cancelled:
        control = session.get(RunExecution, run.id)
        control.cancel_requested_at = control.cancel_requested_at or now(session)
        for work in units:
            if work.status == US.PENDING:
                _fail(work, now(session), "EXTRACTION_CANCELLED", cancel=True)
        # Terminal runs cannot contain active jobs. The control worker disables autoflush.
        session.flush()
    elif read_plan(session, run.id) is None and read_recognition(session, run.id) is not None:
        source = load_source(session, storage, run.id, allow_missing=True)
        plan = seal_plan(
            session,
            run.id,
            source,
            limits=TransportLimits(**operation.policy["transport"]["limits"]),
            configuration=pinned_stage(operation.policy, ATTRIBUTES),
        )
        batches = read_plan(session, run.id)["manifest"].get("batches", ())
        batched = {unit_id for batch in batches for unit_id in batch["unit_ids"]}
        units.extend(
            enqueue_attempt(session, run, request.unit.unit_id)
            for request in plan.requests
            if request.unit.unit_id not in batched
        )
        units.extend(enqueue_attempt(session, run, batch_id=batch["batch_id"]) for batch in batches)
    plan_record = read_plan(session, run.id)
    manifest = plan_record["manifest"] if plan_record else {}
    units = current_provider_jobs(manifest, units)
    completed = [work for work in units if work.status == US.COMPLETED]
    run.units_total = len(units)
    run.units_completed = len(completed)
    run.pages_processed = len({page for work in completed for page in work.page_numbers})
    if any(work.status in UNIT_ACTIVE for work in units):
        return
    # Read the clock before setting terminal state, so ORM autoflush cannot split the update.
    finished_at = now(session)
    if cancelled:
        run.status, run.error_code = RS.CANCELLED, "EXTRACTION_CANCELLED"
    elif completed and len(completed) == len(units):
        if any(
            status == US.FAILED
            for status, _ in _equipment_outcomes(
                session,
                run.id,
                manifest,
                [work for work in units if work.stage == "ATTRIBUTE_EXTRACTION"],
            )
        ):
            run.status, run.error_code = RS.PARTIALLY_COMPLETED, "UNSUCCESSFUL_WORK_UNITS"
            run.finished_at = finished_at
            return
        run.status = RS.COMPLETED
        # A completed request stream may still contain held routes or partial admission.
        if manifest.get("status") in {"partial", "blocked"}:
            run.error_code = "ROUTING_ISSUES"
    elif completed:
        run.status, run.error_code = RS.PARTIALLY_COMPLETED, "UNSUCCESSFUL_WORK_UNITS"
    else:
        run.status, run.error_code = RS.FAILED, "RECOGNITION_DID_NOT_COMPLETE"
    run.finished_at = finished_at


def reconcile(factory, storage, settings, audit_factory, limit=20):
    """Recover receipts, resume local routing, then close settled operations."""
    with factory() as session:
        due = list(
            session.scalars(
                select(ExtractionOperation.id)
                .where(
                    ExtractionOperation.policy["workflow"].astext == MODE,
                    ExtractionOperation.next_check_at <= now(session),
                )
                .order_by(ExtractionOperation.next_check_at, ExtractionOperation.id)
                .limit(limit)
            )
        )
    for operation_id in due:
        with factory() as session:
            unit_ids = list(
                session.scalars(
                    select(ExtractionWorkUnit.id)
                    .join(
                        OperationItem,
                        OperationItem.extraction_run_id == ExtractionWorkUnit.run_id,
                    )
                    .where(OperationItem.operation_id == operation_id)
                )
            )
        for unit_id in unit_ids:
            try:
                _recover_unit(factory, storage, settings, audit_factory, unit_id)
            except (SQLAlchemyError, ValueError, RecursionError):
                # Roll back a failed receipt settlement without skipping other attempts.
                continue
        with factory.begin() as session:
            operation = session.get(ExtractionOperation, operation_id, with_for_update=True)
            items = _items(session, operation_id)
            for item in items:
                try:
                    with session.begin_nested():
                        _progress(session, storage, settings, operation, item)
                except StorageError:
                    # A missing source is held visibly, with the admitted inventory retained.
                    item.blocked_reason = "ROUTING_SOURCE_UNAVAILABLE"
            pending = any(
                session.get(ExtractionRun, item.extraction_run_id).status in ACTIVE
                for item in items
                if item.extraction_run_id is not None
            )
            _, outstanding = exposure(session, operation_id)
            operation.next_check_at = (
                now(session) + timedelta(seconds=settings.extraction_recovery_interval_seconds)
                if pending or outstanding
                else None
            )


def detail(session, operation):
    spent, outstanding = exposure(session, operation.id)
    items = []
    for item in _items(session, operation.id):
        source = session.get(RevisionDocument, item.revision_document_id)
        if source is None or source.status != "INCLUDED":
            continue
        document = session.get(Document, item.document_id)
        metadata = {
            "revision_document_id": item.revision_document_id,
            "filename": document.original_filename,
            "processing_run_id": item.processing_run_id,
            "cancel_requested": bool(item.cancel_requested_at),
        }
        if item.extraction_run_id is None:
            items.append(
                {
                    **metadata,
                    "run_id": None,
                    "phase": "blocked",
                    "blocked_reason": item.blocked_reason,
                    "selected_pages": item.selection["pages"],
                    "eligible_units": 0,
                    "settled": 0,
                }
            )
            continue
        run = session.get(ExtractionRun, item.extraction_run_id)
        plan = read_plan(session, run.id)
        inventory = read_recognition(session, run.id)
        occurrences = inventory.occurrences if inventory else ()
        manifest = plan["manifest"] if plan else {}
        units = current_provider_jobs(manifest, _units(session, run.id))
        recognition_job = next(work for work in units if work.stage == "EQUIPMENT_RECOGNITION")
        extraction_jobs = [work for work in units if work.stage == "ATTRIBUTE_EXTRACTION"]
        outcomes = _equipment_outcomes(session, run.id, manifest, extraction_jobs)
        held = [work.error_code for work in units if work.error_code in HOLD_CODES]
        partial_admission = any(
            work.status == US.COMPLETED and work.output_counts.get("diagnostics", 0)
            for work in units
        )
        phase = run.status.value.lower()
        if run.status in ACTIVE:
            phase = "extracting" if plan else "routing" if inventory else "recognizing"
        elif run.status == RS.FAILED and held:
            phase = "blocked"
        elif run.status == RS.COMPLETED and plan:
            route_status = plan["manifest"]["status"]
            if route_status in {"blocked", "empty"}:
                phase = route_status
            elif route_status == "partial" or partial_admission:
                phase = "partial"
        items.append(
            {
                **metadata,
                "run_id": run.id,
                "phase": phase,
                "inventory_count": len(occurrences) if inventory else None,
                "individual_count": sum(row.kind == "individual" for row in occurrences)
                if inventory
                else None,
                "group_quantities": [row.quantity for row in occurrences if row.kind == "group"],
                "eligible_units": len(plan["manifest"]["units"]) if plan else None,
                "shared_units": sum(
                    row["unit"]["kind"] == "common_configuration"
                    for row in plan["manifest"]["units"]
                )
                if plan
                else None,
                "dispatch_holds": held,
                "routing_holds": sum(
                    d["disposition"] == "held" for d in plan["manifest"]["decisions"]
                )
                if plan
                else None,
                "settled": sum(work.status not in UNIT_ACTIVE for work in units),
                "recognition_status": recognition_job.status,
                "batched_extraction": bool(manifest.get("batches")),
                "extraction_settled": sum(status not in UNIT_ACTIVE for status, _ in outcomes),
                "extraction_completed": sum(status == US.COMPLETED for status, _ in outcomes),
                "extraction_failed": sum(
                    status == US.FAILED and error not in HOLD_CODES for status, error in outcomes
                ),
                "failed_jobs": sum(
                    work.status == US.FAILED and work.error_code not in HOLD_CODES for work in units
                ),
                "errors": [work.error_code for work in units if work.error_code],
                "blocked_reason": item.blocked_reason,
                "selected_pages": item.selection["pages"],
            }
        )
    return {
        "id": operation.id,
        "created_at": operation.created_at,
        "workflow": MODE,
        "items": items,
        "phase": "awaiting_reconciliation"
        if outstanding
        and all(item["phase"] not in {"extracting", "routing", "recognizing"} for item in items)
        else "active"
        if operation.next_check_at
        else "settled",
        "ceiling_usd": operation.policy["ceiling_usd"],
        "settled_usd": str(spent),
        "reserved_usd": str(outstanding),
        "remaining_usd": str(Decimal(operation.policy["ceiling_usd"]) - spent - outstanding),
        "cancel_requested": bool(operation.cancel_requested_at),
    }
