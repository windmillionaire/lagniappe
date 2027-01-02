"""Real stateless MCP protocol over the shared adapter and fake upstream HTTP."""

import asyncio
import base64
from hashlib import sha256
from contextlib import asynccontextmanager
import json
import time
from urllib.parse import urlencode

import httpx
import pytest
from mcp.shared.inbound import encode_header_value

from lagniappe_mcp import server as hosted
from lagniappe_mcp import attachments as hosted_files
from lagniappe_mcp.adapter import LagniappeAdapter
from lagniappe_mcp.configuration import ConnectionConfig
from lagniappe_mcp.errors import AdapterError, ConfigurationError, TransportError
from lagniappe_mcp.url_security import normalize_site_url


CONFIG = hosted.HostedConfig(
    issuer="https://example.com", resource="https://pilot.run.app/mcp"
)
TOKEN_A = "lgmo_a_" + "a" * 43
TOKEN_B = "lgmo_a_" + "b" * 43
MODERN_META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientInfo": {"name": "remote-test", "version": "1"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


@pytest.mark.parametrize("storage_failure", [False, True])
@pytest.mark.parametrize("terminal", [False, True])
def test_remote_attachment_uses_shared_upload_and_preserves_pending_failure(
    monkeypatch, storage_failure, terminal, tmp_path
):
    from lagniappe_mcp.limits import CONTRACT_VERSION_MAX, MIN_UPLOAD_CHUNK_BYTES

    async def scenario():
        requests, revoked, downloads, storage_requests = [], set(), [], []
        declarations, finalized = [], False
        content = b"remote attachment bytes"
        if terminal:
            # An ordinary HTTP client may send the entire file in one PUT,
            # even when it exceeds the manifest's optional chunk-size hint.
            content = b"x" * (MIN_UPLOAD_CHUNK_BYTES + 1)
        batch_id = "batch-aaaaaaaaaaaaaaaa"
        session_url = "https://storage.googleapis.com/upload/storage/v1/b/bucket/o?uploadType=resumable&upload_id=private"
        attachment = {
            "download_url": "https://files.example.com/attachment?private=link",
            "file_id": "file-1",
            "file_name": "notes.txt",
            "mime_type": "text/plain",
        }
        plan_url = CONFIG.audience + "/plans/plan-1"

        async def download(item, directory, index, *, cap):
            assert item == attachment and cap >= len(content)
            path = directory / "notes.txt"
            path.write_bytes(content)
            downloads.append(path)
            return path, len(content)

        monkeypatch.setattr(hosted_files, "download_attachment", download)

        def inventory():
            return (
                [
                    {
                        "ref": "hash:abcdefghijkl",
                        "name": "notes.txt",
                        "filename": "notes.txt",
                        "mimetype": "text/plain",
                        "size": len(content),
                    }
                ]
                if finalized
                else []
            )

        def override(request):
            nonlocal declarations, finalized
            path = request.url.path
            if path.endswith("/contract"):
                assert request.url.params["view"] == "summary"
                return httpx.Response(
                    200,
                    json={
                        "contract_version": CONTRACT_VERSION_MAX,
                        "current_date": "2026-09-05",
                        "timezone": "UTC",
                        "personal_page": {},
                        "file_usage_schema": {"type": "array"},
                        "proposal_schema": None,
                        "schema_scope": "summary",
                        "schema_actions": [],
                        "schema_instructions": "Request the action schemas you need.",
                        "permissions": {},
                        "required_file_refs": [item["ref"] for item in inventory()],
                        "file_checklist": [],
                        "guidance_requirements": {},
                        "uploads_supported": True,
                        "workflow_rules": [],
                        "reference_rules": [],
                        "payload_sizes": {},
                        "limits": {
                            "max_files": 10,
                            "max_file_bytes": len(content) + 1024,
                            "max_total_file_bytes": len(content) + 1024,
                        },
                        "upload_inventory": {
                            "status": "finalized",
                            "authoritative": True,
                            "count": len(inventory()),
                            "files": inventory(),
                        },
                        "submission_format": {
                            "method": "POST",
                            "url": plan_url + "/submit",
                            "contract_version": CONTRACT_VERSION_MAX,
                            "body": {
                                "contract_version": CONTRACT_VERSION_MAX,
                                "proposal": {}, "file_usage": [],
                            },
                            "rule": "Review first.",
                        },
                    },
                )
            if path.endswith("/uploads"):
                declarations = json.loads(request.content)["files"]
                assert declarations == [
                    {
                        "filename": "notes.txt",
                        "content_type": "text/plain",
                        "size": len(content),
                    }
                ]
                return httpx.Response(
                    200,
                    json={
                        "plan_id": "plan-1",
                        "upload_batch_id": batch_id,
                        "uploads": [
                            {
                                "index": 0,
                                "filename": "notes.txt",
                                "session_url": session_url,
                                "chunk_size": MIN_UPLOAD_CHUNK_BYTES,
                            }
                        ],
                    },
                )
            if path.endswith("/uploads/finalize"):
                assert json.loads(request.content) == {"upload_batch_id": batch_id}
                assert not storage_failure
                finalized = True
                return httpx.Response(
                    200,
                    json={
                        "id": "plan-1",
                        "status": "draft",
                        "name": "Attachment plan",
                        "instructions": "Organize the notes.",
                        "files": inventory(),
                        "uploads_pending": False,
                        "contract_version": CONTRACT_VERSION_MAX,
                        "upload_batch_id": batch_id,
                        "preview_url": CONFIG.issuer + "/tools/api-plan/abcdefghijkl",
                        "review_url": CONFIG.issuer + "/tools/reports/abcdefghijkl",
                        "status_url": plan_url,
                        "submit_url": plan_url + "/submit",
                        "contract_url": plan_url + "/contract",
                    },
                )

        async def storage(request):
            data = await request.aread()
            storage_requests.append((request, data))
            assert str(request.url) == session_url
            assert (
                "authorization" not in request.headers
                and "cookie" not in request.headers
            )
            assert hosted.USER_TOKEN_HEADER not in request.headers
            assert request.method == "PUT"
            if terminal:
                assert "content-range" not in request.headers
                assert int(request.headers["content-length"]) == len(content)
                assert request.headers["content-type"] == "text/plain"
            if storage_failure:
                return httpx.Response(403)
            if request.headers.get("content-range", "").startswith("bytes */"):
                return httpx.Response(308)
            assert data == content
            return httpx.Response(200)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(storage)
        ) as storage_client:
            app = hosted.create_app(
                CONFIG,
                adapter_factory=lambda token: _adapter(
                    token,
                    requests,
                    revoked,
                    override,
                    proof="workload-proof",
                    storage=storage_client,
                ),
            )
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin
            ) as client:
                if terminal:
                    path = tmp_path / "notes.txt"
                    path.write_bytes(content)
                    metadata = {
                        "files": [
                            {
                                "filename": path.name,
                                "content_type": "text/plain",
                                "size": path.stat().st_size,
                            }
                        ]
                    }
                    prepared = await _rpc(
                        client,
                        "tools/call",
                        params={
                            "name": "prepare_file_uploads",
                            "arguments": {"plan_id": "plan-1", **metadata},
                        },
                    )
                    assert not prepared.json()["result"]["isError"], prepared.text
                    manifest = prepared.json()["result"]["structuredContent"]
                    # Simulate a terminal's ordinary HTTP client, with no
                    # Lagniappe helper or MCP client credential on Storage.
                    uploaded = await storage_client.put(
                        manifest["uploads"][0]["session_url"],
                        content=path.read_bytes(),
                        headers={
                            "Content-Type": metadata["files"][0]["content_type"]
                        },
                    )
                    if storage_failure:
                        assert uploaded.status_code == 403
                        response = prepared
                        result = {"isError": True}
                    else:
                        assert uploaded.status_code == 200
                        response = await _rpc(
                            client,
                            "tools/call",
                            params={
                                "name": "finalize_file_uploads",
                                "arguments": {
                                    key: manifest[key]
                                    for key in ("plan_id", "upload_batch_id")
                                },
                            },
                        )
                        result = response.json()["result"]
                else:
                    response = await _rpc(
                        client,
                        "tools/call",
                        params={
                            "name": "upload_files",
                            "arguments": {
                                "plan_id": "plan-1",
                                "files": [attachment],
                            },
                        },
                    )
                    result = response.json()["result"]
                assert result["isError"] is storage_failure, response.text
                if not storage_failure:
                    value = result["structuredContent"]
                    assert (
                        value["plan"]["status"] == "draft"
                        and value["plan"]["uploads_pending"] is False
                    )
                    assert value["upload_inventory"] == inventory()
                    assert (
                        value["context"]["contract"]["upload_inventory"]["files"]
                        == inventory()
                    )
                else:
                    assert declarations and not finalized
                assert (
                    TOKEN_A not in response.text
                    and (
                        terminal
                        and storage_failure
                        or session_url not in response.text
                    )
                    and attachment["download_url"] not in response.text
                )
        assert storage_requests
        if terminal:
            assert len(storage_requests) == 1
        else:
            assert downloads and all(not path.exists() for path in downloads)
        paths = [path for _, path in requests]
        assert paths.count("/api/v1/plans/plan-1/uploads") == 1
        assert paths.count("/api/v1/plans/plan-1/uploads/finalize") == (
            0 if storage_failure else 1
        )
        if not terminal and not storage_failure:
            # Pre-upload summary contract is reused instead of fetched twice;
            # only the post-finalization lifecycle context read runs afterward.
            assert paths.count("/api/v1/plans/plan-1/contract") == 2
        assert not any(path.endswith("/submit") for path in paths)

    asyncio.run(scenario())


