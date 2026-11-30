"""Cancellable provider calls use one loop and the current conversation."""
import asyncio
from datetime import datetime, timedelta, UTC
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from google.genai import types

from lagniappe.core.tools.ai import provider_session
from lagniappe.core.tools.deferred_jobs import control as control_module
from lagniappe.core.tools.deferred_jobs.control import DeferredExecutionControl
from lagniappe.core.tools.deferred_jobs.errors import (
    DeferredJobClaimLostError,
    DeferredJobDeadlineError,
    DeferredJobInfrastructureError,
)


@pytest.fixture(autouse=True)
def provider_config(monkeypatch):
    """Mocked provider calls do not discover real workstation/cloud credentials."""
    monkeypatch.setattr(provider_session, "CONFIG", SimpleNamespace(
        GOOGLE_CLOUD_PROJECT="unit-project",
        AI_LOCATION="global",
        google_credentials=object(),
    ))


def test_blocked_request_is_cancelled_and_closed(monkeypatch):
    events = []
    active = [True]

    async def generate(**kwargs):
        active[0] = False
        try:
            await asyncio.Event().wait()
        finally:
            events.append("cancelled")

    async def close():
        events.append("closed")

    def ensure():
        if not active[0]:
            raise DeferredJobClaimLostError("cancelled")

    client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate), aclose=close), close=lambda: events.append("sync_closed"))
    monkeypatch.setattr(provider_session.genai, "Client", lambda **kwargs: client)
    control = SimpleNamespace(ensure_active=ensure, remaining_seconds=0.001)
    session = provider_session.ProviderSession(control)
    try:
        with pytest.raises(DeferredJobClaimLostError):
            session.request(model="fake", contents=[], config=types.GenerateContentConfig())
    finally:
        session.close()
    assert events == ["cancelled", "closed", "sync_closed"]


@pytest.mark.parametrize(
    "stop, expected_error",
    [
        ("cancelled", DeferredJobClaimLostError),
        ("deadline", DeferredJobDeadlineError),
        ("heartbeat-error", DeferredJobInfrastructureError),
    ],
)
def test_execution_control_stops_blocked_provider_at_next_check(monkeypatch, stop, expected_error):
    now = [datetime(2026, 9, 19, tzinfo=UTC)]
    monkeypatch.setattr(control_module, "_utc", lambda: now[0])
    owned = [True]
    activity_reads = Mock(side_effect=lambda: owned[0])
    control = DeferredExecutionControl(
        deadline_at=now[0] + timedelta(seconds=1 if stop == "deadline" else 60),
        active_check=activity_reads,
        progress_callback=lambda _progress: None,
    )
    events = []

    async def generate(**_kwargs):
        if stop == "cancelled":
            owned[0] = False
        elif stop == "heartbeat-error":
            control.mark_background_error(RuntimeError("Heartbeat unavailable"))
        try:
            await asyncio.Event().wait()
        finally:
            events.append("cancelled")

    async def close():
        events.append("closed")

    client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate), aclose=close),
        close=lambda: events.append("sync_closed"),
    )
    monkeypatch.setattr(provider_session.genai, "Client", lambda **_kwargs: client)
    real_wait = asyncio.wait
    waits = []

    async def advance_poll(tasks, *, timeout):
        result = await real_wait(tasks, timeout=0)
        waits.append(timeout)
        now[0] += timedelta(seconds=timeout)
        return result

    monkeypatch.setattr(provider_session.asyncio, "wait", advance_poll)
    session = provider_session.ProviderSession(control)
    try:
        with pytest.raises(expected_error):
            session.request(model="fake", contents=[], config=types.GenerateContentConfig())
    finally:
        session.close()

    assert waits == [1 if stop == "deadline" else provider_session.CLAIM_POLL_INTERVAL_SECONDS]
    assert activity_reads.call_count == (2 if stop == "cancelled" else 1)
    assert events == ["cancelled", "closed", "sync_closed"]


