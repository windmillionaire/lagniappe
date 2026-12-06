"""Deterministic coverage for hosted deferred-job test orchestration."""

from datetime import datetime, timedelta, UTC
from types import SimpleNamespace

import pytest

from lagniappe.core.definitions import DeferredJobStatus
from testing.utility import hosted_deferred_jobs
from testing.utility.browser_failures import BrowserFailureCollector


class _Handle:
    def json_value(self):
        return {"status": "succeeded", "terminal": True}


class _Page:
    def __init__(self):
        self.evaluations = []
        self.wait = None

    def evaluate(self, script, arg):
        self.evaluations.append((script, arg))

    def wait_for_function(self, script, *, arg, polling, timeout):
        self.wait = {
            "script": script,
            "arg": arg,
            "polling": polling,
            "timeout": timeout,
        }
        return _Handle()


def test_hosted_transition_poll_starts_after_existing_revision():
    page = _Page()

    result = hosted_deferred_jobs.wait_for_hosted_job_transition(
        page,
        "job-key",
        after_revision=7,
    )

    assert result == {"status": "succeeded", "terminal": True}
    assert page.evaluations[0][1] == {
        "key": "job-key",
        "stateKey": "__lagniappeHostedJobjob-key",
        "afterRevision": 7,
    }
    assert "revision: afterRevision" in page.evaluations[0][0]
    assert page.wait["timeout"] == (
        hosted_deferred_jobs.DEFERRED_JOB_DISPATCH_DEADLINE_SECONDS + 60
    ) * 1_000


def test_hosted_retry_waits_for_new_revision_and_scheduled_delay(monkeypatch):
    now = datetime.now(UTC)
    retry_job = SimpleNamespace(
        urlsafe_key="retry-job",
        status=DeferredJobStatus.RETRY_WAIT.value,
        status_revision=4,
        next_attempt_at=now + timedelta(seconds=65),
    )
    succeeded_job = SimpleNamespace(
        urlsafe_key="retry-job",
        status=DeferredJobStatus.SUCCEEDED.value,
        status_revision=6,
        next_attempt_at=None,
        attempt=2,
        error={},
        progress={"phase": "complete"},
    )
    waits = []
    created = []
    deleted = []

    monkeypatch.setattr(
        hosted_deferred_jobs,
        "CONFIG",
        SimpleNamespace(
            hosted_e2e_runner=True,
            TASK_QUEUE_ENABLED=True,
            APP_URL="https://hosted-e2e.test",
        ),
    )
    monkeypatch.setattr(
        hosted_deferred_jobs.TaskIdentity,
        "create",
        lambda *args, **kwargs: "retry-task",
    )
    monkeypatch.setattr(
        hosted_deferred_jobs.task_queue,
        "create_task",
        lambda endpoint, payload, **kwargs: created.append(kwargs) or "retry-task",
    )
    monkeypatch.setattr(
        hosted_deferred_jobs.task_queue,
        "delete_task",
        deleted.append,
    )
    monkeypatch.setattr(
        hosted_deferred_jobs,
        "wait_for_hosted_job_transition",
        lambda page, key, **kwargs: waits.append(kwargs)
        or {"status": "succeeded", "terminal": True},
    )
    monkeypatch.setattr(
        hosted_deferred_jobs.Entities,
        "fetch_one",
        lambda *args, **kwargs: succeeded_job,
    )

    completed, attempts = hosted_deferred_jobs.dispatch_hosted_deferred_job(
        object(),
        retry_job,
        attempt_limit=1,
    )

    assert completed is succeeded_job
    assert attempts[0]["status"] == DeferredJobStatus.SUCCEEDED.value
    assert created[0]["delay_seconds"] in {64, 65}
    assert waits == [
        {
            "after_revision": 4,
            "timeout": (
                hosted_deferred_jobs.HOSTED_JOB_TRANSITION_TIMEOUT_MS
                + created[0]["delay_seconds"] * 1_000
            ),
        }
    ]
    assert deleted == ["retry-task"]


class _MonitoredContext:
    def __init__(self):
        self.pages = []
        self._listeners = {}

    def on(self, event, callback):
        self._listeners.setdefault(event, []).append(callback)


class _MonitoredPage(_Page):
    def __init__(self, context, console_events):
        super().__init__()
        self.context = context
        self.url = "https://hosted-e2e.test/pages/abc"
        self._listeners = {}
        self._console_events = console_events
        context.pages.append(self)

    def on(self, event, callback):
        self._listeners.setdefault(event, []).append(callback)

    def wait_for_function(self, script, *, arg, polling, timeout):
        for event in self._console_events:
            for callback in self._listeners.get("console", []):
                callback(event)
        return super().wait_for_function(script, arg=arg, polling=polling, timeout=timeout)


def test_hosted_transition_poll_accounts_for_transient_poll_5xx_only():
    context = _MonitoredContext()
    transient_503 = SimpleNamespace(
        type="error",
        text="Failed to load resource: the server responded with a status of 503 (Service Unavailable)",
        location={"url": "https://hosted-e2e.test/l/poll", "lineNumber": 0},
    )
    page = _MonitoredPage(context, [transient_503, transient_503])
    collector = BrowserFailureCollector()
    collector.monitor_context(context, label="admin")

    result = hosted_deferred_jobs.wait_for_hosted_job_transition(
        page,
        "job-key",
        after_revision=1,
    )
    assert result == {"status": "succeeded", "terminal": True}
    collector.assert_clean()

    # Non-transient 500 on /l/poll or 503 on another route must still fail teardown.
    bad_context = _MonitoredContext()
    poll_500 = SimpleNamespace(
        type="error",
        text="Failed to load resource: the server responded with a status of 500 (Internal Server Error)",
        location={"url": "https://hosted-e2e.test/l/poll", "lineNumber": 0},
    )
    bad_page = _MonitoredPage(bad_context, [poll_500])
    bad_collector = BrowserFailureCollector()
    bad_collector.monitor_context(bad_context, label="admin")

    hosted_deferred_jobs.wait_for_hosted_job_transition(
        bad_page,
        "job-key",
        after_revision=1,
    )
    with pytest.raises(AssertionError, match="status of 500"):
        bad_collector.assert_clean()