def test_hosted_upload_files_reuses_download_hashes_without_rehash(monkeypatch):
    import socket
    from lagniappe_mcp import files as mcp_files
    from lagniappe_mcp.limits import CONTRACT_VERSION_MAX, MIN_UPLOAD_CHUNK_BYTES

    async def scenario():
        requests, revoked = [], set()
        content = b"z" * (64 * 1024 + 512)
        batch_id = "batch-bbbbbbbbbbbbbbbb"
        session_url = (
            "https://storage.googleapis.com/upload/storage/v1/b/bucket/o"
            "?uploadType=resumable&upload_id=private-hash"
        )
        attachment = {
            "download_url": "https://files.example.com/hashed.bin",
            "file_id": "file-hash-1",
            "file_name": "hashed.bin",
            "mime_type": "application/octet-stream",
        }
        plan_url = CONFIG.audience + "/plans/plan-1"
        finalized = False
        capture_calls = 0

        async def resolve(*_args, **_kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)

        def client_factory(*, trust_env, follow_redirects):
            return httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _req: httpx.Response(200, content=content)
                ),
                trust_env=trust_env,
                follow_redirects=follow_redirects,
            )

        real_download = hosted_files.download_attachment

        async def fake_dns_download(item, directory, index, *, cap):
            return await real_download(
                item, directory, index, cap=cap, client_factory=client_factory
            )

        monkeypatch.setattr(hosted_files, "download_attachment", fake_dns_download)

        original_capture = mcp_files._capture_descriptor_hashes

        async def counting_capture(*args, **kwargs):
            nonlocal capture_calls
            capture_calls += 1
            return await original_capture(*args, **kwargs)

        monkeypatch.setattr(mcp_files, "_capture_descriptor_hashes", counting_capture)

        def inventory():
            return (
                [
                    {
                        "ref": "hash:abcdefghijkl",
                        "name": "hashed.bin",
                        "filename": "hashed.bin",
                        "mimetype": "application/octet-stream",
                        "size": len(content),
                    }
                ]
                if finalized
                else []
            )

        def override(request):
            nonlocal finalized
            path = request.url.path
            if path.endswith("/contract"):
                return httpx.Response(
                    200,
                    json={
                        "contract_version": CONTRACT_VERSION_MAX,
                        "current_date": "2026-09-05",
                        "timezone": "UTC",
                        "personal_page": {},
                        "file_usage_schema": {"type": "array"},
                        "proposal_schema": None,
                        "schema_scope": "summary",
                        "schema_actions": [],
                        "schema_instructions": "Request schemas.",
                        "permissions": {},
                        "required_file_refs": [item["ref"] for item in inventory()],
                        "file_checklist": [],
                        "guidance_requirements": {},
                        "uploads_supported": True,
                        "workflow_rules": [],
                        "reference_rules": [],
                        "payload_sizes": {},
                        "limits": {
                            "max_files": 10,
                            "max_file_bytes": len(content) + 1024,
                            "max_total_file_bytes": len(content) + 1024,
                        },
                        "upload_inventory": {
                            "status": "finalized",
                            "authoritative": True,
                            "count": len(inventory()),
                            "files": inventory(),
                        },
                        "submission_format": {
                            "method": "POST",
                            "url": plan_url + "/submit",
                            "contract_version": CONTRACT_VERSION_MAX,
                            "body": {
                                "contract_version": CONTRACT_VERSION_MAX,
                                "proposal": {},
                                "file_usage": [],
                            },
                            "rule": "Review first.",
                        },
                    },
                )
            if path.endswith("/uploads"):
                return httpx.Response(
                    200,
                    json={
                        "plan_id": "plan-1",
                        "upload_batch_id": batch_id,
                        "uploads": [
                            {
                                "index": 0,
                                "filename": "hashed.bin",
                                "session_url": session_url,
                                "chunk_size": MIN_UPLOAD_CHUNK_BYTES,
                            }
                        ],
                    },
                )
            if path.endswith("/uploads/finalize"):
                finalized = True
                return httpx.Response(
                    200,
                    json={
                        "id": "plan-1",
                        "status": "draft",
                        "name": "Hashed plan",
                        "instructions": "Done.",
                        "files": inventory(),
                        "uploads_pending": False,
                        "contract_version": CONTRACT_VERSION_MAX,
                        "upload_batch_id": batch_id,
                        "preview_url": CONFIG.issuer + "/tools/api-plan/abcdefghijkl",
                        "review_url": CONFIG.issuer + "/tools/reports/abcdefghijkl",
                        "status_url": plan_url,
                        "submit_url": plan_url + "/submit",
                        "contract_url": plan_url + "/contract",
                    },
                )

        async def storage(request):
            data = await request.aread()
            assert data == content
            return httpx.Response(200)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(storage)
        ) as storage_client:
            app = hosted.create_app(
                CONFIG,
                adapter_factory=lambda token: _adapter(
                    token,
                    requests,
                    revoked,
                    override,
                    proof="workload-proof",
                    storage=storage_client,
                ),
            )
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin
            ) as client:
                response = await _rpc(
                    client,
                    "tools/call",
                    params={
                        "name": "upload_files",
                        "arguments": {"plan_id": "plan-1", "files": [attachment]},
                    },
                )
                assert response.status_code == 200
                assert response.json()["result"]["isError"] is False, response.text

        assert capture_calls == 0
        paths = [path for _, path in requests]
        assert paths.count("/api/v1/plans/plan-1/contract") == 2

    asyncio.run(scenario())


def _actor(token):
    name = "Alice" if token == TOKEN_A else "Bob"
    return {
        "user": {
            "name": name,
            "hash": name.lower() * 3,
            "timezone": "UTC",
            "personal_page": {
                "kind": "page",
                "hash": "hash:abcdefghijkl",
                "name": "Personal",
                "url": "/pages/personal",
                "can_view": True,
                "can_edit": True,
            },
        },
        "credential": {
            "active": True,
            "display_prefix": None,
            "issued_at": "2026-09-05T00:00:00+00:00",
            "expires_at": "2099-01-01T00:00:00+00:00",
            "generation": 1,
        },
        "capabilities": {"plans": True},
    }


def _catalog(token):
    entries = (
        [
            {
                "name": "get_entity",
                "description": "Read a permitted entity.",
                "input_schema": {
                    "type": "object",
                    "properties": {"hash": {"type": "string"}},
                    "required": ["hash"],
                    "additionalProperties": False,
                },
                "output_schema": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                    "additionalProperties": False,
                },
                "result_paths": {},
            }
        ]
        if token == TOKEN_A
        else []
    )
    return {
        "view": "full",
        "tools": entries,
        "selected_count": len(entries),
        "reference_format": "hash:<12-character-hash>",
        "execution_envelope": {
            "success": {"result": "<value matching the selected output_schema>"},
            "failure": {
                "error": {"code": "tool_error", "message": "<message>"},
                "request_id": "<request id>",
            },
        },
    }


