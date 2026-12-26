"""Error taxonomy shared by the API, the job engine and the CLI."""

from __future__ import annotations

from typing import Any


class StudioError(Exception):
    """An expected failure with a stable machine-readable category."""

    code = "internal_error"
    http_status = 500
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        hint: str | None = None,
        details: dict[str, Any] | None = None,
        retry_after: float | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details or {}
        self.retry_after = retry_after
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message, "retryable": self.retryable}
        if self.hint:
            out["hint"] = self.hint
        if self.details:
            out["details"] = self.details
        return out


class ValidationFailed(StudioError):
    code = "validation_error"
    http_status = 422


class InvalidVoice(ValidationFailed):
    code = "invalid_voice"


class LanguageMismatch(ValidationFailed):
    code = "voice_language_mismatch"


class UnsafePath(ValidationFailed):
    code = "unsafe_path"


class NotFound(StudioError):
    code = "not_found"
    http_status = 404


class Conflict(StudioError):
    code = "conflict"
    http_status = 409


class OutputExists(Conflict):
    code = "output_exists"


class MissingCredentials(StudioError):
    code = "missing_credentials"
    http_status = 503


class CapabilityUnavailable(StudioError):
    code = "capability_unavailable"
    http_status = 409


class InvalidAudio(StudioError):
    code = "invalid_audio"
    http_status = 502


class ToolMissing(StudioError):
    code = "tool_missing"
    http_status = 503


class JobCancelled(StudioError):
    code = "cancelled"
    http_status = 409


# --- provider failures -------------------------------------------------------


class ProviderError(StudioError):
    code = "provider_error"
    http_status = 502


class ProviderAuthError(ProviderError):
    code = "authentication_failed"


class ProviderPermissionError(ProviderError):
    code = "permission_denied"


class ProviderInvalidRequest(ProviderError):
    code = "provider_rejected_request"


class ProviderNotFound(ProviderError):
    code = "provider_not_found"


class ProviderRateLimited(ProviderError):
    code = "rate_limited"
    http_status = 429
    retryable = True


class ProviderUnavailable(ProviderError):
    code = "provider_unavailable"
    retryable = True


class ProviderTimeout(ProviderError):
    code = "timeout"
    http_status = 504
    retryable = True


class ProviderNoAudio(ProviderError):
    code = "no_audio_returned"
