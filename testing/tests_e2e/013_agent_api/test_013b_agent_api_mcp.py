"""Real managed-server boundary coverage for the standalone MCP adapter."""

from __future__ import annotations

import base64
from copy import deepcopy
from datetime import datetime, timedelta, UTC
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import pytest
import requests
from playwright.sync_api import expect
from werkzeug.datastructures import FileStorage

from lagniappe import CONFIG
from lagniappe.core.definitions import AI
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import assets as storage_assets
from lagniappe.core.tools.database import notifications as notification_database
from runner import mcp_environment
from testing.definitions import Groups, Pages, SitePages
from testing.definitions.user_definitions import UserDefinition
from testing.elements import notifications_panel
from testing.utility.network import browser_fetch


pytestmark = pytest.mark.e2e

DRIVER = Path("testing/utility/mcp_client_driver.py")
LIFECYCLE_TOOLS = (
    "answer_question",
    "get_actor",
    "start_plan",
    "get_plan",
    "list_plans",
    "delete_plan",
    "get_plan_contract",
    "upload_local_files",
    "create_artifact",
    "update_artifact",
    "page_image",
    "submit_plan",
)
# Reviewed lifecycle input and output schemas for the ordinary API credential.
# The adapter exposes execute_plan only for a credential with that capability.
LIFECYCLE_SCHEMA_SHA256 = {
    "answer_question": (
        "99334726611ccf58a148b0814696bfa6fe08c1b2d027e946beccf5a74331c9aa",
        "f6adb29d9eb84fc5920b6c8a7bae19d4b4690f7a90003a4f076aaba06131e61d",
    ),
    "get_actor": (
        "99334726611ccf58a148b0814696bfa6fe08c1b2d027e946beccf5a74331c9aa",
        "67f1f90a7a55e2bf678291801655eb551ca5d979b914f39be9abe1ccc05daaeb",
    ),
    "start_plan": (
        "febc18d7d91a25de641e364d358574079883b24e81ad2b961c816667ac2115bb",
        "27eedcdbab603b39fc833c173477ee030af7f2837c136723c6d67260ae7a5e9e",
    ),
    "get_plan": (
        "6ddc49debd71ded568dc1b5928713313380901355a601ce131801d7a034fdc37",
        "121b6009c50f92252cb2b598cb1c97c0a636f167664c8eebef4ac7f6f77a8405",
    ),
    "list_plans": (
        "27965ad174f65b47982501478bf22c6c2adad45ca2f08e68e9feb41e73b864df",
        "39767043d5c7b036fb2eca7ee034817d81b5dbbc1d29d591dcd2026af16cb7d6",
    ),
    "delete_plan": (
        "79fdf3b7715ee289b81b9fcd675247783d2114e5b6882d555bfefa34681705c9",
        "903153f1420814b417d6c338747037411dff2be7bc84e9958f27c64f1bda3c7e",
    ),
    "get_plan_contract": (
        "337cb97fa06d416268081a87b7a7f90574031467337bbc6806554a989ca0dde3",
        "4930cf47f00e025297f0541e961c7233602cc8ebe94e69fb1f494b2c110ef32f",
    ),
    "upload_local_files": (
        "bd1236fbca284ec2a125afdbc0da60bbba3a30cac276cef82fdf7e1b1e432486",
        "42b907b0898ffa55ac81a5e04bb0b0767b8831ab422a3f85990eb4f7ed03791c",
    ),
    "create_artifact": (
        "a7171470d9f25edc69ae44a9bddc82a72abb5cddbb395f2c49bdc3e481b199d8",
        "e5eb96202c1ac458e651ef2e94ba399588dd1f36968a1d60127f136ebfcb0e4c",
    ),
    "update_artifact": (
        "dc9097bdd0745ab001b9ef9d796e6301b7099c73327921893bf79b49a371a6f4",
        "e5eb96202c1ac458e651ef2e94ba399588dd1f36968a1d60127f136ebfcb0e4c",
    ),
    "page_image": (
        "c055d8fc72ec266cbdf35ba0a81933eb23c4071a4b7a59abe42c1f0757ccc909",
        "0ad061f9c675156617eaf6ad9e3f215cd95effae566020101e1b2f7817ebdf90",
    ),
    "submit_plan": (
        "dd9ee98735d6b733ab37289d24e6bb18e7cbd584610223b99d6bfe983ee42ec9",
        "e5eb96202c1ac458e651ef2e94ba399588dd1f36968a1d60127f136ebfcb0e4c",
    ),
}
PLAN_KEYS = {
    "id",
    "status",
    "output_kind",
    "file_usage",
    "name",
    "instructions",
    "files",
    "uploads_pending",
    "contract_version",
    "preview_url",
    "review_url",
    "proposal",
    "correction",
    "superseded_by",
}
RECEIPT_KEYS = {
    "id",
    "status",
    "preview_url",
    "review_url",
    "contract_version",
    "proposal_fingerprint",
}
PRIVATE_TRANSPORT_FIELDS = {
    "api_key",
    "authorization",
    "cookie",
    "download_url",
    "expires_in",
    "session_url",
    "token",
    "upload_id",
    "upload_batch_id",
    "upload_url",
    "x-goog-signature",
}
MCP_BOUNDARY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8A"
    "AQUBAScY42YAAAAASUVORK5CYII="
)


def test_mcp_original_pdf_download_uses_existing_api_and_storage(
    get_admin, get_user,
    tmp_path,
    monkeypatch,
    setup_test_server,
):
    from google.cloud.storage import _signing

    monkeypatch.delenv("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE", raising=False)
    for cookie in setup_test_server.browser_cookies:
        if cookie["name"] == "__Host-lagniappe-e2e":
            monkeypatch.setenv("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE", cookie["value"])
    _prepare_package_environment()
    suffix = uuid4().hex
    owner = get_user(
        UserDefinition(
            name=f"Original PDF Owner {suffix}",
            email=f"pdf-owner-{suffix}@example.test",
            ai_access=AI.NONE,
        ),
        creator=get_admin(),
    )
    intruder = get_user(
        UserDefinition(
            name=f"Original PDF Intruder {suffix}",
            email=f"pdf-intruder-{suffix}@example.test",
            ai_access=AI.NONE,
        ),
        creator=get_admin(),
    )
    owner.go(SitePages.HOME)
    intruder.go(SitePages.HOME)
    source = Path("testing/files/sample_document.pdf").read_bytes()
    file = Entities.FILE.create(
        upload=FileStorage(
            stream=BytesIO(source),
            filename="source.pdf",
            content_type="application/pdf",
        ),
        data={},
        report_user=owner.entity,
    )
    file.summary = "A deliberately incomplete summary; read the original source."
    file.save()
    try:
        owner_token, intruder_token = _issue_key(owner), _issue_key(intruder)
        # Sign with a past issuance time, keeping a valid five-minute duration.
        # This exercises actual Storage expiration without a five-minute wait.
        with monkeypatch.context() as past:
            past.setattr(
                _signing,
                "_NOW",
                lambda _tz: datetime.now(UTC) - timedelta(minutes=10),
            )
            expired = storage_assets.get_signed_url(
                file.properties.file.value.path, expires_in=300
            )
        monkeypatch.setenv("LAGNIAPPE_MCP_EXPIRED_ORIGINAL", expired)
        specification = {"file_ref": f"hash:{file.hash}"}
        result = _run_driver(
            tmp_path,
            monkeypatch,
            mode="original_file",
            token=owner_token,
            specification=specification,
        )
        metadata = _structured(result["metadata"])
        assert metadata["summary"] == file.summary
        assert "content" not in metadata
        assert metadata["delivery"] == {"kind": "none"}
        assert "download_url" not in metadata["original_file"]
        assert result["original"] == {
            "filename": "source.pdf",
            "mimetype": "application/pdf",
            "delivery": {"kind": "download", "mime_type": "application/pdf"},
            "supported": True,
            "attached": False,
            "expires_in": 300,
        }
        assert (
            result["sha256"]
            == result["refreshed_sha256"]
            == hashlib.sha256(source).hexdigest()
        )
        assert result["size_bytes"] == len(source)
        assert result["mime_type"] == "application/pdf"
        assert set(result["rejected"]) == {
            "tampered_signature",
            "different_object",
            "expired",
        }
        for name, rejection in result["rejected"].items():
            assert rejection["code"] == "download_failed"
            # Storage may classify an expired signature as a bad request.
            assert rejection["status"] in ({400, 403} if name == "expired" else {403})
        denied = _run_driver(
            tmp_path,
            monkeypatch,
            mode="original_file",
            token=intruder_token,
            specification={**specification, "denied": True},
        )
        assert (
            _error(denied["denied"], code="tool_error", status=422)["message"]
            == "Access denied"
        )
    finally:
        _revoke_if_active(owner)
        _revoke_if_active(intruder)
        Entities.delete(file)