@asynccontextmanager
async def _adapter(token, requests, revoked, override=None, proof=None, storage=None):
    async def upstream(request):
        requests.append((token, request.url.path))
        if override is not None:
            response = override(request)
            if response is not None:
                return response
        if token in revoked:
            return httpx.Response(
                401, json={"error": {"code": "unauthorized", "message": "Revoked"}}
            )
        path = request.url.path
        if path == "/api/v1":
            value = {
                "version": "v1",
                **{
                    key: "https://example.com" + suffix
                    for key, suffix in {
                        "base_url": "/api/v1",
                        "openapi_url": "/api/v1/openapi.json",
                        "actor_url": "/api/v1/me",
                        "tools_url": "/api/v1/tools",
                        "plans_url": "/api/v1/plans",
                        "client_skill_url": "/api/v1/client-skill.md",
                    }.items()
                },
            }
        elif path == "/api/v1/me":
            value = _actor(token)
        elif path == "/api/v1/tools":
            value = _catalog(token)
        elif path.endswith("/tools/get_entity"):
            value = {"result": {"name": "Alice's record"}}
        else:
            return httpx.Response(
                404, json={"error": {"code": "not_found", "message": "Missing"}}
            )
        await asyncio.sleep(0)
        return httpx.Response(200, json=value)

    config = ConnectionConfig(normalize_site_url(CONFIG.issuer), api_key=token)
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        client.workload_token = proof
        rest = hosted.RequestREST(config, client=client, storage_client=storage)
        adapter = hosted.HostedAdapter(config, rest=rest)
        try:
            yield adapter
        finally:
            await adapter.aclose()


async def _rpc(
    client, method, *, token=TOKEN_A, params=None, request_id=1, version="2025-03-26"
):
    payload = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        payload["params"] = params
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": version,
    }
    if version == "2026-07-28":
        payload["params"] = {**(params or {}), "_meta": MODERN_META}
        headers["Mcp-Method"] = method
        name = (params or {}).get("name")
        if isinstance(name, str):
            headers["Mcp-Name"] = encode_header_value(name)
    if token:
        headers["Authorization"] = "Bearer " + token
    return await client.post("/mcp", json=payload, headers=headers)


def test_hosted_configuration_and_public_discovery_are_exact():
    for issuer, resource in (
        ("http://example.com", CONFIG.resource),
        ("https://example.com/", CONFIG.resource),
        (CONFIG.issuer, CONFIG.resource + "/"),
        (CONFIG.issuer, "https://example.com/mcp"),
    ):
        with pytest.raises(ConfigurationError):
            hosted.HostedConfig(issuer, resource)

    async def scenario():
        app = hosted.create_app(CONFIG)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin
        ) as client:
            response = await client.get("/.well-known/oauth-protected-resource")
            assert response.json()["resource"] == CONFIG.resource
            assert response.json()["authorization_servers"] == [CONFIG.issuer]
            assert "scopes_supported" not in response.json()
            assert (await client.get("/health")).json() == {"status": "ok"}
            response = await _rpc(client, "initialize", token=None)
            assert response.status_code == 401
            assert response.headers["www-authenticate"] == CONFIG.challenge
            assert "scope=" not in response.headers["www-authenticate"]
            assert (
                await _rpc(client, "ping", token="lgn_existing-key")
            ).status_code == 401

    asyncio.run(scenario())


def test_preflight_and_metadata_preserve_429_retry_after_and_403_status():
    async def scenario():
        requests, revoked = [], set()
        me_response = None
        tools_response = None

        def override(request):
            if request.url.path == "/api/v1/me" and me_response is not None:
                return me_response
            if request.url.path == "/api/v1/tools" and tools_response is not None:
                return tools_response
            return None

        app = hosted.create_app(
            CONFIG,
            adapter_factory=lambda token: _adapter(token, requests, revoked, override),
        )
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin
        ) as client:
            # 429 with out-of-range positive Retry-After is clamped to 300.
            me_response = httpx.Response(
                429,
                headers={"Retry-After": "900"},
                json={"error": {"code": "rate_limited", "message": "secret-upstream"}},
            )
            res = await _rpc(client, "ping")
            assert res.status_code == 429
            assert res.json() == {"error": "rate_limited"}
            assert res.headers["retry-after"] == "300"
            assert "secret-upstream" not in res.text

            # 429 with invalid/non-numeric Retry-After omits the header.
            me_response = httpx.Response(
                429,
                headers={"Retry-After": "not-a-number"},
                json={"error": {"code": "rate_limited", "message": "secret-upstream"}},
            )
            res = await _rpc(client, "ping")
            assert res.status_code == 429
            assert res.json() == {"error": "rate_limited"}
            assert "retry-after" not in res.headers

            # 403 maps cleanly to HTTP 403 forbidden without reflecting upstream text.
            me_response = httpx.Response(
                403,
                json={"error": {"code": "external_ai_disabled", "message": "secret-policy"}},
            )
            res = await _rpc(client, "ping")
            assert res.status_code == 403
            assert res.json() == {"error": "forbidden"}
            assert "secret-policy" not in res.text

            # 503 remains upstream_unavailable.
            me_response = httpx.Response(
                503,
                headers={"Retry-After": "12"},
                json={"error": {"code": "unavailable", "message": "secret-outage"}},
            )
            res = await _rpc(client, "ping")
            assert res.status_code == 503
            assert res.json() == {"error": "upstream_unavailable"}
            assert "retry-after" not in res.headers

            # chatgpt_metadata returns distinct fixed messages for 429 and 403.
            me_response = None
            tools_response = httpx.Response(
                429,
                headers={"Retry-After": "15"},
                json={"error": {"code": "rate_limited", "message": "secret-upstream"}},
            )
            rate_limited = await _rpc(client, "tools/list")
            assert rate_limited.status_code == 200
            msg_429 = rate_limited.json()["error"]["message"]
            assert msg_429 == "Too many requests. Try again shortly."
            assert "secret-upstream" not in rate_limited.text

            tools_response = httpx.Response(
                403,
                json={"error": {"code": "forbidden", "message": "secret-policy"}},
            )
            forbidden = await _rpc(client, "tools/list")
            assert forbidden.status_code == 200
            msg_403 = forbidden.json()["error"]["message"]
            assert msg_403 == "Access to this Lagniappe resource is forbidden."
            assert "secret-policy" not in forbidden.text
            assert msg_429 != msg_403

    asyncio.run(scenario())


