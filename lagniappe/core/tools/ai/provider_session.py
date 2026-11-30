"""Generation-owned asynchronous streaming requests behind the synchronous planner."""

import asyncio
from collections.abc import Awaitable, Sequence
from contextlib import suppress
from contextvars import ContextVar
import inspect
import time
from typing import TYPE_CHECKING, TypedDict, Unpack

if TYPE_CHECKING:
    from lagniappe.core.tools.deferred_jobs.control import DeferredExecutionControl

from google import genai
from google.genai import types

from lagniappe import CONFIG

from .observability import current_observer
from .provider_policy import (
    PROVIDER_STREAM_READ_ERROR,
    PROVIDER_STREAM_TIMEOUT_ERROR,
    is_provider_quota_error,
    is_provider_transient_error,
    retry_http_options,
)


class ContentRequest(TypedDict):
    """Exactly the request fields shared by sync and cancellable generation."""

    model: str
    contents: types.ContentListUnionDict
    config: types.GenerateContentConfig


current_session: ContextVar[ProviderSession | None] = ContextVar("ai_provider_session", default=None)
MIN_PROVIDER_RETRY_SECONDS = 30
STREAM_FIRST_CHUNK_TIMEOUT_SECONDS = 180
STREAM_IDLE_TIMEOUT_SECONDS = 90
PER_TURN_PROVIDER_TIMEOUT_MS = 240 * 1000
CLAIM_POLL_INTERVAL_SECONDS = 3
_PRIORITY_TIER_HEADERS = {
    "X-Vertex-AI-LLM-Request-Type": "shared",
    "X-Vertex-AI-LLM-Shared-Request-Type": "priority",
}
_NON_TEXT_PART_FIELDS = (
    "code_execution_result",
    "executable_code",
    "file_data",
    "function_call",
    "function_response",
    "inline_data",
    "tool_call",
    "tool_response",
)


def _is_plain_text_part(part: types.Part) -> bool:
    return part.text is not None and all(
        getattr(part, field, None) is None for field in _NON_TEXT_PART_FIELDS
    )


def _append_merged_part(parts: list[types.Part], part: types.Part) -> None:
    if parts and _is_plain_text_part(parts[-1]) and _is_plain_text_part(part):
        previous = parts[-1]
        if bool(previous.thought) == bool(part.thought) and not (
            previous.thought_signature is not None
            and part.thought_signature is not None
            and previous.thought_signature != part.thought_signature
        ):
            parts[-1] = previous.model_copy(
                update={
                    "text": (previous.text or "") + (part.text or ""),
                    "thought_signature": (
                        previous.thought_signature
                        if previous.thought_signature is not None
                        else part.thought_signature
                    ),
                }
            )
            return
    parts.append(part)


