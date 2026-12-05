"""Bounded live-provider attempts and explicit, independently checked fallbacks."""

from contextlib import ExitStack
from copy import deepcopy
import logging
import re
import time
from urllib.parse import urlsplit

from config.ai_models import AI_REQUEST_TIMEOUT_MS, AI_RETRY_ATTEMPTS
from lagniappe.core.definitions import DeferredJobStatus, DeferredJobType
from lagniappe.core.entities import Entities
from lagniappe.core.tools.deferred_jobs.retry import (
    GENERATION_TIMEOUT_MESSAGE,
    MODEL_BUSY_MESSAGE,
)


# The SDK timeout applies to each provider attempt, not to the complete request.
# Leave one minute for retry delays and the surrounding application response.
LIVE_AI_RESPONSE_TIMEOUT_MS = (
    AI_REQUEST_TIMEOUT_MS * AI_RETRY_ATTEMPTS + 60_000
)
LIVE_AI_QUOTA_BACKOFF_SECONDS = 30
LIVE_AI_ATTEMPTS = 2
PROVIDER_TIMEOUT_ERROR_TYPES = frozenset({
    "ConnectTimeout",
    "DeadlineExceeded",
    "DeferredJobDeadlineError",
    "GatewayTimeout",
    "PoolTimeout",
    "ReadTimeout",
    "ServiceUnavailable",
    "TimeoutError",
    "TimeoutException",
    "WriteTimeout",
})
PROVIDER_TRANSIENT_HTTP_STATUSES = (502, 503, 504)


class ProviderUnavailable(RuntimeError):
    """A positively identified upstream provider outage, never a bad answer."""


class ProviderQuotaBlocked(ProviderUnavailable):
    """A positively identified provider quota failure, never a bad answer."""


class ProviderTimeoutBlocked(ProviderUnavailable):
    """A positively identified upstream provider timeout or busy/503/504 failure."""


def _strip_provider_message_prefix(message):
    message = str(message or "").strip()
    message = message.removeprefix("AI unable to generate summary: ")
    message = message.removeprefix("Generation failed. Please try again.").strip()
    return message


def is_quota_message(message):
    message = _strip_provider_message_prefix(message)
    return message.startswith("AI quota is temporarily exhausted.") or bool(
        re.match(r"429\s+RESOURCE_EXHAUSTED\b", message)
    )


def is_provider_timeout_message(message):
    message = _strip_provider_message_prefix(message)
    if message in {
        GENERATION_TIMEOUT_MESSAGE,
        MODEL_BUSY_MESSAGE,
        "Provider stream timed out waiting for the next chunk.",
        "The read operation timed out",
        "ReadTimeout",
        "timed out",
    }:
        return True
    return bool(
        re.match(
            r"(?:408\s+REQUEST_TIMEOUT|503\s+UNAVAILABLE|504\s+DEADLINE_EXCEEDED)\b",
            message,
        )
    )


def run_live_ai(attempt, *, results, fallback, sleep=None):
    """Try the real boundary; only confirmed quota or provider timeouts select fallback."""
    quota_failures = []
    timeout_failures = []
    attempts_run = 0
    for number in range(1, LIVE_AI_ATTEMPTS + 1):
        attempts_run = number
        try:
            value = attempt(number)
        except ProviderQuotaBlocked as error:
            quota_failures.append({"attempt": number, "error": str(error)[:1000]})
            results.record("provider_quota_attempt", quota_failures[-1])
            if number < LIVE_AI_ATTEMPTS:
                results.record("provider_backoff_seconds", LIVE_AI_QUOTA_BACKOFF_SECONDS)
                (sleep or time.sleep)(LIVE_AI_QUOTA_BACKOFF_SECONDS)
        except ProviderTimeoutBlocked as error:
            # A confirmed provider timeout already consumed the server's internal
            # retry budget; switch immediately to the verified fallback instead
            # of stalling the worker for another full timeout window.
            timeout_failures.append({"attempt": number, "error": str(error)[:1000]})
            results.record("provider_timeout_attempt", timeout_failures[-1])
            break
        else:
            results.record("live_provider_outcome", {
                "live_succeeded": True, "attempts": number, "fallback_used": False,
                "quota_failures": quota_failures,
                "timeout_failures": timeout_failures,
            })
            return value

    # A fallback is a test-owned alternate verification, not permission to turn
    # an arbitrary exception or an incorrect model answer into a passing test.
    value = fallback()
    results.record("live_provider_outcome", {
        "live_succeeded": False, "attempts": attempts_run,
        "fallback_used": True, "quota_failures": quota_failures,
        "timeout_failures": timeout_failures,
    })
    reason = "timed out or remained unavailable" if timeout_failures else "remained quota-limited"
    logging.getLogger(__name__).warning(
        "Live provider %s; the test verified its explicit fallback.", reason
    )
    return value


