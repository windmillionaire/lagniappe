"""Stateless Cloud Run MCP resource using request-scoped existing adapters."""

import asyncio
import base64
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import logging
import os
import re
import ssl
import time
from typing import TypedDict, Unpack, cast
from urllib.parse import urlsplit
import uuid

import httpx
from httpx._client import EventHook, UseClientDefault
from httpx._types import (
    AuthTypes, CertTypes, CookieTypes, HeaderTypes, ProxyTypes, QueryParamTypes, TimeoutTypes,
)
from mcp.server import Server
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError
from mcp_types import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    Tool,
    jsonrpc_message_adapter,
)
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from lagniappe_mcp import JsonObject, JsonValue, __version__
from lagniappe_mcp.adapter import (
    AdapterResult, LagniappeAdapter, _reject_private_model_data, validate_file_result,
)
from lagniappe_mcp.configuration import ConnectionConfig
from lagniappe_mcp.catalog import ToolDefinition
from lagniappe_mcp.errors import AdapterError, ConfigurationError
from lagniappe_mcp.files import (
    PrecomputedFileHash,
    _preflight_contract,
    _preflight_requested_count,
)
from .attachments import spool_attachments
from . import terminal_files
from lagniappe_mcp.schema import validate_value
from lagniappe_mcp.limits import (
    MAX_STRUCTURED_RESULT_BYTES,
    MAX_REQUEST_FRAME_BYTES,
    MAX_REQUEST_ID_BYTES,
    MCP_INSTRUCTIONS,
    UPLOAD_OPERATION_TIMEOUT_SECONDS,
)
from lagniappe_mcp.rest import (
    RESTClient,
    _finite_json_float,
    _reject_json_constant,
    _unique_json_object,
)
from lagniappe_mcp.presentation import _error_result, _success_result, _REQUEST_ID_TOKEN
from lagniappe_mcp.url_security import normalize_site_url, validate_api_url


LOGGER = logging.getLogger("lagniappe_mcp.hosted")
USER_TOKEN_HEADER = "X-Lagniappe-MCP-Token"
_ACCESS_TOKEN = re.compile(r"lgmo_a_[A-Za-z0-9_-]{43}")
_SCHEMES = [{"type": "oauth2", "scopes": []}]
_METADATA_PATH = "/.well-known/oauth-protected-resource"
_LOG_METHODS = {
    "initialize",
    "ping",
    "tools/list",
    "tools/call",
    "server/discover",
    "notifications/initialized",
    "notifications/cancelled",
}
_EXECUTE_CAPABLE_TOOLS = frozenset(
    {"submit_plan", "create_artifact", "update_artifact", "page_image"}
)


@dataclass(frozen=True)
class HostedConfig:
    issuer: str
    resource: str

    def __post_init__(self) -> None:
        for value in (self.issuer, self.resource):
            parsed = urlsplit(value)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.netloc != parsed.hostname
                or parsed.query
                or parsed.fragment
                or "?" in value
                or "#" in value
                or "\\" in value
                or any(ord(char) <= 32 for char in value)
            ):
                raise ConfigurationError(
                    "invalid_hosted_config",
                    "Hosted MCP requires exact canonical HTTPS URLs.",
                )
        if (
            urlsplit(self.issuer).path
            or urlsplit(self.resource).path != "/mcp"
            or self.origin == self.issuer
        ):
            raise ConfigurationError(
                "invalid_hosted_config",
                "Hosted MCP requires separate issuer and /mcp origins.",
            )

    @property
    def origin(self) -> str:
        return self.resource.removesuffix("/mcp")

    @property
    def audience(self) -> str:
        return self.issuer + "/api/v1"

    @property
    def challenge(self) -> str:
        return (
            f'Bearer resource_metadata="{self.origin}{_METADATA_PATH}"'
        )