def test_verified_metadata_reuses_setup_across_reads_and_rechecks_live_grants():
    async def scenario():
        requests, revoked = [], set()
        async with _adapter(TOKEN_A, [], set()) as probe:
            discovery, _, catalog = await probe.rest.startup()
        bulk = {
            **catalog["tools"][0], "name": "get_entities",
            "input_schema": {"type": "object", "required": ["ids"], "properties": {
                "ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 20},
            }},
            "output_schema": {"type": "object", "required": ["results"], "properties": {
                "results": {"type": "array", "items": {"type": "object"}},
            }},
        }
        catalog["tools"].append(bulk)
        catalog["selected_count"] = 2

        def digest(doc):
            wire = "\n".join(json.dumps(part, sort_keys=True, separators=(",", ":")) for part in (discovery, doc))
            return sha256(wire.encode()).hexdigest()

        revision = digest(catalog)
        can_execute = False

        def factory(token):
            def upstream(request):
                if token in revoked:
                    return None  # Delegate to the fixture's revoked-grant response.
                if request.url.path.endswith("/me"):
                    actor = _actor(token)
                    actor["capabilities"]["execute_plan"] = can_execute
                    return httpx.Response(200, json=actor, headers={"X-Lagniappe-MCP-Metadata": revision})
                if request.url.path.endswith("/tools"):
                    return httpx.Response(200, json=catalog)
                if request.url.path.endswith("/tools/get_entities"):
                    ids = json.loads(request.content)["arguments"]["ids"]
                    return httpx.Response(200, json={"result": {"results": [{"entity": {"hash": ref}} for ref in ids]}})
            return _adapter(token, requests, revoked, upstream)

        app = hosted.create_app(CONFIG, adapter_factory=factory)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin,
        ) as client:
            async def listing(token=TOKEN_A):
                response = await _rpc(client, "tools/list", token=token)
                return {tool["name"] for tool in response.json()["result"]["tools"]}

            first, second = await asyncio.gather(listing(), listing(TOKEN_B))
            assert first == second and "get_entities" in first and "get_entity" not in first
            assert [path for _, path in requests].count("/api/v1/tools") == 1
            requests.clear()
            ids = [f"hash:{i:012x}" for i in range(13)]
            reply = await _rpc(client, "tools/call", params={"name": "get_entities", "arguments": {"ids": ids}})
            assert reply.json()["result"]["structuredContent"]["results"] == [{"entity": {"hash": ref}} for ref in ids]
            assert requests == [(TOKEN_A, "/api/v1/tools/get_entities")]
            old = await _rpc(client, "tools/call", params={"name": "get_entity", "arguments": {"hash": ids[0]}})
            assert old.json()["result"]["structuredContent"] == {"name": "Alice's record"}
            who = await _rpc(client, "tools/call", token=TOKEN_B, params={"name": "get_actor", "arguments": {}})
            assert who.json()["result"]["structuredContent"]["user"]["name"] == "Bob"
            revoked.add(TOKEN_B)
            assert (await _rpc(client, "tools/list", token=TOKEN_B)).status_code == 401
            can_execute = True
            assert "execute_plan" in await listing()
            can_execute = False
            assert "execute_plan" not in await listing()

            # A mixed-version response may serve a different catalog than /me advertised.
            catalog["tools"].remove(bulk)
            catalog["selected_count"] = 1
            revision = "0" * 64
            requests.clear()
            assert "get_entity" in await listing()
            assert "get_entities" not in await listing()
            assert [path for _, path in requests].count("/api/v1/tools") == 2
            revision = digest(catalog)
            requests.clear()
            assert "get_entity" in await listing()
            assert "get_entities" not in await listing()
            assert [path for _, path in requests].count("/api/v1/tools") == 1

    asyncio.run(scenario())


def test_warm_cache_skips_actor_preflight_enforces_revocation_and_evicts_on_drift():
    async def scenario():
        requests, revoked = [], set()
        async with _adapter(TOKEN_A, [], set()) as probe:
            discovery, _, catalog = await probe.rest.startup()

        def digest(doc):
            wire = "\n".join(
                json.dumps(part, sort_keys=True, separators=(",", ":"))
                for part in (discovery, doc)
            )
            return sha256(wire.encode()).hexdigest()

        revision = digest(catalog)
        can_execute = True

        def factory(token):
            def upstream(request):
                if token in revoked:
                    return None
                if request.url.path.endswith("/me"):
                    actor = _actor(token)
                    actor["capabilities"]["execute_plan"] = can_execute
                    return httpx.Response(
                        200, json=actor, headers={"X-Lagniappe-MCP-Metadata": revision}
                    )
                if request.url.path.endswith("/tools"):
                    return httpx.Response(
                        200,
                        json=catalog,
                        headers={"X-Lagniappe-MCP-Metadata": revision},
                    )
                if request.url.path.endswith("/tools/get_entity"):
                    return httpx.Response(
                        200,
                        json={"result": {"name": "Alice's record"}},
                        headers={"X-Lagniappe-MCP-Metadata": revision},
                    )
                if request.url.path.endswith("/plans/plan12345678/execute"):
                    return httpx.Response(
                        200,
                        json={
                            "plan": {
                                "id": "plan12345678",
                                "status": "executed",
                                "name": "Test plan",
                                "instructions": "Run",
                                "contract_version": 1,
                                "preview_url": f"{CONFIG.issuer}/tools/api-plan/plan12345678",
                                "review_url": f"{CONFIG.issuer}/tools/reports/plan12345678",
                                "contract_url": f"{CONFIG.issuer}/api/v1/plans/plan12345678/contract",
                                "submit_url": f"{CONFIG.issuer}/api/v1/plans/plan12345678/submit",
                                "status_url": f"{CONFIG.issuer}/api/v1/plans/plan12345678",
                            },
                            "operation": {
                                "id": "op-1",
                                "status": "completed",
                            },
                        },
                        headers={"X-Lagniappe-MCP-Metadata": revision},
                    )
                return None

            return _adapter(token, requests, revoked, upstream)

        app = hosted.create_app(CONFIG, adapter_factory=factory)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin,
        ) as client:
            # Prime warm metadata cache via tools/list.
            listed = await _rpc(client, "tools/list")
            assert listed.status_code == 200
            requests.clear()

            # Normal read tool skips /api/v1/me and makes only 1 upstream call.
            read = await _rpc(
                client,
                "tools/call",
                params={"name": "get_entity", "arguments": {"hash": "hash:0123456789ab"}},
            )
            assert read.status_code == 200
            assert read.json()["result"]["structuredContent"] == {"name": "Alice's record"}
            assert requests == [(TOKEN_A, "/api/v1/tools/get_entity")]

            # Revoked token on valid warm-cache call hits upstream 401 with challenge.
            revoked.add(TOKEN_B)
            requests.clear()
            revoked_valid = await _rpc(
                client,
                "tools/call",
                token=TOKEN_B,
                params={"name": "get_entity", "arguments": {"hash": "hash:0123456789ab"}},
            )
            assert revoked_valid.status_code == 401
            assert 'error="invalid_token"' in revoked_valid.headers["www-authenticate"]
            assert requests == [(TOKEN_B, "/api/v1/tools/get_entity")]

            # Revoked token with invalid tool args still gets 401 via /api/v1/me fallback.
            requests.clear()
            revoked_invalid_args = await _rpc(
                client,
                "tools/call",
                token=TOKEN_B,
                params={"name": "get_entity", "arguments": {}},
            )
            assert revoked_invalid_args.status_code == 401
            assert 'error="invalid_token"' in revoked_invalid_args.headers["www-authenticate"]
            assert requests == [(TOKEN_B, "/api/v1/me")]

            # Revoked token with non-dict arguments falls back to /api/v1/me preflight.
            requests.clear()
            revoked_bad_params = await _rpc(
                client,
                "tools/call",
                token=TOKEN_B,
                params={"name": "get_entity", "arguments": "not-an-object"},
            )
            assert revoked_bad_params.status_code == 401
            assert requests == [(TOKEN_B, "/api/v1/me")]

            # execute_plan NEVER bypasses /api/v1/me even when warm cache has execute=True.
            can_execute = False
            requests.clear()
            denied_exec = await _rpc(
                client,
                "tools/call",
                params={
                    "name": "execute_plan",
                    "arguments": {
                        "plan_id": "plan12345678",
                        "proposal_fingerprint": "a" * 64,
                        "operation_id": "op-1",
                    },
                },
            )
            assert denied_exec.status_code == 200
            assert "error" in denied_exec.json()
            assert requests[0] == (TOKEN_A, "/api/v1/me")

            # Metadata digest drift on /api/v1/tools/* evicts the warm cache.
            requests.clear()
            revision = "f" * 64
            drifted = await _rpc(
                client,
                "tools/call",
                params={"name": "get_entity", "arguments": {"hash": "hash:0123456789ab"}},
            )
            assert drifted.status_code == 200
            assert requests == [(TOKEN_A, "/api/v1/tools/get_entity")]

            # Next tools/call sees evicted cache and preflights /api/v1/me + /api/v1/tools.
            revision = digest(catalog)
            requests.clear()
            refreshed = await _rpc(
                client,
                "tools/call",
                params={"name": "get_entity", "arguments": {"hash": "hash:0123456789ab"}},
            )
            assert refreshed.status_code == 200
            assert (TOKEN_A, "/api/v1/me") in requests
            assert (TOKEN_A, "/api/v1/tools") in requests
            assert (TOKEN_A, "/api/v1/tools/get_entity") in requests

    asyncio.run(scenario())