def _canonical_sha256(value) -> str:
    raw = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def test_rest_and_mcp_share_submission_validation(get_admin, get_user, tmp_path, monkeypatch, setup_test_server):
    monkeypatch.delenv("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE", raising=False)
    for cookie in setup_test_server.browser_cookies:
        if cookie["name"] == "__Host-lagniappe-e2e":
            monkeypatch.setenv("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE", cookie["value"])
    _prepare_package_environment()
    suffix = uuid4().hex
    owner = get_user(
        UserDefinition(
            name=f"Validation Parity {suffix}",
            email=f"validation-parity-{suffix}@example.test",
            groups=[Groups.all_create],
            ai_access=AI.NONE,
        ),
        creator=get_admin(),
    )
    owner.go(SitePages.HOME)
    task = Entities.TASK.create({"name": "Validation parity task", "page": owner.entity.page})
    task.save()
    proposal = {
        "summary": "Update the task deadline.", "confidence": 1,
        "actions": [{"type": "update_task", "data": {
            "entity": f"hash:{task.hash}", "changes": {"due_date": "2028-02-29"},
        }}],
    }
    invalid_date = deepcopy(proposal)
    invalid_date["actions"][0]["data"]["changes"]["due_date"] = "2026-02-29"
    missing_reference = deepcopy(proposal)
    missing_reference["actions"][0]["data"]["entity"] = "hash:zzzzzzzzzzzz"
    null_date = deepcopy(proposal)
    null_date["actions"][0]["data"]["changes"]["due_date"] = None
    invalid_schedule = {
        **proposal,
        "actions": [{"type": "create_task", "data": {
            "name": "Repeat", "page": f"hash:{task.page.hash}",
            "schedule": {"kind": "recurring", "interval": 0, "unit": "week"},
        }}],
    }
    cases = [
        {"name": "stale_version", "body": {"contract_version": 0, "proposal": proposal}},
        {"name": "shape", "body": {"proposal": {"summary": "", "confidence": 2, "actions": [], "extra": True}}},
        {"name": "file_usage", "body": {"proposal": proposal, "file_usage": [{"file": "hash:zzzzzzzzzzzz", "usage": "invalid"}]}},
        {"name": "invalid_date", "body": {"proposal": invalid_date}},
        {"name": "invalid_schedule", "body": {"proposal": invalid_schedule}},
        {"name": "missing_reference", "body": {"proposal": missing_reference}},
        {"name": "leap_date", "body": {"proposal": proposal}},
        {"name": "null_date", "body": {"proposal": null_date}},
    ]
    token = _issue_key(owner)
    try:
        result = _run_driver(tmp_path, monkeypatch, mode="submission_parity", token=token, specification={"cases": cases})
        direct, wrapped = result["defaults"]
        assert direct == wrapped
        assert direct["schema_scope"] == "summary"
        assert direct["proposal_schema"] is None
        for case in result["cases"]:
            direct, wrapped = case["pair"]
            assert direct == wrapped, case["name"]
            if case["name"] in {"leap_date", "null_date"}:
                assert direct["status"] == direct["stored"]["status"] == "ready"
                expected = "2028-02-29" if case["name"] == "leap_date" else None
                assert direct["stored"]["proposal"]["actions"][0]["data"]["changes"]["due_date"] == expected
            else:
                assert direct["http_status"] == 422, case["name"]
                assert direct["code"] == "validation_failed"
                assert direct["stored"]["status"] == "draft"
                assert direct["stored"]["proposal"] is None
        stale = result["cases"][0]["pair"][0]
        assert stale["details"]["errors"][0]["path"] == "$.contract_version"
        assert stale["details"]["errors"][0]["code"] == "contract_version"
    finally:
        _revoke_if_active(owner)