class WorkloadIdentity:
    """Cache only this service's short-lived Google identity, never a user token."""

    def __init__(self, audience: str) -> None:
        self.audience = audience
        self._token: str | None = None
        self._until = 0.0
        self._lock = asyncio.Lock()

    async def token(self) -> str:
        async with self._lock:
            if self._token and time.monotonic() < self._until:
                return self._token
            try:
                async with httpx.AsyncClient(
                    trust_env=False, timeout=5, follow_redirects=False
                ) as client:
                    response = await client.get(
                        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity",
                        params={"audience": self.audience, "format": "full"},
                        headers={"Metadata-Flavor": "Google"},
                    )
                if (
                    response.status_code != 200
                    or len(response.content) > 8192
                    or response.headers.get("Metadata-Flavor") != "Google"
                ):
                    raise ValueError()
                token = response.text
                if not re.fullmatch(
                    r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token
                ):
                    raise ValueError()
                payload = json.loads(
                    base64.urlsafe_b64decode(token.split(".")[1] + "==")
                )
                # This decode only bounds cache lifetime. The main application
                # verifies Google's signature and every identity claim.
                seconds = min(300, int(payload["exp"]) - time.time() - 60)
                if seconds <= 0:
                    raise ValueError()
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                raise AdapterError(
                    "service_identity_unavailable",
                    "The remote connection is temporarily unavailable.",
                    retryable=True,
                    status=503,
                ) from None
            self._token, self._until = token, time.monotonic() + seconds
            return token


class _ClientOptions(TypedDict, total=False):
    """httpx client options that the envelope does not fix itself."""
    auth: AuthTypes | None
    params: QueryParamTypes | None
    headers: HeaderTypes | None
    cookies: CookieTypes | None
    verify: ssl.SSLContext | str | bool
    cert: CertTypes | None
    http1: bool
    http2: bool
    proxy: ProxyTypes | None
    mounts: Mapping[str, httpx.AsyncBaseTransport | None] | None
    timeout: TimeoutTypes
    limits: httpx.Limits
    max_redirects: int
    event_hooks: Mapping[str, list[EventHook]] | None
    base_url: httpx.URL | str
    transport: httpx.AsyncBaseTransport | None
    default_encoding: str | Callable[[bytes], str]


class _SharedTransport(httpx.AsyncBaseTransport):
    """Borrow an app-scoped connection pool without closing it per request."""

    def __init__(self, transport: httpx.AsyncBaseTransport) -> None:
        self._transport = transport

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        return None


class EnvelopeClient(httpx.AsyncClient):
    def __init__(
        self, config: ConnectionConfig, identity: WorkloadIdentity, **kwargs: Unpack[_ClientOptions],
    ) -> None:
        super().__init__(trust_env=False, follow_redirects=False, **kwargs)
        self.config = config
        self.identity = identity
        self.workload_token: str | None = None

    async def send(
        self, request: httpx.Request, *, stream: bool = False,
        auth: AuthTypes | UseClientDefault | None = httpx.USE_CLIENT_DEFAULT,
        follow_redirects: bool | UseClientDefault = httpx.USE_CLIENT_DEFAULT,
    ) -> httpx.Response:
        validate_api_url(
            self.config.authority,
            str(request.url),
            allow_contract_query=request.method == "GET",
        )
        self.workload_token = await self.identity.token()
        request.headers["Authorization"] = "Bearer " + self.workload_token
        request.headers[USER_TOKEN_HEADER] = self.config.api_key
        return await super().send(request, stream=stream, auth=auth, follow_redirects=follow_redirects)