def _merge_stream_chunks(
    chunks: Sequence[types.GenerateContentResponse],
) -> types.GenerateContentResponse:
    """Reassemble streamed response chunks into one complete GenerateContentResponse."""
    if not chunks:
        raise PROVIDER_STREAM_READ_ERROR("Provider stream ended without response chunks.")

    merged_parts: list[types.Part] = []
    role = "model"
    saw_candidate = False
    finish_reason = None
    finish_message = None
    safety_ratings = None
    citation_metadata = None
    grounding_metadata = None
    usage_metadata = None
    model_version = None
    response_id = None
    prompt_feedback = None
    create_time = None

    for chunk in chunks:
        if chunk.usage_metadata is not None:
            usage_metadata = chunk.usage_metadata
        if chunk.model_version is not None:
            model_version = chunk.model_version
        if chunk.response_id is not None:
            response_id = chunk.response_id
        if chunk.prompt_feedback is not None:
            prompt_feedback = chunk.prompt_feedback
        if create_time is None and chunk.create_time is not None:
            create_time = chunk.create_time

        if not chunk.candidates:
            continue
        saw_candidate = True
        candidate = chunk.candidates[0]
        if candidate.finish_reason is not None:
            finish_reason = candidate.finish_reason
        if candidate.finish_message is not None:
            finish_message = candidate.finish_message
        if candidate.safety_ratings is not None:
            safety_ratings = candidate.safety_ratings
        if candidate.citation_metadata is not None:
            citation_metadata = candidate.citation_metadata
        if candidate.grounding_metadata is not None:
            grounding_metadata = candidate.grounding_metadata
        if candidate.content is not None:
            if candidate.content.role:
                role = candidate.content.role
            for part in candidate.content.parts or ():
                _append_merged_part(merged_parts, part)

    has_function_calls = any(part.function_call is not None for part in merged_parts)
    if not saw_candidate and prompt_feedback is None:
        raise PROVIDER_STREAM_READ_ERROR("Provider stream ended without a candidate.")
    if saw_candidate and finish_reason is None and not has_function_calls and prompt_feedback is None:
        raise PROVIDER_STREAM_READ_ERROR("Provider stream ended before finish_reason.")

    candidates: list[types.Candidate] | None = None
    if saw_candidate:
        content = types.Content(role=role, parts=merged_parts) if merged_parts else None
        candidates = [
            types.Candidate(
                index=0,
                content=content,
                finish_reason=finish_reason,
                finish_message=finish_message,
                safety_ratings=safety_ratings,
                citation_metadata=citation_metadata,
                grounding_metadata=grounding_metadata,
            )
        ]

    return types.GenerateContentResponse(
        candidates=candidates,
        create_time=create_time,
        model_version=model_version,
        prompt_feedback=prompt_feedback,
        response_id=response_id,
        usage_metadata=usage_metadata,
    )


def _chunk_has_output_text(chunk: types.GenerateContentResponse) -> bool:
    for candidate in getattr(chunk, "candidates", None) or ():
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or ():
            text = getattr(part, "text", None)
            if isinstance(text, str) and text.strip() and not getattr(part, "thought", False):
                return True
    return False


