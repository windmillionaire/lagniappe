"""Cancellable streaming provider calls use one loop and the current conversation."""

import asyncio
from datetime import datetime, timedelta, UTC
import json
from types import SimpleNamespace
from unittest.mock import Mock

from google.genai import errors as genai_errors
from google.genai import types
import httpx
import pytest

from lagniappe.core.tools.ai import core, observability, provider_session
from lagniappe.core.tools.ai.prompt import Prompt
from lagniappe.core.tools.deferred_jobs import control as control_module
from lagniappe.core.tools.deferred_jobs.control import DeferredExecutionControl
from lagniappe.core.tools.deferred_jobs.errors import (
    DeferredJobClaimLostError,
    DeferredJobDeadlineError,
    DeferredJobInfrastructureError,
)


def _chunk(
    text: str | None = None,
    *,
    finish_reason: types.FinishReason | None = None,
    thought: bool | None = None,
    thought_signature: bytes | None = None,
    function_call: types.FunctionCall | None = None,
    usage_metadata: types.GenerateContentResponseUsageMetadata | None = None,
    grounding_metadata: types.GroundingMetadata | None = None,
) -> types.GenerateContentResponse:
    parts = []
    if text is not None or thought_signature is not None:
        parts.append(
            types.Part(
                text=text,
                thought=thought,
                thought_signature=thought_signature,
            )
        )
    if function_call is not None:
        parts.append(types.Part(function_call=function_call))
    content = types.Content(role="model", parts=parts) if parts else None
    candidate = types.Candidate(
        index=0,
        content=content,
        finish_reason=finish_reason,
        grounding_metadata=grounding_metadata,
    )
    return types.GenerateContentResponse(
        candidates=[candidate],
        usage_metadata=usage_metadata,
    )


def _stream_from(*chunks: types.GenerateContentResponse):
    async def _gen():
        for chunk in chunks:
            yield chunk

    return _gen()


@pytest.fixture(autouse=True)
def provider_config(monkeypatch):
    """Mocked provider calls do not discover real workstation/cloud credentials."""
    monkeypatch.setattr(
        provider_session,
        "CONFIG",
        SimpleNamespace(
            GOOGLE_CLOUD_PROJECT="unit-project",
            AI_LOCATION="global",
            google_credentials=object(),
        ),
    )


def test_blocked_request_is_cancelled_and_closed(monkeypatch):
    events = []
    active = [True]

    async def generate_stream(**kwargs):
        async def _gen():
            active[0] = False
            try:
                await asyncio.Event().wait()
                yield _chunk("never")
            finally:
                events.append("cancelled")

        return _gen()

    async def close():
        events.append("closed")

    def ensure():
        if not active[0]:
            raise DeferredJobClaimLostError("cancelled")

    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content_stream=generate_stream),
            aclose=close,
        ),
        close=lambda: events.append("sync_closed"),
    )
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

    async def generate_stream(**_kwargs):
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
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content_stream=generate_stream),
            aclose=close,
        ),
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

    async def generate_stream(**kwargs):
        calls.append(kwargs)
        if len(calls) != 2:
            raise httpx.ReadTimeout("blocked")
        return _stream_from(_chunk("proposal", finish_reason=types.FinishReason.STOP))

    async def close():
        pass

    def claim_retry():
        retries.append(True)
        return len(retries) == 1

    def make_client(**kwargs):
        created.append(kwargs)
        return SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(generate_content_stream=generate_stream),
                aclose=close,
            ),
            close=lambda: None,
        )

    monkeypatch.setattr(provider_session.genai, "Client", make_client)
    control = SimpleNamespace(
        ensure_active=lambda: None,
        remaining_seconds=60,
        claim_provider_retry=claim_retry,
    )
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
        response = session.request(model="fake", contents=contents, config=config)
        assert response.text == "proposal"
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
    calls = []
    retries = []

    async def generate_stream(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise genai_errors.ClientError(
                429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}}
            )
        return _stream_from(_chunk("ok", finish_reason=types.FinishReason.STOP))

    async def close():
        pass

    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content_stream=generate_stream),
            aclose=close,
        ),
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
        response = session.request(model="fake", contents=[], config=types.GenerateContentConfig())
        assert response.text == "ok"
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

    async def generate_stream(**kwargs):
        calls.append(kwargs)
        raise httpx.ReadTimeout("provider timed out")

    async def close():
        pass

    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content_stream=generate_stream),
            aclose=close,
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