class RequestREST(RESTClient):
    """Reuse the actor preflight within this HTTP request only."""

    actor_preflight: JsonObject | None = None
    api_json_calls = 0
    metadata_verified = False

    async def request_json(
        self, method: str, target: str, *, body: object = None,
        max_bytes: int = MAX_STRUCTURED_RESULT_BYTES,
        timeout_seconds: float | None = None,
    ) -> tuple[JsonValue, str | None]:
        if method == "GET" and target == "me" and self.actor_preflight is not None:
            return deepcopy(self.actor_preflight), None
        self.api_json_calls += 1
        return await super().request_json(
            method,
            target,
            body=body,
            max_bytes=max_bytes,
            timeout_seconds=timeout_seconds,
        )

    async def startup(self) -> tuple[JsonObject, JsonObject, JsonObject]:
        discovery, actor, catalog = await super().startup()
        if self.metadata_digest:
            documents = "\n".join(
                json.dumps(item, sort_keys=True, separators=(",", ":")) for item in (discovery, catalog)
            )
            # A rolling deploy can serve /me and /tools from different revisions.
            self.metadata_verified = sha256(documents.encode()).hexdigest() == self.metadata_digest
        return discovery, actor, catalog


@dataclass(frozen=True)
class _ToolMetadata:
    digest: str
    discovery: JsonObject
    tools: dict[str, ToolDefinition]
    published_json: str


@dataclass
class _MetadataCache:
    # One registry per live execute capability. No actors, grants or tool results.
    entries: dict[bool, _ToolMetadata] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def lookup(self, *, execute: bool, digest: str) -> _ToolMetadata | None:
        entry = self.entries.get(execute)
        return entry if entry is not None and entry.digest == digest else None

    def warm_entry(self) -> _ToolMetadata | None:
        return self.entries.get(False) or self.entries.get(True)

    def invalidate(self, digest: str | None = None) -> None:
        if digest is None:
            self.entries.clear()
            return
        for key in [k for k, v in self.entries.items() if v.digest == digest]:
            self.entries.pop(key, None)