@pytest.mark.parametrize("service_tier", [None, "priority", "flex"])
def test_transient_retry_preserves_request_and_uses_one_budget(monkeypatch, service_tier):
    calls = []
    retries = []
    created = []
    contents = ["existing conversation"]

    async def generate(**kwargs):
        calls.append(kwargs)
        if len(calls) != 2:
            raise httpx.ReadTimeout("blocked")
        return "proposal"

    async def close():
        pass

    def claim_retry():
        retries.append(True)
        return len(retries) == 1

    def make_client(**kwargs):
        created.append(kwargs)
        return SimpleNamespace(
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate), aclose=close),
            close=lambda: None,
        )

    monkeypatch.setattr(provider_session.genai, "Client", make_client)
    control = SimpleNamespace(ensure_active=lambda: None, remaining_seconds=60, claim_provider_retry=claim_retry)
    session = provider_session.ProviderSession(control)
    config = types.GenerateContentConfig()
    headers = None
    if service_tier:
        headers = {
            "X-Vertex-AI-LLM-Request-Type": "shared",
            "X-Vertex-AI-LLM-Shared-Request-Type": service_tier,
        }
        config.http_options = types.HttpOptions(headers=headers)
    original_config = config.model_dump()
    try:
        assert session.request(model="fake", contents=contents, config=config) == "proposal"
        with pytest.raises(httpx.ReadTimeout):
            session.request(model="fake", contents=contents, config=config)
    finally:
        session.close()
    assert len(calls) == 3
    assert len(created) == 2
    assert retries == [True, True]
    assert all(call["model"] == "fake" for call in calls)
    assert all(call["contents"] is contents for call in calls)
    assert all(call["config"].http_options.retry_options.attempts == 1 for call in calls)
    assert all(call["config"].http_options.timeout == 60000 for call in calls)
    expected_retry_headers = (
        provider_session._PRIORITY_TIER_HEADERS if service_tier is None else headers
    )
    assert calls[0]["config"].http_options.headers == headers
    assert calls[1]["config"].http_options.headers == expected_retry_headers
    assert calls[2]["config"].http_options.headers == headers
    assert config.model_dump() == original_config


def test_per_turn_timeout_is_capped_and_quota_retry_is_observed(monkeypatch):
    from google.genai import errors as genai_errors
    from lagniappe.core.tools.ai import observability
    from lagniappe.core.tools.ai.prompt import Prompt

    calls = []
    retries = []

    async def generate(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise genai_errors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}})
        return "ok"

    async def close():
        pass

    client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate), aclose=close),
        close=lambda: None,
    )
    monkeypatch.setattr(provider_session.genai, "Client", lambda **kwargs: client)
    monkeypatch.setattr(observability, "enabled", lambda *_a, **_k: True)
    monkeypatch.setattr(observability, "_write_summary", lambda *_a, **_k: None)
    observer = observability.GenerationObserver(Prompt("Plan", type="ai report"))
    token = observer.install()
    observer.request("tool")
    control = SimpleNamespace(
        ensure_active=lambda: None,
        remaining_seconds=540,
        claim_provider_retry=lambda: (retries.append(True), len(retries) == 1)[1],
    )
    session = provider_session.ProviderSession(control)
    try:
        assert session.request(model="fake", contents=[], config=types.GenerateContentConfig()) == "ok"
    finally:
        session.close()
        observer.reset(token)

    assert len(calls) == 2
    assert calls[0]["config"].http_options.timeout == provider_session.PER_TURN_PROVIDER_TIMEOUT_MS
    assert calls[1]["config"].http_options.headers == provider_session._PRIORITY_TIER_HEADERS
    assert observer.summary.provider_requests == 2
    assert observer.summary.surfaced_quota_stages == ["tool"]


def test_transient_error_does_not_retry_with_too_little_time(monkeypatch):
    calls = []
    claim_retry = Mock(return_value=True)

    async def generate(**kwargs):
        calls.append(kwargs)
        raise httpx.ReadTimeout("provider timed out")

    async def close():
        pass

    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=generate), aclose=close
        ),
        close=lambda: None,
    )
    monkeypatch.setattr(provider_session.genai, "Client", lambda **kwargs: client)
    control = SimpleNamespace(
        ensure_active=lambda: None,
        remaining_seconds=1,
        claim_provider_retry=claim_retry,
    )
    session = provider_session.ProviderSession(control)
    try:
        with pytest.raises(httpx.ReadTimeout, match="provider timed out"):
            session.request(model="fake", contents=[], config=types.GenerateContentConfig())
    finally:
        session.close()

    assert len(calls) == 1
    claim_retry.assert_not_called()
