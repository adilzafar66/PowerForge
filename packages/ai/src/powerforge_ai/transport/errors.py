"""Sanitized errors raised by provider transports."""

from enum import StrEnum


class DispatchLeaseExpired(Exception):
    """The transport's send window elapsed before any generation was sent."""


class EnvelopeError(ValueError):
    """A sanitized provider-envelope rejection independent of engineering admission."""


class TransportFailure(RuntimeError):
    """A provider transport failure whose diagnostic contains no request data."""


class ProviderErrorCode(StrEnum):
    TIMEOUT = "PROVIDER_TIMEOUT"
    UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    RATE_LIMIT = "PROVIDER_RATE_LIMITED"
    AUTH = "PROVIDER_AUTH_ERROR"
    REFUSAL = "PROVIDER_REFUSAL"
    INVALID = "INVALID_PROVIDER_RESPONSE"
    CAPACITY = "PROVIDER_CAPACITY"


class ProviderError(RuntimeError):
    """A classified SDK failure with no provider-supplied text."""

    def __init__(self, code: ProviderErrorCode, *, detail: str | None = None):
        self.code = code
        self.detail = detail
        super().__init__(code.value)