def test_warm_cache_handles_mixed_tiers_rollout_digests_and_output_validation_errors():
    from lagniappe_mcp.limits import CONTRACT_VERSION_MAX

    async def scenario():
        requests, revoked = [], set()
        async with _adapter(TOKEN_A, [], set()) as probe:
            discovery, _, catalog_v1 = await probe.rest.startup()
        catalog_v2 = {
            **catalog_v1,
            "tools": [
                *catalog_v1["tools"],
                {
                    "name": "get_entities",
                    "description": "Read multiple entities.",
                    "input_schema": {
                        "type": "object",
                        "required": ["ids"],
                        "properties": {
                            "ids": {"type": "array", "items": {"type": "string"}},
                        },
                        "additionalProperties": False,
                    },
                    "output_schema": {
                        "type": "object",
                        "required": ["results"],
                        "properties": {
                            "results": {"type": "array", "items": {"type": "object"}},
                        },
                        "additionalProperties": False,
                    },
                    "result_paths": {},
                },
            ],
            "selected_count": 2,
        }

        def digest(doc):
            wire = "\n".join(
                json.dumps(part, sort_keys=True, separators=(",", ":"))
                for part in (discovery, doc)
            )
            return sha256(wire.encode()).hexdigest()

        current_catalog = catalog_v1
        revision = digest(current_catalog)
        bad_output = False
        entity_digest_override = None

        def receipt(plan_id="plan12345678"):
            return {
                "id": plan_id,
                "status": "ready",
                "preview_url": f"{CONFIG.issuer}/tools/api-plan/{plan_id}",
                "review_url": f"{CONFIG.issuer}/tools/reports/{plan_id}",
                "status_url": f"{CONFIG.issuer}/api/v1/plans/{plan_id}",
                "contract_version": CONTRACT_VERSION_MAX,
                "proposal_fingerprint": "f" * 64,
                "execution": {"started": True},
                "operation": {"id": "op-1", "status": "queued"},
            }

        def factory(token):
            def upstream(request):
                if request.url.path.endswith("/me"):
                    actor = _actor(token)
                    # TOKEN_A is standard; TOKEN_B can execute plans.
                    actor["capabilities"]["execute_plan"] = token == TOKEN_B
                    return httpx.Response(
                        200, json=actor, headers={"X-Lagniappe-MCP-Metadata": revision}
                    )
                if request.url.path.endswith("/tools"):
                    return httpx.Response(
                        200,
                        json=current_catalog,
                        headers={"X-Lagniappe-MCP-Metadata": revision},
                    )
                if request.url.path.endswith("/tools/get_entity"):
                    payload = (
                        {"result": {"wrong_field": 1}}
                        if bad_output
                        else {"result": {"name": "Alice's record"}}
                    )
                    header_digest = entity_digest_override or revision
                    return httpx.Response(
                        200,
                        json=payload,
                        headers={"X-Lagniappe-MCP-Metadata": header_digest},
                    )
                if request.url.path.endswith("/plans/plan12345678/submit"):
                    return httpx.Response(
                        200,
                        json=receipt(),
                        headers={"X-Lagniappe-MCP-Metadata": revision},
                    )
                if request.url.path.endswith("/plans/plan12345678/artifacts"):
                    return httpx.Response(
                        200,
                        json=receipt(),
                        headers={"X-Lagniappe-MCP-Metadata": revision},
                    )
                if request.url.path.endswith("/plans/plan12345678/page-image"):
                    return httpx.Response(
                        200,
                        json=receipt(),
                        headers={"X-Lagniappe-MCP-Metadata": revision},
                    )
                return None

            return _adapter(token, requests, revoked, upstream)

        app = hosted.create_app(CONFIG, adapter_factory=factory)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin,
        ) as client:
            # 1. Standard user warms entries[False] first.
            listed = await _rpc(client, "tools/list", token=TOKEN_A)
            assert listed.status_code == 200

            # Privileged user's execute/operation_id calls on all 4 lifecycle tools
            # force /api/v1/me preflight instead of hydrating entries[False].
            execute_calls = (
                (
                    "submit_plan",
                    {
                        "plan_id": "plan12345678",
                        "contract_version": CONTRACT_VERSION_MAX,
                        "proposal": {"title": "Run"},
                        "file_usage": [],
                        "execute": True,
                        "operation_id": "op-1",
                    },
                ),
                (
                    "create_artifact",
                    {
                        "plan_id": "plan12345678",
                        "page": "hash:aabbccddeeff",
                        "name": "Widget",
                        "html": "<p>Hi</p>",
                        "execute": True,
                        "operation_id": "op-1",
                    },
                ),
                (
                    "update_artifact",
                    {
                        "plan_id": "plan12345678",
                        "file": "hash:artifact1234",
                        "html": "<p>Updated</p>",
                        "execute": True,
                        "operation_id": "op-1",
                    },
                ),
                (
                    "page_image",
                    {
                        "plan_id": "plan12345678",
                        "operation": "add",
                        "page": "hash:aabbccddeeff",
                        "file": "hash:112233445566",
                        "execute": True,
                        "operation_id": "op-1",
                    },
                ),
            )
            for name, arguments in execute_calls:
                requests.clear()
                res = await _rpc(
                    client,
                    "tools/call",
                    token=TOKEN_B,
                    params={"name": name, "arguments": arguments},
                )
                assert res.status_code == 200
                assert res.json()["result"]["isError"] is False, (name, res.text)
                assert requests[0] == (TOKEN_B, "/api/v1/me")

            # Non-execute lifecycle call still uses the warm-cache bypass.
            requests.clear()
            non_exec = await _rpc(
                client,
                "tools/call",
                token=TOKEN_B,
                params={
                    "name": "submit_plan",
                    "arguments": {
                        "plan_id": "plan12345678",
                        "contract_version": CONTRACT_VERSION_MAX,
                        "proposal": {"title": "Review"},
                        "file_usage": [],
                    },
                },
            )
            assert non_exec.status_code == 200
            assert non_exec.json()["result"]["isError"] is False
            assert requests == [(TOKEN_B, "/api/v1/plans/plan12345678/submit")]

            # 2. Mixed-digest rollout: privileged user verifies catalog_v2 (D2),
            # evicting entries[False] still holding catalog_v1 (D1).
            current_catalog = catalog_v2
            revision = digest(catalog_v2)
            requests.clear()
            refreshed_b = await _rpc(client, "tools/list", token=TOKEN_B)
            assert refreshed_b.status_code == 200
            assert any(
                tool["name"] == "get_entities"
                for tool in refreshed_b.json()["result"]["tools"]
            )
            # Warm read now serves D2 (get_entities exists) instead of stale D1.
            requests.clear()
            warm_read = await _rpc(
                client,
                "tools/call",
                token=TOKEN_A,
                params={"name": "get_entities", "arguments": {"ids": ["hash:0123456789ab"]}},
            )
            assert warm_read.status_code == 200
            # Upstream mock returns 404 for get_entities, so we confirm it was NOT rejected
            # locally as an unknown tool (which would have triggered a /api/v1/me fallback).
            assert requests[0] == (TOKEN_A, "/api/v1/tools/get_entities")

            # 3. 2xx response with new digest that fails output validation still evicts.
            current_catalog = catalog_v1
            revision = digest(catalog_v1)
            await _rpc(client, "tools/list", token=TOKEN_A)
            requests.clear()
            bad_output = True
            entity_digest_override = "d" * 64
            failed_output = await _rpc(
                client,
                "tools/call",
                token=TOKEN_A,
                params={"name": "get_entity", "arguments": {"hash": "hash:0123456789ab"}},
            )
            assert failed_output.status_code == 200
            assert failed_output.json()["result"]["isError"] is True
            assert requests == [(TOKEN_A, "/api/v1/tools/get_entity")]

            # Next call sees the evicted cache and preflights /api/v1/me + /api/v1/tools.
            bad_output = False
            entity_digest_override = None
            requests.clear()
            recovered = await _rpc(
                client,
                "tools/call",
                token=TOKEN_A,
                params={"name": "get_entity", "arguments": {"hash": "hash:0123456789ab"}},
            )
            assert recovered.status_code == 200
            assert recovered.json()["result"]["isError"] is False
            assert (TOKEN_A, "/api/v1/me") in requests
            assert (TOKEN_A, "/api/v1/tools") in requests
            assert (TOKEN_A, "/api/v1/tools/get_entity") in requests

    asyncio.run(scenario())


