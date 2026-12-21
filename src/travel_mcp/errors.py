"""Shared domain exceptions with safe public serialization (no secrets/URLs)."""

from __future__ import annotations

from typing import Any


class ProviderError(RuntimeError):
    code: str = "provider_error"
    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        retryable: bool | None = None,
        alternatives: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable
        self.alternatives = list(alternatives) if alternatives else []

    def to_public_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.alternatives:
            payload["alternatives"] = self.alternatives
        return payload


class NoTokenError(ProviderError):
    code = "missing_token"
    retryable = False


class ProviderAccessError(ProviderError):
    code = "provider_access_denied"
    retryable = False


class ProviderRateLimitError(ProviderError):
    code = "rate_limited"
    retryable = True


class ProviderTimeoutError(ProviderError):
    code = "provider_timeout"
    retryable = True


class ProviderHTTPError(ProviderError):
    code = "provider_http_error"
    retryable = False


class ProviderProtocolError(ProviderError):
    code = "provider_invalid_response"
    retryable = False