class HostedAdapter(LagniappeAdapter):
    _remote_initialized = False
    metadata_cache: _MetadataCache | None = None
    _cached_digest: str | None = None
    _cached_published_json: str | None = None
    _preflight_skipped: bool = False

    def hydrate_from_cache(self, cached: _ToolMetadata) -> None:
        """Warm-path tool hydration for non-execute_plan tools; App Engine enforces auth."""
        self.discovery = cached.discovery
        self.tools = {
            name: tool
            for name, tool in cached.tools.items()
            if name != "execute_plan"
        }
        self._screen_metadata(
            self.config.api_key,
            published=cached.published_json,
        )
        self._cached_digest = cached.digest
        self._cached_published_json = cached.published_json
        self._preflight_skipped = True
        self._remote_initialized = True

    async def initialize(self) -> None:
        if self._remote_initialized:
            return
        rest = cast(RequestREST, self.rest)
        cache = self.metadata_cache
        digest = rest.metadata_digest
        if cache is None or not digest or self.actor is None:
            await self._load_tools()
        else:
            execute = cast(JsonObject, self.actor["capabilities"]).get("execute_plan") is True
            cached = cache.lookup(execute=execute, digest=digest)
            if cached is None:
                async with cache.lock:
                    cached = cache.lookup(execute=execute, digest=digest)
                    if cached is None:
                        await self._load_tools()
                        verified_digest = rest.metadata_digest
                        if (
                            rest.metadata_verified
                            and verified_digest
                            and self.discovery is not None
                        ):
                            published = self._published_metadata()
                            self._screen_metadata(
                                self.config.api_key,
                                getattr(rest.client, "workload_token", None),
                                published=published,
                            )
                            published_json = json.dumps(published, separators=(",", ":"))
                            for key in [
                                entry_key
                                for entry_key, entry in cache.entries.items()
                                if entry.digest != verified_digest
                            ]:
                                cache.entries.pop(key, None)
                            cache.entries[execute] = _ToolMetadata(
                                verified_digest,
                                self.discovery,
                                self.tools.copy(),
                                published_json,
                            )
            if cached is not None:
                self.discovery = cached.discovery
                self.tools = cached.tools.copy()
                self._screen_metadata(
                    self.config.api_key,
                    getattr(rest.client, "workload_token", None),
                    published=cached.published_json,
                )
        self._remote_initialized = True

    def _published_metadata(self) -> list[dict[str, object]]:
        return [
            tool.as_mcp_tool().model_dump(by_alias=True, exclude_none=True)
            for tool in self.tools.values()
        ]

    def _screen_metadata(
        self,
        *bearers: str | None,
        published: object | None = None,
    ) -> None:
        active_bearers = [bearer for bearer in bearers if bearer]
        if not active_bearers:
            return
        screened = self._published_metadata() if published is None else published
        for bearer in active_bearers:
            _reject_private_model_data(self.actor, bearer=bearer)
            _reject_private_model_data(screened, bearer=bearer)

    async def _load_tools(self) -> None:
        await super().initialize()
        proof = getattr(self.rest.client, "workload_token", None)
        if proof:
            self._screen_metadata(proof)
        local = self.tools.pop("upload_local_files")
        schema = deepcopy(local.input_schema)
        file_properties = cast(dict[str, dict[str, object]], schema["properties"])
        file_properties["files"]["items"] = {
            "type": "object",
            "required": ["download_url", "file_id"],
            "properties": {
                "download_url": {"type": "string", "minLength": 1, "maxLength": 8192},
                "file_id": {"type": "string", "minLength": 1, "maxLength": 256},
                "file_name": {"type": "string", "maxLength": 1024},
                "mime_type": {"type": "string", "maxLength": 256},
            },
            "additionalProperties": False,
        }
        self.tools["upload_files"] = replace(
            local,
            name="upload_files",
            input_schema=schema,
            description="Upload files attached to this ChatGPT conversation into the existing Plan, then finalize them. Reuse plan_id. Files are prepared for browser review and never applied automatically. If an attachment link expires, ask the user to reattach it.",
        )
        self.tools.update(
            {tool.name: tool for tool in terminal_files.tool_definitions(local)}
        )

    async def execute(self, name: str, arguments: object) -> AdapterResult:
        if name not in {"prepare_file_uploads", "finalize_file_uploads"}:
            return await super().execute(name, arguments)
        definition = self.tools[name]
        validate_value(definition.input_schema, arguments, phase="input")
        if name == "prepare_file_uploads":
            result = await terminal_files.prepare_uploads(
                self, cast(terminal_files.PrepareUploadArguments, arguments)
            )
            terminal_files.validate_manifest(result.value, bearer=self.config.api_key)
        else:
            result = await terminal_files.finalize_uploads(
                self, cast(terminal_files.FinalizeUploadArguments, arguments)
            )
            _reject_private_model_data(result.value, bearer=self.config.api_key)
        validate_value(definition.output_schema, result.value, phase="output")
        self._enforce_result_limits(result)
        return result

    async def _upload_files(
        self,
        arguments: dict[str, object],
        *,
        contract: Mapping[str, object] | None = None,
        precomputed_hashes: Mapping[str, PrecomputedFileHash] | None = None,
    ) -> AdapterResult:
        try:
            async with asyncio.timeout(UPLOAD_OPERATION_TIMEOUT_SECONDS):
                plan_id = cast(str, arguments["plan_id"])
                summary = (
                    contract
                    if contract is not None
                    else await self._load_contract(plan_id, view="summary")
                )
                _preflight_requested_count(summary, arguments["files"])
                max_file, max_total = _preflight_contract(summary, ())
                spooled_hashes: dict[str, PrecomputedFileHash] = (
                    dict(precomputed_hashes) if precomputed_hashes is not None else {}
                )
                async with spool_attachments(
                    cast(list[dict[str, str]], arguments["files"]),
                    max_file_bytes=max_file,
                    max_total_bytes=max_total,
                    hashes_out=spooled_hashes,
                ) as files:
                    return await super()._upload_files(
                        {"plan_id": arguments["plan_id"], "files": files},
                        contract=summary,
                        precomputed_hashes=spooled_hashes,
                    )
        except TimeoutError:
            raise AdapterError(
                "upload_timeout",
                "Attachment transfer exceeded the total upload deadline. Check the existing Plan before retrying.",
            ) from None


