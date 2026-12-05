"""Bounded live-AI recovery never hides non-provider failures."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from config.ai_models import AI_REQUEST_TIMEOUT_MS, AI_RETRY_ATTEMPTS
from lagniappe.core.definitions import DeferredJobStatus, DeferredJobType
from lagniappe.core.exceptions import AIException
from testing.utility import live_ai
from testing.utility.browser_failures import BrowserFailureCollector


@pytest.fixture(autouse=True)
def _reset_live_ai_circuit_breaker():
    live_ai.reset_provider_outage_state()
    yield
    live_ai.reset_provider_outage_state()


def test_live_ai_response_timeout_covers_every_provider_attempt():
    assert live_ai.LIVE_AI_RESPONSE_TIMEOUT_MS == (
        AI_REQUEST_TIMEOUT_MS * AI_RETRY_ATTEMPTS + 60_000
    )


def _results():
    entries = []
    return SimpleNamespace(record=lambda name, value: entries.append((name, deepcopy(value)))), entries


@pytest.mark.parametrize("message,expected", [
    ("AI quota is temporarily exhausted. The report can retry shortly.", True),
    ("429 RESOURCE_EXHAUSTED. Resource exhausted, please try again later.", True),
    ("Generation failed. Please try again.  AI quota is temporarily exhausted. The report can retry shortly.", True),
    ("Generation failed. Please try again.  Invalid answer: 429 RESOURCE_EXHAUSTED was not expected", False),
    ("Invalid answer: the phrase RESOURCE_EXHAUSTED was not expected", False),
    ("Invalid answer: 429 RESOURCE_EXHAUSTED was not expected", False),
    ("The saved entity changed; retry", False),
    ("403 PERMISSION_DENIED", False),
    ("500 Internal Server Error", False),
])
def test_quota_classification_does_not_accept_application_errors(message, expected):
    assert live_ai.is_quota_message(message) is expected


@pytest.mark.parametrize("error", [live_ai.ProviderQuotaBlocked("quota"), AssertionError("bad answer"), RuntimeError("bad save")])
def test_live_provider_retries_only_quota_and_records_the_outcome(error):
    results, entries = _results()
    attempts, waits = [], []
    def attempt(number):
        attempts.append(number)
        if number == 1:
            raise error
        return "verified live answer"
    def fallback():
        pytest.fail("A successful retry or product failure must not use fallback")
    if isinstance(error, live_ai.ProviderQuotaBlocked):
        assert live_ai.run_live_ai(attempt, results=results, fallback=fallback, sleep=waits.append) == "verified live answer"
        assert attempts == [1, 2] and waits == [30]
        assert entries[-1][1]["live_succeeded"] is True
        assert entries[-1][1]["fallback_used"] is False
    else:
        with pytest.raises(type(error), match=str(error)):
            live_ai.run_live_ai(attempt, results=results, fallback=fallback, sleep=waits.append)
        assert attempts == [1] and not waits


@pytest.mark.parametrize("fallback_fails", [False, True])
def test_live_provider_requires_verified_fallback_after_bounded_attempts(fallback_fails):
    results, entries = _results()
    attempts, waits, checks = [], [], []
    def attempt(number):
        attempts.append(number)
        raise live_ai.ProviderQuotaBlocked("quota")
    def fallback():
        checks.append("independent verification")
        if fallback_fails:
            raise AssertionError("lookup is wrong")
        return "verified alternate result"
    if fallback_fails:
        with pytest.raises(AssertionError, match="lookup is wrong"):
            live_ai.run_live_ai(attempt, results=results, fallback=fallback, sleep=waits.append)
        assert not any(name == "live_provider_outcome" for name, _ in entries)
    else:
        assert live_ai.run_live_ai(attempt, results=results, fallback=fallback, sleep=waits.append) == "verified alternate result"
        assert entries[-1][1]["live_succeeded"] is False
        assert entries[-1][1]["fallback_used"] is True
    assert attempts == [1, 2] and waits == [30]
    assert checks == ["independent verification"]


def _jobs():
    shared = {"job_type": DeferredJobType.REPORT_AI.value, "actor": SimpleNamespace(key="owner"),
              "inputs": {"report": {"kind": "report", "id": "report"}}}
    failed = SimpleNamespace(**shared, urlsafe_key="old", status="failed", attempt=1,
                             checkpoint={"stage": "summaries_ready"}, error={"type": "AIQuotaError"})
    retry = SimpleNamespace(**shared, urlsafe_key="new", status="queued", attempt=0, checkpoint={}, error={})
    return failed, retry


@pytest.mark.parametrize("error_type,provider,expected", [
    ("AIException", {"quota_exhausted": True, "code": 429, "status": "RESOURCE_EXHAUSTED"}, True),
    ("AIException", {"quota_exhausted": True, "code": "429"}, True),
    ("AIException", {"quota_exhausted": True, "status": "RESOURCE_EXHAUSTED"}, True),
    ("AIException", {"quota_exhausted": False, "code": 429}, False),
    ("AIException", {"quota_exhausted": True, "code": 403, "status": "PERMISSION_DENIED"}, False),
    ("AIException", {"quota_exhausted": True}, False),
    ("AIException", None, False),
    ("AIException", "429 RESOURCE_EXHAUSTED", False),
    ("ValidationError", {"quota_exhausted": True, "code": 429}, False),
])
def test_job_quota_classification_requires_provider_evidence(error_type, provider, expected):
    failed, _retry = _jobs()
    failed.error = {
        "type": error_type,
        "message": "Generation failed. Please try again.  AI quota is temporarily exhausted.",
        "context": {"ai_provider": provider},
    }
    assert live_ai.quota_blocked_job(failed) is expected
    failed.status = "running"
    assert live_ai.quota_blocked_job(failed) is False
    failed.status = "failed"
    failed.checkpoint = {"stage": "ready_to_apply"}
    assert live_ai.quota_blocked_job(failed) is False


@pytest.mark.parametrize("wrapped", [False, True])
def test_quota_fallback_injects_resumable_report_checkpoint(monkeypatch, wrapped):
    failed, retry = _jobs()
    if wrapped:
        failed.error = {"type": "AIException", "context": {"ai_provider": {"quota_exhausted": True, "code": 429}}}
    saved = []
    proposal = {"summary": "Verified answer", "confidence": 1, "answer_html": "<p>Verified answer</p>", "actions": []}
    original = deepcopy(proposal)
    monkeypatch.setattr(live_ai.Entities, "save", saved.append)
    checkpoint = live_ai.inject_quota_fallback_checkpoint(retry, proposal, failed_job=failed)
    assert checkpoint["stage"] == "ready_to_apply"
    assert checkpoint["schema_version"] == 1
    assert checkpoint["file_usage"] == [] and checkpoint["status"] == "complete"
    assert checkpoint["proposal"]["answer_html"] == proposal["answer_html"]
    assert retry.checkpoint == checkpoint and saved == [retry]
    assert failed.status == "failed" and retry.status == "queued"
    assert proposal == original
    with pytest.raises(AIException):
        failed, retry = _jobs()
        live_ai.inject_quota_fallback_checkpoint(retry, {**proposal, "actions": [{"id": "write", "type": "create_project", "data": {"name": "Forbidden"}}]}, failed_job=failed)
    assert len(saved) == 1


@pytest.mark.parametrize("change", ["non_quota", "active", "checkpoint", "different_report", "different_actor", "same_job", "started"])
def test_quota_fallback_rejects_non_quota_job(change):
    failed, retry = _jobs()
    if change == "non_quota":
        failed.error = {"type": "ValidationError", "message": "quota", "retryable": True}
    elif change == "active":
        failed.status = DeferredJobStatus.RUNNING.value
    elif change == "checkpoint":
        failed.checkpoint = {"stage": "ready_to_apply"}
    elif change == "different_report":
        retry.inputs = {"report": {"kind": "report", "id": "different"}}
    elif change == "different_actor":
        retry.actor = SimpleNamespace(key="different")
    elif change == "same_job":
        retry.urlsafe_key = failed.urlsafe_key
    elif change == "started":
        retry.attempt = 1
    with pytest.raises(AssertionError, match="unstarted retry"):
        live_ai.inject_quota_fallback_checkpoint(retry, {}, failed_job=failed)


@pytest.mark.parametrize("failure", [None, "non_quota", "terminal", "wrong_type", "permission", "drift", "schema", "file", "actor", "target", "started", "checkpoint", "prompt", "upload"])
@pytest.mark.parametrize("wrapped", [False, True])
def test_autofill_fallback_retains_preparation_and_rejects_unrelated_failures(monkeypatch, failure, wrapped):
    from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
    from lagniappe.core.tools.deferred_jobs import locks
    from lagniappe.core.tools.database import assets
    from lagniappe.core import mutations

    schema = [{"id": "notes", "type": "textarea"}]
    failed, job = _jobs()
    for item in (failed, job):
        item.job_type = "autofill"
        item.inputs = {"target": {"kind": "task", "id": "task"}}
        item.parameters = {"snapshot": {"form": None, "generation": 0, "revision": "saved", "prompt": {"schema": schema}},
                           "user_context": "Use the evidence", "upload_record": {"object": "evidence"}, "mode": "fill"}
        item.key = item.urlsafe_key
        item.db = {"status": item.status, "attempt": item.attempt}
    original_job = deepcopy(job.db)
    if wrapped:
        failed.error = {"type": "AIException", "context": {"ai_provider": {"quota_exhausted": True, "code": 429}}}
    target = SimpleNamespace(key="task", db={"submission": "{}"}, form=None, generation=0,
                             submission_schema=schema, autofill_revision="saved")
    context = SimpleNamespace(input=lambda name: target, actor=job.actor)
    calls, saved = [], []
    def authorize(_context):
        calls.append("authorize")
        if failure == "permission":
            raise ValueError("denied")
    def verify(record, **kwargs):
        calls.append("file")
        assert record == {"object": "evidence"} and kwargs["max_age"] is None
        if failure == "file":
            raise ValueError("missing upload")
    adapter = SimpleNamespace(load=lambda value: value, authorize=authorize,
                              prepare=lambda _: pytest.fail("Fallback must not call the provider"))
    monkeypatch.setattr(DeferredJobs, "adapter", lambda _kind: adapter)
    monkeypatch.setattr(DeferredJobs, "_context", lambda _job: context)
    monkeypatch.setattr(assets, "verify_direct_upload", verify)
    monkeypatch.setattr(locks, "deferred_job_lock_key", lambda _: "lock")
    monkeypatch.setattr(mutations, "plan_root", lambda entity, **kwargs: entity)
    monkeypatch.setattr(mutations, "execute_mutation", lambda plan, **kwargs: saved.append((plan, kwargs["guards"])))
    if failure == "non_quota":
        failed.error = {"type": "ValidationError"}
    elif failure == "terminal":
        job.status = "failed"
    elif failure == "wrong_type":
        job.job_type = DeferredJobType.REPORT_AI.value
    elif failure == "drift":
        target.autofill_revision = "changed"
    elif failure == "schema":
        target.submission_schema = []
    elif failure == "actor":
        job.actor = SimpleNamespace(key="other")
    elif failure == "target":
        job.inputs = {"target": {"id": "other"}}
    elif failure == "started":
        job.attempt = 1
    elif failure == "checkpoint":
        job.checkpoint = {"submission": {}}
    elif failure == "prompt":
        job.parameters["user_context"] = "Different evidence"
    elif failure == "upload":
        job.parameters["upload_record"] = {"object": "other"}
    if failure:
        with pytest.raises((AssertionError, ValueError)):
            live_ai.prepare_autofill_fallback(job, {"notes": "Known value"}, failed_job=failed)
        assert not saved
        assert "prepare" not in calls
    else:
        submission = {"notes": "Known value"}
        checkpoint = live_ai.prepare_autofill_fallback(job, submission, failed_job=failed)
        assert checkpoint["submission"] == submission
        assert checkpoint["proposal"]["values"] == submission
        assert calls == ["authorize", "file"]
        assert job.status == "queued" and failed.status == "failed"
        assert saved[0][0] is job
        assert saved[0][1] == [(job.key, original_job), ("task", {"submission": "{}"}), ("lock", {"operation": job.urlsafe_key})]
        checkpoint["submission"]["notes"] = "Changed copy"
        assert job.checkpoint["submission"] == submission


@pytest.mark.parametrize("message,expected", [
    ("Generation timed out before finishing. Try again.", True),
    ("The model is too busy right now. Try again later.", True),
    ("Generation failed. Please try again.  Generation timed out before finishing. Try again.", True),
    ("AI unable to generate summary: Provider stream timed out waiting for the next chunk.", True),
    ("504 DEADLINE_EXCEEDED. Deadline exceeded.", True),
    ("503 UNAVAILABLE. The service is currently unavailable.", True),
    ("408 REQUEST_TIMEOUT", True),
    ("The read operation timed out", True),
    ("Invalid answer: Generation timed out before finishing. Try again.", False),
    ("Invalid answer: 504 DEADLINE_EXCEEDED was not expected", False),
    ("The saved entity changed; retry", False),
    ("403 PERMISSION_DENIED", False),
    ("500 Internal Server Error", False),
])
def test_timeout_classification_does_not_accept_application_errors(message, expected):
    assert live_ai.is_provider_timeout_message(message) is expected


def test_live_provider_switches_to_verified_fallback_immediately_on_provider_timeout():
    results, entries = _results()
    attempts, waits, checks = [], [], []

    def attempt(number):
        attempts.append(number)
        raise live_ai.ProviderTimeoutBlocked("Generation timed out before finishing. Try again.")

    def fallback():
        checks.append("verified")
        return "verified timeout fallback"

    assert live_ai.run_live_ai(attempt, results=results, fallback=fallback, sleep=waits.append) == "verified timeout fallback"
    assert attempts == [1]
    assert waits == []
    assert checks == ["verified"]
    outcome = entries[-1][1]
    assert outcome["live_succeeded"] is False
    assert outcome["attempts"] == 1
    assert outcome["fallback_used"] is True
    assert len(outcome["timeout_failures"]) == 1


@pytest.mark.parametrize("error,expected", [
    ({"type": "AIException", "message": "Generation timed out before finishing. Try again."}, True),
    ({"type": "AIException", "message": "The model is too busy right now. Try again later."}, True),
    ({"type": "AIException", "message": "upstream", "context": {"ai_provider": {"timeout": True}}}, True),
    ({"type": "AIException", "message": "upstream", "context": {"ai_provider": {"code": 504, "status": "DEADLINE_EXCEEDED"}}}, True),
    ({"type": "ReadTimeout", "message": "The read operation timed out"}, True),
    ({"type": "DeferredJobDeadlineError", "message": "deadline"}, True),
    ({"type": "AIException", "message": "Invalid answer: Generation timed out before finishing. Try again."}, False),
    ({"type": "AIException", "message": "Model returned malformed JSON"}, False),
    ({"type": "ValidationError", "message": "Generation timed out before finishing. Try again."}, False),
    ({"type": "AIException", "message": "403 PERMISSION_DENIED", "context": {"ai_provider": {"code": 403}}}, False),
])
def test_job_timeout_classification_requires_provider_timeout_evidence(error, expected):
    failed, retry = _jobs()
    failed.error = error
    assert live_ai.provider_timeout_blocked_job(failed) is expected
    assert live_ai.provider_blocked_job(failed) is expected
    if expected:
        saved = []
        proposal = {"summary": "Verified answer", "confidence": 1, "answer_html": "<p>Verified answer</p>", "actions": []}
        original_save = live_ai.Entities.save
        live_ai.Entities.save = saved.append
        try:
            checkpoint = live_ai.inject_quota_fallback_checkpoint(retry, proposal, failed_job=failed)
        finally:
            live_ai.Entities.save = original_save
        assert checkpoint["stage"] == "ready_to_apply"
        assert saved == [retry]
    failed.checkpoint = {"stage": "ready_to_apply"}
    assert live_ai.provider_timeout_blocked_job(failed) is False


class _FakeEmitter:
    def __init__(self):
        self._listeners: dict[str, list] = {}

    def on(self, event, callback):
        self._listeners.setdefault(event, []).append(callback)

    def remove_listener(self, event, callback):
        listeners = self._listeners.get(event, [])
        if callback in listeners:
            listeners.remove(callback)

    def emit(self, event, payload):
        for callback in list(self._listeners.get(event, [])):
            callback(payload)


class _FakeContext(_FakeEmitter):
    def __init__(self):
        super().__init__()
        self.pages = []


class _FakePage(_FakeEmitter):
    def __init__(self, context, url="https://example.test/"):
        super().__init__()
        self.context = context
        self.url = url
        self.waits = []
        context.pages.append(self)

    def wait_for_timeout(self, ms):
        self.waits.append(ms)

    def expect_event(self, event, *, predicate=None, timeout=None):
        page = self

        class _EventWaiter:
            def __init__(self):
                self.value = None

            def _capture(self, payload):
                if self.value is None and (predicate is None or predicate(payload)):
                    self.value = payload

            def __enter__(self):
                page.on(event, self._capture)
                return self

            def __exit__(self, exc_type, exc, tb):
                page.remove_listener(event, self._capture)
                if exc_type is None and self.value is None:
                    raise TimeoutError(f"Timed out waiting for {event}")
                return False

        return _EventWaiter()


@pytest.mark.parametrize("failure,transient", [
    ("net::ERR_FAILED", True),
    ("net::ERR_CONNECTION_RESET", True),
    ("net::ERR_BLOCKED_BY_CLIENT", False),
])
def test_submit_live_ai_handles_requestfailed_fast_and_preserves_non_transient_errors(
    failure, transient
):
    context = _FakeContext()
    page = _FakePage(context)
    collector = BrowserFailureCollector()
    collector.monitor_context(context, label="admin")
    user = SimpleNamespace(page=page)
    results, entries = _results()
    path = "/categories/create"
    url = f"https://example.test{path}"

    def submit():
        req = SimpleNamespace(
            method="POST", url=url, failure=failure, response=lambda: None
        )
        page.emit("request", req)
        page.emit("requestfailed", req)
        page.emit(
            "console",
            SimpleNamespace(
                type="error",
                text=f"Failed to load resource: {failure}",
                location={"url": url, "lineNumber": 0},
            ),
        )

    fallback_called = []

    def fallback():
        fallback_called.append(True)
        return SimpleNamespace(ok=True, status=200)

    if transient:
        response = live_ai.submit_live_ai(
            user,
            path=path,
            submit=submit,
            results=results,
            browser_failures=collector,
            fallback=fallback,
            timeout=660_000,
        )
        assert response.ok is True
        assert fallback_called == [True]
        assert page.waits == [200]
        assert any(
            name == "provider_response" and value == {"status": "requestfailed", "failure": failure}
            for name, value in entries
        )
        collector.assert_clean()
    else:
        with pytest.raises(AssertionError, match="unexpected transport error"):
            live_ai.submit_live_ai(
                user,
                path=path,
                submit=submit,
                results=results,
                browser_failures=collector,
                fallback=fallback,
                timeout=660_000,
            )
        assert not fallback_called
        with pytest.raises(AssertionError, match="Unexpected browser failures"):
            collector.assert_clean()


def test_worker_provider_outage_circuit_breaker_opens_resets_and_short_circuits(monkeypatch):
    results, entries = _results()

    # One timeout does not trip the threshold; a live success resets the streak.
    assert live_ai.run_live_ai(
        lambda _n: (_ for _ in ()).throw(live_ai.ProviderTimeoutBlocked("timeout 1")),
        results=results,
        fallback=lambda: "fallback-1",
        short_circuit_fallback=lambda: pytest.fail("Circuit should still be closed"),
    ) == "fallback-1"
    assert live_ai.provider_outage_circuit_open() is False

    assert live_ai.run_live_ai(
        lambda _n: "live-ok",
        results=results,
        fallback=lambda: pytest.fail("Live succeeded"),
        short_circuit_fallback=lambda: pytest.fail("Circuit should still be closed"),
    ) == "live-ok"
    assert live_ai.provider_outage_circuit_open() is False

    # Two consecutive timeouts open the circuit breaker.
    for idx in range(live_ai.LIVE_AI_WORKER_OUTAGE_THRESHOLD):
        assert live_ai.run_live_ai(
            lambda _n, idx=idx: (_ for _ in ()).throw(
                live_ai.ProviderTimeoutBlocked(f"consecutive timeout {idx + 1}")
            ),
            results=results,
            fallback=lambda idx=idx: f"timeout-fallback-{idx + 1}",
        ) == f"timeout-fallback-{idx + 1}"
    assert live_ai.provider_outage_circuit_open() is True

    # Opt-in callers short-circuit directly to their verified non-live fallback.
    attempts = []
    short_result = live_ai.run_live_ai(
        lambda n: attempts.append(n) or "should-not-run",
        results=results,
        fallback=lambda: pytest.fail("Should use short_circuit_fallback"),
        short_circuit_fallback=lambda: "short-circuited-verified",
    )
    assert short_result == "short-circuited-verified"
    assert attempts == []
    assert entries[-1][1]["attempts"] == 0
    assert entries[-1][1]["fallback_used"] is True
    assert entries[-1][1]["circuit_breaker_open"] is True
    assert "consecutive timeout 2" in entries[-1][1]["circuit_breaker_reason"]

    # A failing short-circuit fallback still fails hard.
    with pytest.raises(AssertionError, match="broken short-circuit"):
        live_ai.run_live_ai(
            lambda _n: pytest.fail("Should not call live"),
            results=results,
            fallback=lambda: None,
            short_circuit_fallback=lambda: (_ for _ in ()).throw(AssertionError("broken short-circuit")),
        )

    # Callers without short_circuit_fallback still probe live (e.g. credential checks).
    probe_attempts = []
    assert live_ai.run_live_ai(
        lambda n: probe_attempts.append(n) or "probe-ok",
        results=results,
        fallback=lambda: "fallback",
    ) == "probe-ok"
    assert probe_attempts == [1]
    assert live_ai.provider_outage_circuit_open() is False

    # Disabling CIRCUIT_BREAKER_ENABLED (used by forced quota-fallback fixtures)
    # isolates synthetic runs from both tripping and consulting the circuit.
    monkeypatch.setattr(live_ai, "CIRCUIT_BREAKER_ENABLED", False)
    for _ in range(live_ai.LIVE_AI_WORKER_OUTAGE_THRESHOLD + 1):
        live_ai.run_live_ai(
            lambda _n: (_ for _ in ()).throw(live_ai.ProviderTimeoutBlocked("synthetic")),
            results=results,
            fallback=lambda: "synthetic-fallback",
        )
    assert live_ai.provider_outage_circuit_open() is False
    monkeypatch.setattr(live_ai, "CIRCUIT_BREAKER_ENABLED", True)
    assert live_ai.provider_outage_circuit_open() is False


def test_circuit_breaker_report_and_autofill_fallbacks_require_open_circuit(monkeypatch):
    from lagniappe.core import mutations
    from lagniappe.core.tools.database import assets
    from lagniappe.core.tools.deferred_jobs import locks
    from lagniappe.core.tools.deferred_jobs.service import DeferredJobs

    _failed, queued_report = _jobs()
    proposal = {"summary": "Verified", "confidence": 1, "answer_html": "<p>Verified</p>", "actions": []}
    saved = []
    monkeypatch.setattr(live_ai.Entities, "save", saved.append)

    # Rejected while circuit is closed.
    with pytest.raises(AssertionError, match="open provider-outage circuit"):
        live_ai.inject_quota_fallback_checkpoint(
            queued_report, proposal, failed_job=None, allow_circuit_breaker=True
        )

    # Open the circuit via consecutive provider timeouts.
    results, _ = _results()
    for _ in range(live_ai.LIVE_AI_WORKER_OUTAGE_THRESHOLD):
        live_ai.run_live_ai(
            lambda _n: (_ for _ in ()).throw(live_ai.ProviderTimeoutBlocked("outage")),
            results=results,
            fallback=lambda: None,
        )
    assert live_ai.provider_outage_circuit_open() is True

    # Accepted on an unstarted queued report job when circuit is open.
    checkpoint = live_ai.inject_quota_fallback_checkpoint(
        queued_report, proposal, failed_job=None, allow_circuit_breaker=True
    )
    assert checkpoint["stage"] == "ready_to_apply"
    assert saved == [queued_report]

    # Still rejected if job already started or has a checkpoint.
    with pytest.raises(AssertionError, match="open provider-outage circuit"):
        live_ai.inject_quota_fallback_checkpoint(
            queued_report, proposal, failed_job=None, allow_circuit_breaker=True
        )

    # Autofill circuit-breaker fallback still runs full authorization and guards.
    schema = [{"id": "notes", "type": "textarea"}]
    _failed_af, af_job = _jobs()
    af_job.job_type = DeferredJobType.AUTOFILL.value
    af_job.inputs = {"target": {"kind": "task", "id": "task"}}
    af_job.parameters = {
        "snapshot": {"form": None, "generation": 0, "revision": "saved", "prompt": {"schema": schema}},
        "user_context": "Use evidence",
        "mode": "fill",
    }
    af_job.key = af_job.urlsafe_key
    af_job.db = {"status": af_job.status, "attempt": af_job.attempt}
    target = SimpleNamespace(
        key="task", db={"submission": "{}"}, form=None, generation=0,
        submission_schema=schema, autofill_revision="saved",
    )
    context = SimpleNamespace(input=lambda _name: target, actor=af_job.actor)
    authorized = []
    mutated = []
    adapter = SimpleNamespace(load=lambda value: value, authorize=lambda _c: authorized.append(True))
    monkeypatch.setattr(DeferredJobs, "adapter", lambda _kind: adapter)
    monkeypatch.setattr(DeferredJobs, "_context", lambda _job: context)
    monkeypatch.setattr(assets, "verify_direct_upload", lambda *a, **k: None)
    monkeypatch.setattr(locks, "deferred_job_lock_key", lambda _: "lock")
    monkeypatch.setattr(mutations, "plan_root", lambda entity, **kwargs: entity)
    monkeypatch.setattr(mutations, "execute_mutation", lambda plan, **kwargs: mutated.append(plan))

    af_checkpoint = live_ai.prepare_autofill_fallback(
        af_job, {"notes": "Grounded"}, failed_job=None, allow_circuit_breaker=True
    )
    assert af_checkpoint["submission"] == {"notes": "Grounded"}
    assert authorized == [True]
    assert mutated == [af_job]