def test_stream_merges_split_json_thoughts_signatures_tools_and_metadata(monkeypatch):
    usage_partial = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=100, candidates_token_count=5, total_token_count=105
    )
    usage_final = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=100,
        cached_content_token_count=40,
        candidates_token_count=25,
        thoughts_token_count=50,
        total_token_count=175,
    )
    grounding = types.GroundingMetadata(web_search_queries=["civic service interval"])
    chunks = [
        _chunk("thinking step 1 ", thought=True),
        _chunk("step 2", thought=True, thought_signature=b"thought-sig"),
        _chunk('{"sum', usage_metadata=usage_partial),
        _chunk('mary": "Filed 2', thought_signature=b"text-sig"),
        _chunk(
            ' receipts"}',
            finish_reason=types.FinishReason.STOP,
            usage_metadata=usage_final,
            grounding_metadata=grounding,
        ),
    ]

    async def generate_stream(**_kwargs):
        return _stream_from(*chunks)

    async def close():
        pass

    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content_stream=generate_stream),
            aclose=close,
        ),
        close=lambda: None,
    )
    monkeypatch.setattr(provider_session.genai, "Client", lambda **kwargs: client)
    control = SimpleNamespace(ensure_active=lambda: None, remaining_seconds=120)
    session = provider_session.ProviderSession(control)
    try:
        merged = session.request(model="fake", contents=[], config=types.GenerateContentConfig())
    finally:
        session.close()

    parts = merged.candidates[0].content.parts
    assert len(parts) == 2
    assert parts[0].thought is True
    assert parts[0].text == "thinking step 1 step 2"
    assert parts[0].thought_signature == b"thought-sig"
    assert not parts[1].thought
    assert parts[1].thought_signature == b"text-sig"
    assert json.loads(parts[1].text) == {"summary": "Filed 2 receipts"}
    assert core.GenAI._extract_text(merged, "JSON") == {"summary": "Filed 2 receipts"}
    assert merged.candidates[0].finish_reason == types.FinishReason.STOP
    assert merged.candidates[0].grounding_metadata == grounding
    assert merged.usage_metadata == usage_final

    # Function calls and their signatures stay intact in order.
    tool_chunks = [
        types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    index=0,
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part(
                                function_call=types.FunctionCall(
                                    name="search_entities", args={"query": "civic"}
                                ),
                                thought_signature=b"call-sig",
                            )
                        ],
                    ),
                )
            ]
        ),
        _chunk(
            function_call=types.FunctionCall(name="get_schema", args={"entity": "hash:abc"}),
            finish_reason=types.FinishReason.STOP,
        ),
    ]
    tool_merged = provider_session._merge_stream_chunks(tool_chunks)
    assert [call.name for call in tool_merged.function_calls] == ["search_entities", "get_schema"]
    assert tool_merged.candidates[0].content.parts[0].thought_signature == b"call-sig"