def submit_live_ai(user, *, path, submit, results, browser_failures, fallback,
                   timeout=LIVE_AI_RESPONSE_TIMEOUT_MS):
    """Retry one UI request, accepting only confirmed quota/timeout provider responses."""
    def attempt(_number):
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, expect

        with ExitStack() as stack:
            for status in (422, *PROVIDER_TRANSIENT_HTTP_STATUSES):
                stack.enter_context(
                    browser_failures.expect_http_error(
                        user, status=status, path=path, count=0, max_count=1
                    )
                )
            try:
                with user.page.expect_response(
                    lambda response: response.request.method == "POST" and urlsplit(response.url).path == path,
                    timeout=timeout,
                ) as response_info:
                    submit()
            except PlaywrightTimeoutError as error:
                message = f"Timed out waiting for live AI response from {path} after {timeout}ms"
                results.record("provider_response", {"status": "timeout", "body": message})
                raise ProviderTimeoutBlocked(message) from error
            response = response_info.value
            body = response.text()
            results.record("provider_response", {"status": response.status, "body": body})
            quota = response.status == 422 and is_quota_message(body)
            provider_timeout = (
                response.status in PROVIDER_TRANSIENT_HTTP_STATUSES
                or (response.status == 422 and is_provider_timeout_message(body))
            )
            assert response.ok or quota or provider_timeout, body
        if quota:
            # Receiving headers does not mean the form has rendered its error.
            # In forced-quota stories the backoff is zero, so observe that UI
            # boundary before retrying or switching to the manual fallback.
            expect(user.page.get_by_text(body, exact=True)).to_be_visible()
            raise ProviderQuotaBlocked(body)
        if provider_timeout:
            if response.status == 422 and body:
                expect(user.page.get_by_text(body, exact=True)).to_be_visible()
            raise ProviderTimeoutBlocked(body or f"HTTP {response.status}")
        return response

    return run_live_ai(attempt, results=results, fallback=fallback)


def quota_blocked_job(job):
    error = job.error or {}
    context = error.get("context") or {}
    provider = context.get("ai_provider", {}) if isinstance(context, dict) else {}
    wrapped_quota = (
        error.get("type") == "AIException"
        and isinstance(provider, dict)
        and provider.get("quota_exhausted") is True
        and (
            str(provider.get("code")) == "429"
            or provider.get("status") == "RESOURCE_EXHAUSTED"
        )
    )
    return (
        job.status in {DeferredJobStatus.FAILED.value, DeferredJobStatus.RETRY_WAIT.value}
        and (error.get("type") == "AIQuotaError" or wrapped_quota)
        and (job.checkpoint or {}).get("stage") != "ready_to_apply"
    )


def provider_timeout_blocked_job(job):
    error = job.error or {}
    context = error.get("context") or {}
    provider = context.get("ai_provider", {}) if isinstance(context, dict) else {}
    error_type = error.get("type")
    message = str(error.get("message") or "").strip()
    wrapped_timeout = error_type == "AIException" and (
        message in {GENERATION_TIMEOUT_MESSAGE, MODEL_BUSY_MESSAGE}
        or (
            isinstance(provider, dict)
            and (
                provider.get("timeout") is True
                or str(provider.get("code")) in {"408", "503", "504"}
                or str(provider.get("status") or "").upper() in {"DEADLINE_EXCEEDED", "UNAVAILABLE"}
            )
        )
    )
    return (
        job.status in {DeferredJobStatus.FAILED.value, DeferredJobStatus.RETRY_WAIT.value}
        and (error_type in PROVIDER_TIMEOUT_ERROR_TYPES or wrapped_timeout)
        and (job.checkpoint or {}).get("stage") != "ready_to_apply"
    )


def provider_blocked_job(job):
    return quota_blocked_job(job) or provider_timeout_blocked_job(job)


def inject_quota_fallback_checkpoint(job, proposal, *, failed_job):
    """Publish a verified answer through a fresh, UI-created retry operation."""
    if (
        not provider_blocked_job(failed_job)
        or job.job_type != DeferredJobType.REPORT_AI.value
        or failed_job.job_type != job.job_type
        or job.status != DeferredJobStatus.QUEUED.value
        or job.attempt
        or job.checkpoint
        or job.urlsafe_key == failed_job.urlsafe_key
        or job.inputs != failed_job.inputs
        or job.actor.key != failed_job.actor.key
    ):
        raise AssertionError(
            "AI fallback requires an unstarted retry of the same provider-blocked report."
        )

    from lagniappe.core.tools.ai.reporting.proposals.validation import validate_proposal

    proposal = validate_proposal(deepcopy(proposal), allowed_actions=(), require_response=True)
    checkpoint = {
        "schema_version": 1,
        "stage": "ready_to_apply",
        "proposal": proposal,
        "file_usage": [],
        "status": "complete",
    }
    job.checkpoint = checkpoint
    Entities.save(job)
    return checkpoint


