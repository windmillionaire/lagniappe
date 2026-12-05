"""Hosted E2E delivery helpers for real App Engine deferred jobs."""

from contextlib import ExitStack
from datetime import datetime, UTC
import math
from types import SimpleNamespace

from lagniappe import CONFIG
from lagniappe.core.definitions import (
    DEFERRED_JOB_DISPATCH_DEADLINE_SECONDS,
    DeferredJobStatus,
    Fetch,
)
from lagniappe.core.entities import Entities
from lagniappe.core.properties.deferred_job_dispatch import TaskIdentity
from lagniappe.core.tools.services import task_queue

from .browser_failures import BrowserFailureCollector


# A valid worker may consume the complete Cloud Tasks delivery window. Leave
# one minute for queue dispatch and the terminal operation projection.
HOSTED_JOB_TRANSITION_TIMEOUT_MS = (
    DEFERRED_JOB_DISPATCH_DEADLINE_SECONDS + 60
) * 1_000
HOSTED_JOB_POLL_TRANSIENT_STATUSES = (502, 503, 504)
HOSTED_JOB_POLL_TRANSIENT_LIMIT = 3


def _ai_diagnostics(job):
    """Return privacy-bounded provider telemetry for one hosted job."""
    telemetry_id = getattr(job, "telemetry_id", None)
    if not telemetry_id:
        return []

    from lagniappe.core.tools.ai.observability import diagnostic_record
    from lagniappe.core.tools.database import analytics

    return [
        diagnostic_record(record)
        for record in analytics.ai_observability_records(limit=1000)
        if record.get("telemetry_id") == telemetry_id
    ]


def wait_for_hosted_job_transition(
    page,
    job_key,
    *,
    after_revision=0,
    timeout=HOSTED_JOB_TRANSITION_TIMEOUT_MS,
    browser_failures=None,
):
    """Poll until a worker attempt newer than ``after_revision`` settles."""
    state_key = f"__lagniappeHostedJob{job_key[-24:]}"
    collector = browser_failures or BrowserFailureCollector.for_page(page)
    with ExitStack() as stack:
        if collector is not None:
            for status in HOSTED_JOB_POLL_TRANSIENT_STATUSES:
                stack.enter_context(
                    collector.expect_http_error(
                        SimpleNamespace(page=page),
                        status=status,
                        path="/l/poll",
                        count=0,
                        max_count=HOSTED_JOB_POLL_TRANSIENT_LIMIT,
                    )
                )
        page.evaluate(
            """({ key, stateKey, afterRevision }) => {
            const state = { payload: null, error: null, stopped: false };
            window[stateKey] = state;
            const poll = async () => {
                if (state.stopped) return;
                try {
                    const token = document.getElementById("token")?.value || "";
                    const response = await fetch("/l/poll", {
                        method: "POST",
                        headers: {
                            "Content-Type": "application/json",
                            "X-CSRFToken": token,
                            "X-Lagniappe-Request": "true",
                        },
                        body: JSON.stringify({
                            version: 1,
                            client_id: `hosted-job-${key.slice(-16)}`,
                            subscriptions: [{
                                id: `operation:${key}`,
                                type: "operation",
                                key,
                                revision: afterRevision,
                            }],
                            closed_documents: [],
                        }),
                    });
                    if (!response.ok) {
                        if ([502, 503, 504].includes(response.status) && (state.transientErrors = (state.transientErrors || 0) + 1) <= 3) {
                            window.setTimeout(poll, 1000);
                            return;
                        }
                        throw new Error(`Operation poll returned ${response.status}`);
                    }
                    state.transientErrors = 0;
                    const result = (await response.json()).results?.[0];
                    const payload = result?.payload;
                    if (
                        payload?.terminal === true ||
                        payload?.status === "retry_wait"
                    ) {
                        state.payload = payload;
                        return;
                    }
                } catch (error) {
                    state.error = String(error);
                    return;
                }
                window.setTimeout(poll, 1000);
            };
            void poll();
        }""",
            {
                "key": job_key,
                "stateKey": state_key,
                "afterRevision": after_revision,
            },
        )
        try:
            handle = page.wait_for_function(
                """stateKey => {
                const state = window[stateKey];
                if (state?.error) throw new Error(state.error);
                return state?.payload || false;
            }""",
                arg=state_key,
                polling=250,
                timeout=timeout,
            )
            return handle.json_value()
        finally:
            page.evaluate(
                """stateKey => {
                if (window[stateKey]) window[stateKey].stopped = true;
                delete window[stateKey];
            }""",
                state_key,
            )


def dispatch_hosted_deferred_job(
    page,
    job,
    *,
    attempt_limit=2,
    task_suffix="hosted-e2e",
):
    """Deliver a persisted job through Cloud Tasks and the deployed OIDC route."""
    assert CONFIG.hosted_e2e_runner
    endpoint = f"{str(CONFIG.APP_URL).rstrip('/')}/process/jobs"
    created_tasks = []
    attempts = []
    queue_was_enabled = CONFIG.TASK_QUEUE_ENABLED
    CONFIG.TASK_QUEUE_ENABLED = True
    try:
        current_job = job
        for attempt in range(1, attempt_limit + 1):
            starting_revision = int(current_job.status_revision or 0)
            delay_seconds = 0
            if current_job.status == DeferredJobStatus.RETRY_WAIT.value:
                delay_seconds = max(
                    math.ceil(
                        (
                            current_job.next_attempt_at
                            - datetime.now(UTC)
                        ).total_seconds()
                    ),
                    0,
                )
            task_identity = task_queue.create_task(
                endpoint,
                {"job_key": job.urlsafe_key},
                delay_seconds=delay_seconds,
                task_id=TaskIdentity.create(
                    job,
                    attempt,
                    suffix=task_suffix,
                ),
                dispatch_deadline_seconds=DEFERRED_JOB_DISPATCH_DEADLINE_SECONDS,
            )
            assert task_identity
            created_tasks.append(task_identity)
            transition = wait_for_hosted_job_transition(
                page,
                job.urlsafe_key,
                after_revision=starting_revision,
                timeout=(
                    HOSTED_JOB_TRANSITION_TIMEOUT_MS
                    + delay_seconds * 1_000
                ),
            )
            current_job = Entities.fetch_one(
                job.urlsafe_key,
                request=Fetch.direct(),
            )
            error = current_job.error or {}
            progress = current_job.progress or {}
            attempt_record = {
                "attempt": current_job.attempt,
                "status": current_job.status,
                "phase": (
                    transition.get("phase")
                    or progress.get("phase")
                    or current_job.status
                ),
                "error": {
                    key: error[key]
                    for key in ("type", "message", "retryable", "attempt")
                    if error.get(key) is not None
                },
            }
            if current_job.status == DeferredJobStatus.FAILED.value:
                attempt_record["ai_generations"] = _ai_diagnostics(current_job)
            attempts.append(attempt_record)
            if current_job.status != DeferredJobStatus.RETRY_WAIT.value:
                break
        return current_job, attempts
    finally:
        for task_identity in created_tasks:
            task_queue.delete_task(task_identity)
        CONFIG.TASK_QUEUE_ENABLED = queue_was_enabled
