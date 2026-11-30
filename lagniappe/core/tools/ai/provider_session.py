"""Generation-owned asynchronous requests behind the synchronous planner."""

import asyncio
from contextlib import suppress
from contextvars import ContextVar
from typing import TYPE_CHECKING, TypedDict, Unpack

if TYPE_CHECKING:
    from lagniappe.core.tools.deferred_jobs.control import DeferredExecutionControl

from google import genai
from google.genai import types

from config.ai_models import AI_REQUEST_TIMEOUT_MS
from lagniappe import CONFIG

from .observability import current_observer
from .provider_policy import (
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
PER_TURN_PROVIDER_TIMEOUT_MS = AI_REQUEST_TIMEOUT_MS
CLAIM_POLL_INTERVAL_SECONDS = 3
_PRIORITY_TIER_HEADERS = {
    "X-Vertex-AI-LLM-Request-Type": "shared",
    "X-Vertex-AI-LLM-Shared-Request-Type": "priority",
}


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
            task = asyncio.create_task(client.aio.models.generate_content(
                model=kwargs["model"], contents=kwargs["contents"], config=config,
            ))
            try:
                while not task.done():
                    await asyncio.wait(
                        {task},
                        timeout=min(CLAIM_POLL_INTERVAL_SECONDS, self.control.remaining_seconds),
                    )
                    self.control.ensure_active()
                return task.result()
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
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)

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