@pytest.mark.parametrize("version", ["2025-03-26", "2026-07-28"])
def test_remote_catalog_and_calls_reuse_adapter_behavior_and_isolate_users(version):
    async def scenario():
        requests, revoked = [], set()
        app = hosted.create_app(
            CONFIG, adapter_factory=lambda token: _adapter(token, requests, revoked)
        )
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin
        ) as client:
            initialized = await _rpc(
                client,
                "initialize",
                params={
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            )
            assert initialized.status_code == 200, initialized.text
            assert initialized.json()["result"]["protocolVersion"] == "2025-03-26"
            a, b = await asyncio.gather(
                _rpc(client, "tools/list", version=version),
                _rpc(client, "tools/list", token=TOKEN_B, version=version),
            )
            assert a.status_code == b.status_code == 200
            alice = {item["name"]: item for item in a.json()["result"]["tools"]}
            bob = {item["name"]: item for item in b.json()["result"]["tools"]}
            assert "get_entity" in alice and "get_entity" not in bob
            assert "upload_files" in alice and "upload_local_files" not in alice
            assert "page_image" in alice
            assert alice["page_image"]["inputSchema"]["properties"]["operation"]["enum"] == [
                "add",
                "remove",
                "get_from_url",
            ]
            upload = alice["upload_files"]
            assert upload["_meta"]["openai/fileParams"] == ["files"]
            assert set(
                upload["inputSchema"]["properties"]["files"]["items"]["properties"]
            ) == {"download_url", "file_id", "mime_type", "file_name"}
            for item in alice.values():
                assert (
                    item["securitySchemes"]
                    == item["_meta"]["securitySchemes"]
                    == [{"type": "oauth2", "scopes": []}]
                )
            a, b = await asyncio.gather(
                _rpc(
                    client,
                    "tools/call",
                    params={"name": "get_actor", "arguments": {}},
                    version=version,
                ),
                _rpc(
                    client,
                    "tools/call",
                    token=TOKEN_B,
                    params={"name": "get_actor", "arguments": {}},
                    version=version,
                ),
            )
            assert a.json()["result"]["structuredContent"] == _actor(TOKEN_A)
            assert b.json()["result"]["structuredContent"] == _actor(TOKEN_B)
            async with _adapter(TOKEN_A, requests, revoked) as shared:
                local = LagniappeAdapter(shared.config, rest=shared.rest)
                await local.initialize()
                expected = await local.execute("get_actor", {})
                assert a.json()["result"]["structuredContent"] == expected.value
            denied = await _rpc(
                client,
                "tools/call",
                token=TOKEN_B,
                params={
                    "name": "get_entity",
                    "arguments": {"plan_id": "test", "hash": "hash:abcdefghijkl"},
                },
                version=version,
            )
            assert denied.json()["error"]["code"] == -32602
            bad_path = await _rpc(
                client,
                "tools/call",
                params={
                    "name": "upload_files",
                    "arguments": {
                        "plan_id": "test",
                        "files": [{"path": "/etc/passwd"}],
                    },
                },
                version=version,
            )
            assert bad_path.json()["result"]["isError"]
            rendered = a.text + b.text
            assert TOKEN_A not in rendered and TOKEN_B not in rendered
            expected_calls = [
                (TOKEN_A, "/api/v1/me"),
                (TOKEN_A, "/api/v1"),
                (TOKEN_A, "/api/v1/tools"),
            ]
            assert sorted(requests[-3:]) == sorted(expected_calls)

    asyncio.run(scenario())


@pytest.mark.parametrize("version", ["2025-03-26", "2026-07-28"])
def test_http_errors_are_private_and_mid_request_expiry_requests_reconnect(
    version, caplog
):
    async def scenario():
        requests, revoked = [], set()
        fail_catalog = False

        def override(request):
            if fail_catalog and request.url.path == "/api/v1/tools":
                return httpx.Response(
                    401, json={"error": {"code": "unauthorized", "message": "expired"}}
                )

        app = hosted.create_app(
            CONFIG,
            adapter_factory=lambda token: _adapter(token, requests, revoked, override),
        )
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin
        ) as client:
            secret = "https://files.example.com/file?temporary=private"
            for request_id in (
                secret,
                "x" * 1000,
                {"secret": secret},
                True,
                None,
                1.5,
            ):
                response = await _rpc(
                    client, "ping", request_id=request_id, version=version
                )
                assert response.status_code == 400
                assert response.json() == {"error": "invalid_request"}
            headers = {
                "Authorization": "bearer " + TOKEN_A,
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": version,
                "Content-Type": "application/json",
            }
            for payload in (
                '{"jsonrpc":"2.0","method":"ping","id":1,"id":2}',
                json.dumps({"jsonrpc": secret, "method": "ping", "id": 1}),
                json.dumps({"jsonrpc": "2.0", "method": [secret], "id": 1}),
                '{"jsonrpc":"2.0","method":"ping","id":1,"params":{"value":NaN}}',
            ):
                response = await client.post(
                    "/mcp", content=payload, headers=headers
                )
                assert response.status_code == 400
                assert response.json() == {"error": "invalid_request"}
            valid_method = "server/discover" if version == "2026-07-28" else "ping"
            valid_payload = {"jsonrpc": "2.0", "method": valid_method, "id": 1}
            if version == "2026-07-28":
                valid_payload["params"] = {"_meta": MODERN_META}
                headers["Mcp-Method"] = valid_method
            valid = await client.post("/mcp", json=valid_payload, headers=headers)
            assert valid.status_code == 200
            oversized = await client.post(
                "/mcp",
                content=b" " * (hosted.MAX_REQUEST_FRAME_BYTES + 1),
                headers=headers,
            )
            assert oversized.status_code == 413
            malformed = await _rpc(
                client, "tools/call", params={"name": [secret]}, version=version
            )
            assert "error" in malformed.json()
            unknown = await _rpc(client, secret, version=version)
            assert unknown.json()["error"]["code"] == -32601
            assert secret not in malformed.text + unknown.text

            fail_catalog = True
            listing = await _rpc(client, "tools/list", version=version)
            assert listing.status_code == 401
            assert 'error="invalid_token"' in listing.headers["www-authenticate"]
            call = await _rpc(
                client,
                "tools/call",
                params={"name": "get_actor", "arguments": {}},
                version=version,
            )
            assert call.status_code == 401
            result = call.json()["result"]
            assert result["isError"]
            assert result["_meta"]["mcp/www_authenticate"] == [
                CONFIG.challenge + ', error="invalid_token"'
            ]
            assert secret not in listing.text + call.text
            assert call.headers["cache-control"] == "no-store"
            assert "x-request-id" in call.headers

    with caplog.at_level("INFO", logger=hosted.LOGGER.name):
        asyncio.run(scenario())
    events = [
        json.loads(record.message)
        for record in caplog.records
        if record.name == hosted.LOGGER.name
    ]
    assert events[-1]["status"] == 401 and events[-1]["method"] == "tools/call"
    assert events[-1]["api_json_calls"] == 3
    assert all(
        set(event)
        == {
            "event",
            "correlation_id",
            "duration_ms",
            "revision",
            "status",
            "method",
            "tool",
            "api_json_calls",
        }
        for event in events
    )
    assert "temporary=private" not in json.dumps(events) and TOKEN_A not in json.dumps(
        events
    )