def test_truncated_or_idle_stream_retries_on_priority(monkeypatch):
    attempts = []
    retries = []

    async def generate_stream(**kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            # Truncated stream: yields partial JSON with no finish_reason.
            return _stream_from(_chunk('{"partial":'))
        return _stream_from(
            _chunk('{"complete": true}', finish_reason=types.FinishReason.STOP)
        )

    async def close():
        pass

    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content_stream=generate_stream),
            aclose=close,
        ),
        close=lambda: None,
    )
    monkeypatch.setattr(provider_session.genai, "Client", lambda **kwargs: client)
    control = SimpleNamespace(
        ensure_active=lambda: None,
        remaining_seconds=120,
        claim_provider_retry=lambda: (retries.append(True), len(retries) == 1)[1],
    )
    session = provider_session.ProviderSession(control)
    try:
        merged = session.request(model="fake", contents=[], config=types.GenerateContentConfig())
    finally:
        session.close()

    assert len(attempts) == 2
    assert attempts[1]["config"].http_options.headers == provider_session._PRIORITY_TIER_HEADERS
    assert core.GenAI._extract_text(merged, "JSON") == {"complete": True}

    # Silent stream waiting for chunk #1 uses the longer first-chunk timeout,
    # while mid-stream stalls after chunk #1 fail at the shorter idle timeout.
    idle_attempts = []
    idle_retries = []
    monkeypatch.setattr(provider_session, "STREAM_FIRST_CHUNK_TIMEOUT_SECONDS", 0.08)
    monkeypatch.setattr(provider_session, "STREAM_IDLE_TIMEOUT_SECONDS", 0.02)

    async def stalled_then_ok(**kwargs):
        idle_attempts.append(kwargs)
        if len(idle_attempts) == 1:
            async def _stalled_mid_stream():
                # First chunk arrives after STREAM_IDLE_TIMEOUT_SECONDS (0.04s > 0.02s)
                # but within STREAM_FIRST_CHUNK_TIMEOUT_SECONDS (0.08s), then stalls.
                await asyncio.sleep(0.04)
                yield _chunk("first")
                await asyncio.sleep(5)
                yield _chunk("late")

            return _stalled_mid_stream()
        return _stream_from(_chunk("recovered", finish_reason=types.FinishReason.STOP))

    idle_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content_stream=stalled_then_ok),
            aclose=close,
        ),
        close=lambda: None,
    )
    monkeypatch.setattr(provider_session.genai, "Client", lambda **kwargs: idle_client)
    idle_control = SimpleNamespace(
        ensure_active=lambda: None,
        remaining_seconds=120,
        claim_provider_retry=lambda: (idle_retries.append(True), len(idle_retries) == 1)[1],
    )
    idle_session = provider_session.ProviderSession(idle_control)
    try:
        recovered = idle_session.request(
            model="fake", contents=[], config=types.GenerateContentConfig()
        )
    finally:
        idle_session.close()

    assert len(idle_attempts) == 2
    assert recovered.text == "recovered"


def test_stream_throttles_claim_checks_and_advances_tool_phase_on_output(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(provider_session.time, "monotonic", lambda: clock[0])
    now = [datetime(2026, 9, 19, tzinfo=UTC)]
    monkeypatch.setattr(control_module, "_utc", lambda: now[0])

    phases = []
    activity_reads = Mock(return_value=True)
    control = DeferredExecutionControl(
        deadline_at=now[0] + timedelta(seconds=120),
        active_check=activity_reads,
        progress_callback=lambda progress: phases.append(progress["phase"]),
    )
    control.before_provider("tool")
    assert phases == ["using_tools"]
    reads_before_stream = activity_reads.call_count

    async def generate_stream(**_kwargs):
        async def _gen():
            # Thought-only chunks and function-call-free thinking do not flip the phase.
            for idx in range(15):
                clock[0] += 0.1
                yield _chunk(f"thinking-{idx}", thought=True)
            # First non-thought output text flips using_tools -> finalizing once.
            for idx in range(25):
                clock[0] += 0.1
                yield _chunk(
                    f"part-{idx}",
                    finish_reason=types.FinishReason.STOP if idx == 24 else None,
                )

        return _gen()

    async def close():
        pass

    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content_stream=generate_stream),
            aclose=close,
        ),
        close=lambda: None,
    )
    monkeypatch.setattr(provider_session.genai, "Client", lambda **_kwargs: client)
    session = provider_session.ProviderSession(control)
    try:
        merged = session.request(
            model="fake", contents=[], config=types.GenerateContentConfig()
        )
    finally:
        session.close()

    assert merged.text is not None
    assert phases == ["using_tools", "finalizing"]
    # 40 chunks over 4.0s with CLAIM_POLL_INTERVAL_SECONDS=3:
    # 1 initial check + 1 phase-transition check + 0-1 interval check (far below 40).
    stream_reads = activity_reads.call_count - reads_before_stream
    assert stream_reads <= 4

    # During initial (generating) or held summarizing phases, streamed output leaves the phase alone.
    initial_phases = []
    initial_control = DeferredExecutionControl(
        deadline_at=now[0] + timedelta(seconds=120),
        active_check=lambda: True,
        progress_callback=lambda progress: initial_phases.append(progress["phase"]),
    )
    initial_control.before_provider("initial")
    assert initial_control.on_provider_output() is False
    assert initial_phases == ["generating"]

    with initial_control.hold_phase("summarizing"):
        assert initial_control.on_provider_output() is False
    assert initial_phases == ["generating", "summarizing"]