def prepare_autofill_fallback(job, submission, *, failed_job):
    """Stage verified values on a fresh UI retry; never revive a terminal job."""
    from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
    from lagniappe.core.tools.deferred_jobs.locks import deferred_job_lock_key
    from lagniappe.core.tools.forms import review
    from lagniappe.core.tools.database import assets
    from lagniappe.core.tools.database.utility import ExactEntityState
    from lagniappe.core.mutations import execute_mutation, plan_root
    from lagniappe.core.definitions import Action, Fetch, FileConsumer

    assert (
        provider_blocked_job(failed_job)
        and failed_job.status == DeferredJobStatus.FAILED.value
        and job.job_type == failed_job.job_type == DeferredJobType.AUTOFILL.value
        and job.status == DeferredJobStatus.QUEUED.value
        and not job.attempt and not job.checkpoint
        and job.urlsafe_key != failed_job.urlsafe_key
        and job.inputs == failed_job.inputs and job.actor.key == failed_job.actor.key
        and all(job.parameters.get(key) == failed_job.parameters.get(key)
                for key in ("user_context", "upload_record", "file_key", "mode", "lock_target"))
    ), "Autofill fallback requires an unstarted retry of the same provider-blocked input."
    original = ExactEntityState(deepcopy(dict(job.db)))
    adapter = DeferredJobs.adapter(job.job_type)
    context = adapter.load(DeferredJobs._context(job))
    adapter.authorize(context)
    target = context.input("target")
    snapshot = job.parameters["snapshot"]
    assert review.snapshot_matches_form(snapshot, target), "The retry form changed."
    assert snapshot["revision"] == target.autofill_revision, "The retry answers changed."
    if job.parameters.get("upload_record"):
        assets.verify_direct_upload(job.parameters["upload_record"], max_age=None, consumer=FileConsumer.AI_INLINE)
    if job.parameters.get("file_key"):
        file = Entities.fetch_one(job.parameters["file_key"], request=Fetch.direct())
        assert isinstance(file, Entities.FILE) and file.allowed(Action.VIEW, user=context.actor)
    proposal = review.prepare_proposal(snapshot["prompt"]["schema"], deepcopy(submission), target, context.actor)
    guards = [(job.key, original), (target.key, ExactEntityState(deepcopy(dict(target.db))))]
    if target.form:
        guards.append((target.form.key, ExactEntityState(deepcopy(dict(target.form.db)))))
    if job.parameters.get("lock_target", True):
        guards.append((deferred_job_lock_key(target), {"operation": job.urlsafe_key}))
    job.checkpoint = {"submission": deepcopy(submission), "proposal": proposal}
    execute_mutation(plan_root(job, property_mask=("checkpoint",)), guards=guards)
    return deepcopy(job.checkpoint)


def run_hosted_autofill(user, job, *, results, verify_submission):
    """Exercise live autofill and its normal checkpoint/lock/publication path."""
    from testing.utility.hosted_deferred_jobs import dispatch_hosted_deferred_job

    current_job = job
    records = []

    def retry():
        nonlocal current_job
        from lagniappe.core.definitions import Fetch
        from playwright.sync_api import expect

        failed = current_job
        assert provider_blocked_job(failed) and (
            failed.status == DeferredJobStatus.FAILED.value
        )
        target_key = failed.inputs["target"]["id"]
        form = user.page.locator(f'form[data-operation="{failed.urlsafe_key}"]')
        button = form.get_by_role("button", name="Retry autofill", exact=True)
        # Operation polls back off to 30 seconds. The terminal poll must also
        # reconcile the form before its retry action becomes available.
        expect(button).to_be_visible(timeout=45_000)
        with user.page.expect_response(
            lambda response: response.request.method == "PUT"
            and urlsplit(response.url).path.endswith(f"/{target_key}/update")
        ) as response_info:
            button.click()
        response = response_info.value
        assert response.ok, response.text()
        payload = response.json()
        assert payload.get("operation") and payload["operation"] != failed.urlsafe_key
        current_job = Entities.fetch_one(payload["operation"], request=Fetch.direct())
        results.record("provider_retry_operation", current_job.urlsafe_key)
        return failed

    def deliver():
        nonlocal current_job
        current_job, attempts = dispatch_hosted_deferred_job(
            user.page, current_job, attempt_limit=1,
            task_suffix=f"hosted-e2e-live-{len(records) + 1}",
        )
        records.extend(attempts)
        results.record("deferred_job_attempts", list(records))
        return current_job

    def attempt(number):
        if number > 1:
            retry()
        deliver()
        if quota_blocked_job(current_job):
            raise ProviderQuotaBlocked((current_job.error or {}).get("message", "AIQuotaError"))
        if provider_timeout_blocked_job(current_job):
            raise ProviderTimeoutBlocked((current_job.error or {}).get("message", "Provider timeout"))
        assert current_job.status == DeferredJobStatus.SUCCEEDED.value, records
        return current_job

    def fallback():
        submission = verify_submission()
        failed = retry()
        checkpoint = prepare_autofill_fallback(current_job, submission, failed_job=failed)
        results.record("provider_quota_fallback", {"used": True, "checkpoint": checkpoint})
        deliver()
        assert current_job.status == DeferredJobStatus.SUCCEEDED.value, records
        return current_job

    return run_live_ai(attempt, results=results, fallback=fallback)