class ProviderSession:
    """Own the client and loop; never leave a blocked request in a worker thread."""

    def __init__(self, control: DeferredExecutionControl) -> None:
        self.control = control
        self.runner = asyncio.Runner()
        self.client: genai.Client | None = None

    def request(self, **kwargs: Unpack[ContentRequest]) -> types.GenerateContentResponse:
        return self.runner.run(self._request(kwargs))

    def _ensure_client(self) -> genai.Client:
        if self.client is None:
            self.client = genai.Client(
                project=CONFIG.GOOGLE_CLOUD_PROJECT,
                location=CONFIG.AI_LOCATION,
                vertexai=True,
                credentials=CONFIG.google_credentials,
                http_options=types.HttpOptions(
                    api_version="v1",
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        return self.client

    async def _reset_client(self) -> None:
        client = self.client
        self.client = None
        if client is None:
            return
        try:
            with suppress(Exception):
                await asyncio.wait_for(client.aio.aclose(), timeout=2)
        finally:
            with suppress(Exception):
                client.close()

    async def _await_with_control[T](
        self,
        awaitable: Awaitable[T],
        *,
        idle_deadline: float,
        next_claim_check: list[float | None],
    ) -> T:
        async def _resolve() -> T:
            return await awaitable

        task = asyncio.create_task(_resolve())
        try:
            while not task.done():
                now = time.monotonic()
                until_idle = idle_deadline - now
                if until_idle <= 0:
                    raise PROVIDER_STREAM_TIMEOUT_ERROR(
                        "Provider stream timed out waiting for the next chunk."
                    )
                if next_claim_check[0] is None:
                    until_claim = float(CLAIM_POLL_INTERVAL_SECONDS)
                    next_claim_check[0] = now + CLAIM_POLL_INTERVAL_SECONDS
                else:
                    until_claim = max(next_claim_check[0] - now, 0.0)
                timeout = min(
                    until_claim,
                    self.control.remaining_seconds,
                    until_idle,
                )
                done, _ = await asyncio.wait({task}, timeout=max(timeout, 0))
                if (
                    not done
                    or self.control.remaining_seconds <= 0
                    or (
                        next_claim_check[0] is not None
                        and time.monotonic() >= next_claim_check[0]
                    )
                ):
                    self.control.ensure_active()
                    next_claim_check[0] = (
                        None if not done else time.monotonic() + CLAIM_POLL_INTERVAL_SECONDS
                    )
            return task.result()
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _stream_once(
        self,
        client: genai.Client,
        kwargs: ContentRequest,
        config: types.GenerateContentConfig,
    ) -> types.GenerateContentResponse:
        turn_deadline = time.monotonic() + PER_TURN_PROVIDER_TIMEOUT_MS / 1000
        next_claim_check: list[float | None] = [None]
        stream = await self._await_with_control(
            client.aio.models.generate_content_stream(
                model=kwargs["model"],
                contents=kwargs["contents"],
                config=config,
            ),
            idle_deadline=min(
                turn_deadline,
                time.monotonic() + STREAM_FIRST_CHUNK_TIMEOUT_SECONDS,
            ),
            next_claim_check=next_claim_check,
        )
        chunks: list[types.GenerateContentResponse] = []
        output_reported = False
        try:
            iterator = stream.__aiter__()
            while True:
                idle_timeout = (
                    STREAM_IDLE_TIMEOUT_SECONDS
                    if chunks
                    else STREAM_FIRST_CHUNK_TIMEOUT_SECONDS
                )
                idle_deadline = min(
                    turn_deadline,
                    time.monotonic() + idle_timeout,
                )
                try:
                    chunk = await self._await_with_control(
                        iterator.__anext__(),
                        idle_deadline=idle_deadline,
                        next_claim_check=next_claim_check,
                    )
                except StopAsyncIteration:
                    break
                chunks.append(chunk)
                if not output_reported and _chunk_has_output_text(chunk):
                    output_reported = True
                    on_output = getattr(self.control, "on_provider_output", None)
                    if callable(on_output) and on_output():
                        next_claim_check[0] = (
                            time.monotonic() + CLAIM_POLL_INTERVAL_SECONDS
                        )
        finally:
            aclose = getattr(stream, "aclose", None)
            if callable(aclose):
                with suppress(Exception):
                    close_result = aclose()
                    if inspect.isawaitable(close_result):
                        await asyncio.wait_for(close_result, timeout=2)
        return _merge_stream_chunks(chunks)

    async def _request(self, kwargs: ContentRequest) -> types.GenerateContentResponse:
        self.control.ensure_active()
        escalated_to_priority = False
        while True:
            client = self._ensure_client()
            config = kwargs["config"].model_copy(deep=True)
            headers = getattr(getattr(config, "http_options", None), "headers", None)
            if escalated_to_priority and not headers:
                headers = _PRIORITY_TIER_HEADERS
            config.http_options = retry_http_options(attempts=1, headers=headers)
            config.http_options.timeout = min(
                PER_TURN_PROVIDER_TIMEOUT_MS,
                max(1, int(self.control.remaining_seconds * 1000)),
            )
            try:
                return await self._stream_once(client, kwargs, config)
            except Exception as error:
                self.control.ensure_active()
                if (
                    not is_provider_transient_error(error)
                    or self.control.remaining_seconds < MIN_PROVIDER_RETRY_SECONDS
                    or not self.control.claim_provider_retry()
                ):
                    raise
                observer = current_observer()
                if observer is not None:
                    stage = observer.summary.active_provider_stage
                    if is_provider_quota_error(error):
                        observer.provider_error(error, stage, quota=True)
                    observer.request(stage)
                escalated_to_priority = True
                await self._reset_client()

    def close(self) -> None:
        try:
            if self.client is not None:
                try:
                    self.runner.run(self._close_client())
                finally:
                    self.client.close()
        finally:
            self.runner.close()

    async def _close_client(self) -> None:
        if self.client is not None:
            await asyncio.wait_for(self.client.aio.aclose(), timeout=2)