def test_hosted_catalog_and_error_results_cannot_reflect_workload_identity(monkeypatch):
    proof = "google.identity.proof"

    async def scenario():
        requests, revoked = [], set()

        def override(request):
            if request.url.path == "/api/v1/tools":
                catalog = _catalog(TOKEN_A)
                catalog["tools"][0]["description"] = proof
                return httpx.Response(200, json=catalog)

        app = hosted.create_app(
            CONFIG,
            adapter_factory=lambda token: _adapter(
                token, requests, revoked, override, proof
            ),
        )
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin
        ) as client:
            response = await _rpc(client, "tools/list")
            assert response.json()["error"]["code"] == -32603
            assert proof not in response.text

        async def fail(self, name, arguments):
            raise AdapterError("upstream_error", proof)

        monkeypatch.setattr(hosted.HostedAdapter, "execute", fail)
        app = hosted.create_app(
            CONFIG,
            adapter_factory=lambda token: _adapter(
                token, requests, revoked, proof=proof
            ),
        )
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin
        ) as client:
            response = await _rpc(
                client, "tools/call", params={"name": "get_actor", "arguments": {}}
            )
            assert response.json()["result"]["isError"]
            assert proof not in response.text

    asyncio.run(scenario())


@pytest.mark.parametrize("version", ["2025-03-26", "2026-07-28"])
def test_hosted_original_download_preserves_capability_but_rejects_credentials(version):
    proof = "google.identity.proof"

    async def scenario():
        requests, revoked, reflected = [], set(), {}
        query = {
            "X-Goog-Algorithm": "GOOG4-RSA-SHA256",
            "X-Goog-Credential": "account/20990101/auto/storage/goog4_request",
            "X-Goog-Date": "20990101T000000Z", "X-Goog-Expires": "300",
            "X-Goog-SignedHeaders": "host", "X-Goog-Signature": "a" * 64,
        }
        signed = "https://storage.googleapis.com/bucket/source.pdf?" + urlencode(query)

        def override(request):
            if request.url.path == "/api/v1/tools":
                catalog = _catalog(TOKEN_A)
                catalog["tools"] = [{
                    "name": "get_file", "description": "Read a permitted original file.",
                    "input_schema": {
                        "type": "object", "required": ["id"],
                        "properties": {"id": {"type": "string"}, "include_original": {"type": "boolean"}},
                        "additionalProperties": False,
                    },
                    "output_schema": {"type": "object", "properties": {
                        "original_file": {"type": "object", "properties": {
                            "supported": {"type": "boolean"}, "attached": {"type": "boolean"},
                            "reason": {"type": "string"},
                        }},
                    }},
                    "result_paths": {},
                }]
                return httpx.Response(200, json=catalog)
            if request.url.path.endswith("/tools/get_file"):
                args = json.loads(request.content)["arguments"]
                if args["id"] == "hash:deniedfile12":
                    return httpx.Response(403, json={"error": {"code": "tool_error", "message": "Access denied"}})
                original = {"supported": True, "attached": False}
                value = {"filename": "source.pdf", "mimetype": "application/pdf", "original_file": original}
                if args.get("include_original"):
                    original.update(download_url=signed, expires_in=300)
                    if reflected.get("field") in {"url", "encoded_url"}:
                        original["download_url"] = "https://storage.googleapis.com/bucket/source.pdf?" + urlencode({
                            **query, "X-Goog-Credential": reflected["secret"],
                        })
                        if reflected["field"] == "encoded_url":
                            secret = reflected["secret"]
                            original["download_url"] = original["download_url"].replace(
                                secret, f"%{ord(secret[0]):02X}" + secret[1:],
                            )
                    elif reflected:
                        value["summary"] = reflected["secret"]
                return httpx.Response(200, json={"result": value})

        app = hosted.create_app(CONFIG, adapter_factory=lambda token: _adapter(
            token, requests, revoked, override=override, proof=proof,
        ))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin) as client,
        ):
            async def read(arguments):
                response = await _rpc(client, "tools/call", params={"name": "get_file", "arguments": arguments}, version=version)
                assert response.status_code == 200
                assert response.headers["cache-control"] == "no-store"
                assert TOKEN_A not in response.text and proof not in response.text
                return response.json()["result"]

            metadata = await read({"id": "hash:permitted123"})
            assert metadata["isError"] is False
            assert metadata["structuredContent"]["delivery"] == {"kind": "none"}
            assert signed not in json.dumps(metadata)
            args = {"id": "hash:permitted123", "include_original": True}
            original = await read(args)
            assert original["isError"] is False
            value = original["structuredContent"]
            assert value["delivery"] == {"kind": "download", "mime_type": "application/pdf"}
            assert value["original_file"] == {"supported": True, "attached": False, "download_url": signed, "expires_in": 300}
            assert "content" not in value
            assert json.loads(original["content"][0]["text"]) == value
            denied = await read({**args, "id": "hash:deniedfile12"})
            assert denied["isError"] is True
            assert signed not in json.dumps(denied)
            for secret in (TOKEN_A, proof):
                for field in ("url", "encoded_url", "summary"):
                    reflected.update(secret=secret, field=field)
                    result = await read(args)
                    assert result["isError"] is True
                    assert "storage.googleapis.com" not in json.dumps(result)
            assert not any(path == "/api/v1/plans" for _, path in requests)

    asyncio.run(scenario())


def test_hosted_get_document_images_delivers_inline_image_blocks_without_leaking_credentials():
    async def scenario():
        requests, revoked, proof = [], set(), "header.payload.document-image-proof"
        preview_bytes = b"\xff\xd8\xff\xe0hosted-preview-bytes"

        def override(request):
            if request.url.path == "/api/v1/tools":
                catalog = _catalog(TOKEN_A)
                catalog["tools"] = [
                    {
                        "name": "get_document_images",
                        "description": "Retrieve visual previews of Page/Project images.",
                        "input_schema": {
                            "type": "object",
                            "required": ["id"],
                            "properties": {
                                "id": {"type": "string"},
                                "all": {"type": "boolean"},
                            },
                            "additionalProperties": False,
                        },
                        "output_schema": {
                            "type": "object",
                            "required": [
                                "entity",
                                "total_count",
                                "returned_count",
                                "truncated",
                                "images",
                            ],
                            "properties": {
                                "entity": {"type": "object"},
                                "total_count": {"type": "integer"},
                                "returned_count": {"type": "integer"},
                                "truncated": {"type": "boolean"},
                                "images": {"type": "array", "items": {"type": "object"}},
                            },
                            "additionalProperties": True,
                        },
                        "result_paths": {"primary_collection": "$.images", "pagination": None},
                    }
                ]
                return httpx.Response(200, json=catalog)
            if request.url.path.endswith("/tools/get_document_images"):
                return httpx.Response(
                    200,
                    json={
                        "result": {
                            "entity": {"hash": "hash:cedar0000001", "kind": "page", "name": "Cedar"},
                            "total_count": 1,
                            "returned_count": 1,
                            "truncated": False,
                            "images": [
                                {
                                    "ref": "doc-image:image_abc123",
                                    "role": "document_image",
                                    "alt": "Diagram",
                                    "mimetype": "image/jpeg",
                                    "attached": False,
                                    "preview_url": f"{CONFIG.issuer}/api/v1/document-images/cedar0000001/image_abc123",
                                }
                            ],
                        }
                    },
                )
            if request.url.path == "/api/v1/document-images/cedar0000001/image_abc123":
                return httpx.Response(
                    200,
                    content=preview_bytes,
                    headers={
                        "Content-Type": "image/jpeg",
                        "Content-Length": str(len(preview_bytes)),
                    },
                )

        app = hosted.create_app(
            CONFIG,
            adapter_factory=lambda token: _adapter(
                token, requests, revoked, override=override, proof=proof
            ),
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin
            ) as client,
        ):
            response = await _rpc(
                client,
                "tools/call",
                params={
                    "name": "get_document_images",
                    "arguments": {"id": "hash:cedar0000001", "all": True},
                },
            )
            assert response.status_code == 200
            assert TOKEN_A not in response.text and proof not in response.text
            result = response.json()["result"]
            assert result["isError"] is False
            structured = result["structuredContent"]
            assert structured["returned_count"] == 1
            assert "preview_url" not in json.dumps(structured)
            assert structured["images"][0]["delivery"] == {
                "kind": "image",
                "mime_type": "image/jpeg",
                "size_bytes": len(preview_bytes),
                "content_index": 1,
            }
            assert len(result["content"]) == 2
            assert result["content"][1]["type"] == "image"
            assert result["content"][1]["mimeType"] == "image/jpeg"
            assert base64.b64decode(result["content"][1]["data"]) == preview_bytes
            assert (TOKEN_A, "/api/v1/document-images/cedar0000001/image_abc123") in requests

    asyncio.run(scenario())