def _canonical_file_sha256(value) -> str:
    raw = (json.dumps(value, allow_nan=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )
    return hashlib.sha256(raw).hexdigest()


def _origin(value: str) -> str:
    parsed = urlsplit(value)
    return f"{parsed.scheme}://{parsed.netloc}"


def _request(
    method: str,
    path: str,
    *,
    token: str | None = None,
    body=None,
    headers: dict[str, str] | None = None,
    cookies: dict[str, str] | None = None,
) -> requests.Response:
    url = urljoin(f"{CONFIG.BASE_URL.rstrip('/')}/", path.lstrip("/"))
    if _origin(url) != _origin(CONFIG.BASE_URL):
        raise ValueError("Direct test client refused a different origin")
    request_headers = {"Accept": "application/json", **(headers or {})}
    if token is not None:
        request_headers["Authorization"] = f"Bearer {token}"
    run_cookie = os.environ.get("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE")
    request_cookies = dict(cookies or {})
    if run_cookie:
        request_cookies["__Host-lagniappe-e2e"] = run_cookie
    options = {
        "headers": request_headers,
        "cookies": request_cookies,
        "timeout": 60,
        "allow_redirects": False,
    }
    if body is not None:
        options["json"] = body
    return requests.request(
        method,
        url,
        **options,
    )


def _json_response(response: requests.Response, status: int) -> dict:
    assert response.status_code == status, response.text[:240]
    assert response.headers["Content-Type"].split(";", 1)[0] == "application/json"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Lagniappe-Build-ID"] == CONFIG.BUILD_ID
    value = response.json()
    assert isinstance(value, dict)
    return value


def _issue_key(user) -> str:
    issued = browser_fetch(user, "/users/me/api-key", method="POST")
    assert issued["status"] == 201
    assert issued["data"]["shown_once"] is True
    token = issued["data"]["token"]
    assert isinstance(token, str) and token.startswith("lgn_")
    return token


def _revoke_if_active(user) -> None:
    status = browser_fetch(user, "/users/me/api-key", method="GET")
    if status["status"] == 200 and status["data"]["credential"]["active"] is True:
        revoked = browser_fetch(user, "/users/me/api-key", method="DELETE")
        assert revoked["status"] == 200
        assert revoked["data"]["credential"]["active"] is False


def _prepare_package_environment() -> None:
    if CONFIG.hosted_e2e_runner:
        mcp_environment.check_environment()
    else:
        mcp_environment.prepare_environment()


def _run_driver(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    mode: str,
    token: str,
    specification: dict,
) -> dict:
    identifier = uuid4().hex
    specification_path = tmp_path / f"mcp-{identifier}.json"
    result_path = tmp_path / f"mcp-{identifier}-result.json"
    specification_path.write_text(
        json.dumps(specification, ensure_ascii=False), encoding="utf-8"
    )
    with monkeypatch.context() as environment:
        environment.setenv("LAGNIAPPE_URL", CONFIG.BASE_URL)
        environment.setenv("LAGNIAPPE_API_KEY", token)
        status = mcp_environment.run_python(
            [DRIVER, mode, specification_path, result_path],
            prepared=True,
        )
    assert result_path.is_file(), "The isolated MCP SDK driver returned no result."
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert status == 0, result.get("driver_error", "MCP SDK driver failed")
    assert "driver_error" not in result
    assert result["diagnostics"]["contains_sensitive_value"] is False
    assert result["diagnostics"]["invalid_events"] == 0
    assert result["diagnostics"]["max_event_bytes"] <= 8 * 1024
    assert result["diagnostics"]["truncated"] is False
    return result


def _structured(result: dict) -> object:
    assert result.get("resultType") == "complete"
    assert result.get("isError") is not True
    assert "structuredContent" in result
    return result["structuredContent"]


def _error(result: dict, *, code: str, status: int | None = None) -> dict:
    assert result.get("resultType") == "complete"
    assert result.get("isError") is True
    assert "structuredContent" not in result
    assert len(result["content"]) == 1
    assert result["content"][0]["type"] == "text"
    value = json.loads(result["content"][0]["text"])
    assert value["code"] == code
    if status is not None:
        assert value["http_status"] == status
    return value


def _assert_human_url(value: str, *, preview: bool) -> None:
    parsed = urlsplit(value)
    assert _origin(value) == _origin(CONFIG.BASE_URL)
    pattern = (
        r"/tools/api-plan/[A-Za-z0-9_-]{12}"
        if preview
        else r"/tools/reports/[A-Za-z0-9_-]+"
    )
    assert re.fullmatch(pattern, parsed.path)
    assert parsed.query == parsed.fragment == ""


def _assert_no_private_transport(value: object) -> None:
    if isinstance(value, dict):
        assert not PRIVATE_TRANSPORT_FIELDS.intersection(value)
        for child in value.values():
            _assert_no_private_transport(child)
    elif isinstance(value, list):
        for child in value:
            _assert_no_private_transport(child)
    elif isinstance(value, str):
        assert "storage.googleapis.com" not in value
        assert "x-goog-" not in value.casefold()


def _assert_safe_plan(
    result: dict, *, tool: str, status: str, context: str | None = None
) -> dict:
    value = _structured(result)
    assert isinstance(value, dict)
    expected_keys = (
        PLAN_KEYS
        | {"original_brief"}
        | (
            {"execution", "action_summary"}
            if value["output_kind"] == "proposal"
            else set()
        )
        | ({"context"} if context else set())
    )
    assert set(value) in (expected_keys, expected_keys - {"proposal"})
    assert "tool" not in value
    assert value["status"] == status
    _assert_no_private_transport(value)
    if context:
        assert set(value["context"]) == {context}
    _assert_human_url(value["preview_url"], preview=True)
    _assert_human_url(value["review_url"], preview=False)
    return value


def _assert_mcp_contract(contract: dict, *, tool: str, compact: bool = False) -> None:
    _assert_no_private_transport(contract)
    assert "submission_format" not in contract
    assert "tool" not in contract
    submission = contract["mcp_submission"]
    assert set(submission) == {
        "contract_version",
        "proposal",
        "proposal_schema",
        "file_usage",
        "instructions",
    }
    assert submission["contract_version"] == contract["contract_version"] == 12
    assert submission["proposal"] == {}
    assert submission["proposal_schema"] == "$.proposal_schema"
    assert submission["instructions"].startswith("Call submit_plan")
    if compact:
        assert "get_plan_contract" in submission["instructions"]
        assert "view=full" in submission["instructions"]
        assert "workflow_rules" not in contract
        return
    assert "to this contract object" in submission["instructions"]
    assert "refreshes summary context" in submission["instructions"]
    assert "API validates the submission" in submission["instructions"]
    workflow = "\n".join(contract["workflow_rules"])
    assert "fetch the latest contract and submit it" not in workflow
    assert "Fetch this contract after finalizing uploads" not in workflow
    assert "user requests saving an answer or workspace changes" in workflow
    assert "file_usage" in workflow


def _assert_safe_receipt(result: dict, *, status: str) -> dict:
    value = _structured(result)
    assert isinstance(value, dict) and set(value) == RECEIPT_KEYS | (
        {"action_summary"} if status == "ready" else set()
    )
    assert value["status"] == status
    assert not PRIVATE_TRANSPORT_FIELDS.intersection(value)
    _assert_human_url(value["preview_url"], preview=True)
    _assert_human_url(value["review_url"], preview=False)
    return value


def _expected_catalog_input(schema: dict) -> dict:
    result = deepcopy(schema)
    result.setdefault("properties", {})["plan_id"] = {
        "type": "string",
        "minLength": 1,
        "maxLength": 2048,
        "description": "Optional existing Plan ID for report-scoped work. Omit for ordinary questions, task lookups and workspace reads; no Plan is created.",
    }
    result.setdefault("required", [])
    return result


def _assert_catalog_matches_live_rest(tools: list[dict], catalog: dict) -> None:
    assert len(tools) <= 64
    assert (
        len(json.dumps(tools, ensure_ascii=False).encode("utf-8")) <= 12 * 1024 * 1024
    )
    by_name = {tool["name"]: tool for tool in tools}
    rest_by_name = {tool["name"]: tool for tool in catalog["tools"]}
    if "get_entities" in rest_by_name:
        rest_by_name.pop("get_entity", None)  # Legacy call is hidden in the model's menu.
    assert list(by_name) == [*LIFECYCLE_TOOLS, *sorted(rest_by_name)]
    assert not set(LIFECYCLE_TOOLS).intersection(rest_by_name)
    assert all(re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name) for name in by_name)
    assert len(by_name) == len(tools)

    for name, expected_hashes in LIFECYCLE_SCHEMA_SHA256.items():
        assert (
            _canonical_sha256(by_name[name]["inputSchema"]),
            _canonical_sha256(by_name[name]["outputSchema"]),
        ) == expected_hashes, name

    # The adapter preserves REST descriptions and adds transport-specific
    # guidance for selected reads; these additions shipped in local 0.1.6.
    description_guidance = {
        "query_workspace_filter": (
            "Preserve counts, continuation/truncation flags, and partial errors.",
            "never start another Plan to change output formatting.",
        ),
        "search_entities": (
            "Returned hits are view-authorized; reuse their evidence.",
            "Load full details only for information missing from the results.",
        ),
        "get_entity": (
            "Reuse attached Form schemas and other returned evidence;",
            "fetch again only for missing information or relevant changes.",
        ),
        "get_entities": (
            "Reuse attached Form schemas and other returned evidence;",
            "fetch again only for missing information or relevant changes.",
        ),
        "get_document_images": (
            "MCP delivers bounded visual previews inline as image content blocks",
            "delivery.content_index matching its image block.",
        ),
    }
    for name, rest_tool in rest_by_name.items():
        published = by_name[name]
        assert published["inputSchema"] == _expected_catalog_input(
            rest_tool["input_schema"]
        )
        assert published["_meta"] == {
            "lagniappe/resultPaths": rest_tool["result_paths"]
        }
        if name != "get_file":
            if name in description_guidance:
                assert published["description"].startswith(
                    rest_tool["description"] + " "
                )
                for guidance in description_guidance[name]:
                    assert guidance in published["description"]
            else:
                assert published["description"] == rest_tool["description"]
            if name != "get_document_images":
                assert published["outputSchema"] == rest_tool["output_schema"]

    get_doc_images = by_name["get_document_images"]["outputSchema"]
    assert get_doc_images["additionalProperties"] is False
    assert set(get_doc_images["properties"]) == {
        "entity",
        "total_count",
        "returned_count",
        "truncated",
        "omitted_images",
        "images",
    }
    doc_image_item = get_doc_images["properties"]["images"]["items"]
    assert doc_image_item["additionalProperties"] is False
    assert "preview_url" not in doc_image_item["properties"]
    assert not PRIVATE_TRANSPORT_FIELDS.intersection(doc_image_item["properties"])
    assert doc_image_item["properties"]["delivery"]["additionalProperties"] is False

    get_file = by_name["get_file"]["outputSchema"]
    assert not PRIVATE_TRANSPORT_FIELDS.intersection(get_file["properties"])
    assert set(get_file["properties"]["original_file"]["properties"]) == {
        "supported",
        "attached",
        "reason",
        "download_url",
        "expires_in",
    }
    assert get_file["properties"]["original_file"]["additionalProperties"] is False
    assert get_file["properties"]["delivery"]["additionalProperties"] is False
    assert set(get_file["properties"]) == {
        "hash",
        "display_name",
        "filename",
        "mimetype",
        "large",
        "summary",
        "is_public",
        "public_url",
        "is_artifact",
        "created",
        "modified",
        "permissions",
        "url",
        "content",
        "error",
        "original_file",
        "delivery",
    }
    assert get_file["additionalProperties"] is False


