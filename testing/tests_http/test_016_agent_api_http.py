"""HTTP contract coverage for external-agent API and key management."""

from types import SimpleNamespace
import hashlib
import re
from uuid import uuid4

import pytest
from google.cloud import datastore

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.definitions import AI
from lagniappe.core.definitions.asset import FileAsset
from lagniappe.core.entities import Entities
from lagniappe.core.tools.ai.reporting import uploads as report_uploads
from lagniappe.core.tools.ai import external_api
from lagniappe.core.tools.ai.external import plans as external_plans
from lagniappe.core.tools.ai.external import uploads as external_uploads
from lagniappe.core.tools.ai.external import validation as external_validation
from lagniappe.core.tools.ai import external_operations
from lagniappe.core.tools.ai import functions as ai_functions
from lagniappe.core.tools.auth import agent_api as agent_auth
from lagniappe.core.tools import cache as cache_store
from lagniappe.core.tools.cache import rate_limit as rate_limiter
from lagniappe.core.tools.database import agent_api as agent_api_store
from lagniappe.core.tools.database import assets as storage_assets
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.database.core import KINDS
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from lagniappe.core.tools.email.notifications import presence
from lagniappe.web import app


pytestmark = pytest.mark.http


class FakeProperties(SimpleNamespace):
    """Minimal property registry for route-level fake entities."""

    def __contains__(self, _name):
        return False


class PersonalPage:
    hash = "personalpage"
    name = "External Planner"
    url = "/pages/actor-page"
    urlsafe_key = "actor-page-key"

    def allowed(self, action, user=None):
        return True


class Actor:
    name = "External Planner"
    hash = "actorhash123"
    urlsafe_key = "actor-key"
    key = "actor-datastore-key"
    ai_access = "CREATE"
    db = {"timezone": "America/Los_Angeles"}
    is_public = False
    is_authenticated = True
    page = PersonalPage()

    def __init__(self):
        identifier = uuid4().hex
        self.urlsafe_key = f"actor-{identifier}"
        self.key = f"actor-key-{identifier}"
        from collections import defaultdict
        self.properties = SimpleNamespace(restrictions=SimpleNamespace(ai_action_capabilities=defaultdict(lambda: True)))

    def access(self, required):
        return required in {AI.ASK, AI.CREATE}

    def _get_current_object(self):
        return self

    def get_id(self):
        return self.urlsafe_key


def _authenticated_client(monkeypatch, actor):
    client = app.test_client()
    monkeypatch.setattr(presence, "record_site_activity", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(Entities, "USER", Actor)
    monkeypatch.setattr(
        app.login_manager,
        "_user_callback",
        lambda identifier: actor if identifier == actor.get_id() else None,
    )
    with client.session_transaction() as client_session:
        client_session["_user_id"] = actor.get_id()
        client_session["_fresh"] = True
    return client


class Plan(SimpleNamespace):
    @property
    def output_kind(self):
        return None if self.proposal is None else "proposal" if self.proposal.get("actions") else "answer"


def _report(actor):
    return Plan(
        available=True, format_version=2, file_usage=[],
        key="report-datastore-key",
        kind="report",
        db={},
        processes={},
        urlsafe_key="report-key",
        hash="reporthash12",
        status="draft",
        name="External plan",
        instructions="Organize these files.",
        input_files=[],
        upload_manifest=None,
        proposal=None,
        result=None,
        error=None,
        deferred_job=None,
        agent_manifest={"contract_version": external_api.CONTRACT_VERSION},
        origin="api",
        parent=None,
        user=None,
        properties=FakeProperties(
            user=SimpleNamespace(key=actor.key),
            parent=SimpleNamespace(key=actor.key),
        ),
        allowed=lambda action, user=None: user is actor,
    )


def _allow_claimed_saves(monkeypatch, saved_reports=None):
    """Commit route mutation plans without bypassing the decorated HTTP route."""

    def commit(_report_key, *, writes, **_options):
        if saved_reports is not None:
            saved_reports.extend(
                entity
                for entity, _property_mask in writes
                if getattr(entity, "kind", None) == "report"
            )
        return agent_api_store.PLAN_OPERATION_COMMITTED

    monkeypatch.setattr(agent_api_store, "commit_plan_operation", commit)
    monkeypatch.setattr(cache_store, "update", lambda *_entities, **_options: None)
    monkeypatch.setattr(
        cache_store,
        "update_owner_projection",
        lambda *_entities, **_options: None,
    )


def test_plan_free_reads_and_answer_context_do_not_create_reports(monkeypatch):
    actor = Actor()
    headers = {"Authorization": "Bearer valid-key"}
    monkeypatch.setattr(
        agent_auth, "authenticate_credential", lambda _token: (actor, {"active": True})
    )
    monkeypatch.setattr(
        external_api,
        "create_plan",
        lambda *_args, **_kwargs: pytest.fail("A read created a Plan"),
    )
    monkeypatch.setattr(
        Entities,
        "save",
        lambda *_args, **_kwargs: pytest.fail("A read saved an entity"),
    )
    client = app.test_client()
    context = client.get("/api/v1/answer-context", headers=headers)
    assert context.status_code == 200
    assert context.json["report_created"] is False
    assert context.json["personal_page"]["name"] == "External Planner"
    result = client.post(
        "/api/v1/tools/get_guidelines",
        headers=headers,
        json={"arguments": {"task": "page_document"}},
    )
    assert result.status_code == 200
    assert result.json["result"]["task"] == "page_document"
    assert result.headers["Cache-Control"] == "no-store"
    assert (
        client.post(
            "/api/v1/tools/get_guidelines",
            json={"arguments": {"task": "page_document"}},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/tools/not_registered", headers=headers, json={"arguments": {}}
        ).status_code
        == 404
    )

    def revoked(_token):
        raise agent_auth.AgentAPICredentialError("revoked")

    monkeypatch.setattr(agent_auth, "authenticate_credential", revoked)
    assert client.get("/api/v1/answer-context", headers=headers).status_code == 401
    assert (
        client.post(
            "/api/v1/tools/get_guidelines",
            headers=headers,
            json={"arguments": {"task": "page_document"}},
        ).status_code
        == 401
    )


def test_external_plan_start_limit_is_100_per_hour_without_raising_other_limits(
    monkeypatch,
):
    actor = Actor()
    report = _report(actor)
    report.urlsafe_key = f"rate-limit-plan-{uuid4().hex}"
    authorization = {"Authorization": "Bearer valid-key"}
    created = []
    dispatched = []
    limiter_keys = []
    actor_ip = f"{actor.urlsafe_key}:127.0.0.1"

    def create_report(user, **_arguments):
        created.append(user)
        return report

    def dispatch(name, arguments, user, *, external):
        dispatched.append((name, arguments, user, external))
        return {"guidelines": "Provided guidance."}, []

    def seed(scope, identifier, count, window_seconds):
        digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:16]
        key = cache_store.Keys.RATE_LIMIT.value.format(scope, digest)
        limiter_keys.append(key)
        rate_limiter.cache.redis.set(key, count, ex=window_seconds)

    monkeypatch.setattr(
        agent_auth, "authenticate_credential", lambda _token: (actor, {"active": True})
    )
    monkeypatch.setattr(external_api, "create_plan", create_report)
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(Entities, "fetch_one", lambda _identifier, request: report)
    monkeypatch.setattr(ai_functions, "execute_registered_tool", dispatch)
    client = app.test_client()

    try:
        seed("agent-api-general", actor_ip, 0, 60)
        seed("agent-api-plan-start", actor_ip, 99, 3600)
        seed("agent-api-plan-tools", report.urlsafe_key, 99, 31 * 24 * 60 * 60)

        allowed = client.post(
            "/api/v1/plans",
            headers=authorization,
            json={"instructions": "Check the plan-start boundary."},
        )
        limited = client.post(
            "/api/v1/plans",
            headers=authorization,
            json={"instructions": "Check the plan-start boundary."},
        )
        assert allowed.status_code == 201
        assert allowed.json["id"] == report.urlsafe_key
        assert created == [actor]
        assert limited.status_code == 429
        assert limited.json["error"]["code"] == "rate_limited"
        assert 0 < int(limited.headers["Retry-After"]) <= 3600

        tool_path = f"/api/v1/plans/{report.urlsafe_key}/tools/get_guidelines"
        allowed = client.post(
            tool_path, headers=authorization, json={"arguments": {"task": "filing"}}
        )
        limited = client.post(
            tool_path, headers=authorization, json={"arguments": {"task": "filing"}}
        )
        assert allowed.status_code == 200
        assert dispatched == [("get_guidelines", {"task": "filing"}, actor, True)]
        assert limited.status_code == 429
        assert limited.json["error"]["code"] == "rate_limited"
        assert 0 < int(limited.headers["Retry-After"]) <= 31 * 24 * 60 * 60

        seed("agent-api-general", actor_ip, 59, 60)
        allowed = client.get("/api/v1/me", headers=authorization)
        limited = client.get("/api/v1/me", headers=authorization)
        assert allowed.status_code == 200
        assert limited.status_code == 429
        assert limited.json["error"]["code"] == "rate_limited"
        assert 0 < int(limited.headers["Retry-After"]) <= 60
        assert [int(rate_limiter.cache.redis.get(key)) for key in limiter_keys[:3]] == [
            61,
            101,
            101,
        ]
    finally:
        if limiter_keys:
            rate_limiter.cache.redis.delete(*set(limiter_keys))