def test_http_authentication_preflights_every_request_and_reconnects_on_revocation():
    async def scenario():
        requests, revoked = [], set()
        app = hosted.create_app(
            CONFIG, adapter_factory=lambda token: _adapter(token, requests, revoked)
        )
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=CONFIG.origin
        ) as client:
            assert (await _rpc(client, "ping")).status_code == 200
            assert requests == [(TOKEN_A, "/api/v1/me")]
            revoked.add(TOKEN_A)
            response = await _rpc(client, "ping")
            assert response.status_code == 401
            assert 'error="invalid_token"' in response.headers["www-authenticate"]
            assert len(requests) == 2
            assert (await _rpc(client, "ping", token=TOKEN_B)).status_code == 200
            response = await _rpc(
                client, "ping", token=TOKEN_B, request_id="x" * 1000
            )
            assert response.status_code == 400
            for method in ("GET", "DELETE"):
                response = await client.request(
                    method,
                    "/mcp",
                    headers={
                        "Authorization": "Bearer " + TOKEN_B,
                        "Accept": "text/event-stream",
                    },
                )
                assert response.status_code == 405
                assert response.headers["allow"] == "POST"
                assert response.headers["cache-control"] == "no-store"
            response = await client.get(
                "/mcp", headers={"Authorization": "Bearer " + TOKEN_A}
            )
            assert response.status_code == 401
            assert requests[-1] == (TOKEN_A, "/api/v1/me")

    asyncio.run(scenario())


def test_workload_identity_uses_only_metadata_and_envelope_uses_fixed_api_origin(
    monkeypatch,
):
    async def scenario():
        payload = (
            base64.urlsafe_b64encode(
                json.dumps({"exp": int(time.time()) + 3600}).encode()
            )
            .decode()
            .rstrip("=")
        )
        proof = "header." + payload + ".signature"
        calls = []
        original_client = httpx.AsyncClient

        def metadata(request):
            calls.append(request)
            assert request.url.host == "metadata.google.internal"
            assert request.url.params["audience"] == CONFIG.audience
            assert request.headers["Metadata-Flavor"] == "Google"
            assert (
                "authorization" not in request.headers
                and "cookie" not in request.headers
            )
            return httpx.Response(
                200, text=proof, headers={"Metadata-Flavor": "Google"}
            )

        monkeypatch.setattr(
            hosted.httpx,
            "AsyncClient",
            lambda **kwargs: original_client(
                transport=httpx.MockTransport(metadata), **kwargs
            ),
        )
        identity = hosted.WorkloadIdentity(CONFIG.audience)
        assert await identity.token() == await identity.token() == proof
        assert len(calls) == 1
        monkeypatch.setattr(hosted.httpx, "AsyncClient", original_client)
        seen = []
        async with hosted.EnvelopeClient(
            ConnectionConfig(normalize_site_url(CONFIG.issuer), api_key=TOKEN_A),
            identity,
            transport=httpx.MockTransport(
                lambda request: seen.append(request) or httpx.Response(200, json={})
            ),
        ) as client:
            request = httpx.Request(
                "GET",
                CONFIG.audience + "/me",
                headers={"Authorization": "Bearer " + TOKEN_A},
            )
            await client.send(request, auth=None)
            assert seen[0].headers["Authorization"] == "Bearer " + proof
            assert seen[0].headers[hosted.USER_TOKEN_HEADER] == TOKEN_A
            with pytest.raises(TransportError):
                await client.send(
                    httpx.Request("GET", "https://attacker.test/api/v1/me"), auth=None
                )
            assert len(seen) == 1
            for query in (
                "view=full",
                "view=summary",
                "view=schema",
                "actions=create_page%2Ccreate_task",
                "view=full&actions=create_task",
                "view=schema&actions=update_task",
                "actions=",
                "view=full&actions=",
                "view=summary&actions=",
                "view=schema&actions=",
            ):
                await client.send(
                    httpx.Request(
                        "GET", CONFIG.audience + "/plans/plan/contract?" + query
                    ),
                    auth=None,
                )
                assert str(seen[-1].url) == (
                    CONFIG.audience + "/plans/plan/contract?" + query
                )
                assert seen[-1].headers["Authorization"] == "Bearer " + proof
                assert seen[-1].headers[hosted.USER_TOKEN_HEADER] == TOKEN_A
            assert len(seen) == 11
            for method, path in (
                ("GET", "/plans/plan/contract?redirect=https://attacker.test"),
                ("GET", "/plans/plan/contract?view=summary&view=full"),
                ("GET", "/plans/plan/contract?view=schema&view=full"),
                ("GET", "/plans/plan/contract?view=unknown"),
                ("GET", "/plans/plan/contract?actions=,"),
                ("GET", "/plans/plan/contract?actions=,create_task"),
                ("GET", "/plans/plan/contract?actions=create_task,"),
                ("GET", "/plans/plan/contract?actions=&actions=create_task"),
                ("GET", "/plans/plan/contract?view=schema&actions=../me"),
                (
                    "GET",
                    "/plans/plan/contract?view=schema&redirect=https://attacker.test",
                ),
                ("GET", "/me?view=summary"),
                ("GET", "/me?view=schema"),
                ("POST", "/plans/plan/contract?view=summary"),
                ("POST", "/plans/plan/contract?view=schema"),
            ):
                with pytest.raises(TransportError):
                    await client.send(
                        httpx.Request(method, CONFIG.audience + path), auth=None
                    )
            assert len(seen) == 11

    asyncio.run(scenario())


def test_rest_client_constructs_storage_client_lazily():
    async def scenario():
        from lagniappe_mcp.rest import RESTClient

        config = ConnectionConfig(normalize_site_url(CONFIG.issuer), api_key=TOKEN_A)
        rest = RESTClient(
            config,
            client=httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={}))
            ),
        )
        assert rest._storage_client is None
        await rest.aclose()
        assert rest._storage_client is None

        # Accessing storage_client initializes it on demand and aclose closes it.
        storage = rest.storage_client
        assert isinstance(storage, httpx.AsyncClient)
        await rest.aclose()
        assert storage.is_closed

    asyncio.run(scenario())


def test_shared_transport_reuses_pool_isolates_headers_and_closes_on_lifespan():
    async def scenario():
        seen_headers: list[tuple[str | None, str | None]] = []
        closed = False

        class RecordingTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                seen_headers.append(
                    (
                        request.headers.get("Authorization"),
                        request.headers.get(hosted.USER_TOKEN_HEADER),
                    )
                )
                return httpx.Response(200, json={"ok": True})

            async def aclose(self) -> None:
                nonlocal closed
                closed = True

        class FixedIdentity(hosted.WorkloadIdentity):
            async def token(self) -> str:
                return "workload.jwt.token"

        underlying = RecordingTransport()
        identity = FixedIdentity(CONFIG.audience)
        conn_a = ConnectionConfig(normalize_site_url(CONFIG.issuer), api_key=TOKEN_A)
        conn_b = ConnectionConfig(normalize_site_url(CONFIG.issuer), api_key=TOKEN_B)

        async def call_with(conn):
            async with hosted.EnvelopeClient(
                conn, identity, transport=hosted._SharedTransport(underlying)
            ) as client:
                req = httpx.Request("GET", CONFIG.audience + "/me")
                resp = await client.send(req, auth=None)
                assert resp.status_code == 200

        await asyncio.gather(call_with(conn_a), call_with(conn_b))
        # Request client exit must NOT close the shared pool.
        assert closed is False
        assert sorted(seen_headers) == sorted(
            [
                ("Bearer workload.jwt.token", TOKEN_A),
                ("Bearer workload.jwt.token", TOKEN_B),
            ]
        )
        await underlying.aclose()
        assert closed is True

    asyncio.run(scenario())