# @styles modal.wrapper modal.content modal.header modal.actions button.close label.default
# @template notifications.html::item
def test_managed_mcp_adapter_exercises_the_real_api_boundary(
    get_admin, get_user,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    setup_test_server,
) -> None:
    monkeypatch.delenv("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE", raising=False)
    for cookie in setup_test_server.browser_cookies:
        if cookie["name"] == "__Host-lagniappe-e2e":
            monkeypatch.setenv("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE", cookie["value"])
    with monkeypatch.context() as guarded:
        guarded.setattr(
            requests,
            "request",
            lambda *args, **kwargs: pytest.fail(
                "A foreign-origin request reached the network boundary"
            ),
        )
        with pytest.raises(ValueError, match="different origin"):
            _request("GET", "https://storage.googleapis.com/object", token="test-only")
    _prepare_package_environment()
    owner = get_admin()
    owner.go(SitePages.HOME)
    readable_page = Pages.test_create_page.get(owner)

    suffix = uuid4().hex
    intruder = get_user(
        UserDefinition(
            name=f"MCP Boundary Intruder {suffix}",
            email=f"mcp-boundary-intruder-{suffix}@example.test",
            ai_access=AI.NONE,
        ),
        creator=owner,
    )
    intruder.go(SitePages.HOME)

    owner_token = _issue_key(owner)
    intruder_token = _issue_key(intruder)
    upload_path = tmp_path / "mcp-boundary-image.png"
    upload_path.write_bytes(MCP_BOUNDARY_PNG)

    try:
        discovery_response = _request("GET", "/api/v1", token=owner_token)
        discovery = _json_response(discovery_response, 200)
        assert discovery["version"] == "v1"
        assert isinstance(discovery["contract_version"], int)
        expected_api_origin = _origin(CONFIG.BASE_URL)
        for field, path in {
            "base_url": "/api/v1",
            "openapi_url": "/api/v1/openapi.json",
            "actor_url": "/api/v1/me",
            "tools_url": "/api/v1/tools",
            "plans_url": "/api/v1/plans",
            "client_skill_url": "/api/v1/client-skill.md",
            "connector_skill_url": "/api/v1/connector-skill.md",
        }.items():
            assert discovery[field] == f"{expected_api_origin}{path}"

        openapi = _json_response(
            _request("GET", "/api/v1/openapi.json", token=owner_token), 200
        )
        assert openapi["openapi"] == "3.1.0"
        expected_methods = {
            "/api/v1/answer-context": {"get"},
            "/api/v1/document-images/{entity_id}/{image_name}": {"get"},
            "/api/v1/tools/{tool_name}": {"post"},
            "/api/v1": {"get"},
            "/api/v1/client-skill.md": {"get"},
            "/api/v1/connector-skill.md": {"get"},
            "/api/v1/me": {"get"},
            "/api/v1/plans": {"get", "post"},
            "/api/v1/plans/{plan_id}": {"get", "delete"},
            "/api/v1/plans/{plan_id}/artifacts": {"post", "patch"},
            "/api/v1/plans/{plan_id}/contract": {"get"},
            "/api/v1/plans/{plan_id}/page-image": {"post"},
            "/api/v1/plans/{plan_id}/submit": {"post"},
            "/api/v1/plans/{plan_id}/execute": {"post"},
            "/api/v1/plans/{plan_id}/tools/{tool_name}": {"post"},
            "/api/v1/plans/{plan_id}/uploads": {"post"},
            "/api/v1/plans/{plan_id}/uploads/finalize": {"post"},
            "/api/v1/plans/{plan_id}/uploads/from-url": {"post"},
            "/api/v1/tools": {"get"},
        }
        assert set(openapi["paths"]) == set(expected_methods)
        assert all(
            set(openapi["paths"][path]) == methods
            for path, methods in expected_methods.items()
        )
        upload_schema = openapi["components"]["schemas"]["UploadFile"]
        assert upload_schema["additionalProperties"] is False
        assert upload_schema["required"] == ["filename", "size"]
        assert {
            name: schema["type"] for name, schema in upload_schema["properties"].items()
        } == {
            "filename": "string",
            "content_type": "string",
            "size": "integer",
        }

        catalog = _json_response(
            _request("GET", "/api/v1/tools", token=owner_token), 200
        )
        assert catalog["view"] == "full"
        assert catalog["selected_count"] == len(catalog["tools"])

        invalid_plan = _json_response(
            _request(
                "POST",
                "/api/v1/plans",
                token=owner_token,
                body={
                    "name": "MCP upload declaration parity",
                    "instructions": "Validate rejected upload declarations.",
                },
            ),
            201,
        )
        forbidden_execution = _json_response(_request(
            "POST", f"/api/v1/plans/{invalid_plan['id']}/execute",
            token=owner_token, body={},
        ), 403)
        assert forbidden_execution["error"]["code"] == "execution_forbidden"
        invalid_upload_path = f"/api/v1/plans/{invalid_plan['id']}/uploads"
        invalid_declarations = (
            (
                {"files": [{"filename": "note.txt", "size": 1, "extra": True}]},
                "unsupported_field",
                "$.files[0]",
            ),
            (
                {"files": [{"filename": 7, "size": 1}]},
                "invalid_file",
                "$.files[0].filename",
            ),
            (
                {"files": [{"filename": "note.txt", "content_type": 7, "size": 1}]},
                "invalid_content_type",
                "$.files[0].content_type",
            ),
        )
        for declaration, code, path in invalid_declarations:
            rejected = _json_response(
                _request(
                    "POST",
                    invalid_upload_path,
                    token=owner_token,
                    body=declaration,
                ),
                422,
            )
            assert rejected["error"]["code"] == code
            assert rejected["error"]["details"]["path"] == path

        hostile_headers = {
            "Host": "credential-thief.invalid",
            "X-Forwarded-Host": "credential-thief.invalid",
        }
        hostile = _request("GET", "/api/v1", token=owner_token, headers=hostile_headers)
        assert hostile.status_code == 200 or 400 <= hostile.status_code < 500
        assert "credential-thief.invalid" not in hostile.text
        forwarded = _json_response(
            _request(
                "GET",
                f"/api/v1/plans/{invalid_plan['id']}/contract",
                token=owner_token,
                headers={"X-Forwarded-Host": "credential-thief.invalid"},
            ),
            200,
        )
        submission = forwarded["submission_format"]
        assert submission["method"] == "POST"
        assert submission["url"] == (
            f"{expected_api_origin}/api/v1/plans/{invalid_plan['id']}/submit"
        )
        assert submission["contract_version"] == forwarded["contract_version"] == 12
        assert submission["body"] == {
            "contract_version": 12,
            "proposal": {},
            "file_usage": [],
        }
        assert set(submission) == {"method", "url", "contract_version", "body", "rule"}
        assert "credential-thief.invalid" not in json.dumps(forwarded)

        listed_plans = _json_response(
            _request("GET", "/api/v1/plans?status=draft", token=owner_token),
            200,
        )
        assert any(
            item["id"] == invalid_plan["id"] and "proposal" not in item
            for item in listed_plans["plans"]
        )
        deleted_plan = _json_response(
            _request(
                "DELETE",
                f"/api/v1/plans/{invalid_plan['id']}",
                token=owner_token,
            ),
            200,
        )
        assert deleted_plan == {"deleted": True, "id": invalid_plan["id"]}
        _json_response(
            _request(
                "GET",
                f"/api/v1/plans/{invalid_plan['id']}",
                token=owner_token,
            ),
            404,
        )

        browser_state = {
            cookie["name"]: cookie["value"] for cookie in owner.page.context.cookies()
        }
        csrf_token = owner.page.locator("#token").input_value()
        notification_counts = notification_database.ensure_notification_aggregate(
            owner.entity
        )
        starting_notifications = (
            notification_counts["ordinary_count"]
            + notification_counts["unread_message_count"]
        )
        workflow = _run_driver(
            tmp_path,
            monkeypatch,
            mode="workflow",
            token=owner_token,
            specification={
                "upload_path": str(upload_path),
                "search_name": readable_page.entity.name,
                "page_ref": f"hash:{readable_page.entity.hash}",
                "revoke": {
                    "cookies": browser_state,
                    "csrf_token": csrf_token,
                },
            },
        )
        _assert_catalog_matches_live_rest(workflow["tools"], catalog)

        actor = _structured(workflow["actor"])
        assert actor["user"]["hash"] == owner.entity.hash
        assert actor["user"]["name"] == owner.name
        assert actor["capabilities"] == {
            "plans": True,
            "execute_plan": False,
        }
        assert actor["credential"]["active"] is True
        assert _structured(workflow["answer_context"])["report_created"] is False
        schema_values = _structured(workflow["schema_values"])
        assert schema_values["entity"]["hash"] == f"hash:{readable_page.entity.hash}"
        if schema_values["form"]:
            assert isinstance(schema_values["values"], dict)
            assert set(schema_values["values"]) <= {
                field["id"] for field in schema_values["schema"]
            }
        else:
            assert schema_values["values"] is None
        assert any(
            item.get("hash") == f"hash:{readable_page.entity.hash}"
            for item in _structured(workflow["plan_free_search"])
        )

        ask_start = _assert_safe_plan(
            workflow["ask"]["start"], tool="ask", status="draft", context="contract"
        )
        search = _structured(workflow["ask"]["search"])
        assert isinstance(search, list) and search
        readable_matches = [
            item
            for item in search
            if item.get("hash") == f"hash:{readable_page.entity.hash}"
        ]
        assert len(readable_matches) == 1
        assert readable_matches[0]["permissions"] == {
            "can_view": True,
            "can_edit": True,
            "can_create": True,
        }
        ask_contract = ask_start["context"]["contract"]
        _assert_mcp_contract(ask_contract, tool="ask", compact=True)
        assert ask_contract["schema_scope"] == "selected"
        assert ask_contract["schema_actions"] == []
        assert ask_contract["proposal_schema"]["properties"]["actions"] == {"type": "array", "maxItems": 0}
        assert ask_contract["required_file_refs"] == []
        ask_receipt = _assert_safe_receipt(
            workflow["ask"]["receipt"], status="complete"
        )
        ask_get = _assert_safe_plan(
            workflow["ask"]["get"], tool="ask", status="complete"
        )
        assert ask_get["id"] == ask_start["id"] == ask_receipt["id"]
        assert ask_get["proposal"]["actions"] == []

        create_start = _assert_safe_plan(
            workflow["create"]["start"],
            tool="create",
            status="draft",
            context="contract",
        )
        create_contract = create_start["context"]["contract"]
        _assert_mcp_contract(create_contract, tool="create", compact=True)
        assert "create_page" in create_contract["permissions"]["allowed_actions"]
        assert create_contract["schema_scope"] == "selected"
        assert set(create_contract["proposal_schema"]["$defs"]) == {
            "create_page",
            "create_task",
        }
        selected_contract = _structured(workflow["create"]["selected_contract"])
        assert selected_contract["schema_scope"] == "selected"
        assert "workflow_rules" not in selected_contract
        assert "submission_format" not in selected_contract
        assert selected_contract["mcp_submission"]["contract_version"] == 12
        assert set(selected_contract["proposal_schema"]["$defs"]) == {
            "create_page",
            "create_task",
        }
        create_receipt = _assert_safe_receipt(
            workflow["create"]["receipt"], status="ready"
        )
        create_get = _assert_safe_plan(
            workflow["create"]["get"], tool="create", status="ready"
        )
        assert "proposal" not in create_get
        replacement_receipt = _assert_safe_receipt(
            workflow["create"]["replacement_receipt"], status="ready"
        )
        replacement_get = _assert_safe_plan(
            workflow["create"]["replacement_get"], tool="create", status="ready"
        )
        assert {
            create_start["id"],
            create_receipt["id"],
            create_get["id"],
            replacement_receipt["id"],
            replacement_get["id"],
        } == {create_start["id"]}
        assert replacement_get["proposal"]["summary"] == (
            "Create the revised field guide Page."
        )
        assert replacement_get["name"] == "MCP revised Create"
        assert (
            replacement_get["instructions"]
            == "Prepare the revised field guide Page for browser review."
        )
        assert replacement_get["original_brief"]["name"] == "MCP live Create"
        assert (
            "Revised before browser review."
            in replacement_get["proposal"]["actions"][0]["data"]["document_markdown"]
        )

        update_start = _assert_safe_plan(
            workflow["update"]["start"],
            tool="organize",
            status="draft",
            context="contract",
        )
        update_context = update_start["context"]["contract"]
        assert update_context["proposal_schema"] is None
        assert "guidance_requirements" not in update_context
        update_contract = _structured(workflow["update"]["contract"])
        _assert_mcp_contract(update_contract, tool="organize")
        assert update_contract["required_file_refs"] == []
        assert set(update_contract["proposal_schema"]["$defs"]) == {
            "update_page",
            "complete_task",
        }
        assert "create_task" in update_contract["permissions"]["allowed_actions"]
        assert "create_page" in update_contract["permissions"]["allowed_actions"]
        _assert_safe_receipt(workflow["update"]["receipt"], status="ready")
        update_get = _assert_safe_plan(
            workflow["update"]["get"], tool="organize", status="ready"
        )
        assert (
            update_get["proposal"]["actions"][0]["data"]["entity"]
            == f"hash:{readable_page.entity.hash}"
        )
        assert (
            update_get["proposal"]["actions"][0]["data"]["changes"]["name"]
            == "Proposed MCP Page name"
        )

        organize_start = _assert_safe_plan(
            workflow["organize"]["start"],
            tool="organize",
            status="draft",
            context="contract",
        )
        assert organize_start["context"]["contract"]["proposal_schema"] is None
        guidelines = _structured(workflow["organize"]["guidelines"])
        assert guidelines["task"] == "filing"
        assert (
            "Author final form values using exact target schema ids"
            in guidelines["guidelines"]
        )
        assert (
            "No action contains submission-generation fields"
            not in guidelines["guidelines"]
        )
        organize_contract_before = _structured(
            workflow["organize"]["contract_before_upload"]
        )
        _assert_mcp_contract(organize_contract_before, tool="organize")
        assert organize_contract_before["required_file_refs"] == []
        _error(workflow["organize"]["invalid_type"], code="input_validation_failed")
        _error(workflow["organize"]["invalid_field"], code="input_validation_failed")
        upload = _structured(workflow["organize"]["upload"])
        _assert_no_private_transport(upload)
        assert set(upload) == {"plan", "upload_inventory", "context"}
        assert set(upload["context"]) == {"contract"}
        assert workflow["organize"]["uploaded_count"] == 1
        assert upload["plan"]["files"] == upload["upload_inventory"]
        assert str(upload_path) not in json.dumps(upload)
        organize_contract = upload["context"]["contract"]
        _assert_mcp_contract(organize_contract, tool="organize", compact=True)
        assert "schema_actions" not in organize_contract
        assert organize_contract["proposal_schema"] is None
        assert organize_contract["schema_scope"] == "summary"
        organize_selected = _structured(workflow["organize"]["selected_contract"])
        assert organize_selected["schema_scope"] == "selected"
        assert "workflow_rules" not in organize_selected
        assert "upload_inventory" not in organize_selected
        assert set(organize_selected["proposal_schema"]["$defs"]) == {
            "create_task",
            "attach_file",
            "summarize_file",
        }
        assert organize_contract["required_file_refs"] == [
            organize_contract["upload_inventory"]["files"][0]["ref"]
        ]
        assert organize_contract["upload_inventory"]["status"] == "finalized"
        assert organize_contract["permissions"]["allowed_actions"]
        assert (
            organize_contract["upload_inventory"]["files"] == upload["upload_inventory"]
        )
        for tool in ("create", "organize"):
            assert workflow[tool]["schedule_checks"] == {
                "recurring": True,
                "periodic": True,
                "weekly": True,
                "monthly": True,
                "yearly": True,
                "missing_interval": False,
                "zero_interval": False,
                "missing_periodic_description": False,
                "missing_mode": False,
                "empty_days": False,
                "invalid_weekday": False,
                "missing_month_day": False,
                "missing_year_month": False,
            }
        file_metadata = _structured(workflow["organize"]["file_metadata"])
        assert file_metadata["delivery"] == {"kind": "none"}
        assert len(workflow["organize"]["file_metadata"]["content"]) == 1
        file_original = _structured(workflow["organize"]["file_original"])
        assert file_original["delivery"] == {
            "kind": "image",
            "mime_type": "image/png",
            "size_bytes": len(MCP_BOUNDARY_PNG),
            "content_index": 1,
        }
        original_content = workflow["organize"]["file_original"]["content"]
        assert len(original_content) == 2
        assert original_content[1] == {
            "type": "image",
            "data": base64.b64encode(MCP_BOUNDARY_PNG).decode("ascii"),
            "mimeType": "image/png",
        }
        serialized_original = json.dumps(workflow["organize"]["file_original"])
        assert not PRIVATE_TRANSPORT_FIELDS.intersection(file_original)
        assert "storage.googleapis.com" not in serialized_original
        assert "x-goog-" not in serialized_original.casefold()
        organize_receipt = _assert_safe_receipt(
            workflow["organize"]["receipt"], status="ready"
        )
        organize_get = _assert_safe_plan(
            workflow["organize"]["get"], tool="organize", status="ready"
        )
        assert "proposal" not in organize_get
        assert organize_get["id"] == organize_start["id"] == organize_receipt["id"]
        assert organize_get["files"] == upload["upload_inventory"]

        assert workflow["revocation"]["status"] == 200
        assert workflow["revocation"]["body"]["credential"]["active"] is False
        _error(workflow["revoked_call"], code="unauthorized", status=401)

        foreign = _run_driver(
            tmp_path,
            monkeypatch,
            mode="foreign",
            token=intruder_token,
            specification={"plan_id": create_start["id"]},
        )
        assert [tool["name"] for tool in foreign["tools"]] == [
            tool["name"] for tool in workflow["tools"]
        ]
        _error(foreign["foreign_plan"], code="not_found", status=404)

        owner.go(SitePages.HOME)
        notifications = owner.locate("[data-role='notifications']")
        expect(notifications).to_have_attribute(
            "aria-label", f"Notifications: {starting_notifications + 4}"
        )
        notifications.click()
        panel = notifications_panel(owner.page)
        expect(panel).to_be_visible()
        for published in (ask_start, create_start, update_start, organize_start):
            target = panel.locator(
                f"[data-role='target'][href='/tools/reports/{published['id']}']"
            )
            expect(target).to_have_count(1)
            expect(target).to_be_visible()
        expect(panel).to_contain_text("AI report is ready.")

        review_response = owner.page.goto(
            create_receipt["review_url"], wait_until="load"
        )
        assert review_response is not None and review_response.status == 200
        expect(owner.page.get_by_role("button", name="Execute")).to_be_visible()
        assert {"execute", "execute_plan"}.isdisjoint(tool["name"] for tool in workflow["tools"])

        hostile_setup = _request(
            "GET",
            owner.suffix(),
            headers=hostile_headers,
            cookies=browser_state,
        )
        assert (
            hostile_setup.status_code == 200 or 400 <= hostile_setup.status_code < 500
        )
        assert "credential-thief.invalid" not in hostile_setup.text
    finally:
        _revoke_if_active(owner)
        _revoke_if_active(intruder)