def create_app(
    config: HostedConfig, *,
    adapter_factory: Callable[[str], AbstractAsyncContextManager[HostedAdapter]] | None = None,
) -> Starlette:
    identity = WorkloadIdentity(config.audience)
    metadata_cache = _MetadataCache()
    upstream_transport = httpx.AsyncHTTPTransport(
        limits=httpx.Limits(
            max_connections=16,
            max_keepalive_connections=8,
            keepalive_expiry=25.0,
        )
    )

    @asynccontextmanager
    async def request_adapter(token: str) -> AsyncGenerator[HostedAdapter]:
        connection = ConnectionConfig(normalize_site_url(config.issuer), api_key=token)
        async with EnvelopeClient(
            connection, identity, transport=_SharedTransport(upstream_transport)
        ) as client:
            rest = RequestREST(connection, client=client)
            adapter = HostedAdapter(connection, rest=rest)
            try:
                yield adapter
            finally:
                await adapter.aclose()

    factory = adapter_factory or request_adapter

    async def list_tools(
        ctx: ServerRequestContext[dict[str, object], Request], _params: PaginatedRequestParams | None,
    ) -> ListToolsResult:
        assert ctx.request is not None
        adapter: HostedAdapter = ctx.request.state.mcp_adapter
        await adapter.initialize()
        tools = []
        for definition in adapter.listed_tools():
            tool = definition.as_mcp_tool(ctx.protocol_version)
            values = tool.model_dump(by_alias=True, exclude_none=True)
            values["_meta"] = {**values.get("_meta", {}), "securitySchemes": _SCHEMES}
            if definition.name == "upload_files":
                values["_meta"]["openai/fileParams"] = ["files"]
            tools.append(Tool(**values))
        return ListToolsResult(tools=tools, result_type="complete")

    async def call_tool(
        ctx: ServerRequestContext[dict[str, object], Request], params: CallToolRequestParams,
    ) -> CallToolResult:
        assert ctx.request is not None
        adapter: HostedAdapter = ctx.request.state.mcp_adapter
        try:
            await adapter.initialize()
            definition = adapter.tools.get(params.name)
            if definition is None:
                raise MCPError(
                    code=INVALID_PARAMS, message="Unknown Lagniappe MCP tool."
                )
            ctx.request.state.mcp_tool = params.name
            result = await adapter.execute(params.name, params.arguments)
            client = adapter.rest.client
            proof = getattr(client, "workload_token", None)
            if proof:
                if adapter._preflight_skipped and adapter._cached_published_json:
                    _reject_private_model_data(
                        adapter._cached_published_json, bearer=proof
                    )
                if params.name == "prepare_file_uploads":
                    terminal_files.validate_manifest(result.value, bearer=proof)
                elif params.name == "get_file":
                    validate_file_result(
                        result.value, arguments=params.arguments or {}, bearer=proof,
                    )
                else:
                    _reject_private_model_data(result.value, bearer=proof)
                _reject_private_model_data(
                    tuple(item.data for item in result.media), bearer=proof
                )
            if params.name == "upload_files":
                for item in (params.arguments or {}).get("files", []):
                    _reject_private_model_data(
                        result.value, bearer=item["download_url"]
                    )
            return _success_result(
                result,
                request_id=ctx.request_id or 0,
                server_info=server.server_info_stamp
                if ctx.protocol_version == "2026-07-28"
                else None,
                wrap_result=definition.requires_result_wrapper(ctx.protocol_version),
            )
        except AdapterError as error:
            if (
                error.status != 401
                and adapter._preflight_skipped
                and cast(RequestREST, adapter.rest).api_json_calls == 0
            ):
                try:
                    await adapter._get_actor()
                except AdapterError as auth_error:
                    if auth_error.status == 401:
                        error = auth_error
            if error.status == 401:
                ctx.request.state.mcp_auth_failed = True
                result = _error_result(
                    AdapterError(
                        "authentication_required", "Reconnect Lagniappe to continue."
                    )
                )
                result.meta = {
                    "mcp/www_authenticate": [
                        config.challenge + ', error="invalid_token"'
                    ]
                }
                return result
            try:
                proof = getattr(adapter.rest.client, "workload_token", None)
                if proof:
                    _reject_private_model_data(error.render(), bearer=proof)
                if params.name == "upload_files":
                    for item in (params.arguments or {}).get("files", []):
                        url = (
                            item.get("download_url") if isinstance(item, dict) else None
                        )
                        if isinstance(url, str) and url:
                            _reject_private_model_data(error.render(), bearer=url)
            except AdapterError:
                error = AdapterError(
                    "adapter_failure",
                    "The remote adapter could not complete this call.",
                )
            return _error_result(error, request_id=ctx.request_id or 0)
        except MCPError:
            raise
        except Exception:
            return _error_result(
                AdapterError(
                    "adapter_failure",
                    "The remote adapter could not complete this call.",
                )
            )
        finally:
            rest = cast(RequestREST, adapter.rest)
            if (
                adapter._cached_digest
                and rest.metadata_digest
                and rest.metadata_digest != adapter._cached_digest
            ):
                metadata_cache.invalidate(adapter._cached_digest)

    server = Server[dict[str, object]](
        "lagniappe",
        version=__version__,
        title="Lagniappe",
        instructions=MCP_INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )
    server.middleware.clear()

    async def chatgpt_metadata(
        ctx: ServerRequestContext[dict[str, object], Request], call_next: CallNext,
    ) -> HandlerResult:
        # SDK 2.1.1's version serializer strips unknown Tool fields. Its public
        # middleware runs after that serializer, so mirror the standard _meta
        # declaration here for ChatGPT clients that inspect the top-level field.
        try:
            result = await call_next(ctx)
        except AdapterError as error:
            if error.status == 401:
                assert ctx.request is not None
                ctx.request.state.mcp_auth_failed = True
                raise MCPError(
                    code=-32001, message="Reconnect Lagniappe to continue."
                ) from None
            if error.status == 429:
                raise MCPError(
                    code=INTERNAL_ERROR,
                    message="Too many requests. Try again shortly.",
                ) from None
            if error.status == 403:
                raise MCPError(
                    code=INTERNAL_ERROR,
                    message="Access to this Lagniappe resource is forbidden.",
                ) from None
            raise MCPError(
                code=INTERNAL_ERROR,
                message="The remote adapter is temporarily unavailable.",
            ) from None
        except ValidationError:
            raise MCPError(
                code=INVALID_PARAMS, message="Invalid request parameters."
            ) from None
        except MCPError as error:
            message = (
                "Unknown MCP method."
                if error.code == METHOD_NOT_FOUND
                else "The MCP request could not be completed."
            )
            raise MCPError(code=error.code, message=message) from None
        except Exception:
            raise MCPError(
                code=INTERNAL_ERROR,
                message="The remote adapter could not complete this request.",
            ) from None
        if ctx.method == "tools/list" and isinstance(result, dict):
            for tool in result["tools"]:
                tool["securitySchemes"] = deepcopy(_SCHEMES)
        return result

    server.middleware.append(chatgpt_metadata)
    manager = StreamableHTTPSessionManager(
        server,
        stateless=True,
        json_response=True,
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[urlsplit(config.origin).netloc],
            allowed_origins=[
                config.origin,
                "https://chatgpt.com",
                "https://claude.ai",
                "https://claude.com",
            ],
        ),
    )

    async def metadata(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "resource": config.resource,
                "authorization_servers": [config.issuer],
                "bearer_methods_supported": ["header"],
                "resource_name": "Lagniappe MCP",
            }
        )

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncGenerator[None]:
        try:
            async with manager.run():
                yield
        finally:
            await upstream_transport.aclose()

    class ProtectedMCP:
        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            started, correlation = time.monotonic(), uuid.uuid4().hex
            request = Request(scope, receive)
            authorization = request.headers.get("authorization", "").split(" ")
            token = (
                authorization[1]
                if len(authorization) == 2 and authorization[0].casefold() == "bearer"
                else ""
            )
            headers = {"Cache-Control": "no-store", "X-Request-ID": correlation}
            status, method, adapter = 500, "other", None

            async def annotate(message: Message) -> None:
                nonlocal status
                if message["type"] == "http.response.start":
                    message["headers"] = list(message.get("headers", [])) + [
                        (key.lower().encode(), value.encode())
                        for key, value in headers.items()
                    ]
                    if scope.get("state", {}).get("mcp_auth_failed"):
                        message["status"] = 401
                        message["headers"].append(
                            (
                                b"www-authenticate",
                                (config.challenge + ', error="invalid_token"').encode(),
                            )
                        )
                    status = message["status"]
                await send(message)

            try:
                if (
                    not _ACCESS_TOKEN.fullmatch(token)
                    or len(request.headers.getlist("authorization")) != 1
                ):
                    await JSONResponse(
                        {"error": "authentication_required"},
                        401,
                        headers={"WWW-Authenticate": config.challenge},
                    )(scope, receive, annotate)
                    return
                async with factory(token) as adapter:
                    adapter.metadata_cache = metadata_cache
                    scope.setdefault("state", {})["mcp_adapter"] = adapter
                    if request.method != "POST":
                        # Validate the live grant before exposing method handling.
                        actor = await adapter._get_actor()
                        cast(RequestREST, adapter.rest).actor_preflight = actor.value
                        # This service sends complete JSON responses and has no
                        # resumable sessions or server-to-client event stream.
                        await JSONResponse(
                            {"error": "method_not_allowed"},
                            405,
                            headers={"Allow": "POST"},
                        )(scope, receive, annotate)
                        return
                    body = bytearray()
                    async with asyncio.timeout(30):
                        async for chunk in request.stream():
                            if len(chunk) > MAX_REQUEST_FRAME_BYTES - len(body):
                                await adapter._get_actor()
                                await JSONResponse(
                                    {"error": "request_too_large"}, 413
                                )(scope, receive, annotate)
                                return
                            body.extend(chunk)
                    try:
                        payload = json.loads(
                            body,
                            object_pairs_hook=_unique_json_object,
                            parse_constant=_reject_json_constant,
                            parse_float=_finite_json_float,
                        )
                        request_id = (
                            payload.get("id") if isinstance(payload, dict) else None
                        )
                        if not isinstance(payload, dict):
                            raise ValueError()
                        if "id" in payload and (
                            type(request_id) not in {str, int}
                            or isinstance(request_id, str)
                            and not _REQUEST_ID_TOKEN.fullmatch(request_id)
                            or len(
                                json.dumps(request_id, ensure_ascii=False).encode()
                            )
                            > MAX_REQUEST_ID_BYTES
                        ):
                            raise ValueError()
                        # The SDK's raw-envelope validation includes input
                        # values in failures. Validate here so malformed
                        # frames get a fixed error without reflecting data.
                        jsonrpc_message_adapter.validate_python(
                            payload, by_name=False
                        )
                        method = payload.get("method", "other")
                        if method not in _LOG_METHODS:
                            method = "other"
                    except (ValueError, RecursionError):
                        await adapter._get_actor()
                        await JSONResponse({"error": "invalid_request"}, 400)(
                            scope, receive, annotate
                        )
                        return

                    params = payload.get("params") if method == "tools/call" else None
                    can_bypass_preflight = (
                        "id" in payload
                        and isinstance(params, dict)
                        and set(params) <= {"name", "arguments", "_meta"}
                        and isinstance(params.get("name"), str)
                        and (
                            params.get("arguments") is None
                            or isinstance(params.get("arguments"), dict)
                        )
                        and (
                            params.get("_meta") is None
                            or isinstance(params.get("_meta"), dict)
                        )
                    )
                    tool_name = (
                        cast(str, params["name"])
                        if can_bypass_preflight and isinstance(params, dict)
                        else None
                    )
                    raw_arguments = (
                        params.get("arguments")
                        if can_bypass_preflight and isinstance(params, dict)
                        else None
                    )
                    uses_execute_args = (
                        tool_name in _EXECUTE_CAPABLE_TOOLS
                        and isinstance(raw_arguments, dict)
                        and ("execute" in raw_arguments or "operation_id" in raw_arguments)
                    )
                    warm = (
                        metadata_cache.warm_entry()
                        if tool_name is not None
                        and tool_name not in {"get_actor", "execute_plan"}
                        and not uses_execute_args
                        else None
                    )
                    if warm is not None and tool_name in warm.tools:
                        # The upstream tool call authenticates the live grant on
                        # App Engine and returns X-Lagniappe-MCP-Metadata.
                        adapter.hydrate_from_cache(warm)
                    else:
                        # Cold cache, initialize, ping, tools/list, get_actor,
                        # execute_plan, and unknown tools preflight /api/v1/me.
                        actor = await adapter._get_actor()
                        cast(RequestREST, adapter.rest).actor_preflight = actor.value

                    sent = False
                    original_receive = receive

                    async def replay() -> Message:
                        nonlocal sent
                        if not sent:
                            sent = True
                            return {
                                "type": "http.request",
                                "body": bytes(body),
                                "more_body": False,
                            }
                        return await original_receive()

                    receive = replay

                    await manager.handle_request(scope, receive, annotate)
            except AdapterError as error:
                if error.status == 401:
                    await JSONResponse(
                        {"error": "authentication_required"},
                        401,
                        headers={
                            "WWW-Authenticate": config.challenge
                            + ', error="invalid_token"'
                        },
                    )(scope, receive, annotate)
                elif error.status == 429:
                    retry_headers = (
                        {"Retry-After": str(min(error.retry_after, 300))}
                        if error.retry_after is not None and error.retry_after > 0
                        else None
                    )
                    await JSONResponse(
                        {"error": "rate_limited"},
                        429,
                        headers=retry_headers,
                    )(scope, receive, annotate)
                elif error.status == 403:
                    await JSONResponse({"error": "forbidden"}, 403)(
                        scope, receive, annotate
                    )
                else:
                    await JSONResponse({"error": "upstream_unavailable"}, 503)(
                        scope, receive, annotate
                    )
            except TimeoutError:
                await JSONResponse({"error": "request_timeout"}, 408)(
                    scope, receive, annotate
                )
            finally:
                LOGGER.info(
                    json.dumps(
                        {
                            "event": "remote_mcp_request",
                            "correlation_id": correlation,
                            "duration_ms": round((time.monotonic() - started) * 1000),
                            "revision": os.environ.get("K_REVISION", "local"),
                            "status": status,
                            "method": method,
                            "tool": scope.get("state", {}).get("mcp_tool"),
                            "api_json_calls": getattr(
                                getattr(adapter, "rest", None), "api_json_calls", 0
                            ),
                        }
                    )
                )

    return Starlette(
        routes=[
            Route("/health", health),
            Route(_METADATA_PATH, metadata),
            Route("/mcp", ProtectedMCP(), methods=["GET", "POST", "DELETE"]),
        ],
        lifespan=lifespan,
    )


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for name in ("httpx", "httpcore", "httpx2", "httpcore2", "mcp", "mcp.server"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    if os.environ.get("LAGNIAPPE_MCP_ENABLED", "false") != "true":
        async def unavailable(_request: Request) -> JSONResponse:
            return JSONResponse({"status": "unavailable"}, 503)

        app = Starlette(
            routes=[
                Route("/{path:path}", unavailable, methods=["GET", "POST", "DELETE"])
            ]
        )
    else:
        app = create_app(
            HostedConfig(
                issuer=os.environ["LAGNIAPPE_MCP_ISSUER"],
                resource=os.environ["LAGNIAPPE_MCP_RESOURCE"],
            )
        )
    uvicorn.run(
        app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), access_log=False
    )


if __name__ == "__main__":
    main()