def test_external_api_uses_only_a_configured_request_origin(monkeypatch):
    actor = Actor()
    report = _report(actor)
    allowed_origin = "https://version-dot-project.uc.r.appspot.com"
    monkeypatch.setattr(CONFIG, "GOOGLE_LOGIN_URI", allowed_origin)
    monkeypatch.setattr(CONFIG, "APP_URL", allowed_origin)
    authorization = {"Authorization": "Bearer valid-key"}
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda _token: (actor, {"active": True}),
    )
    monkeypatch.setattr(
        CONFIG,
        "BASE_URL",
        allowed_origin,
    )
    monkeypatch.setattr(
        external_api,
        "create_plan",
        lambda *_args, **_kwargs: report,
    )
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda _identifier, request: report,
    )
    monkeypatch.setattr(
        external_api,
        "plan_contract",
        lambda current, user, *, submit_url, execution_allowed: {
            "contract_version": external_api.CONTRACT_VERSION,
            "actor": user.hash,
            "submission_format": {"method": "POST", "url": submit_url},
        },
    )
    client = app.test_client()

    index = client.get(
        "/api/v1",
        base_url=allowed_origin,
        headers=authorization,
    )
    assert index.status_code == 200
    for field in (
        "base_url",
        "openapi_url",
        "actor_url",
        "tools_url",
        "plans_url",
        "client_skill_url",
        "connector_skill_url",
    ):
        assert index.json[field].startswith(f"{allowed_origin}/")

    skill = client.get(
        "/api/v1/client-skill.md",
        base_url=allowed_origin,
        headers=authorization,
    )
    assert skill.status_code == 200
    assert allowed_origin in skill.get_data(as_text=True)

    connector_skill = client.get(
        "/api/v1/connector-skill.md",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert connector_skill.status_code == 200
    assert connector_skill.mimetype == "text/markdown"
    assert (
        connector_skill.headers["Content-Disposition"]
        == 'inline; filename="CONNECTOR_SKILL.md"'
    )
    assert connector_skill.headers["Cache-Control"] == "no-store"
    connector_text = connector_skill.get_data(as_text=True)
    assert "name: lagniappe-connector" in connector_text
    assert "$LAGNIAPPE_API_KEY" in connector_text
    assert "get_task_history" in connector_text
    assert 'notify: "on_failure"' in connector_text

    openapi = client.get(
        "/api/v1/openapi.json",
        base_url=allowed_origin,
        headers=authorization,
    )
    assert openapi.status_code == 200
    assert openapi.json["servers"] == [{"url": allowed_origin}]

    created = client.post(
        "/api/v1/plans",
        base_url=allowed_origin,
        headers=authorization,
        json={"instructions": "Organize these files."},
    )
    assert created.status_code == 201
    for field in (
        "contract_url",
        "submit_url",
        "status_url",
        "preview_url",
        "review_url",
    ):
        assert created.json[field].startswith(f"{allowed_origin}/")

    contract = client.get(
        "/api/v1/plans/report-key/contract",
        base_url=allowed_origin,
        headers=authorization,
    )
    assert contract.status_code == 200
    assert contract.json["submission_format"]["url"].startswith(f"{allowed_origin}/")

    hostile = client.get(
        "/api/v1",
        base_url="https://credential-thief.invalid",
        headers=authorization,
    )
    assert hostile.status_code == 200
    assert all(
        "credential-thief.invalid" not in hostile.json[field]
        for field in (
            "base_url",
            "openapi_url",
            "actor_url",
            "tools_url",
            "plans_url",
            "client_skill_url",
            "connector_skill_url",
        )
    )

    # Browser citations must be usable outside the site, including nested
    # records, without trusting the incoming Host or altering source evidence.
    monkeypatch.setattr(
        ai_functions,
        "execute_registered_tool",
        lambda *_args, **_kwargs: ({
            "hash": "hash:02464143dc09",
            "url": "/files/file-key",
            "summary": "See [source](/files/file-key).",
            "original_file": {"supported": True, "attached": False},
            "page": {"hash": "hash:fbfffc2428c2", "url": "/pages/page-key"},
        }, []),
    )
    for tool_path in (
        "/api/v1/tools/get_file",
        "/api/v1/plans/report-key/tools/get_file",
    ):
        read = client.post(
            tool_path,
            base_url="https://credential-thief.invalid",
            headers=authorization,
            json={"arguments": {"id": "hash:02464143dc09"}},
        )
        assert read.status_code == 200
        assert read.json["result"]["url"] == f"{allowed_origin}/files/file-key"
        assert read.json["result"]["page"]["url"] == f"{allowed_origin}/pages/page-key"
        assert read.json["result"]["summary"] == "See [source](/files/file-key)."


def test_external_agent_api_requires_bearer_and_dispatches_as_bound_user(monkeypatch):
    allowed_origin = "https://workspace.example.test"
    monkeypatch.setattr(CONFIG, "GOOGLE_LOGIN_URI", allowed_origin)
    monkeypatch.setattr(CONFIG, "APP_URL", allowed_origin)
    monkeypatch.setattr(CONFIG, "BASE_URL", allowed_origin)
    actor = Actor()
    report = _report(actor)
    seen = {}
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda token: (
            (
                actor,
                {
                    "active": True,
                    "expires_at": "2026-09-30T00:00:00+00:00",
                    "generation": 4,
                },
            )
            if token == "valid-key"
            else (_ for _ in ()).throw(agent_auth.AgentAPICredentialError("invalid"))
        ),
    )

    client = app.test_client()
    family_unauthorized = client.get("/api")
    assert family_unauthorized.status_code == 401
    assert family_unauthorized.json["error"]["code"] == "unauthorized"

    unauthorized = client.get("/api/v1/me")
    assert unauthorized.status_code == 401
    assert unauthorized.json["error"]["code"] == "unauthorized"
    # The focused security-wiring module owns the complete API header matrix;
    # this workflow retains one representative cache-boundary assertion.
    assert unauthorized.headers["Cache-Control"] == "no-store"

    authorized = client.get(
        "/api/v1/me",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert authorized.status_code == 200
    assert authorized.json["user"] == {
        "name": actor.name,
        "hash": actor.hash,
        "timezone": "America/Los_Angeles",
        "personal_page": {
            "kind": "page",
            "hash": "hash:personalpage",
            "name": "External Planner",
            "url": f"{allowed_origin}/pages/actor-page",
            "can_view": True,
            "can_edit": True,
        },
    }
    assert authorized.json["capabilities"] == {
        "plans": True,
        "execute_plan": False,
    }

    family = client.get(
        "/api",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert family.status_code == 200
    assert family.json["current_version"] == "v1"
    assert family.json["versions"][0]["openapi_url"].endswith("/api/v1/openapi.json")

    index = client.get(
        "/api/v1",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert index.status_code == 200
    assert index.json["version"] == "v1"
    assert index.json["contract_version"] == external_api.CONTRACT_VERSION
    assert family.json["versions"][0]["contract_version"] == external_api.CONTRACT_VERSION
    assert index.json["openapi_url"].endswith("/api/v1/openapi.json")
    assert index.json["actor_url"].endswith("/api/v1/me")
    assert index.json["client_skill_url"].endswith("/api/v1/client-skill.md")
    assert index.json["connector_skill_url"].endswith("/api/v1/connector-skill.md")
    assert "before using or guessing resource paths" in index.json["instructions"]
    hostile_host_index = client.get(
        "/api/v1",
        headers={
            "Authorization": "Bearer valid-key",
            "Host": "credential-thief.invalid",
        },
    )
    assert hostile_host_index.status_code == 200
    assert hostile_host_index.json == index.json
    trailing_index = client.get(
        "/api/v1/",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert trailing_index.status_code == 200
    assert trailing_index.json == index.json

    client_skill = client.get(
        "/api/v1/client-skill.md",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert client_skill.status_code == 200
    assert client_skill.mimetype == "text/markdown"
    assert client_skill.headers["Content-Disposition"] == 'inline; filename="SKILL.md"'
    assert client_skill.headers["Cache-Control"] == "no-store"
    assert "name: lagniappe" in client_skill.get_data(as_text=True)
    assert "$LAGNIAPPE_API_KEY" in client_skill.get_data(as_text=True)
    assert "follow its returned `contract_url`" in client_skill.get_data(as_text=True)

    connector_skill = client.get(
        "/api/v1/connector-skill.md",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert connector_skill.status_code == 200
    assert connector_skill.mimetype == "text/markdown"
    assert (
        connector_skill.headers["Content-Disposition"]
        == 'inline; filename="CONNECTOR_SKILL.md"'
    )
    assert connector_skill.headers["Cache-Control"] == "no-store"
    connector_text = connector_skill.get_data(as_text=True)
    assert "name: lagniappe-connector" in connector_text
    assert "$LAGNIAPPE_API_KEY" in connector_text
    assert "get_task_history" in connector_text
    assert 'notify: "on_failure"' in connector_text

    openapi = client.get(
        "/api/v1/openapi.json",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert openapi.status_code == 200
    assert openapi.json["openapi"] == "3.1.0"
    hostile_host_openapi = client.get(
        "/api/v1/openapi.json",
        headers={
            "Authorization": "Bearer valid-key",
            "Host": "credential-thief.invalid",
        },
    )
    assert hostile_host_openapi.status_code == 200
    assert hostile_host_openapi.json["servers"] == openapi.json["servers"]
    assert (
        "credential-thief.invalid" not in hostile_host_openapi.json["servers"][0]["url"]
    )
    assert "/api/v1" in openapi.json["paths"]
    assert "/api/v1/client-skill.md" in openapi.json["paths"]
    assert "/api/v1/connector-skill.md" in openapi.json["paths"]
    assert "/api/v1/plans/{plan_id}/submit" in openapi.json["paths"]
    assert set(openapi.json["paths"]["/api/v1/plans/{plan_id}/execute"]) == {"post"}
    assert (
        "Proposals require authenticated browser approval"
        in openapi.json["info"]["description"]
    )
    assert "capabilities.execute_plan" in openapi.json["info"]["description"]
    assert "task=filing" in openapi.json["info"]["description"]
    assert "does not call a model" in openapi.json["info"]["description"]
    assert "one summary and two retrieval terms" in openapi.json["info"]["description"]
    operations = [
        operation
        for path in openapi.json["paths"].values()
        for operation in path.values()
    ]
    assert all(operation["operationId"] for operation in operations)
    assert all(operation["description"] for operation in operations)
    assert all(operation["responses"] for operation in operations)
    create_schema = openapi.json["paths"]["/api/v1/plans"]["post"]["requestBody"][
        "content"
    ]["application/json"]["schema"]
    assert create_schema["required"] == []
    assert create_schema["additionalProperties"] is False
    assert "tool" not in create_schema["properties"]
    create_description = openapi.json["paths"]["/api/v1/plans"]["post"]["description"]
    assert "Follow the returned contract_url, submit_url, and status_url" in (
        create_description
    )
    assert "instead of reconstructing those lifecycle paths" in create_description
    upload_operation = openapi.json["paths"]["/api/v1/plans/{plan_id}/uploads"]["post"]
    assert upload_operation["requestBody"]["required"] is True
    upload_response_schema = upload_operation["responses"]["201"]["content"][
        "application/json"
    ]["schema"]
    assert upload_response_schema["additionalProperties"] is False
    assert upload_response_schema["required"] == [
        "plan_id",
        "upload_batch_id",
        "uploads",
    ]
    finalize_schema = openapi.json["paths"]["/api/v1/plans/{plan_id}/uploads/finalize"][
        "post"
    ]["requestBody"]
    assert finalize_schema["required"] is True
    assert finalize_schema["content"]["application/json"]["schema"]["required"] == [
        "upload_batch_id"
    ]
    tools_operation = openapi.json["paths"]["/api/v1/tools"]["get"]
    assert "task=filing" in tools_operation["description"]
    assert "exact input_schema" in tools_operation["description"]
    assert {parameter["name"] for parameter in tools_operation["parameters"]} == {
        "names",
        "view",
    }
    assert "ToolDefinition" in openapi.json["components"]["schemas"]
    execute_tool_operation = openapi.json["paths"][
        "/api/v1/plans/{plan_id}/tools/{tool_name}"
    ]["post"]
    assert "ready proposals" in execute_tool_operation["description"]
    assert "top-level arguments object" in execute_tool_operation["description"]
    assert "error.code=tool_error" in execute_tool_operation["description"]
    assert execute_tool_operation["responses"]["422"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/Error"}
    submit_operation = openapi.json["paths"]["/api/v1/plans/{plan_id}/submit"]["post"]
    assert (
        "Updates and creation do not require files"
        in submit_operation["description"]
    )
    assert "A mutation proposal becomes ready for review" in submit_operation["description"]
    assert "When capabilities.execute_plan is true" in submit_operation["description"]
    assert "Pass require_review=true to force browser review" in submit_operation["description"]
    assert "only after the user requests saving" in submit_operation["description"]
    assert "mutation proposal replaces" in submit_operation["description"]
    assert "submit it again" in submit_operation["description"]
    assert "authenticated website" in submit_operation["description"]
    submit_schema = submit_operation["requestBody"]["content"]["application/json"][
        "schema"
    ]
    assert submit_schema["required"] == ["contract_version", "proposal", "file_usage"]
    assert submit_operation["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/SubmissionReceipt"}
    assert submit_operation["responses"]["422"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/Error"}
    assert "error.details.errors" in submit_operation["responses"]["422"]["description"]
    assert "ValidationErrorDetail" in openapi.json["components"]["schemas"]
    contract_response_schema = openapi.json["paths"][
        "/api/v1/plans/{plan_id}/contract"
    ]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert contract_response_schema == {"oneOf": [
        {"$ref": "#/components/schemas/PlanContract"},
        {"$ref": "#/components/schemas/PlanSchemaContract"},
    ]}
    compact_schema = openapi.json["components"]["schemas"]["PlanSchemaContract"]
    assert set(compact_schema["required"]) == {
        "contract_version", "file_usage_schema", "submission_format", "proposal_schema",
        "schema_scope", "schema_actions", "schema_instructions",
    }
    assert compact_schema["properties"]["proposal_schema"] == {"type": "object"}
    plan_contract_schema = openapi.json["components"]["schemas"]["PlanContract"]
    expected_contract_fields = {
        "schema_scope",
        "schema_actions",
        "schema_instructions",
        "contract_version",
        "file_usage_schema",
        "current_date",
        "timezone",
        "personal_page",
        "submission_format",
        "proposal_schema",
        "permissions",
        "required_file_refs",
        "upload_inventory",
        "file_checklist",
        "guidance_requirements",
        "uploads_supported",
        "workflow_rules",
        "reference_rules",
        "limits",
        "payload_sizes",
    }
    assert set(plan_contract_schema["required"]) == expected_contract_fields
    assert set(plan_contract_schema["properties"]) == expected_contract_fields
    submission_format_schema = openapi.json["components"]["schemas"][
        "PlanSubmissionFormat"
    ]
    assert submission_format_schema["required"] == [
        "method",
        "url",
        "contract_version",
        "body",
        "rule",
    ]
    assert submission_format_schema["properties"]["method"]["const"] == "POST"
    plan_schema = openapi.json["components"]["schemas"]["Plan"]
    assert "submit_url" in plan_schema["required"]
    assert "upload_batch_id" in plan_schema["required"]
    assert plan_schema["properties"]["submit_url"] == {
        "type": "string",
        "format": "uri",
    }
    assert "execute_url" not in plan_schema["properties"]
    assert plan_schema["properties"]["execution"]["type"] == ["object", "null"]
    assert "execution" not in plan_schema["required"]
    assert "Execution" not in openapi.json["components"]["schemas"]
    receipt_schema = openapi.json["components"]["schemas"]["SubmissionReceipt"]
    assert "proposal" not in receipt_schema["properties"]
    assert "proposal_fingerprint" in receipt_schema["required"]

    unknown = client.get(
        "/api/v1/not-a-resource",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert unknown.status_code == 404
    assert unknown.is_json
    assert unknown.json["error"]["code"] == "not_found"

    unsupported_method = client.post(
        "/api/v1/me",
        headers={"Authorization": "Bearer valid-key"},
        json={},
    )
    assert unsupported_method.status_code == 405
    assert unsupported_method.is_json
    assert unsupported_method.json["error"]["code"] == "method_not_allowed"
    assert "GET" in unsupported_method.headers["Allow"]

    catalog = client.get(
        "/api/v1/tools",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert catalog.status_code == 200
    assert {tool["name"] for tool in catalog.json["tools"]} == set(
        ai_functions.DECLARATIONS
    )
    assert all("output_schema" in tool for tool in catalog.json["tools"])
    assert all("result_paths" in tool for tool in catalog.json["tools"])
    selected_catalog = client.get(
        "/api/v1/tools?names=search_entities,get_page_details",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert [tool["name"] for tool in selected_catalog.json["tools"]] == [
        "search_entities",
        "get_page_details",
    ]
    compact_catalog = client.get(
        "/api/v1/tools?view=names&names=get_entity&names=get_file",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert compact_catalog.json["tools"] == ["get_entity", "get_file"]
    get_file = next(
        tool for tool in catalog.json["tools"] if tool["name"] == "get_file"
    )
    assert "short-lived download URL" in get_file["description"]
    assert "expires after five minutes" in get_file["description"]
    assert "temporary credential" in get_file["description"]
    assert "provider file part" not in get_file["description"]

    monkeypatch.setattr(external_api, "create_plan", lambda *args, **kwargs: report)
    malformed_plan_requests = [
        (
            {"instructions": report.instructions, "unexpected": True},
            "unsupported_field",
            {"path": "$", "fields": ["unexpected"]},
        ),
        (
            {"instructions": [report.instructions]},
            "invalid_instructions",
            {"path": "$.instructions", "expected": "string"},
        ),
        (
            {"instructions": report.instructions, "name": 7},
            "invalid_name",
            {
                "path": "$.name",
                "expected": "string with at most 120 characters",
            },
        ),
        (
            {"instructions": report.instructions, "name": None},
            "invalid_name",
            {
                "path": "$.name",
                "expected": "string with at most 120 characters",
            },
        ),
        (
            {"instructions": report.instructions, "name": "x" * 121},
            "invalid_name",
            {
                "path": "$.name",
                "expected": "string with at most 120 characters",
            },
        ),
        (
            {"tool": "ORGANIZE", "instructions": report.instructions},
            "unsupported_field",
            {"path": "$", "fields": ["tool"]},
        ),
    ]
    for payload, code, expected_details in malformed_plan_requests:
        invalid_plan = client.post(
            "/api/v1/plans",
            headers={"Authorization": "Bearer valid-key"},
            json=payload,
        )
        assert invalid_plan.status_code == 422
        assert invalid_plan.json["error"]["code"] == code
        for field, value in expected_details.items():
            assert invalid_plan.json["error"]["details"][field] == value
    created = client.post(
        "/api/v1/plans",
        headers={"Authorization": "Bearer valid-key"},
        json={"instructions": report.instructions},
    )
    assert created.status_code == 201
    assert created.json["id"] == report.urlsafe_key
    assert created.json["status"] == "draft"
    assert created.json["status_url"].endswith("/api/v1/plans/report-key")
    assert created.json["submit_url"].endswith("/api/v1/plans/report-key/submit")
    assert "execute_url" not in created.json
    assert created.json["output_kind"] is None
    assert "execution" not in created.json
    assert created.json["preview_url"].endswith("/tools/api-plan/reporthash12")

    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda identifier, request: report,
    )
    fetched = client.get(
        "/api/v1/plans/report-key",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert fetched.status_code == 200
    assert fetched.json["id"] == "report-key"
    hostile_host_plan = client.get(
        "/api/v1/plans/report-key",
        headers={
            "Authorization": "Bearer valid-key",
            "Host": "credential-thief.invalid",
        },
    )
    assert hostile_host_plan.status_code == 200
    for field in (
        "contract_url",
        "submit_url",
        "status_url",
        "preview_url",
        "review_url",
    ):
        assert hostile_host_plan.json[field] == fetched.json[field]

    monkeypatch.setattr(
        external_api,
        "plan_contract",
        lambda current, user, *, submit_url, actions=None, execution_allowed=False: {
            "contract_version": external_api.CONTRACT_VERSION,
            "required_file_refs": [],
            "actor": user.hash,
            **({"schema_actions": actions} if actions is not None else {}),
            "submission_format": {
                "method": "POST",
                "url": submit_url,
            },
        },
    )
    contract = client.get(
        "/api/v1/plans/report-key/contract",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert contract.status_code == 200
    assert contract.json == {
        "contract_version": external_api.CONTRACT_VERSION,
        "required_file_refs": [],
        "actor": actor.hash,
        "submission_format": {
            "method": "POST",
            "url": created.json["submit_url"],
        },
    }

    for query, expected in (("actions=", []), ("actions=create_task,create_page", ["create_task", "create_page"])):
        selected_contract = client.get(
            f"/api/v1/plans/report-key/contract?{query}",
            headers={"Authorization": "Bearer valid-key"},
        )
        assert selected_contract.status_code == 200
        assert selected_contract.json["schema_actions"] == expected

    monkeypatch.setattr(
        storage_assets,
        "create_direct_upload_session",
        lambda *args, **kwargs: {
            "token": "signed-upload-token",
            "session_url": "https://storage.example/upload",
            "chunk_size": 8 * 1024 * 1024,
        },
    )
    monkeypatch.setattr(
        agent_api_store,
        "claim_plan_operation",
        lambda *_args, **_kwargs: agent_api_store.PLAN_OPERATION_CLAIMED,
    )
    monkeypatch.setattr(
        agent_api_store,
        "renew_plan_operation",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(
        agent_api_store,
        "release_plan_operation",
        lambda *_args, **_kwargs: True,
    )
    _allow_claimed_saves(monkeypatch)
    monkeypatch.setattr(
        external_uploads,
        "bind_upload_file_identities",
        lambda _report, manifest, *, upload_batch_id: [
            {
                **record,
                "file_index": index,
                "file_key": f"stable-file-{index}",
            }
            for index, record in enumerate(manifest)
        ],
    )
    monkeypatch.setattr(Entities, "save", lambda *entities: None)
    invalid_upload = client.post(
        "/api/v1/plans/report-key/uploads",
        headers={"Authorization": "Bearer valid-key"},
        json={"files": [{"filename": "records.pdf", "size_bytes": 100}]},
    )
    assert invalid_upload.status_code == 422
    assert invalid_upload.json["error"] == {
        "code": "unsupported_field",
        "message": "Upload file entry contains unsupported fields.",
        "details": {
            "path": "$.files[0]",
            "fields": ["size_bytes"],
            "allowed_fields": ["content_type", "filename", "size"],
            "use_field": "size",
        },
    }
    redundant_alias = client.post(
        "/api/v1/plans/report-key/uploads",
        headers={"Authorization": "Bearer valid-key"},
        json={"files": [{"filename": "records.pdf", "size": 100, "size_bytes": 100}]},
    )
    assert redundant_alias.status_code == 422
    assert redundant_alias.json["error"]["code"] == "unsupported_field"
    unsupported_top_level = client.post(
        "/api/v1/plans/report-key/uploads",
        headers={"Authorization": "Bearer valid-key"},
        json={
            "files": [{"filename": "records.pdf", "size": 100}],
            "plan_id": "report-key",
        },
    )
    assert unsupported_top_level.status_code == 422
    assert unsupported_top_level.json["error"]["details"] == {
        "path": "$",
        "fields": ["plan_id"],
        "allowed_fields": ["files"],
    }
    malformed_upload = client.post(
        "/api/v1/plans/report-key/uploads",
        headers={"Authorization": "Bearer valid-key"},
        json={
            "files": [
                {"filename": "valid.pdf", "size": 100},
                {"filename": "invalid.pdf", "size": "many"},
            ]
        },
    )
    assert malformed_upload.status_code == 422
    assert malformed_upload.json["error"] == {
        "code": "invalid_file_size",
        "message": 'Each file\'s "size" must be a positive integer byte size.',
        "details": {
            "path": "$.files[1].size",
            "expected": "positive integer byte size",
        },
    }
    boolean_upload = client.post(
        "/api/v1/plans/report-key/uploads",
        headers={"Authorization": "Bearer valid-key"},
        json={"files": [{"filename": "invalid.pdf", "size": True}]},
    )
    assert boolean_upload.status_code == 422
    assert boolean_upload.json["error"]["details"] == {
        "path": "$.files[0].size",
        "expected": "positive integer byte size",
    }
    invalid_filename = client.post(
        "/api/v1/plans/report-key/uploads",
        headers={"Authorization": "Bearer valid-key"},
        json={"files": [{"filename": ["records.pdf"], "size": 100}]},
    )
    assert invalid_filename.status_code == 422
    assert invalid_filename.json["error"]["details"] == {
        "path": "$.files[0].filename",
        "expected": "non-empty string",
    }
    invalid_content_type = client.post(
        "/api/v1/plans/report-key/uploads",
        headers={"Authorization": "Bearer valid-key"},
        json={"files": [{"filename": "records.pdf", "content_type": 7, "size": 100}]},
    )
    assert invalid_content_type.status_code == 422
    assert invalid_content_type.json["error"]["details"] == {
        "path": "$.files[0].content_type",
        "expected": "non-empty string",
    }

    upload = client.post(
        "/api/v1/plans/report-key/uploads",
        headers={"Authorization": "Bearer valid-key"},
        json={
            "files": [
                {
                    "filename": "records.pdf",
                    "content_type": "application/pdf",
                    "size": 100,
                }
            ]
        },
    )
    assert upload.status_code == 201
    upload_batch_id = upload.json["upload_batch_id"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{16,128}", upload_batch_id)
    assert upload.json["uploads"] == [
        {
            "index": 0,
            "filename": "records.pdf",
            "session_url": "https://storage.example/upload",
            "chunk_size": 8 * 1024 * 1024,
        }
    ]
    assert "token" not in upload.json["uploads"][0]

    def finalize(
        current,
        user,
        *,
        asset_nonce=None,
        ensure_active=None,
        save=None,
    ):
        assert user is actor
        assert re.fullmatch(r"[a-f0-9]{32}", asset_nonce)
        assert ensure_active is not None
        assert save is not None
        ensure_active()
        current.upload_manifest = None

    monkeypatch.setattr(external_uploads, "finalize_uploads", finalize)
    invalid_finalization = client.post(
        "/api/v1/plans/report-key/uploads/finalize",
        headers={"Authorization": "Bearer valid-key"},
        json={"force": True},
    )
    assert invalid_finalization.status_code == 422
    assert invalid_finalization.json["error"] == {
        "code": "unsupported_field",
        "message": "Upload finalization request contains unsupported fields.",
        "details": {
            "path": "$",
            "fields": ["force"],
            "allowed_fields": ["upload_batch_id"],
        },
    }
    missing_batch_identity = client.post(
        "/api/v1/plans/report-key/uploads/finalize",
        headers={"Authorization": "Bearer valid-key"},
        json={},
    )
    assert missing_batch_identity.status_code == 422
    assert missing_batch_identity.json["error"]["code"] == ("invalid_upload_batch_id")
    assert report.upload_manifest
    finalized = client.post(
        "/api/v1/plans/report-key/uploads/finalize",
        headers={"Authorization": "Bearer valid-key"},
        json={"upload_batch_id": upload_batch_id},
    )
    assert finalized.status_code == 200
    assert finalized.json["uploads_pending"] is False
    assert finalized.json["upload_batch_id"] == upload_batch_id

    guidance = client.post(
        "/api/v1/plans/report-key/tools/get_guidelines",
        headers={"Authorization": "Bearer valid-key"},
        json={"arguments": {"task": "filing"}},
    )
    assert guidance.status_code == 200, guidance.get_data(as_text=True)
    assert (
        "Author final form values using exact target schema ids"
        in (guidance.json["result"]["guidelines"])
    )
    assert (
        "No action contains submission-generation fields"
        not in (guidance.json["result"]["guidelines"])
    )

    registered_executor = ai_functions.execute_registered_tool

    def execute(name, arguments, user, *, external=False):
        seen.update(name=name, arguments=arguments, user=user, external=external)
        return {"items": [{"hash": "pagehash1234"}]}, []

    monkeypatch.setattr(ai_functions, "execute_registered_tool", execute)
    tool = client.post(
        "/api/v1/plans/report-key/tools/search_entities",
        headers={"Authorization": "Bearer valid-key"},
        json={"arguments": {"query": "records"}},
    )
    assert tool.status_code == 200
    assert tool.json["result"] == {"items": [{"hash": "pagehash1234"}]}
    assert seen == {
        "name": "search_entities",
        "arguments": {"query": "records"},
        "user": actor,
        "external": True,
    }

    monkeypatch.setattr(
        ai_functions,
        "execute_registered_tool",
        lambda name, arguments, user, **_context: (
            {
                "error": "id is required",
                "required": ["id"],
                "received": sorted(arguments),
            },
            [],
        ),
    )
    monkeypatch.setattr(
        agent_api_store,
        "claim_plan_operation",
        lambda *_args, **_kwargs: agent_api_store.PLAN_OPERATION_CLAIMED,
    )
    monkeypatch.setattr(
        agent_api_store,
        "release_plan_operation",
        lambda *_args, **_kwargs: True,
    )
    rejected_tool = client.post(
        "/api/v1/plans/report-key/tools/get_schema",
        headers={"Authorization": "Bearer valid-key"},
        json={"arguments": {"hash": "pagehash1234"}},
    )
    assert rejected_tool.status_code == 422
    assert rejected_tool.json["error"] == {
        "code": "tool_error",
        "message": "id is required",
        "details": {
            "tool": "get_schema",
            "required": ["id"],
            "received": ["hash"],
        },
    }

    class DownloadableFile:
        key = "downloadable-file-key"
        entity_kind = "file"
        properties = SimpleNamespace(
            file=SimpleNamespace(value=FileAsset({"path": "private/person.vcf"}), uri_to_ai=None),
            text=SimpleNamespace(asset=None),
            get=lambda _name: None,
        )

        def to_ai(self, user):
            return {"filename": "person.vcf"}

        def allowed(self, action, user=None):
            return user is actor

    monkeypatch.setattr(Entities, "FILE", DownloadableFile)
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda identifier, request: {"report-key": report, DownloadableFile.key: DownloadableFile()}.get(identifier),
    )
    monkeypatch.setattr(ai_functions, "execute_registered_tool", registered_executor)
    monkeypatch.setattr(cache_store, "get_details_by_hash", lambda hashes: {
        "filehash1234": {"id": DownloadableFile.key}
    } if "filehash1234" in hashes else {})
    signed = []
    monkeypatch.setattr(
        storage_assets,
        "get_signed_url",
        lambda path, expires_in: (
            signed.append((path, expires_in)) or "https://storage.example/download"
        ),
    )

    original_available = client.post(
        "/api/v1/plans/report-key/tools/get_file",
        headers={"Authorization": "Bearer valid-key"},
        json={"arguments": {"id": "hash:filehash1234"}},
    )
    assert original_available.status_code == 200
    assert original_available.json["result"]["original_file"] == {
        "supported": True,
        "attached": False,
        "reason": (
            "Original content was not included by default. Call get_file again "
            "with include_original=true to receive a five-minute signed download URL."
        ),
    }
    assert signed == []

    original_requested = client.post(
        "/api/v1/plans/report-key/tools/get_file",
        headers={"Authorization": "Bearer valid-key"},
        json={
            "arguments": {
                "id": "hash:filehash1234",
                "include_original": True,
            }
        },
    )
    assert original_requested.status_code == 200
    assert original_requested.json["result"]["original_file"] == {
        "supported": True,
        "attached": False,
        "download_url": "https://storage.example/download",
        "expires_in": 300,
    }
    assert signed == [("private/person.vcf", 300)]

    def submit(current, user, proposal, *, contract_version, file_usage, save=None):
        assert user is actor
        assert contract_version == external_api.CONTRACT_VERSION
        assert save is not None
        current.status = "ready"
        current.proposal = proposal
        current.agent_manifest["proposal_fingerprint"] = "normalized-proposal"
        return current

    monkeypatch.setattr(external_plans, "submit_plan", submit)
    monkeypatch.setattr(
        external_validation,
        "_external_allowed_report_actions",
        lambda user: ("needs_review", "summarize_file"),
    )
    proposal = {
        "summary": "Ready for review.",
        "confidence": 1,
        "issues": [],
        "actions": [{
            "type": "needs_review",
            "data": {"note": "Review requested changes.", "questions": []},
        }],
    }
    malformed_submission = client.post(
        "/api/v1/plans/report-key/submit",
        headers={"Authorization": "Bearer valid-key"},
        json={"summary": "Raw proposal", "actions": []},
    )
    assert malformed_submission.status_code == 422
    assert malformed_submission.json["error"]["code"] == "validation_failed"
    malformed_paths = {
        error["path"]
        for error in malformed_submission.json["error"]["details"]["errors"]
    }
    assert {"$.contract_version", "$.proposal", "$.summary"} <= malformed_paths
    submitted = client.post(
        "/api/v1/plans/report-key/submit",
        headers={"Authorization": "Bearer valid-key"},
        json={"file_usage": [],
            "contract_version": external_api.CONTRACT_VERSION,
            "proposal": proposal,
        },
    )
    assert submitted.status_code == 200, submitted.json
    assert submitted.json["status"] == "ready"
    assert submitted.json["proposal_fingerprint"] == "normalized-proposal"
    assert "proposal" not in submitted.json
    assert "execute_url" not in submitted.json
    assert "execution" not in submitted.json

    detailed_plan = client.get(
        "/api/v1/plans/report-key",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert detailed_plan.status_code == 200
    assert detailed_plan.json["proposal"] == proposal

    monkeypatch.setattr(ai_functions, "execute_registered_tool", execute)
    ready_read = client.post(
        "/api/v1/plans/report-key/tools/search_entities",
        headers={"Authorization": "Bearer valid-key"},
        json={"arguments": {"query": "additional category"}},
    )
    assert ready_read.status_code == 200
    revised_proposal = {**proposal, "summary": "Revised organization for review."}
    revised_submission = client.post(
        "/api/v1/plans/report-key/submit",
        headers={"Authorization": "Bearer valid-key"},
        json={"file_usage": [],
            "contract_version": external_api.CONTRACT_VERSION,
            "proposal": revised_proposal,
        },
    )
    assert revised_submission.status_code == 200
    assert revised_submission.json["status"] == "ready"
    assert "proposal" not in revised_submission.json

    create_ready_read = client.post(
        "/api/v1/plans/report-key/tools/search_entities",
        headers={"Authorization": "Bearer valid-key"},
        json={"arguments": {"query": "additional form"}},
    )
    assert create_ready_read.status_code == 200
    create_revision = {**proposal, "summary": "Ready with a form for review."}
    create_revised_submission = client.post(
        "/api/v1/plans/report-key/submit",
        headers={"Authorization": "Bearer valid-key"},
        json={"file_usage": [],
            "contract_version": external_api.CONTRACT_VERSION,
            "proposal": create_revision,
        },
    )
    assert create_revised_submission.status_code == 200
    assert create_revised_submission.json["status"] == "ready"
    assert "proposal" not in create_revised_submission.json

    missing_execution = client.post(
        "/api/v1/plans/report-key/execute",
        headers={"Authorization": "Bearer valid-key"},
        json={},
    )
    assert missing_execution.status_code == 403
    assert missing_execution.json["error"]["code"] == "execution_forbidden"

    report.status = "running"
    browser_execution_locked_revision = client.post(
        "/api/v1/plans/report-key/submit",
        headers={"Authorization": "Bearer valid-key"},
        json={"file_usage": [],
            "contract_version": external_api.CONTRACT_VERSION,
            "proposal": proposal,
        },
    )
    assert browser_execution_locked_revision.status_code == 409
    assert browser_execution_locked_revision.json["error"]["code"] == (
        "plan_state_conflict"
    )


def test_upload_batch_identity_rejects_a_same_metadata_last_writer(monkeypatch):
    actor = Actor()
    report = _report(actor)
    headers = {
        "Authorization": "Bearer valid-key",
        "X-Request-ID": "upload-race-test",
    }
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda _token: (actor, {"active": True}),
    )
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(Entities, "fetch_one", lambda *_args, **_kwargs: report)
    monkeypatch.setattr(Entities, "save", lambda *_entities: None)
    claim_outcomes = {
        "create": agent_api_store.PLAN_OPERATION_CLAIMED,
        "finalize": agent_api_store.PLAN_OPERATION_CLAIMED,
    }
    claim_calls = []
    renew_calls = []

    def claim(report_key, **options):
        claim_calls.append((report_key, options))
        return claim_outcomes[options["phase"]]

    def renew(report_key, **options):
        renew_calls.append((report_key, options))
        return True

    monkeypatch.setattr(agent_api_store, "claim_plan_operation", claim)
    monkeypatch.setattr(agent_api_store, "renew_plan_operation", renew)
    monkeypatch.setattr(
        agent_api_store,
        "release_plan_operation",
        lambda *_args, **_kwargs: True,
    )
    _allow_claimed_saves(monkeypatch)
    monkeypatch.setattr(
        external_uploads,
        "bind_upload_file_identities",
        lambda _report, manifest, *, upload_batch_id: [
            {
                **record,
                "file_index": index,
                "file_key": f"stable-file-{index}",
            }
            for index, record in enumerate(manifest)
        ],
    )

    session_count = 0

    def create_session(*_args, **_kwargs):
        nonlocal session_count
        session_count += 1
        return {
            "token": f"storage-token-{session_count}",
            "session_url": f"https://storage.example/upload-{session_count}",
            "chunk_size": 8 * 1024 * 1024,
        }

    monkeypatch.setattr(
        storage_assets,
        "create_direct_upload_session",
        create_session,
    )
    client = app.test_client()
    first_bytes = b"AAAA"
    second_bytes = b"BBBB"
    assert first_bytes != second_bytes
    assert len(first_bytes) == len(second_bytes)
    declaration = {
        "files": [
            {
                "filename": "same.bin",
                "content_type": "application/octet-stream",
                "size": len(first_bytes),
            }
        ]
    }

    first = client.post(
        "/api/v1/plans/report-key/uploads",
        headers=headers,
        json=declaration,
    )
    assert first.status_code == 201
    first_record = dict(report.upload_manifest[0])

    # A worker with a pre-claim snapshot that shows no manifest cannot create
    # storage sessions while another transaction owns the report claim.
    report.upload_manifest = None
    claim_outcomes["create"] = agent_api_store.PLAN_OPERATION_BUSY
    competing = client.post(
        "/api/v1/plans/report-key/uploads",
        headers=headers,
        json=declaration,
    )
    assert competing.status_code == 409
    assert competing.json["error"]["code"] == "plan_operation_in_progress"
    assert session_count == 1
    assert report.upload_manifest is None

    # Once the previous operation has durably completed, a later batch with
    # identical public metadata remains valid and gets a distinct identity.
    claim_outcomes["create"] = agent_api_store.PLAN_OPERATION_CLAIMED
    second = client.post(
        "/api/v1/plans/report-key/uploads",
        headers=headers,
        json=declaration,
    )
    assert second.status_code == 201
    second_record = dict(report.upload_manifest[0])
    assert re.fullmatch(r"[A-Za-z0-9_-]{16,128}", first.json["upload_batch_id"])
    assert re.fullmatch(r"[A-Za-z0-9_-]{16,128}", second.json["upload_batch_id"])
    assert first.json["upload_batch_id"] != second.json["upload_batch_id"]
    assert first_record["token"] != second_record["token"]
    assert {key: first_record[key] for key in ("filename", "content_type", "size")} == {
        key: second_record[key] for key in ("filename", "content_type", "size")
    }

    finalized_batches = []

    def finalize(
        current,
        user,
        *,
        asset_nonce=None,
        ensure_active=None,
        save=None,
    ):
        assert user is actor
        assert re.fullmatch(r"[a-f0-9]{32}", asset_nonce)
        assert ensure_active is not None
        assert save is not None
        ensure_active()
        finalized_batches.append(current.upload_manifest[0]["upload_batch_id"])
        current.upload_manifest = None

    monkeypatch.setattr(external_uploads, "finalize_uploads", finalize)
    stale = client.post(
        "/api/v1/plans/report-key/uploads/finalize",
        headers=headers,
        json={"upload_batch_id": first.json["upload_batch_id"]},
    )
    assert stale.status_code == 409
    assert stale.json["error"]["code"] == "upload_batch_mismatch"
    assert finalized_batches == []
    assert report.upload_manifest[0]["token"] == second_record["token"]

    claim_outcomes["finalize"] = agent_api_store.PLAN_OPERATION_BUSY
    competing_finalizer = client.post(
        "/api/v1/plans/report-key/uploads/finalize",
        headers=headers,
        json={"upload_batch_id": second.json["upload_batch_id"]},
    )
    assert competing_finalizer.status_code == 409
    assert competing_finalizer.json["error"]["code"] == ("plan_operation_in_progress")
    assert finalized_batches == []

    claim_outcomes["finalize"] = agent_api_store.PLAN_OPERATION_CLAIMED
    current = client.post(
        "/api/v1/plans/report-key/uploads/finalize",
        headers=headers,
        json={"upload_batch_id": second.json["upload_batch_id"]},
    )
    assert current.status_code == 200
    assert current.json["upload_batch_id"] == second.json["upload_batch_id"]
    assert finalized_batches == [second.json["upload_batch_id"]]
    assert len([call for call in claim_calls if call[1]["phase"] == "create"]) == 3
    assert len([call for call in claim_calls if call[1]["phase"] == "finalize"]) == 2
    assert len([call for call in renew_calls if call[1]["phase"] == "create"]) == 2
    assert len([call for call in renew_calls if call[1]["phase"] == "finalize"]) == 1


def test_claimed_upload_routes_reload_before_storage_side_effects(monkeypatch):
    actor = Actor()
    headers = {"Authorization": "Bearer valid-key"}
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda _token: (actor, {"active": True}),
    )
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(
        agent_api_store,
        "claim_plan_operation",
        lambda *_args, **_kwargs: agent_api_store.PLAN_OPERATION_CLAIMED,
    )
    monkeypatch.setattr(
        agent_api_store,
        "renew_plan_operation",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(
        agent_api_store,
        "release_plan_operation",
        lambda *_args, **_kwargs: True,
    )

    existing_file = SimpleNamespace(
        key="existing-file-key",
        db={},
        properties={},
        urlsafe_key="existing-file-key",
        hash="existingfile1",
        name="Earlier upload",
        filename="earlier.txt",
        mimetype="text/plain",
        size=7,
    )
    initial_create = _report(actor)
    canonical_create = _report(actor)
    canonical_create.input_files = [existing_file]
    fetched = iter((initial_create, canonical_create))
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda *_args, **_kwargs: next(fetched),
    )
    saved_reports = []
    _allow_claimed_saves(monkeypatch, saved_reports)
    monkeypatch.setattr(
        storage_assets,
        "create_direct_upload_session",
        lambda *_args, **_kwargs: {
            "token": "new-storage-token",
            "session_url": "https://storage.example/new-session",
            "chunk_size": 8 * 1024 * 1024,
        },
    )
    monkeypatch.setattr(
        external_uploads,
        "bind_upload_file_identities",
        lambda _report, manifest, *, upload_batch_id: [
            {
                **record,
                "file_index": index,
                "file_key": f"stable-file-{index}",
            }
            for index, record in enumerate(manifest)
        ],
    )
    client = app.test_client()
    created = client.post(
        "/api/v1/plans/report-key/uploads",
        headers=headers,
        json={"files": [{"filename": "new.txt", "size": 5}]},
    )
    assert created.status_code == 201
    assert saved_reports == [canonical_create]
    assert canonical_create.input_files == [existing_file]
    assert initial_create.upload_manifest is None

    batch_id = "batch-aaaaaaaaaaaaaaaa"
    initial_finalize = _report(actor)
    initial_finalize.agent_manifest["upload_batch_id"] = batch_id
    initial_finalize.upload_manifest = [
        {"upload_batch_id": batch_id, "token": "old-first"},
        {"upload_batch_id": batch_id, "token": "old-second"},
    ]
    canonical_finalize = _report(actor)
    canonical_finalize.agent_manifest["upload_batch_id"] = batch_id
    canonical_finalize.input_files = [existing_file]
    canonical_finalize.upload_manifest = [
        {
            "upload_batch_id": batch_id,
            "token": "old-first",
            "file_key": existing_file.urlsafe_key,
            "complete": True,
        },
        {"upload_batch_id": batch_id, "token": "old-second"},
    ]
    fetched = iter((initial_finalize, canonical_finalize, canonical_finalize))
    finalized_reports = []
    monkeypatch.setattr(
        external_uploads,
        "finalize_uploads",
        lambda current, _user, **_kwargs: (
            finalized_reports.append(current),
            setattr(current, "upload_manifest", None),
        ),
    )
    finalized = client.post(
        "/api/v1/plans/report-key/uploads/finalize",
        headers=headers,
        json={"upload_batch_id": batch_id},
    )
    assert finalized.status_code == 200
    assert finalized_reports == [canonical_finalize]
    assert initial_finalize.upload_manifest[0].get("complete") is not True


def test_submission_is_serialized_with_upload_operations(monkeypatch):
    actor = Actor()
    report = _report(actor)
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda _token: (actor, {"active": True}),
    )
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(Entities, "fetch_one", lambda *_args, **_kwargs: report)
    claims = []

    def claim(report_key, **options):
        claims.append((report_key, options))
        return agent_api_store.PLAN_OPERATION_BUSY

    monkeypatch.setattr(agent_api_store, "claim_plan_operation", claim)
    monkeypatch.setattr(
        external_plans,
        "submit_plan",
        lambda *_args, **_kwargs: pytest.fail(
            "submission must not run while an upload operation owns the claim"
        ),
    )
    response = app.test_client().post(
        "/api/v1/plans/report-key/submit",
        headers={"Authorization": "Bearer valid-key"},
        json={"file_usage": [], "contract_version": external_api.CONTRACT_VERSION, "proposal": {}},
    )
    assert response.status_code == 409
    assert response.json["error"]["code"] == "plan_operation_in_progress"
    assert claims[0][0] == report.key
    assert claims[0][1]["phase"] == "submit"


def test_external_api_ignores_provider_entitlement_but_rechecks_public_eligibility(
    monkeypatch,
):
    actor = Actor()
    report = _report(actor)
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda token: (actor, {"active": True, "generation": 1}),
    )
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda plan_id, request: report,
    )

    client = app.test_client()
    headers = {"Authorization": "Bearer valid-key"}
    assert client.get("/api/v1/plans/report-key", headers=headers).status_code == 200

    actor.access = lambda required: False
    plan_without_provider_access = client.get(
        "/api/v1/plans/report-key", headers=headers
    )
    assert plan_without_provider_access.status_code == 200
    actor_without_provider_access = client.get("/api/v1/me", headers=headers)
    assert actor_without_provider_access.status_code == 200
    assert actor_without_provider_access.json["capabilities"] == {
        "plans": True,
        "execute_plan": False,
    }

    actor.is_public = True
    public = client.get("/api/v1/me", headers=headers)
    assert public.status_code == 403
    assert public.json["error"] == {
        "code": "forbidden",
        "message": "This user cannot use external agent plans.",
    }


def test_external_plan_resources_hide_other_users_plans(monkeypatch):
    owner = Actor()
    intruder = Actor()
    intruder.key = "other-user-key"
    intruder.urlsafe_key = "other-user-url-key"
    report = _report(owner)

    def authenticate(token):
        actor = owner if token == "owner-key" else intruder
        return actor, {"active": True, "generation": 1}

    monkeypatch.setattr(agent_auth, "authenticate_credential", authenticate)
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda plan_id, request: report if plan_id == "report-key" else None,
    )

    client = app.test_client()
    foreign = client.get(
        "/api/v1/plans/report-key",
        headers={"Authorization": "Bearer intruder-key"},
    )
    missing = client.get(
        "/api/v1/plans/missing-key",
        headers={"Authorization": "Bearer intruder-key"},
    )
    assert foreign.status_code == missing.status_code == 404
    assert (
        foreign.json["error"]
        == missing.json["error"]
        == {
            "code": "not_found",
            "message": "Plan not found.",
        }
    )

    owned = client.get(
        "/api/v1/plans/report-key",
        headers={"Authorization": "Bearer owner-key"},
    )
    assert owned.status_code == 200
    assert owned.json["id"] == "report-key"


def test_external_plan_types_are_available_without_provider_access(monkeypatch):
    class ProviderDisabledActor(Actor):
        ai_access = "NONE"

        def access(self, required):
            return False

    actor = ProviderDisabledActor()
    report = _report(actor)
    report.instructions = "Which pages have open tasks?"
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda token: (
            actor,
            {
                "active": True,
                "expires_at": "2026-09-30T00:00:00+00:00",
                "generation": 1,
            },
        ),
    )
    created_tools = []

    def create(
        current,
        *,
        instructions,
        name=None,
        remote_mcp=False,
        revises_plan_id=None,
        require_review=False,
    ):
        assert current is actor
        assert remote_mcp is False
        assert require_review is False
        created_tools.append(instructions)
        report.instructions = instructions
        return report

    monkeypatch.setattr(external_api, "create_plan", create)
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda identifier, request: report,
    )
    monkeypatch.setattr(
        agent_api_store,
        "claim_plan_operation",
        lambda *_args, **_kwargs: agent_api_store.PLAN_OPERATION_CLAIMED,
    )
    monkeypatch.setattr(
        agent_api_store,
        "release_plan_operation",
        lambda *_args, **_kwargs: True,
    )
    _allow_claimed_saves(monkeypatch)
    monkeypatch.setattr(
        ai_functions,
        "execute_registered_tool",
        lambda tool_name, arguments, user, **_context: (
            {"tool": tool_name, "query": arguments.get("query")},
            [],
        ),
    )

    client = app.test_client()
    headers = {"Authorization": "Bearer ask-key"}
    capabilities = client.get("/api/v1/me", headers=headers)
    assert capabilities.status_code == 200
    assert capabilities.json["capabilities"] == {
        "plans": True,
        "execute_plan": False,
    }

    create_draft = client.post(
        "/api/v1/plans",
        headers=headers,
        json={"instructions": "Make a project."},
    )
    assert create_draft.status_code == 201, create_draft.get_json()

    organize_draft = client.post(
        "/api/v1/plans",
        headers=headers,
        json={"instructions": "Organize these files."},
    )
    assert organize_draft.status_code == 201, organize_draft.get_json()

    created = client.post(
        "/api/v1/plans",
        headers=headers,
        json={"instructions": report.instructions},
    )
    assert created.status_code == 201, created.get_json()
    assert "tool" not in created.json
    assert "execute_url" not in created.json
    assert "execution" not in created.json
    assert len(created_tools) == 3

    malformed_tool = client.post(
        "/api/v1/plans/report-key/tools/search_entities",
        headers=headers,
        json={"query": "Avery"},
    )
    assert malformed_tool.status_code == 422
    assert malformed_tool.json["error"]["code"] == "invalid_arguments"
    assert "top-level arguments object" in malformed_tool.json["error"]["message"]

    proposal = {
        "summary": "Two pages have open tasks.",
        "answer_markdown": "## Open tasks\n\nTwo pages have open tasks.",
        "confidence": 0.9,
        "actions": [],
    }

    def submit(current, user, value, *, contract_version, file_usage, save=None):
        assert current is report
        assert user is actor
        assert value is not None
        assert contract_version == external_api.CONTRACT_VERSION
        assert save is not None
        current.status = "complete"
        current.proposal = {
            **value,
            "answer_html": "<h2>Open tasks</h2><p>Two pages have open tasks.</p>",
        }
        current.proposal.pop("answer_markdown", None)
        current.agent_manifest["proposal_fingerprint"] = "normalized-answer"
        return current

    monkeypatch.setattr(external_plans, "submit_plan", submit)
    submitted = client.post(
        "/api/v1/plans/report-key/submit",
        headers=headers,
        json={"file_usage": [],
            "contract_version": external_api.CONTRACT_VERSION,
            "proposal": proposal,
        },
    )
    assert submitted.status_code == 200
    assert submitted.json["status"] == "complete"
    assert "execute_url" not in submitted.json
    assert "execution" not in submitted.json
    assert submitted.json["proposal_fingerprint"] == "normalized-answer"
    assert "proposal" not in submitted.json

    follow_up_read = client.post(
        "/api/v1/plans/report-key/tools/search_entities",
        headers=headers,
        json={"arguments": {"query": "Avery Rowan"}},
    )
    assert follow_up_read.status_code == 200
    assert follow_up_read.json["result"] == {
        "tool": "search_entities",
        "query": "Avery Rowan",
    }

    revised = client.post(
        "/api/v1/plans/report-key/submit",
        headers=headers,
        json={"file_usage": [],
            "contract_version": external_api.CONTRACT_VERSION,
            "proposal": {**proposal, "summary": "One page has an open task."},
        },
    )
    assert revised.status_code == 200
    assert revised.json["status"] == "complete"
    assert "proposal" not in revised.json

    missing_execution = client.post(
        "/api/v1/plans/report-key/execute",
        headers=headers,
        json={},
    )
    assert missing_execution.status_code == 403
    assert missing_execution.json["error"]["code"] == "execution_forbidden"


def test_api_plan_preview_redirect_is_session_and_creator_bound(monkeypatch):
    actor = Actor()
    actor.access = lambda required: False
    report = _report(actor)
    looked_up = []
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(
        database_get,
        "ai_report_by_hash",
        lambda user_key, report_hash: (
            looked_up.append((user_key, report_hash)) or "raw-report"
        ),
    )
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda record, request: report,
    )

    client = _authenticated_client(monkeypatch, actor)
    redirected = client.get("/tools/api-plan/reporthash12")
    assert redirected.status_code == 302, redirected.get_data(as_text=True)
    assert redirected.headers["Location"].endswith("/tools/reports/report-key")
    assert looked_up == [(actor.key, report.hash)]

    invalid = client.get("/tools/api-plan/not-valid")
    assert invalid.status_code == 404
    assert looked_up == [(actor.key, report.hash)]

    report.properties.user.key = "different-owner"
    denied = client.get("/tools/api-plan/reporthash12")
    assert denied.status_code == 404

    with client.session_transaction() as client_session:
        client_session.clear()
    logged_out = client.get("/tools/api-plan/reporthash12")
    assert logged_out.status_code in {302, 401}
    assert "/tools/reports/report-key" not in logged_out.headers.get("Location", "")


def test_user_can_rotate_and_revoke_external_agent_api_key(monkeypatch):
    actor = Actor()
    actor.access = lambda required: False
    issued = {
        "active": True,
        "display_prefix": "lgn_actor…",
        "expires_at": "2026-09-30T00:00:00+00:00",
        "generation": 1,
    }
    revoked = {**issued, "active": False, "generation": 2}
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setattr(
        agent_auth,
        "credential_status",
        lambda current: {"active": False, "generation": 0},
    )
    monkeypatch.setattr(
        agent_auth,
        "issue_credential",
        lambda current: ("lgn_shown-once", issued),
    )
    monkeypatch.setattr(
        agent_auth,
        "revoke_credential",
        lambda current: revoked,
    )

    client = _authenticated_client(monkeypatch, actor)
    status = client.get("/users/me/api-key")
    assert status.status_code == 200, status.get_data(as_text=True)
    assert status.json == {"credential": {"active": False, "generation": 0}}

    rotated = client.post("/users/me/api-key", json={})
    assert rotated.status_code == 201
    assert rotated.json["token"] == "lgn_shown-once"
    assert rotated.json["shown_once"] is True
    assert rotated.json["credential"] == issued

    removed = client.delete("/users/me/api-key")
    assert removed.status_code == 200
    assert removed.json == {"credential": revoked}


def test_api_report_revision_requires_create_access_and_fences_idle_save(monkeypatch):
    actor = Actor()
    actor.access = AI.ASK.implies
    report = _report(actor)
    report.origin = "api"
    report.status = "ready"
    report.pending = False
    report.proposal = {"summary": "Ready", "actions": []}
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda identifier, request: report,
    )
    monkeypatch.setattr(
        DeferredJobs,
        "start",
        lambda *args, **kwargs: pytest.fail("Unauthorized or draft API revision called the provider"),
    )

    response = _authenticated_client(monkeypatch, actor).post(
        "/tools/reports/report-key/revise",
        data={"feedback": "Change it"},
    )
    assert response.status_code == 403

    actor.access = AI.CREATE.implies
    draft = _report(actor)
    draft.origin = "api"
    draft.status = "draft"
    draft.pending = False
    draft.proposal = None
    monkeypatch.setattr(Entities, "fetch_one", lambda identifier, request: draft)
    draft_response = _authenticated_client(monkeypatch, actor).post(
        "/tools/reports/report-key/revise",
        data={"feedback": "Change it"},
    )
    assert draft_response.status_code == 422
    assert "Only reports with saved responses can be revised." in draft_response.get_data(as_text=True)


@pytest.mark.parametrize("tier", [AI.NONE, AI.ASK, AI.CREATE])
@pytest.mark.parametrize("origin,executed", [("api", True), ("web", True), ("web", False)])
def test_browser_correction_requires_create_access(monkeypatch, tier, origin, executed):
    actor = Actor()
    actor.access = tier.implies
    report = _report(actor)
    report.origin, report.pending = origin, False
    report.status = "complete" if executed else "ready"
    report.proposal = {"summary": "Saved proposal", "actions": []}
    if executed:
        report.result = {"status": "complete", "actions": []}
    else:
        report.db["correction"] = {"source": "original-plan"}
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setattr(Entities, "REPORT", Plan)
    monkeypatch.setattr(Entities, "fetch_one", lambda _identifier, **_kwargs: report)
    monkeypatch.setattr(Entities, "save", lambda *_args: pytest.fail("Unauthorized or invalid request saved a report"))
    monkeypatch.setattr(DeferredJobs, "start", lambda *_args: pytest.fail("Unauthorized or invalid request queued provider work"))

    response = _authenticated_client(monkeypatch, actor).post(
        "/tools/reports/report-key/revise",
        data={"feedback": "Change it" if tier is not AI.CREATE else ""},
    )

    assert response.status_code == (422 if tier is AI.CREATE else 403)
    if tier is AI.CREATE:
        assert "Add feedback before revising" in response.get_data(as_text=True)


@pytest.mark.parametrize(
    ("outcome", "message"),
    (
        (agent_api_store.PLAN_OPERATION_BUSY, "being updated"),
        (agent_api_store.PLAN_OPERATION_STALE, "plan changed"),
    ),
)
def test_api_report_browser_mutations_reject_fenced_state_without_side_effects(
    monkeypatch,
    outcome,
    message,
):
    actor = Actor()
    report = _report(actor)
    report.status = "ready"
    report.db = {"proposal": "authoritative-api-proposal"}
    report.proposal = {
        "summary": "Review this external proposal.",
        "confidence": 1,
        "actions": [
            {
                "id": "review-external-plan",
                "type": "needs_review",
                "display_label": "Review external plan",
                "data": {},
            }
        ],
    }
    guarded_calls = []

    def reject_save(current, expected_report, *_entities):
        guarded_calls.append(("save", current, expected_report))
        return outcome

    def reject_delete(current, expected_report, *_entities):
        guarded_calls.append(("delete", current, expected_report))
        return outcome

    def forbidden_side_effect(*_args, **_kwargs):
        pytest.fail("A rejected browser Plan mutation performed a side effect")

    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(Entities, "fetch_one", lambda *_args, **_kwargs: report)
    monkeypatch.setattr(Entities, "save", forbidden_side_effect)
    monkeypatch.setattr(Entities, "delete", forbidden_side_effect)
    monkeypatch.setattr(Entities, "touch", forbidden_side_effect)
    monkeypatch.setattr(
        external_operations,
        "save_plan_if_idle",
        reject_save,
    )
    monkeypatch.setattr(
        external_operations,
        "delete_plan_if_idle",
        reject_delete,
    )
    monkeypatch.setattr(DeferredJobs, "cancel", forbidden_side_effect)
    monkeypatch.setattr(
        report_uploads,
        "cleanup_report_upload_manifest",
        forbidden_side_effect,
    )
    client = _authenticated_client(monkeypatch, actor)

    skipped = client.post(
        "/tools/reports/report-key/actions/1/skip",
        json={},
    )
    deleted = client.delete("/tools/reports/report-key")

    assert skipped.status_code == 409, skipped.get_data(as_text=True)
    assert deleted.status_code == 409, deleted.get_data(as_text=True)
    assert message in skipped.get_data(as_text=True).lower()
    assert message in deleted.get_data(as_text=True).lower()
    assert [call[0] for call in guarded_calls] == ["save", "delete"]
    assert all(call[1] is report for call in guarded_calls)
    assert all(
        call[2] == {"proposal": "authoritative-api-proposal"} for call in guarded_calls
    )


def test_api_report_delete_rejects_active_execution_without_side_effects(monkeypatch):
    actor = Actor()
    report = _report(actor)
    report.status = "ready"
    report.deferred_job = {"key": "active-execution-job"}

    def forbidden_side_effect(*_args, **_kwargs):
        pytest.fail("Deleting an active API-origin report performed a side effect")

    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(Entities, "fetch_one", lambda *_args, **_kwargs: report)
    monkeypatch.setattr(Entities, "delete", forbidden_side_effect)
    monkeypatch.setattr(Entities, "touch", forbidden_side_effect)
    monkeypatch.setattr(
        external_operations,
        "delete_plan_if_idle",
        forbidden_side_effect,
    )
    monkeypatch.setattr(DeferredJobs, "cancel", forbidden_side_effect)
    monkeypatch.setattr(
        report_uploads,
        "cleanup_report_upload_manifest",
        forbidden_side_effect,
    )

    response = _authenticated_client(monkeypatch, actor).delete(
        "/tools/reports/report-key"
    )

    assert response.status_code == 409, response.get_data(as_text=True)
    assert "being updated" in response.get_data(as_text=True).lower()


def test_api_report_run_start_error_does_not_save_stale_report(monkeypatch):
    actor = Actor()
    actor.key = datastore.Key(KINDS.users.value, actor.urlsafe_key, project="test-project")
    monkeypatch.setattr(
        database_utility,
        "create_named_key",
        lambda kind, identifier, parent=None: datastore.Key(
            KINDS[kind].value, identifier, project="test-project"
        ),
    )
    report = _report(actor)
    report.status = "ready"
    report.proposal = {"summary": "Ready", "actions": []}
    start_calls = []

    def fail_start(spec):
        start_calls.append(spec)
        raise RuntimeError("stale external report")

    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(Entities, "fetch_one", lambda *_args, **_kwargs: report)
    monkeypatch.setattr(
        Entities,
        "save",
        lambda *_args, **_kwargs: pytest.fail(
            "The API-origin report was saved after its run start failed"
        ),
    )
    monkeypatch.setattr(DeferredJobs, "start", fail_start)
    monkeypatch.setattr(exceptions, "capture", lambda *_args, **_kwargs: None)

    response = _authenticated_client(monkeypatch, actor).post(
        "/tools/reports/report-key/run",
        data={"operation-id": "external-run"},
    )

    assert response.status_code == 422, response.get_data(as_text=True)
    assert "could not be started" in response.get_data(as_text=True)
    assert len(start_calls) == 1
    assert start_calls[0].inputs["report"] is report


def test_upload_image_from_url_and_standalone_page_image_endpoints(monkeypatch):
    from io import BytesIO
    from PIL import Image
    from lagniappe.core.tools.ai import auto_execute
    from lagniappe.core.tools.ai.external import uploads as external_uploads
    from lagniappe.core.tools.database import assets as storage_assets
    from lagniappe.core.tools.http import OutboundResult, OutboundStatus
    from lagniappe.core.tools.ai.reporting.execution import request as execution
    from lagniappe.web.routes.api import http as api_http
    from lagniappe.web.routes.api import main as api_routes

    buf = BytesIO()
    Image.new("RGB", (4, 4), color=(50, 160, 210)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    actor = Actor()
    actor.allow_auto_execute = True
    actor.key = datastore.Key(KINDS.users.value, actor.urlsafe_key, project="test-project")
    report = _report(actor)
    report.key = datastore.Key(KINDS.report.value, report.urlsafe_key, project="test-project")
    report.db = {"type": "report", "origin": "api", "process": "{}"}

    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "BASE_URL", "https://example.test")
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda token: (actor, {"active": True}) if token == "valid-key" else (None, None),
    )

    rate_calls = []
    host_burst_limited = False

    def fake_limit(scope, identifier, limit, window):
        rate_calls.append((scope, identifier, limit, window))
        if scope == "agent-api-url-image" and sum(1 for s, *_ in rate_calls if s == scope) > 2:
            return {"allowed": False, "count": 101, "limit": limit, "retry_after": 60}
        if scope == "agent-api-url-image-host" and host_burst_limited:
            return {"allowed": False, "count": 11, "limit": limit, "retry_after": 45}
        return {"allowed": True, "count": 1, "limit": limit, "retry_after": 0}

    monkeypatch.setattr(api_http, "check_limit", fake_limit)
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(database_get, "entity", lambda *_a, **_k: None)
    monkeypatch.setattr(Entities, "fetch_one", lambda identifier, request=None: report if identifier == "report-key" else None)
    monkeypatch.setattr(
        agent_api_store,
        "claim_plan_operation",
        lambda *_a, **_k: agent_api_store.PLAN_OPERATION_CLAIMED,
    )
    monkeypatch.setattr(
        agent_api_store,
        "release_plan_operation",
        lambda *_a, **_k: True,
    )
    monkeypatch.setattr(
        external_uploads,
        "claimed_plan_save",
        lambda *_a, **_k: (lambda *_entities: None),
    )
    monkeypatch.setattr(
        storage_assets,
        "save_file",
        lambda content, path, content_type, visibility: SimpleNamespace(
            size=len(png_bytes), generation=42, md5_hash=None
        ),
    )
    monkeypatch.setattr(
        "lagniappe.core.properties.common_entity.cache.check_hash",
        lambda *_a, **_k: False,
    )
    monkeypatch.setattr(
        agent_api_store,
        "upload_file_key",
        lambda report_key, op_id, idx: datastore.Key(
            KINDS.file.value, f"url-img-{op_id[:8]}-{idx}", project="test-project"
        ),
    )

    # 1. OpenAPI exposes Contract v12 + endpoints + document_image file_usage.
    client = app.test_client()
    headers = {"Authorization": "Bearer valid-key"}
    spec = client.get("/api/v1/openapi.json", headers=headers)
    assert spec.status_code == 200
    assert "/api/v1/plans/{plan_id}/uploads/from-url" in spec.json["paths"]
    assert "/api/v1/plans/{plan_id}/page-image" in spec.json["paths"]
    assert spec.json["components"]["schemas"]["Plan"]["properties"]["contract_version"]["const"] == 12
    assert "document_image" in (
        spec.json["components"]["schemas"]["Plan"]["properties"]["file_usage"]["items"]["properties"]["usage"]["enum"]
    )

    # 2. Rejected / invalid URLs and media types fail fast with HTTP 422.
    bad_scheme = client.post(
        "/api/v1/plans/report-key/uploads/from-url",
        headers=headers,
        json={"url": "http://example.com/photo.png"},
    )
    assert bad_scheme.status_code == 422
    assert bad_scheme.json["error"]["code"] == "invalid_url"
    assert ("agent-api-url-image", 100, 3600) in [(s, lim, win) for s, _, lim, win in rate_calls]
    assert not any(s == "agent-api-url-image-host" for s, *_ in rate_calls)

    monkeypatch.setattr(
        external_uploads,
        "fetch_user_content",
        lambda url, policy, *, headers=None: OutboundResult(status=OutboundStatus.WRONG_TYPE),
    )
    wrong_type = client.post(
        "/api/v1/plans/report-key/uploads/from-url",
        headers=headers,
        json={"url": "https://example.com/xss.svg"},
    )
    assert wrong_type.status_code == 422
    assert wrong_type.json["error"]["code"] == "invalid_content_type"
    assert ("agent-api-url-image-host", "example.com", 10, 60) in rate_calls

    # 3. Hourly per-user rate limit on url-image scope triggers HTTP 429 on 3rd call.
    limited = client.post(
        "/api/v1/plans/report-key/uploads/from-url",
        headers=headers,
        json={"url": "https://example.com/photo.png"},
    )
    assert limited.status_code == 429
    assert limited.json["error"]["code"] == "rate_limited"
    assert limited.headers.get("Retry-After") == "60"

    # 4. Per-host burst limit normalizes hostnames and rejects with 429 before fetching.
    rate_calls.clear()
    host_burst_limited = True
    fetch_headers = []

    def fake_fetch_ok(url, policy, *, headers=None):
        fetch_headers.append(headers)
        return OutboundResult(
            status=OutboundStatus.OK,
            body=png_bytes,
            media_type="image/png",
            size=len(png_bytes),
            final_url=url,
        )

    monkeypatch.setattr(external_uploads, "fetch_user_content", fake_fetch_ok)
    host_limited = client.post(
        "/api/v1/plans/report-key/uploads/from-url",
        headers=headers,
        json={"url": "https://CDN.Example.COM./images/sunset.png"},
    )
    assert host_limited.status_code == 429
    assert host_limited.json["error"]["code"] == "rate_limited"
    assert host_limited.headers.get("Retry-After") == "45"
    assert "host" in host_limited.json["error"]["message"].lower()
    assert ("agent-api-url-image-host", "cdn.example.com", 10, 60) in rate_calls
    assert not fetch_headers

    # 5. Valid HTTPS PNG stages cleanly as a draft Plan File and returns 201 {file, plan}.
    rate_calls.clear()
    host_burst_limited = False
    staged = client.post(
        "/api/v1/plans/report-key/uploads/from-url",
        headers=headers,
        json={"url": "https://cdn.example.com/images/sunset.png"},
    )
    assert staged.status_code == 201, staged.get_data(as_text=True)
    assert ("agent-api-url-image-host", "cdn.example.com", 10, 60) in rate_calls
    assert fetch_headers and "Lagniappe/" in fetch_headers[-1]["User-Agent"]
    assert "image/webp" in fetch_headers[-1]["Accept"]
    staged_ref = staged.json["file"]["ref"]
    assert staged_ref.startswith("hash:")
    assert staged.json["file"]["mimetype"] == "image/png"
    assert staged.json["file"]["filename"] == "sunset.png"
    assert len(staged.json["plan"]["files"]) == 1

    # 6. Standalone /page-image validates inputs and forwards set_page_image / remove_page_image.
    bad_remove = client.post(
        "/api/v1/plans/report-key/page-image",
        headers=headers,
        json={"operation": "remove", "page": "hash:1234567890ab", "file": staged_ref},
    )
    assert bad_remove.status_code == 422
    assert bad_remove.json["error"]["code"] == "invalid_page_image"

    submitted_payloads = []

    def fake_submit_plan_request(r, u, submission, **kwargs):
        submitted_payloads.append((submission, kwargs))
        r.status = "ready"
        r.proposal = submission["proposal"]
        # Simulate server-stamped _page_image on add
        if r.proposal["actions"][0]["type"] == "set_page_image":
            r.proposal["actions"][0]["_page_image"] = {
                "replaces_existing": False,
                "content_type": "image/png",
            }
        r.agent_manifest = {"proposal_fingerprint": "e" * 64}
        return r

    monkeypatch.setattr(api_routes.external_api, "submit_plan_request", fake_submit_plan_request)
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": True},
    )
    monkeypatch.setattr(
        execution,
        "request_execution",
        lambda r, u, **kwargs: (
            setattr(r, "status", "running")
            or SimpleNamespace(idempotency_key=kwargs["operation_id"], status="queued"),
            None,
        ),
    )

    add_resp = client.post(
        "/api/v1/plans/report-key/page-image",
        headers=headers,
        json={
            "operation": "add",
            "page": "hash:1234567890ab",
            "file": staged_ref,
            "execute": True,
            "operation_id": "add-cover-1",
        },
    )
    assert add_resp.status_code == 200, add_resp.get_data(as_text=True)
    assert add_resp.json["execution"] == {"started": True}
    assert add_resp.json["operation"] == {"id": "add-cover-1", "status": "queued"}
    add_sub, add_kwargs = submitted_payloads[-1]
    assert add_kwargs["draft_only"] is True
    assert add_sub["file_usage"] == [{"file": staged_ref, "usage": "page_image"}]
    assert add_sub["proposal"]["actions"][0]["type"] == "set_page_image"

    # Remove with execute=True pauses for browser confirmation on ordinary accounts.
    report.status = "draft"
    report.input_files = []
    remove_resp = client.post(
        "/api/v1/plans/report-key/page-image",
        headers=headers,
        json={
            "operation": "remove",
            "page": "hash:1234567890ab",
            "execute": True,
            "operation_id": "remove-cover-1",
        },
    )
    assert remove_resp.status_code == 200, remove_resp.get_data(as_text=True)
    assert remove_resp.json["status"] == "ready"
    assert remove_resp.json["execution"]["started"] is False
    assert "removes a page image" in remove_resp.json["execution"]["reason"].lower()


def test_upload_batch_enforces_ten_file_cap_and_throttles_claim_renewals(monkeypatch):
    from lagniappe.web.routes.api import http as api_http

    actor = Actor()
    headers = {"Authorization": "Bearer valid-key"}
    report = _report(actor)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "BASE_URL", "https://example.test")
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda token: (actor, {"active": True}) if token == "valid-key" else (None, None),
    )
    monkeypatch.setattr(
        api_http,
        "check_limit",
        lambda *_a, **_k: {"allowed": True, "count": 1, "limit": 100, "retry_after": 0},
    )
    monkeypatch.setattr(Entities, "REPORT", SimpleNamespace)
    monkeypatch.setattr(Entities, "fetch_one", lambda identifier, request=None: report if identifier == "report-key" else None)
    monkeypatch.setattr(
        agent_api_store,
        "claim_plan_operation",
        lambda *_a, **_k: agent_api_store.PLAN_OPERATION_CLAIMED,
    )
    renew_phases = []

    def record_renew(_report_key, **options):
        renew_phases.append(options["phase"])
        return True

    monkeypatch.setattr(agent_api_store, "renew_plan_operation", record_renew)
    monkeypatch.setattr(agent_api_store, "release_plan_operation", lambda *_a, **_k: True)
    _allow_claimed_saves(monkeypatch)
    monkeypatch.setattr(
        external_uploads,
        "bind_upload_file_identities",
        lambda _report, manifest, *, upload_batch_id: [
            {**record, "file_index": index, "file_key": f"stable-file-{index}"}
            for index, record in enumerate(manifest)
        ],
    )
    monkeypatch.setattr(
        storage_assets,
        "create_direct_upload_session",
        lambda filename, **_k: {
            "token": f"token-{filename}",
            "session_url": f"https://storage.example/{filename}",
            "chunk_size": 8 * 1024 * 1024,
        },
    )

    def _batch_files(count):
        return [
            {"filename": f"poster-{i}.jpg", "content_type": "image/jpeg", "size": 100}
            for i in range(count)
        ]

    client = app.test_client()
    assert external_api.MAX_PLAN_FILES == 10
    too_many = client.post(
        "/api/v1/plans/report-key/uploads",
        headers=headers,
        json={"files": _batch_files(11)},
    )
    assert too_many.status_code == 422
    assert too_many.json["error"]["code"] == "too_many_files"

    created = client.post(
        "/api/v1/plans/report-key/uploads",
        headers=headers,
        json={"files": _batch_files(10)},
    )
    assert created.status_code == 201, created.get_data(as_text=True)
    assert len(created.json["uploads"]) == 10
    assert [u["index"] for u in created.json["uploads"]] == list(range(10))
    assert renew_phases == ["create"]

    def fake_finalize(current, _user, *, asset_nonce=None, ensure_active=None, save=None):
        for _ in range(10):
            ensure_active()
            ensure_active()
        current.upload_manifest = None

    monkeypatch.setattr(external_uploads, "finalize_uploads", fake_finalize)
    finalized = client.post(
        "/api/v1/plans/report-key/uploads/finalize",
        headers=headers,
        json={"upload_batch_id": created.json["upload_batch_id"]},
    )
    assert finalized.status_code == 200, finalized.get_data(as_text=True)
    assert renew_phases == ["create", "finalize"]


@pytest.mark.http
def test_document_image_submit_422_rejections_and_browser_preview_http(
    monkeypatch,
    authenticated_http_client,
):
    from io import BytesIO
    from PIL import Image
    from bs4 import BeautifulSoup
    from lagniappe.core.tools.ai.external import (
        contracts as external_contracts,
        plans as external_plans,
        validation as external_validation,
    )
    from lagniappe.core.tools.ai.reporting import page_images as page_images_mod
    from lagniappe.core.tools.ai.reporting.proposals import (
        validation as proposal_validation,
    )
    from lagniappe.web import responses as web_responses
    from lagniappe.web.routes.api import http as api_http
    from lagniappe.web.routes.tools import main as tools_routes
    from testing.utility.ai_report_fakes import _test_user
    from testing.utility.test_entities import TestEntities

    user = _test_user("doc-img-http-user")
    user.db["email"] = "doc-img-http@example.test"
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "BASE_URL", "https://example.test")
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda token: (user, {"active": True}) if token == "valid-key" else (None, None),
    )
    monkeypatch.setattr(
        api_http,
        "check_limit",
        lambda *_a, **_k: {"allowed": True, "count": 1, "limit": 60, "retry_after": 0},
    )
    monkeypatch.setattr(
        agent_api_store,
        "claim_plan_operation",
        lambda *_a, **_k: agent_api_store.PLAN_OPERATION_CLAIMED,
    )
    monkeypatch.setattr(
        agent_api_store, "release_plan_operation", lambda *_a, **_k: True
    )
    _allow_claimed_saves(monkeypatch)
    monkeypatch.setattr(
        external_plans.notification_service,
        "publish_plan_notification",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.cache.add.invalidate_revisions",
        lambda *_a, **_k: None,
    )

    buf = BytesIO()
    Image.new("RGB", (4, 4), color=(15, 90, 200)).save(buf, format="PNG")
    valid_png = buf.getvalue()

    def _make_file(name, file_hash, *, raw_bytes, size=None, mimetype="image/png"):
        file = TestEntities.get(
            "FILE",
            {
                "name": name,
                "filename": f"{name}.png",
                "hash": file_hash,
                "mimetype": mimetype,
                "size": len(raw_bytes) if size is None else size,
                "assets": {
                    "file": {
                        "type": "file",
                        "path": f"{file_hash}_file.png",
                        "visibility": "private",
                        "size": len(raw_bytes) if size is None else size,
                    }
                },
            },
        )
        file.allowed = lambda action, user=None: True
        asset = SimpleNamespace(
            size=len(raw_bytes) if size is None else size,
            get=lambda data=raw_bytes: data,
            url=f"/assets/{file.urlsafe_key}/file.png",
        )
        file.get_asset = lambda asset_name, _asset=asset: _asset if asset_name == "file" else None
        return file

    good_file = _make_file("panel", "httpdocgood1", raw_bytes=valid_png)
    svg_file = _make_file(
        "vector",
        "httpdocsvg01",
        raw_bytes=b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        mimetype="image/svg+xml",
    )
    huge_file = _make_file(
        "huge", "httpdochuge1", raw_bytes=valid_png, size=11 * 1024 * 1024
    )

    report = TestEntities.get(
        "REPORT",
        {
            "name": "Doc image submit",
            "hash": "httpdocrep01",
            "parent": user,
            "user": user,
            "origin": "api",
            "status": "draft",
            "pending": False,
            "instructions": "Create a guide with an inline image.",
            "input_files": [good_file],
            "agent_manifest": {"contract_version": external_api.CONTRACT_VERSION},
        },
    )
    entities = {
        report.urlsafe_key: report,
        good_file.urlsafe_key: good_file,
        svg_file.urlsafe_key: svg_file,
        huge_file.urlsafe_key: huge_file,
    }

    monkeypatch.setattr(
        external_contracts,
        "allowed_report_actions",
        lambda _user: ("create_page", "append_page_document", "replace_page_document"),
    )
    monkeypatch.setattr(
        external_plans,
        "load_plan",
        lambda _plan_id, _user: report,
    )
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda ref, **_k: entities.get(ref),
    )
    monkeypatch.setattr(
        external_validation.Entities,
        "fetch",
        lambda *ids, **_k: [entities[i] for i in ids if i in entities],
    )
    monkeypatch.setattr(
        page_images_mod.Entities,
        "fetch_one",
        lambda ref, **_k: entities.get(ref),
    )

    def hash_details(hashes):
        return {
            entity.hash: {
                "id": entity.urlsafe_key,
                "name": entity.name,
                "kind": entity.entity_kind,
            }
            for entity in (good_file, svg_file, huge_file)
            if entity.hash in hashes
        }

    monkeypatch.setattr(external_validation.cache, "get_details_by_hash", hash_details)
    from lagniappe.core.tools.ai import references as ai_refs

    def _normalize(value, resolved_details=None):
        hashes = ai_refs._collect_hash_references(value)
        details = hash_details(hashes) if hashes else {}
        if resolved_details is not None:
            resolved_details.update(details)
        replacements = {
            f"hash:{h}": item["id"]
            for h, item in details.items()
            if isinstance(item, dict) and item.get("id")
        }
        return ai_refs._replace_hash_references(value, replacements) if replacements else value

    monkeypatch.setattr(proposal_validation, "normalize_hash_references", _normalize)

    client = app.test_client()
    headers = {"Authorization": "Bearer valid-key"}

    # 1. Arbitrary external image URL is rejected with HTTP 422.
    ext_resp = client.post(
        f"/api/v1/plans/{report.urlsafe_key}/submit",
        headers=headers,
        json={
            "contract_version": external_api.CONTRACT_VERSION,
            "file_usage": [{"file": f"hash:{good_file.hash}", "usage": "evidence"}],
            "proposal": {
                "summary": "External hotlink.",
                "confidence": 0.9,
                "issues": [],
                "actions": [
                    {
                        "id": "p1",
                        "type": "create_page",
                        "data": {
                            "name": "Hotlink Page",
                            "document_markdown": "![Bad](https://evil.example/a.png)",
                        },
                    }
                ],
            },
        },
    )
    assert ext_resp.status_code == 422
    assert "External or direct image URLs" in ext_resp.json["error"]["message"]

    # 2. SVG and >10 MiB document_image uploads fail fast with HTTP 422.
    for bad_file in (svg_file, huge_file):
        report.input_files = [bad_file]
        bad_resp = client.post(
            f"/api/v1/plans/{report.urlsafe_key}/submit",
            headers=headers,
            json={
                "contract_version": external_api.CONTRACT_VERSION,
                "file_usage": [{"file": f"hash:{bad_file.hash}", "usage": "document_image"}],
                "proposal": {
                    "summary": "Bad raster upload.",
                    "confidence": 0.9,
                    "issues": [],
                    "actions": [
                        {
                            "id": "p1",
                            "type": "create_page",
                            "data": {
                                "name": "Bad Image",
                                "document_markdown": f"![Bad](doc-image:hash:{bad_file.hash})",
                            },
                        }
                    ],
                },
            },
        )
        assert bad_resp.status_code == 422

    # 3. Valid document_image submission succeeds (HTTP 200) and report display renders safe thumbnail.
    report.input_files = [good_file]
    ok_resp = client.post(
        f"/api/v1/plans/{report.urlsafe_key}/submit",
        headers=headers,
        json={
            "contract_version": external_api.CONTRACT_VERSION,
            "file_usage": [{"file": f"hash:{good_file.hash}", "usage": "document_image"}],
            "proposal": {
                "summary": "Create guide with verified photo.",
                "confidence": 0.95,
                "issues": [],
                "actions": [
                    {
                        "id": "p1",
                        "type": "create_page",
                        "data": {
                            "name": "Panel Guide",
                            "document_markdown": f'# Panel\n\n![Panel](doc-image:hash:{good_file.hash} "Main panel")',
                        },
                    }
                ],
            },
        },
    )
    assert ok_resp.status_code == 200, ok_resp.get_data(as_text=True)
    assert ok_resp.json["contract_version"] == 12
    assert ok_resp.json["status"] == "ready"

    # Verify browser report review page renders safe same-origin preview thumbnail via Flask route.
    monkeypatch.setattr(tools_routes, "_get_report", lambda _key, **_kw: report)
    monkeypatch.setattr(
        web_responses, "render_operation_statuses", lambda *_a, **_k: None
    )
    browser_client = authenticated_http_client(user)
    review_resp = browser_client.get(f"/tools/reports/{report.urlsafe_key}")
    assert review_resp.status_code == 200
    soup = BeautifulSoup(review_resp.get_data(as_text=True), "html.parser")
    preview_imgs = soup.select("[data-role='proposal-image-preview']")
    assert len(preview_imgs) == 1
    assert preview_imgs[0]["src"] == f"/assets/{good_file.urlsafe_key}/file.png"
    assert preview_imgs[0]["alt"] == "Panel"
    doc_preview = soup.select_one("[data-role='proposal-document-preview']")
    assert doc_preview is not None
    assert "Panel" in doc_preview.get_text()
    assert "doc-image:" not in doc_preview.get_text()