def test_page_image_api_and_browser_review_flow(
    get_admin,
    get_user,
    monkeypatch: pytest.MonkeyPatch,
    setup_test_server,
) -> None:
    """Verify staged upload -> page-image review thumbnail -> execute -> replace/remove."""
    monkeypatch.delenv("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE", raising=False)
    for cookie in setup_test_server.browser_cookies:
        if cookie["name"] == "__Host-lagniappe-e2e":
            monkeypatch.setenv("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE", cookie["value"])
    suffix = uuid4().hex
    owner = get_user(
        UserDefinition(
            name=f"Page Image Reviewer {suffix[:8]}",
            email=f"page-image-reviewer-{suffix}@example.test",
            admin=True,
        ),
        creator=get_admin(),
    )
    owner.go(SitePages.HOME)
    target_page = Pages.test_create_page.get(owner)
    page_ref = f"hash:{target_page.entity.hash}"
    token = _issue_key(owner)
    try:
        # 1. Editable Page read projection exposes has_image.
        read_before = _json_response(
            _request(
                "POST",
                "/api/v1/tools/get_entities",
                token=token,
                body={"arguments": {"ids": [page_ref], "view": "edit"}},
            ),
            200,
        )
        assert read_before["result"]["results"][0]["entity"]["has_image"] is False

        # 2. Invalid non-HTTPS URL is rejected fast with HTTP 422.
        plan = _json_response(
            _request(
                "POST",
                "/api/v1/plans",
                token=token,
                body={"instructions": "Add a cover image to the page."},
            ),
            201,
        )
        bad_url = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{plan['id']}/uploads/from-url",
                token=token,
                body={"url": "http://127.0.0.1/not-https.png"},
            ),
            422,
        )
        assert bad_url["error"]["code"] == "invalid_url"

        # 3. Upload a real PNG into the draft Plan and submit standalone page-image add.
        sessions = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{plan['id']}/uploads",
                token=token,
                body={
                    "files": [
                        {
                            "filename": "cover.png",
                            "content_type": "image/png",
                            "size": len(MCP_BOUNDARY_PNG),
                        }
                    ]
                },
            ),
            201,
        )
        put_resp = requests.put(
            sessions["uploads"][0]["session_url"],
            data=MCP_BOUNDARY_PNG,
            headers={"Content-Type": "image/png"},
            timeout=30,
            allow_redirects=False,
        )
        assert put_resp.status_code in (200, 201), put_resp.text[:240]
        finalized = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{plan['id']}/uploads/finalize",
                token=token,
                body={"upload_batch_id": sessions["upload_batch_id"]},
            ),
            200,
        )
        file_ref = finalized["files"][0]["ref"]

        add_receipt = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{plan['id']}/page-image",
                token=token,
                body={"operation": "add", "page": page_ref, "file": file_ref},
            ),
            200,
        )
        assert add_receipt["status"] == "ready"

        # 4. Browser review shows a same-origin /assets/... thumbnail preview, then executes.
        review_resp = owner.page.goto(add_receipt["review_url"], wait_until="load")
        assert review_resp is not None and review_resp.status == 200
        preview_img = owner.page.locator("[data-role='proposal-image-preview']")
        expect(preview_img).to_have_count(1)
        expect(preview_img).to_be_visible()
        src = preview_img.get_attribute("src") or ""
        assert src.startswith("/assets/")
        owner.page.get_by_role("button", name="Execute").click()
        expect(owner.page.locator("[data-role='report-result']")).to_contain_text(
            "Work done.", timeout=30_000
        )

        read_after_add = _json_response(
            _request(
                "POST",
                "/api/v1/tools/get_entities",
                token=token,
                body={"arguments": {"ids": [page_ref], "view": "edit"}},
            ),
            200,
        )
        assert read_after_add["result"]["results"][0]["entity"]["has_image"] is True

        # 5. Standalone remove_page_image Plan executes and clears has_image.
        remove_plan = _json_response(
            _request(
                "POST",
                "/api/v1/plans",
                token=token,
                body={"instructions": "Remove the page image."},
            ),
            201,
        )
        remove_receipt = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{remove_plan['id']}/page-image",
                token=token,
                body={"operation": "remove", "page": page_ref},
            ),
            200,
        )
        assert remove_receipt["status"] == "ready"
        owner.page.goto(remove_receipt["review_url"], wait_until="load")
        owner.page.get_by_role("button", name="Execute").click()
        expect(owner.page.locator("[data-role='report-result']")).to_contain_text(
            "Work done.", timeout=30_000
        )

        read_after_remove = _json_response(
            _request(
                "POST",
                "/api/v1/tools/get_entities",
                token=token,
                body={"arguments": {"ids": [page_ref], "view": "edit"}},
            ),
            200,
        )
        assert read_after_remove["result"]["results"][0]["entity"]["has_image"] is False
    finally:
        _revoke_if_active(owner)


