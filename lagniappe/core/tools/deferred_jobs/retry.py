"""Deferred-job retry classification, backoff, and terminal errors."""

import random

from google.api_core import exceptions as google_exceptions

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    DEFERRED_JOB_QUOTA_RETRY_DELAYS,
    DEFERRED_JOB_QUOTA_RETRY_JITTER_SECONDS,
    DEFERRED_JOB_RETRY_DELAYS,
)
from lagniappe.core.tools.ai.provider_policy import PROVIDER_TIMEOUT_ERRORS

from .errors import DeferredJobDeadlineError


TRANSIENT_GOOGLE_ERRORS = (
    google_exceptions.BadGateway,
    google_exceptions.DeadlineExceeded,
    google_exceptions.GatewayTimeout,
    google_exceptions.InternalServerError,
    google_exceptions.ServiceUnavailable,
    google_exceptions.TooManyRequests,
)
TIMEOUT_ERRORS = (
    DeferredJobDeadlineError,
    TimeoutError,
    google_exceptions.DeadlineExceeded,
    google_exceptions.GatewayTimeout,
    *PROVIDER_TIMEOUT_ERRORS,
)
MODEL_BUSY_MESSAGE = "The model is too busy right now. Try again later."
GENERATION_TIMEOUT_MESSAGE = "Generation timed out before finishing. Try again."




def _retryable(error):
    transient = (
        DeferredJobDeadlineError,
        exceptions.AIQuotaError,
        *TRANSIENT_GOOGLE_ERRORS,
        ConnectionError,
        TimeoutError,
    )
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        from lagniappe.core.tools.ai.provider_policy import is_provider_transient_error

        if isinstance(current, transient) or is_provider_transient_error(current):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False




def _quota_error(error):
    """Return a wrapped provider-quota error, when present."""
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        if isinstance(current, exceptions.AIQuotaError):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None




def _retry_delays(error):
    """Choose stronger application backoff after provider quota exhaustion."""
    if _quota_error(error):
        return DEFERRED_JOB_QUOTA_RETRY_DELAYS
    return DEFERRED_JOB_RETRY_DELAYS




def _provider_retry_attempt(job):
    """Return the provider attempt number after excluding dependency-only runs."""
    parameters = getattr(job, "parameters", None) or {}
    dependency_waits = int(parameters.get("_dependency_waits", 0) or 0)
    return max(int(getattr(job, "attempt", 0) or 0) - dependency_waits, 1)




def _timeout_error(error):
    """Return whether an error chain represents an attempt or provider timeout."""
    from lagniappe.core.tools.ai.provider_policy import provider_error_details

    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        if isinstance(current, TIMEOUT_ERRORS):
            return True
        details = provider_error_details(current)
        if (
            str(details.get("code")) in {"408", "504"}
            or str(details.get("status") or "").upper() == "DEADLINE_EXCEEDED"
        ):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def _terminal_error(error, *, requires_ai=False):
    """Replace exhausted provider details with a concise user-facing message."""
    quota_error = _quota_error(error)
    if quota_error is not None:
        return exceptions.AIQuotaError(
            MODEL_BUSY_MESSAGE,
            context=dict(getattr(quota_error, "context", None) or {}),
        )
    if requires_ai and _timeout_error(error):
        return exceptions.AIException(
            GENERATION_TIMEOUT_MESSAGE,
            context=dict(getattr(error, "context", None) or {}),
        )
    if requires_ai and _retryable(error):
        return exceptions.AIException(
            MODEL_BUSY_MESSAGE,
            context=dict(getattr(error, "context", None) or {}),
        )
    if isinstance(error, RuntimeError) and (
        "SERVER_NAME" in str(error)
        or "outside an active request" in str(error)
    ):
        if requires_ai:
            return exceptions.AIException(
                "The AI service ran into an unexpected configuration problem. Try again later.",
                context=dict(getattr(error, "context", None) or {}),
            )
        return RuntimeError(
            "This operation ran into an unexpected configuration problem. Try again later."
        )
    return error




def _retry_delay(error, attempt):
    delays = _retry_delays(error)
    delay = delays[int(attempt) - 1]
    if delays is DEFERRED_JOB_QUOTA_RETRY_DELAYS:
        delay += random.randint(0, DEFERRED_JOB_QUOTA_RETRY_JITTER_SECONDS)
    return delay