def test_api_family_endpoint_returns_json_envelopes_for_errors(monkeypatch):
    from lagniappe.web.routes.api import http as api_http, main as api_routes

    actor = Actor()
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda token: (
            (actor, {"active": True, "expires_at": None, "generation": 1})
            if token == "valid-key"
            else (_ for _ in ()).throw(agent_auth.AgentAPICredentialError("invalid"))
        ),
    )
    monkeypatch.setattr(
        api_http,
        "check_limit",
        lambda _scope, _id, limit, _window: {
            "allowed": True,
            "count": 1,
            "limit": limit,
            "retry_after": 0,
        },
    )

    client = app.test_client()
    headers = {"Authorization": "Bearer valid-key"}

    def _raise_problem():
        raise api_http.APIProblem(
            "service_unavailable",
            "Discovery paused.",
            503,
            details={"reason": "maintenance"},
            retry_after=15,
        )

    monkeypatch.setattr(api_routes, "_discovery_payload", _raise_problem)
    problem_resp = client.get("/api", headers=headers)
    assert problem_resp.status_code == 503
    assert problem_resp.is_json
    assert problem_resp.json["error"] == {
        "code": "service_unavailable",
        "message": "Discovery paused.",
        "details": {"reason": "maintenance"},
    }
    assert problem_resp.json["request_id"]
    assert problem_resp.headers["Retry-After"] == "15"
    assert problem_resp.headers["Cache-Control"] == "no-store"

    captured = []
    monkeypatch.setattr(
        exceptions,
        "capture",
        lambda error, context=None, **_k: captured.append((error, context)),
    )
    monkeypatch.setattr(
        api_routes,
        "_discovery_payload",
        lambda: (_ for _ in ()).throw(RuntimeError("unexpected discovery crash")),
    )
    unexpected_resp = client.get("/api", headers=headers)
    assert unexpected_resp.status_code == 500
    assert unexpected_resp.is_json
    assert unexpected_resp.json["error"] == {
        "code": "internal_error",
        "message": "The API request could not be completed.",
    }
    assert unexpected_resp.json["request_id"]
    assert unexpected_resp.headers["Cache-Control"] == "no-store"
    assert len(captured) == 1
    assert isinstance(captured[0][0], RuntimeError)
    assert captured[0][1]["agent_api"]["path"] == "/api"


