"""Application-owned errors contain only bounded safe messages."""

from enum import StrEnum

from powerforge_ai.transport.errors import ProviderErrorCode


class ErrorCode(StrEnum):
    TIMEOUT = ProviderErrorCode.TIMEOUT.value
    UNAVAILABLE = ProviderErrorCode.UNAVAILABLE.value
    RATE_LIMIT = ProviderErrorCode.RATE_LIMIT.value
    AUTH = ProviderErrorCode.AUTH.value
    REFUSAL = ProviderErrorCode.REFUSAL.value
    INVALID = ProviderErrorCode.INVALID.value
    INPUT = "INVALID_SOURCE_INPUT"
    NO_TEXT = "NO_READABLE_SOURCE_TEXT"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    INTERRUPTED = "WORKER_INTERRUPTED"
    BUDGET = "CALL_BUDGET_EXHAUSTED"
    DISABLED = "EXTERNAL_PROCESSING_DISABLED"
    INTERNAL = "EXECUTION_FAILED"
    AUDIT = "RESPONSE_AUDIT_UNAVAILABLE"
    DEPENDENCY = "PREREQUISITE_FAILED"


class AuditUnavailable(RuntimeError):
    def __init__(self):
        super().__init__(ErrorCode.AUDIT.value)


class ExtractionError(ValueError):
    code = "invalid_extraction_request"
    status_code = 422


class ExtractionConflict(ExtractionError):
    code = "extraction_conflict"
    status_code = 409


class ExtractionDisabled(ExtractionError):
    code = "extraction_disabled"
    status_code = 409


class LeaseLost(ExtractionConflict):
    code = "extraction_lease_lost"


class ExtractionNotFound(ExtractionError):
    code = "extraction_not_found"
    status_code = 404