def test_document_image_api_and_browser_review_flow(
    get_admin,
    get_user,
    monkeypatch: pytest.MonkeyPatch,
    setup_test_server,
) -> None:
    """Verify staged document_image -> 422 rejections -> preview thumbnail -> isolated execute -> edit round-trip."""
    monkeypatch.delenv("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE", raising=False)
    for cookie in setup_test_server.browser_cookies:
        if cookie["name"] == "__Host-lagniappe-e2e":
            monkeypatch.setenv("LAGNIAPPE_HOSTED_E2E_TEST_COOKIE", cookie["value"])
    suffix = uuid4().hex
    owner = get_user(
        UserDefinition(
            name=f"Doc Image Reviewer {suffix[:8]}",
            email=f"doc-image-reviewer-{suffix}@example.test",
            admin=True,
        ),
        creator=get_admin(),
    )
    owner.go(SitePages.HOME)
    target_page = Pages.test_create_page.get(owner)
    page_ref = f"hash:{target_page.entity.hash}"
    token = _issue_key(owner)
    try:
        # 1. Start a draft Plan, upload a real PNG, and verify Contract v12 exposes document_image.
        plan = _json_response(
            _request(
                "POST",
                "/api/v1/plans",
                token=token,
                body={"instructions": "Add an inline image to the page document."},
            ),
            201,
        )
        sessions = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{plan['id']}/uploads",
                token=token,
                body={
                    "files": [
                        {
                            "filename": "inline-panel.png",
                            "content_type": "image/png",
                            "size": len(MCP_BOUNDARY_PNG),
                        }
                    ]
                },
            ),
            201,
        )
        put_resp = requests.put(
            sessions["uploads"][0]["session_url"],
            data=MCP_BOUNDARY_PNG,
            headers={"Content-Type": "image/png"},
            timeout=30,
            allow_redirects=False,
        )
        assert put_resp.status_code in (200, 201), put_resp.text[:240]
        finalized = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{plan['id']}/uploads/finalize",
                token=token,
                body={"upload_batch_id": sessions["upload_batch_id"]},
            ),
            200,
        )
        png_ref = finalized["files"][0]["ref"]

        contract = _json_response(
            _request(
                "GET",
                f"/api/v1/plans/{plan['id']}/contract?view=full",
                token=token,
            ),
            200,
        )
        assert contract["contract_version"] == 12
        assert "document_image" in (
            contract["file_usage_schema"]["items"]["properties"]["usage"]["enum"]
        )

        # 2. Arbitrary external image URL in document_markdown is rejected with HTTP 422.
        ext_rejected = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{plan['id']}/submit",
                token=token,
                body={
                    "contract_version": 12,
                    "file_usage": [{"file": png_ref, "usage": "evidence"}],
                    "proposal": {
                        "summary": "Attempt external hotlink.",
                        "confidence": 0.9,
                        "issues": [],
                        "actions": [
                            {
                                "id": "bad-ext",
                                "type": "append_page_document",
                                "data": {
                                    "page": page_ref,
                                    "document_markdown": "![Hotlink](https://evil.example/img.png)",
                                },
                            }
                        ],
                    },
                },
            ),
            422,
        )
        assert "External or direct image URLs" in ext_rejected["error"]["message"]

        # 3. SVG staged upload classified as document_image is rejected with HTTP 422.
        svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'
        svg_plan = _json_response(
            _request(
                "POST",
                "/api/v1/plans",
                token=token,
                body={"instructions": "Embed an SVG image."},
            ),
            201,
        )
        svg_sessions = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{svg_plan['id']}/uploads",
                token=token,
                body={
                    "files": [
                        {
                            "filename": "vector.svg",
                            "content_type": "image/svg+xml",
                            "size": len(svg_bytes),
                        }
                    ]
                },
            ),
            201,
        )
        svg_put = requests.put(
            svg_sessions["uploads"][0]["session_url"],
            data=svg_bytes,
            headers={"Content-Type": "image/svg+xml"},
            timeout=30,
            allow_redirects=False,
        )
        assert svg_put.status_code in (200, 201), svg_put.text[:240]
        svg_finalized = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{svg_plan['id']}/uploads/finalize",
                token=token,
                body={"upload_batch_id": svg_sessions["upload_batch_id"]},
            ),
            200,
        )
        svg_ref = svg_finalized["files"][0]["ref"]
        svg_rejected = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{svg_plan['id']}/submit",
                token=token,
                body={
                    "contract_version": 12,
                    "file_usage": [{"file": svg_ref, "usage": "document_image"}],
                    "proposal": {
                        "summary": "Embed SVG.",
                        "confidence": 0.9,
                        "issues": [],
                        "actions": [
                            {
                                "id": "bad-svg",
                                "type": "append_page_document",
                                "data": {
                                    "page": page_ref,
                                    "document_markdown": f"![Vector](doc-image:{svg_ref})",
                                },
                            }
                        ],
                    },
                },
            ),
            422,
        )
        assert "JPEG, PNG, GIF, or WebP" in svg_rejected["error"]["message"]

        # 4. Valid document_image submission succeeds and round-trips hash: token in GET /plans.
        receipt = _json_response(
            _request(
                "POST",
                f"/api/v1/plans/{plan['id']}/submit",
                token=token,
                body={
                    "contract_version": 12,
                    "file_usage": [{"file": png_ref, "usage": "document_image"}],
                    "proposal": {
                        "summary": "Append a note and verified inline image.",
                        "confidence": 0.95,
                        "issues": [],
                        "actions": [
                            {
                                "id": "append-img",
                                "type": "append_page_document",
                                "data": {
                                    "page": page_ref,
                                    "document_markdown": (
                                        "> [!NOTE]\n> Inline image check.\n\n"
                                        f'![Staged panel](doc-image:{png_ref} "Verified caption")'
                                    ),
                                },
                            }
                        ],
                    },
                },
            ),
            200,
        )
        assert receipt["status"] == "ready"
        assert receipt["contract_version"] == 12

        plan_state = _json_response(
            _request(
                "GET",
                f"/api/v1/plans/{plan['id']}?include_proposal=true",
                token=token,
            ),
            200,
        )
        assert (
            f"doc-image:{png_ref}"
            in plan_state["proposal"]["actions"][0]["data"]["document_markdown"]
        )

        # 5. Browser review renders safe same-origin /assets/... thumbnail, then executes cleanly.
        review_resp = owner.page.goto(receipt["review_url"], wait_until="load")
        assert review_resp is not None and review_resp.status == 200
        preview_img = owner.page.locator("[data-role='proposal-image-preview']")
        expect(preview_img).to_have_count(1)
        expect(preview_img).to_be_visible()
        src = preview_img.get_attribute("src") or ""
        assert src.startswith("/assets/")
        owner.page.get_by_role("button", name="Execute").click()
        expect(owner.page.locator("[data-role='report-result']")).to_contain_text(
            "Work done.", timeout=30_000
        )

        # 6. Target page edit projection returns page_document_markdown_complete=True
        # with the newly created isolated page-owned doc-image:image_* token and caption,
        # while the staged File stayed unattached to page.files.
        read_after = _json_response(
            _request(
                "POST",
                "/api/v1/tools/get_entities",
                token=token,
                body={"arguments": {"ids": [page_ref], "view": "edit"}},
            ),
            200,
        )
        entity = read_after["result"]["results"][0]["entity"]
        assert entity["page_document_markdown_complete"] is True
        md = entity["page_document_markdown"]
        assert "> [!NOTE]" in md
        assert re.search(r'!\[Staged panel\]\(doc-image:image_[A-Za-z0-9_-]+ "Verified caption"\)', md)

        details_after = _json_response(
            _request(
                "POST",
                "/api/v1/tools/get_page_details",
                token=token,
                body={"arguments": {"id": page_ref, "exclude_tasks": True}},
            ),
            200,
        )
        attached_files = details_after["result"].get("files") or []
        assert all(item.get("hash") != png_ref for item in attached_files)
    finally:
        _revoke_if_active(owner)