def test_document_images_tool_and_preview_route_enforce_auth_and_origin(monkeypatch):
    from io import BytesIO
    from PIL import Image
    from lagniappe.core.definitions import Action
    from lagniappe.core.definitions.asset import ImageAsset
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.ai import references as ai_references
    from lagniappe.web.routes.api import http as api_http
    from testing.utility.test_entities import TestEntities

    allowed_origin = "https://workspace.example.test"
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "GOOGLE_LOGIN_URI", allowed_origin)
    monkeypatch.setattr(CONFIG, "APP_URL", allowed_origin)
    monkeypatch.setattr(CONFIG, "BASE_URL", allowed_origin)

    actor = Actor()
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda token: (
            (actor, {"active": True, "expires_at": None, "generation": 1})
            if token == "valid-key"
            else (_ for _ in ()).throw(agent_auth.AgentAPICredentialError("invalid"))
        ),
    )
    monkeypatch.setattr(
        api_http,
        "check_limit",
        lambda _scope, _id, limit, _window: {
            "allowed": True,
            "count": 1,
            "limit": limit,
            "retry_after": 0,
        },
    )

    buf_photo = BytesIO()
    Image.new("RGB", (1400, 900), color=(30, 100, 180)).save(buf_photo, format="JPEG")
    photo_bytes = buf_photo.getvalue()
    buf_doc = BytesIO()
    Image.new("RGBA", (320, 240), color=(20, 180, 90, 200)).save(buf_doc, format="PNG")
    doc_bytes = buf_doc.getvalue()
    buf_orphan = BytesIO()
    Image.new("RGB", (64, 64), color=(200, 10, 10)).save(buf_orphan, format="JPEG")
    orphan_bytes = buf_orphan.getvalue()

    page_hash = "docimgpage01"
    blobs = {
        f"{page_hash}_image.jpg": photo_bytes,
        f"{page_hash}_image_live1.png": doc_bytes,
        f"{page_hash}_image_orphan1.jpg": orphan_bytes,
    }
    assets_meta = {
        "image": {
            "type": "image",
            "path": f"{page_hash}_image.jpg",
            "size": len(photo_bytes),
        },
        "image_live1": {
            "type": "image",
            "path": f"{page_hash}_image_live1.png",
            "size": len(doc_bytes),
        },
        "image_orphan1": {
            "type": "image",
            "path": f"{page_hash}_image_orphan1.jpg",
            "size": len(orphan_bytes),
        },
    }
    page = TestEntities.get(
        "PAGE",
        {
            "name": "Workshop Notes",
            "hash": page_hash,
            "assets": assets_meta,
        },
    )
    real_assets = {
        name: ImageAsset(defn, name=name, entity=page)
        for name, defn in assets_meta.items()
    }
    monkeypatch.setattr(
        page,
        "get_asset",
        lambda asset_name: real_assets.get(str(asset_name).split(".")[0]),
    )
    live_url = page.get_asset("image_live1").url
    monkeypatch.setattr(
        page.properties.document,
        "_source_html",
        f'<figure><img src="{live_url}" alt="Bench"><figcaption>Main bench</figcaption></figure>',
    )
    allow_view = {"allowed": True}
    monkeypatch.setattr(
        page,
        "allowed",
        lambda action, user=None: allow_view["allowed"] and action == Action.VIEW,
    )
    monkeypatch.setattr(
        ai_references.cache,
        "get_details_by_hash",
        lambda hashes: (
            {page_hash: {"id": page.urlsafe_key}} if page_hash in hashes else {}
        ),
    )
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda identifier, **_k: page if identifier == page.urlsafe_key else None,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.database.assets.download_file",
        lambda path, visibility, **kwargs: blobs.get(path),
    )

    client = app.test_client()
    headers = {"Authorization": "Bearer valid-key"}

    connector_skill = client.get(
        "/api/v1/connector-skill.md",
        headers={"Authorization": "Bearer valid-key"},
    )
    assert connector_skill.status_code == 200
    assert connector_skill.mimetype == "text/markdown"
    assert (
        connector_skill.headers["Content-Disposition"]
        == 'inline; filename="CONNECTOR_SKILL.md"'
    )
    assert connector_skill.headers["Cache-Control"] == "no-store"
    connector_text = connector_skill.get_data(as_text=True)
    assert "name: lagniappe-connector" in connector_text
    assert "$LAGNIAPPE_API_KEY" in connector_text
    assert "get_task_history" in connector_text
    assert 'notify: "on_failure"' in connector_text

    openapi = client.get("/api/v1/openapi.json", headers=headers)
    assert openapi.status_code == 200
    assert "/api/v1/document-images/{entity_id}/{image_name}" in openapi.json["paths"]

    tool_resp = client.post(
        "/api/v1/tools/get_document_images",
        base_url="https://credential-thief.invalid",
        headers=headers,
        json={"arguments": {"id": f"hash:{page_hash}", "all": True}},
    )
    assert tool_resp.status_code == 200
    result = tool_resp.json["result"]
    assert result["total_count"] == 2
    assert result["returned_count"] == 2
    assert [item["preview_url"] for item in result["images"]] == [
        f"{allowed_origin}/api/v1/document-images/{page_hash}/page_image",
        f"{allowed_origin}/api/v1/document-images/{page_hash}/image_live1",
    ]
    assert "credential-thief.invalid" not in str(result)

    photo_resp = client.get(
        f"/api/v1/document-images/{page_hash}/page_image", headers=headers
    )
    assert photo_resp.status_code == 200
    assert photo_resp.headers["Content-Type"].startswith("image/jpeg")
    assert photo_resp.headers["X-Content-Type-Options"] == "nosniff"
    assert photo_resp.headers["Cache-Control"] == "no-store"
    with Image.open(BytesIO(photo_resp.data)) as resized:
        assert max(resized.size) <= 1024

    doc_resp = client.get(
        f"/api/v1/document-images/{page_hash}/image_live1", headers=headers
    )
    assert doc_resp.status_code == 200
    assert doc_resp.headers["Content-Type"].startswith("image/png")
    assert doc_resp.data == doc_bytes

    # Orphaned image, non-image asset, bad token, unauth, and denied viewer fail cleanly.
    assert (
        client.get(
            f"/api/v1/document-images/{page_hash}/image_orphan1", headers=headers
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/document-images/{page_hash}/document", headers=headers
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/document-images/{page_hash}/page_image").status_code == 401
    )
    allow_view["allowed"] = False
    assert (
        client.get(
            f"/api/v1/document-images/{page_hash}/page_image", headers=headers
        ).status_code
        == 404
    )


@pytest.mark.http
def test_rest_api_list_plans_and_delete_plan(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import Mock
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe import CONFIG
    from lagniappe.core.definitions import AI
    from lagniappe.core.entities import Entities
    from lagniappe.core.entities.ai_report import REPORT_FORMAT_VERSION
    from lagniappe.core.tools.ai import external_api, external_operations
    from lagniappe.core.tools.auth import agent_api as agent_auth
    from lagniappe.core.tools.database import agent_api as agent_api_store
    from lagniappe.core.tools.database import get as database_get
    from lagniappe.web import app as flask_app
    from lagniappe.web.routes.api import http as api_http
    from lagniappe.web.routes.api import main as api_main

    def _make_key(kind: str, ident: int | str, parent: Key | None = None) -> Key:
        if parent is not None:
            return Key(*parent.flat_path, kind, ident, project="test-agent-api-http")
        return Key(kind, ident, project="test-agent-api-http")

    def _ds_row(
        kind: str,
        entity_id: str | int,
        data: dict[str, object],
        *,
        parent: Key | None = None,
    ) -> DatastoreEntity:
        row = DatastoreEntity(key=_make_key(kind, entity_id, parent=parent))
        row.update(data)
        return row

    now = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    page_row = _ds_row(
        "instances",
        "page-9001",
        {
            "type": "page",
            "name": "Agent",
            "hash": "pagehash9001",
            "active": True,
            "created": now,
            "modified": now,
        },
    )
    actor = Entities.USER(
        _ds_row(
            "users",
            9001,
            {
                "type": "user",
                "name": "Agent",
                "email": "agent@example.test",
                "hash": "userhash9001",
                "admin": True,
                "owner": True,
                "public": False,
                "demo_guest": False,
                "active": True,
                "ai_access": AI.CREATE.value,
                "page": page_row.key,
                "created": now,
                "modified": now,
            },
        )
    )
    actor_page = Entities.PAGE(page_row)
    actor.attach({actor_page.key: actor_page}, resolved_keys={actor_page.key})
    actor.access = AI.CREATE.implies  # type: ignore[method-assign]

    def _make_report(ident: int, *, name: str, status: str, origin: str):
        row = _ds_row(
            "activity",
            ident,
            {
                "type": "report",
                "name": name,
                "hash": f"rep{ident:09d}",
                "format_version": REPORT_FORMAT_VERSION,
                "user": actor.key,
                "parent": actor.key,
                "origin": origin,
                "instructions": "",
                "status": status,
                "pending": False,
                "created": now,
                "modified": now,
            },
            parent=actor.key,
        )
        rep = Entities.REPORT(row)
        rep.status = status
        rep.pending = False
        rep.properties.parent._key = actor.key
        rep.properties.user._key = actor.key
        return rep

    api_plan_1 = _make_report(9101, name="Draft 1", status="draft", origin="api")
    web_report = _make_report(9102, name="Web Only", status="ready", origin="web")
    api_plan_2 = _make_report(9103, name="Ready 2", status="ready", origin="api")

    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(
        api_http,
        "check_limit",
        lambda *_a, **_kw: {"allowed": True, "retry_after": 0},
    )
    monkeypatch.setattr(
        agent_auth,
        "authenticate_credential",
        lambda _token: (
            actor,
            {
                "active": True,
                "display_prefix": "lgn_test",
                "issued_at": None,
                "expires_at": None,
                "generation": 1,
            },
        ),
    )
    monkeypatch.setattr(
        database_get,
        "ai_reports",
        lambda _u, start_cursor=None, limit=50: SimpleNamespace(
            results=[api_plan_1.db, web_report.db, api_plan_2.db],
            next_cursor=None,
        ),
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(lambda *items, **_kw: [api_plan_1, web_report, api_plan_2]),
    )

    client = flask_app.test_client()
    headers = {"Authorization": "Bearer lgn_test_secret"}

    res1 = client.get("/api/v1/plans?limit=1", headers=headers)
    assert res1.status_code == 200
    body1 = res1.get_json()
    assert body1["returned_count"] == 1
    assert body1["has_more"] is True
    assert body1["next_cursor"]
    assert body1["plans"][0]["id"] == api_plan_1.urlsafe_key
    assert "proposal" not in body1["plans"][0]

    res2 = client.get(
        f"/api/v1/plans?limit=1&cursor={body1['next_cursor']}", headers=headers
    )
    assert res2.status_code == 200
    body2 = res2.get_json()
    assert body2["returned_count"] == 1
    assert body2["has_more"] is False
    assert body2["plans"][0]["id"] == api_plan_2.urlsafe_key

    res_ready = client.get("/api/v1/plans?status=ready", headers=headers)
    assert res_ready.status_code == 200
    assert [p["id"] for p in res_ready.get_json()["plans"]] == [api_plan_2.urlsafe_key]

    monkeypatch.setattr(external_api, "load_plan", lambda _id, _u: api_plan_1)
    monkeypatch.setattr(
        api_main,
        "delete_report_record",
        lambda _r: agent_api_store.PLAN_OPERATION_COMMITTED,
    )
    monkeypatch.setattr(Entities, "touch", staticmethod(Mock()))
    del_ok = client.delete(f"/api/v1/plans/{api_plan_1.urlsafe_key}", headers=headers)
    assert del_ok.status_code == 200
    assert del_ok.get_json() == {"deleted": True, "id": api_plan_1.urlsafe_key}

    monkeypatch.setattr(
        api_main,
        "delete_report_record",
        lambda _r: agent_api_store.PLAN_OPERATION_BUSY,
    )
    del_busy = client.delete(f"/api/v1/plans/{api_plan_1.urlsafe_key}", headers=headers)
    assert del_busy.status_code == 409

    assert callable(external_operations.save_plan_if_idle)


def test_browser_multi_key_routes_and_wire_safe_actor_credential(monkeypatch):
    from lagniappe.core.tools.ai import auto_execute as ai_auto_execute
    from lagniappe.web.routes.users import api_key as api_key_routes

    actor = Actor()
    actor.allow_auto_execute = False
    actor.is_active = True
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(api_key_routes, "site_auto_execute_enabled", lambda: True)
    monkeypatch.setattr(ai_auto_execute, "site_auto_execute_enabled", lambda config=CONFIG: True)

    stored = []

    def fake_list(_actor):
        return list(stored)

    def fake_create(_actor, *, name, expiry_preset, execution_policy):
        item = {
            "id": "abcdefghijklmnopqrstuvwx",
            "name": str(name).strip(),
            "active": True,
            "display_prefix": "lgn_abcdefgh…",
            "issued_at": "2026-12-26T12:00:00+00:00",
            "expires_at": None if expiry_preset == "never" else "2027-01-25T12:00:00+00:00",
            "expiry_preset": expiry_preset,
            "last_used_at": None,
            "execution_policy": execution_policy,
            "legacy": False,
            "generation": 1,
        }
        stored.append(item)
        return "lgn_abcdefghijklmnopqrstuvwx.secretsecretsecretsecretsecretsecret1234", item

    def fake_update(_actor, key_id, *, name=None, execution_policy=None):
        for item in stored:
            if item["id"] == key_id:
                if name is not None:
                    item["name"] = str(name).strip()
                if execution_policy is not None:
                    item["execution_policy"] = execution_policy
                item["generation"] += 1
                return dict(item)
        raise agent_auth.AgentAPICredentialError("API key not found.")

    def fake_revoke(_actor, key_id):
        for idx, item in enumerate(stored):
            if item["id"] == key_id:
                removed = stored.pop(idx)
                return {**removed, "active": False}
        raise agent_auth.AgentAPICredentialError("API key not found.")

    monkeypatch.setattr(agent_auth, "list_credentials", fake_list)
    monkeypatch.setattr(agent_auth, "create_credential", fake_create)
    monkeypatch.setattr(agent_auth, "update_credential", fake_update)
    monkeypatch.setattr(agent_auth, "revoke_credential_by_id", fake_revoke)

    client = _authenticated_client(monkeypatch, actor)
    listed = client.get("/users/me/api-keys")
    assert listed.status_code == 200
    assert listed.json == {"credentials": [], "max_keys": 10, "site_auto_execute": True}

    created = client.post(
        "/users/me/api-keys",
        json={"name": "Toolbox sync", "expiry": "never", "execution_policy": "safe_auto_execute"},
    )
    assert created.status_code == 201
    assert created.json["shown_once"] is True
    assert created.json["token"].startswith("lgn_")
    assert created.json["credential"]["execution_policy"] == "safe_auto_execute"
    assert created.json["credential"]["expires_at"] is None

    # /api/v1/me projects only the 5 wire-safe Actor.credential fields while
    # capabilities.execute_plan reflects the named key's safe_auto_execute policy.
    named_cred = created.json["credential"]
    monkeypatch.setattr(Entities, "REPORT", Plan)
    monkeypatch.setattr(
        agent_auth, "authenticate_credential", lambda _token: (actor, dict(named_cred))
    )
    me_resp = app.test_client().get(
        "/api/v1/me", headers={"Authorization": "Bearer lgn_named_test"}
    )
    assert me_resp.status_code == 200
    assert set(me_resp.json["credential"]) == {
        "active",
        "display_prefix",
        "issued_at",
        "expires_at",
        "generation",
    }
    assert me_resp.json["capabilities"]["execute_plan"] is True

    patched = client.patch(
        f"/users/me/api-keys/{named_cred['id']}",
        json={"name": "Toolbox daily", "execution_policy": "review_only"},
    )
    assert patched.status_code == 200
    assert patched.json["credential"]["name"] == "Toolbox daily"
    assert patched.json["credential"]["execution_policy"] == "review_only"

    deleted = client.delete(f"/users/me/api-keys/{named_cred['id']}")
    assert deleted.status_code == 200
    assert deleted.json["revoked"] is True
    assert deleted.json["credentials"] == []

    # Creating safe_auto_execute when site auto-execute is disabled is rejected.
    monkeypatch.setattr(api_key_routes, "site_auto_execute_enabled", lambda: False)
    blocked = client.post(
        "/users/me/api-keys",
        json={"name": "Blocked key", "execution_policy": "safe_auto_execute"},
    )
    assert blocked.status_code == 422


def test_notify_on_failure_suppresses_clean_runs_and_alerts_on_pause_or_422(monkeypatch):
    from lagniappe.core.tools.ai import auto_execute as ai_auto_execute
    from lagniappe.core.tools.ai.reporting.execution import request as exec_request
    from lagniappe.core.tools.notifications import service as notification_service
    from lagniappe.web.routes.api import main as api_main

    actor = Actor()
    actor.allow_auto_execute = False
    actor.is_active = True
    named_cred = {
        "id": "abcdefghijklmnopqrstuvwx",
        "name": "Toolbox sync",
        "active": True,
        "display_prefix": "lgn_abcdefgh…",
        "issued_at": "2026-12-26T12:00:00+00:00",
        "expires_at": None,
        "execution_policy": "safe_auto_execute",
        "legacy": False,
        "generation": 1,
    }
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXPERIMENTS_ENABLED", False)
    monkeypatch.setattr(ai_auto_execute, "site_auto_execute_enabled", lambda config=CONFIG: True)
    monkeypatch.setattr(Entities, "REPORT", Plan)
    monkeypatch.setattr(
        agent_auth, "authenticate_credential", lambda _token: (actor, dict(named_cred))
    )

    ordinary_alerts = []
    published_alerts = []
    commit_notification_users = []

    monkeypatch.setattr(
        notification_service,
        "create_ordinary_notification",
        lambda user, *, identifier, body, target=None, **kw: ordinary_alerts.append(
            (identifier, body, target)
        )
        or (None, True),
    )
    monkeypatch.setattr(
        notification_service,
        "publish_plan_notification",
        lambda rep, user: published_alerts.append(rep),
    )
    monkeypatch.setattr(
        agent_api_store,
        "claim_plan_operation",
        lambda *_a, **_kw: agent_api_store.PLAN_OPERATION_CLAIMED,
    )
    monkeypatch.setattr(
        agent_api_store,
        "release_plan_operation",
        lambda *_a, **_kw: True,
    )
    monkeypatch.setattr(
        agent_api_store,
        "commit_plan_operation",
        lambda _k, **kw: commit_notification_users.append(kw.get("notification_user"))
        or agent_api_store.PLAN_OPERATION_COMMITTED,
    )
    monkeypatch.setattr(cache_store, "update", lambda *_a, **_kw: None)
    monkeypatch.setattr(cache_store, "update_owner_projection", lambda *_a, **_kw: None)

    client = app.test_client()
    headers = {"Authorization": "Bearer lgn_named_test"}

    # 1) Clean quiet auto-execution suppresses publication notification and creates no alerts.
    clean_report = _report(actor)
    clean_report.status = "draft"
    clean_report.properties = FakeProperties(
        user=SimpleNamespace(key=actor.key),
        parent=SimpleNamespace(key=actor.key),
        process=SimpleNamespace(
            set_proposal=lambda prop: setattr(clean_report, "proposal", prop)
            or setattr(clean_report, "status", "ready")
        ),
    )
    monkeypatch.setattr(external_api, "load_plan", lambda _id, _u: clean_report)
    monkeypatch.setattr(external_plans, "load_plan", lambda _id, _u: clean_report)
    monkeypatch.setattr(
        external_plans,
        "validate_external_proposal",
        lambda prop, *_a, **_kw: prop,
    )
    monkeypatch.setattr(
        external_plans,
        "submission_validation_errors",
        lambda *_a, **_kw: [],
    )
    monkeypatch.setattr(
        exec_request,
        "request_execution",
        lambda rep, user, **_kw: (
            SimpleNamespace(idempotency_key="op-clean-1", status="queued"),
            None,
        ),
    )

    resp_clean = client.post(
        f"/api/v1/plans/{clean_report.urlsafe_key}/submit",
        headers=headers,
        json={
            "contract_version": external_api.CONTRACT_VERSION,
            "file_usage": [],
            "proposal": {
                "summary": "Sync row",
                "confidence": 1,
                "actions": [{"id": "a1", "type": "create_task", "data": {"name": "Log"}}],
            },
            "execute": True,
            "operation_id": "op-clean-1",
            "notify": "on_failure",
        },
    )
    assert resp_clean.status_code == 200
    assert resp_clean.json["execution"] == {"started": True}
    assert commit_notification_users == [None]
    assert published_alerts == []
    assert ordinary_alerts == []
    assert clean_report.agent_manifest["credential_name"] == "Toolbox sync"
    assert clean_report.agent_manifest["notify"] == "on_failure"

    # 2) Review pause under notify='on_failure' fires an immediate alert targeting the Plan.
    paused_report = _report(actor)
    paused_report.status = "draft"
    paused_report.properties = FakeProperties(
        user=SimpleNamespace(key=actor.key),
        parent=SimpleNamespace(key=actor.key),
        process=SimpleNamespace(
            set_proposal=lambda prop: setattr(paused_report, "proposal", prop)
            or setattr(paused_report, "status", "ready")
        ),
    )
    monkeypatch.setattr(external_api, "load_plan", lambda _id, _u: paused_report)
    monkeypatch.setattr(external_plans, "load_plan", lambda _id, _u: paused_report)

    resp_paused = client.post(
        f"/api/v1/plans/{paused_report.urlsafe_key}/submit",
        headers=headers,
        json={
            "contract_version": external_api.CONTRACT_VERSION,
            "file_usage": [],
            "proposal": {
                "summary": "Delete something",
                "confidence": 1,
                "actions": [{"id": "d1", "type": "delete_task", "data": {"entity": "hash:0123456789ab"}}],
            },
            "execute": True,
            "operation_id": "op-pause-1",
            "notify": "on_failure",
        },
    )
    assert resp_paused.status_code == 200
    assert resp_paused.json["execution"]["started"] is False
    assert len(ordinary_alerts) == 1
    assert ordinary_alerts[0][0] == f"connector-review-{paused_report.urlsafe_key}"
    assert "Toolbox sync" in ordinary_alerts[0][1]
    assert ordinary_alerts[0][2] is paused_report

    # 3) HTTP 422 validation_failed under notify='on_failure' leaves draft unmutated and fires date-bucketed alert.
    ordinary_alerts.clear()
    draft_report = _report(actor)
    draft_report.status = "draft"
    monkeypatch.setattr(external_api, "load_plan", lambda _id, _u: draft_report)
    monkeypatch.setattr(external_plans, "load_plan", lambda _id, _u: draft_report)
    monkeypatch.setattr(
        external_plans,
        "submission_validation_errors",
        lambda *_a, **_kw: [{"code": "enum", "path": "$.proposal", "message": "Unknown field_id"}],
    )
    monkeypatch.setattr(
        api_main.core_dates,
        "user_today",
        lambda _u: SimpleNamespace(date=lambda: SimpleNamespace(isoformat=lambda: "2026-12-26")),
    )

    resp_422 = client.post(
        f"/api/v1/plans/{draft_report.urlsafe_key}/submit",
        headers=headers,
        json={
            "contract_version": external_api.CONTRACT_VERSION,
            "file_usage": [],
            "proposal": {"summary": "Bad", "confidence": 1, "actions": []},
            "execute": True,
            "operation_id": "op-422-1",
            "notify": "on_failure",
        },
    )
    assert resp_422.status_code == 422
    assert draft_report.status == "draft"
    assert draft_report.proposal is None
    assert len(ordinary_alerts) == 1
    assert ordinary_alerts[0][0] == "connector-validation-abcdefghijklmnopqrstuvwx-2026-12-26"
    assert "Toolbox sync" in ordinary_alerts[0][1]
    assert "Unknown field_id" in ordinary_alerts[0][1]
    assert ordinary_alerts[0][2] is None


