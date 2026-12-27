"""Unit tests for v2.5 app-wide opt-in automatic plan execution and safety pauses."""

from types import SimpleNamespace

import pytest

from config.ai_settings import normalize_ai_settings
from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.definitions import AI, DeferredJobStatus
from lagniappe.core.properties.ai_report_proposal import proposal_fingerprint
from lagniappe.core.tools.ai import auto_execute
from lagniappe.core.tools.ai.external.validation import submission_validation_errors
from lagniappe.core.tools.ai.reporting.execution import request as execution
from lagniappe.core.tools.deferred_jobs.adapters.reports import (
    ReportAdapter,
    ReportExecutionAdapter,
)

pytestmark = pytest.mark.unit


def _make_user(
    *,
    allow_auto_execute=True,
    ai_create=True,
    is_public=False,
    is_admin=False,
    is_active=True,
    is_authenticated=True,
    email="user@example.test",
):
    from collections import defaultdict

    return SimpleNamespace(
        email=email,
        key="user-key",
        urlsafe_key="user-key",
        is_authenticated=is_authenticated,
        is_active=is_active,
        is_public=is_public,
        is_admin=is_admin,
        allow_auto_execute=allow_auto_execute,
        access=lambda level: ai_create if level == AI.CREATE else True,
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(
                ai_action_capabilities=defaultdict(lambda: True)
            )
        ),
    )


def _make_report(actor, *, proposal=None, origin="api", require_review=False):
    proposal = proposal if proposal is not None else {
        "summary": "Create a task",
        "actions": [{"id": "a1", "type": "create_task", "data": {"name": "Test"}}],
        "issues": [],
    }
    manifest = {"proposal_fingerprint": proposal_fingerprint(proposal)}
    if require_review:
        manifest["require_review"] = True
    return SimpleNamespace(
        available=True,
        allowed=lambda *args, **kwargs: True,
        db={},
        origin=origin,
        entity_kind="report",
        properties=SimpleNamespace(user=SimpleNamespace(key=actor.key)),
        proposal=proposal,
        agent_manifest=manifest,
        result=None,
        status="ready",
        upload_manifest=None,
        deferred_job=None,
        urlsafe_key="report-key",
    )


def test_ai_settings_auto_execute_normalization_and_runtime_default(monkeypatch):
    options = {
        "text": [{"id": "gemini-3.7-flash"}, {"id": "gemini-3.5-flash-lite"}],
        "image": [{"id": "gemini-3.1-flash-image"}],
    }
    base = {
        "AI_MODEL": "gemini-3.7-flash",
        "AI_UTILITY_MODEL": "gemini-3.5-flash-lite",
        "AI_IMAGE_MODEL": "gemini-3.1-flash-image",
        "AI_LOCATION": "global",
    }
    normalized = normalize_ai_settings(base, current_settings=base, model_options=options)
    assert "AI_AUTO_EXECUTE" not in normalized

    enabled = normalize_ai_settings(
        {**base, "AI_AUTO_EXECUTE": "true"},
        current_settings=base,
        model_options=options,
    )
    assert enabled["AI_AUTO_EXECUTE"] is True

    disabled = normalize_ai_settings(
        {**base, "AI_AUTO_EXECUTE": "false"},
        current_settings={**base, "AI_AUTO_EXECUTE": True},
        model_options=options,
    )
    assert disabled["AI_AUTO_EXECUTE"] is False

    with pytest.raises(exceptions.AISettingsError):
        normalize_ai_settings(
            {**base, "AI_AUTO_EXECUTE": "maybe"},
            current_settings=base,
            model_options=options,
        )


def test_policy_gates_for_site_user_external_and_onsite(monkeypatch):
    actor = _make_user(allow_auto_execute=True, ai_create=True)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXPERIMENTS_ENABLED", False)
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": True},
    )

    assert auto_execute.site_auto_execute_enabled()
    assert auto_execute.can_execute_external_plan(actor, remote_mcp=False)
    assert auto_execute.can_execute_external_plan(actor, remote_mcp=True)
    assert auto_execute.can_auto_execute_onsite_plan(actor)

    # Disabling user opt-in blocks unattended external execution, while explicit
    # on-site per-request opt-in remains allowed when site policy & AI.CREATE hold.
    opted_out = _make_user(allow_auto_execute=False)
    assert not auto_execute.can_execute_external_plan(opted_out, remote_mcp=False)
    assert not auto_execute.can_execute_external_plan(opted_out, remote_mcp=True)
    assert auto_execute.can_auto_execute_onsite_plan(opted_out)

    # Public users are always blocked.
    public_user = _make_user(allow_auto_execute=True, is_public=True)
    assert not auto_execute.can_execute_external_plan(public_user, remote_mcp=True)
    assert not auto_execute.can_auto_execute_onsite_plan(public_user)

    # Without AI.CREATE, on-site auto-execute is blocked while external API/MCP still follows user opt-in.
    ask_only = _make_user(allow_auto_execute=True, ai_create=False)
    assert not auto_execute.can_auto_execute_onsite_plan(ask_only)
    assert auto_execute.can_execute_external_plan(ask_only, remote_mcp=False)

    # Disabling site setting blocks all non-experiments execution.
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": False},
    )
    assert not auto_execute.site_auto_execute_enabled()
    assert not auto_execute.can_execute_external_plan(actor, remote_mcp=False)
    assert not auto_execute.can_auto_execute_onsite_plan(actor)


def test_safety_pause_detects_schema_updates_needs_review_issues_and_require_review():
    actor = _make_user()
    safe_report = _make_report(actor)
    assert auto_execute.plan_requires_review(safe_report) is None

    locked_report = _make_report(actor, require_review=True)
    assert "browser review" in (auto_execute.plan_requires_review(locked_report) or "")

    schema_report = _make_report(
        actor,
        proposal={
            "summary": "Edit form",
            "actions": [{"id": "s1", "type": "update_form_schema", "data": {}}],
            "issues": [],
        },
    )
    assert "form schema" in (auto_execute.plan_requires_review(schema_report) or "")

    for delete_type in (
        "delete_page",
        "delete_task",
        "delete_category",
        "delete_project",
        "delete_model_task",
        "delete_file",
    ):
        delete_report = _make_report(
            actor,
            proposal={
                "summary": "Delete record",
                "actions": [{"id": "d1", "type": delete_type, "data": {}}],
                "issues": [],
            },
        )
        assert "deletes workspace records" in (
            auto_execute.plan_requires_review(delete_report) or ""
        )
        assert (
            auto_execute.plan_requires_review(
                delete_report, enforce_safety_pause=False
            )
            is None
        )

    needs_review_report = _make_report(
        actor,
        proposal={
            "summary": "Check",
            "actions": [{"id": "n1", "type": "needs_review", "data": {}}],
            "issues": [],
        },
    )
    assert "manual review" in (auto_execute.plan_requires_review(needs_review_report) or "")

    issues_report = _make_report(
        actor,
        proposal={
            "summary": "Check",
            "actions": [{"id": "a1", "type": "create_task", "data": {}}],
            "issues": ["Ambiguous target page"],
        },
    )
    assert "flagged issues" in (auto_execute.plan_requires_review(issues_report) or "")


def test_request_execution_supports_direct_api_and_enforces_safety_pause(monkeypatch):
    from lagniappe.core.tools.ai.reporting import corrections, schema_updates

    actor = _make_user(allow_auto_execute=True)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXPERIMENTS_ENABLED", False)
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": True},
    )
    started = []
    monkeypatch.setattr(execution.database_utility, "create_named_key", lambda *args: "job-key")
    monkeypatch.setattr(execution.Entities, "fetch_one", lambda *args, **kwargs: None)
    monkeypatch.setattr(schema_updates, "prepare_schema_updates", lambda *args, **kwargs: None)
    monkeypatch.setattr(corrections, "approve_correction", lambda *args: None)
    monkeypatch.setattr(
        execution.DeferredJobs,
        "start",
        lambda spec: started.append(spec) or (SimpleNamespace(idempotency_key=spec.idempotency_key, status="queued"), None),
    )

    safe_report = _make_report(actor, origin="api")
    fp = safe_report.agent_manifest["proposal_fingerprint"]
    job, _ = execution.request_execution(
        safe_report,
        actor,
        operation_id="api-op-1",
        expected_fingerprint=fp,
        remote_mcp=False,
        external_execution=True,
    )
    assert job.idempotency_key == "api-op-1"
    assert started[0].parameters == {"external_execution": True, "remote_mcp": False}

    # Safety-paused proposal is rejected for automatic/external execution.
    schema_report = _make_report(
        actor,
        origin="api",
        proposal={
            "summary": "Schema edit",
            "actions": [{"id": "s1", "type": "update_form_schema", "data": {}}],
            "issues": [],
        },
    )
    with pytest.raises(exceptions.ValidationError, match="form schema"):
        execution.request_execution(
            schema_report,
            actor,
            operation_id="api-op-2",
            expected_fingerprint=schema_report.agent_manifest["proposal_fingerprint"],
            external_execution=True,
        )

    # require_review lock blocks external execution.
    locked = _make_report(actor, origin="api", require_review=True)
    with pytest.raises(exceptions.ValidationError, match="browser review"):
        execution.request_execution(
            locked,
            actor,
            operation_id="api-op-3",
            expected_fingerprint=locked.agent_manifest["proposal_fingerprint"],
            external_execution=True,
        )


def test_report_adapter_chains_safe_onsite_plans_and_pauses_unsafe_or_email(monkeypatch):
    actor = _make_user(allow_auto_execute=True, ai_create=True)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": True},
    )

    saved_roots = []
    chained = []
    monkeypatch.setattr(
        "lagniappe.core.tools.deferred_jobs.adapters.reports.Entities.fetch_one",
        lambda key, **kwargs: actor if key == actor.key else None,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.deferred_jobs.adapters.reports.Entities.save_root",
        lambda entity, **kwargs: saved_roots.append((entity, kwargs)),
    )
    monkeypatch.setattr(
        execution,
        "request_execution",
        lambda report, user, **kwargs: chained.append((report, user, kwargs)) or (None, None),
    )

    adapter = ReportAdapter()
    context = SimpleNamespace(
        actor=actor,
        job=SimpleNamespace(
            status=DeferredJobStatus.SUCCEEDED.value,
            idempotency_key="gen-1",
            urlsafe_key="job-1",
        ),
        parameters={"auto_execute": True},
    )

    # Safe web report chains straight into execution.
    safe_web = _make_report(actor, origin="web")
    adapter._chain_auto_execution(context, safe_web)
    assert len(chained) == 1
    assert chained[0][2]["auto_execute"] is True
    assert chained[0][2]["operation_id"].startswith("auto-execute-")

    # Unsafe web report pauses and records reason instead of chaining.
    unsafe_web = _make_report(
        actor,
        origin="web",
        proposal={
            "summary": "Edit form",
            "actions": [{"id": "s1", "type": "update_form_schema", "data": {}}],
            "issues": [],
        },
    )
    adapter._chain_auto_execution(context, unsafe_web)
    assert len(chained) == 1
    assert "form schema" in unsafe_web.db["auto_execute_pause_reason"]
    assert saved_roots[-1][1] == {"property_mask": ("auto_execute_pause_reason",)}


def test_execution_adapter_rechecks_auto_execute_and_external_policy(monkeypatch):
    actor = _make_user(allow_auto_execute=True, ai_create=True)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXPERIMENTS_ENABLED", False)
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": True},
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.deferred_jobs.adapters.reports.Entities.fetch_one",
        lambda *args, **kwargs: actor,
    )

    adapter = ReportExecutionAdapter()
    for params in (
        {"external_execution": True, "remote_mcp": False},
        {"auto_execute": True},
    ):
        context = SimpleNamespace(actor=actor, parameters=params, ensure_active=lambda: None)
        adapter._ensure_execution_active(context)

    actor.allow_auto_execute = False
    context = SimpleNamespace(
        actor=actor,
        parameters={"external_execution": True, "remote_mcp": False},
        ensure_active=lambda: None,
    )
    with pytest.raises(exceptions.ValidationError, match="no longer allowed"):
        adapter._ensure_execution_active(context)

    # Disabling site AI_AUTO_EXECUTE halts both external and on-site auto-execution.
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": False},
    )
    for params in (
        {"external_execution": True, "remote_mcp": False},
        {"auto_execute": True},
    ):
        context = SimpleNamespace(actor=actor, parameters=params, ensure_active=lambda: None)
        with pytest.raises(exceptions.ValidationError, match="no longer allowed"):
            adapter._ensure_execution_active(context)


def test_submission_validation_checks_execute_operation_id_and_require_review():
    actor = _make_user()
    report = _make_report(actor)
    from lagniappe.core.tools.ai.external.definitions import CONTRACT_VERSION

    base = {"contract_version": CONTRACT_VERSION, "proposal": {"summary": "ok", "confidence": 0.9, "actions": []}, "file_usage": []}

    missing_op = submission_validation_errors({**base, "execute": True}, report, actor)
    assert any(err["path"] == "$.operation_id" for err in missing_op)

    conflict = submission_validation_errors(
        {**base, "execute": True, "require_review": True, "operation_id": "op-1"},
        report,
        actor,
    )
    assert any(err["code"] == "invalid_execution" for err in conflict)

    bad_op = submission_validation_errors(
        {**base, "execute": True, "operation_id": "bad/id"},
        report,
        actor,
    )
    assert any(err["code"] == "invalid_operation_id" for err in bad_op)


def test_experiments_agent_bypasses_safety_pause_but_honors_require_review(monkeypatch):
    agent = _make_user(
        allow_auto_execute=False,
        is_admin=True,
        email="agent@localhost",
    )
    for name, value in {
        "AI_ENABLED": True,
        "EXTERNAL_AI_ENABLED": True,
        "EXPERIMENTS_ENABLED": True,
        "EXPERIMENTS_EXECUTION_ENABLED": True,
        "EXPERIMENTS_PROJECT": "proj-exp",
        "GOOGLE_CLOUD_PROJECT": "proj-exp",
        "AGENT_ACCESS_ENABLED": True,
        "AGENT_ACCESS_EMAIL": "agent@localhost",
    }.items():
        monkeypatch.setattr(CONFIG, name, value)
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": False},
    )
    started = []
    monkeypatch.setattr(
        execution.database_utility,
        "create_named_key",
        lambda *args, **kwargs: "job-key",
    )
    monkeypatch.setattr(
        execution.Entities,
        "fetch_one",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.schema_updates.prepare_schema_updates",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.corrections.approve_correction",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        execution.DeferredJobs,
        "start",
        lambda spec: (started.append(spec) or SimpleNamespace(idempotency_key=spec.idempotency_key, status="queued"), None),
    )

    schema_report = _make_report(
        agent,
        proposal={
            "summary": "Update form schema",
            "actions": [{"id": "a1", "type": "update_form_schema", "data": {}}],
            "issues": ["Breaking type change"],
        },
    )
    fp = schema_report.agent_manifest["proposal_fingerprint"]
    job, _ = execution.request_execution(
        schema_report,
        agent,
        operation_id="exp-schema-op",
        expected_fingerprint=fp,
        remote_mcp=True,
        external_execution=True,
    )
    assert job.idempotency_key == "exp-schema-op"
    assert started[-1].parameters == {"experiments_execution": True}

    # Explicit require_review=True still pauses even the designated experiments agent.
    review_report = _make_report(
        agent,
        proposal=schema_report.proposal,
        require_review=True,
    )
    with pytest.raises(exceptions.ValidationError, match="marked for browser review"):
        execution.request_execution(
            review_report,
            agent,
            operation_id="exp-review-op",
            expected_fingerprint=fp,
            remote_mcp=True,
            external_execution=True,
        )


def test_page_image_confirmation_gate_pauses_remove_and_live_or_stamped_replace(
    monkeypatch,
):
    from lagniappe.core.entities import Entities
    from testing.utility.test_entities import TestEntities

    actor = _make_user(allow_auto_execute=True, ai_create=True)
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXPERIMENTS_ENABLED", False)
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": True},
    )

    # First-time set_page_image does not pause in static review.
    first_add = _make_report(
        actor,
        proposal={
            "summary": "Add first page image",
            "actions": [
                {
                    "id": "img1",
                    "type": "set_page_image",
                    "data": {"page": "page-without-image", "file": "file-1"},
                    "_page_image": {"replaces_existing": False, "content_type": "image/png"},
                }
            ],
            "issues": [],
        },
    )
    assert auto_execute.plan_requires_review(first_add) is None

    # Stamped replacement pauses under standard auto-execute.
    stamped_replace = _make_report(
        actor,
        proposal={
            "summary": "Replace existing page image",
            "actions": [
                {
                    "id": "img2",
                    "type": "set_page_image",
                    "data": {"page": "page-with-image", "file": "file-1"},
                    "_page_image": {"replaces_existing": True, "content_type": "image/png"},
                }
            ],
            "issues": [],
        },
    )
    assert "replaces an existing page image" in (
        auto_execute.plan_requires_review(stamped_replace) or ""
    )

    # remove_page_image always pauses under standard auto-execute.
    remove_report = _make_report(
        actor,
        proposal={
            "summary": "Remove page image",
            "actions": [
                {
                    "id": "img3",
                    "type": "remove_page_image",
                    "data": {"page": "page-with-image"},
                }
            ],
            "issues": [],
        },
    )
    assert "removes a page image" in (
        auto_execute.plan_requires_review(remove_report) or ""
    )

    # Live check in request_execution catches a race where an image was added
    # between submission (replaces_existing=False) and execution request time!
    page_now_has_image = TestEntities.get(
        "PAGE",
        {
            "name": "Raced Page",
            "hash": "racedpage001",
            "assets": {
                "image": {
                    "type": "image",
                    "path": "racedpage001_image.jpg",
                    "visibility": "private",
                }
            },
        },
    )
    monkeypatch.setattr(
        execution.database_utility,
        "create_named_key",
        lambda *args, **kwargs: "job-key",
    )
    monkeypatch.setattr(execution.Entities, "fetch_one", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *keys, request=None: [page_now_has_image],
    )
    fp = first_add.agent_manifest["proposal_fingerprint"]
    with pytest.raises(
        exceptions.ValidationError, match="replaces an existing page image"
    ):
        execution.request_execution(
            first_add,
            actor,
            operation_id="race-replace-op",
            expected_fingerprint=fp,
            remote_mcp=True,
            external_execution=True,
        )


@pytest.mark.unit
def test_reopen_task_is_allowed_for_auto_execute_and_delete_note_is_blocked():
    from lagniappe.core.tools.ai import auto_execute as ai_auto_execute

    assert "reopen_task" not in ai_auto_execute.DELETE_ACTION_TYPES
    assert "delete_note" in ai_auto_execute.DELETE_ACTION_TYPES

    reopen_pause = ai_auto_execute.review_required_reason(
        {"actions": [{"type": "reopen_task", "data": {"task": "t1"}}]}
    )
    assert reopen_pause is None

    delete_note_pause = ai_auto_execute.review_required_reason(
        {"actions": [{"type": "delete_note", "data": {"note": "n1"}}]}
    )
    assert delete_note_pause is not None


def test_per_key_execution_policy_is_independent_of_user_flag_and_rechecked_async(monkeypatch):
    from lagniappe.core.tools.ai.reporting import corrections, schema_updates
    from lagniappe.core.tools.auth import agent_api as agent_auth

    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXPERIMENTS_ENABLED", False)
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": True},
    )

    user_mcp_off = _make_user(allow_auto_execute=False)
    user_mcp_on = _make_user(allow_auto_execute=True)

    auto_key = {
        "id": "abcdefghijklmnopqrstuvwx",
        "name": "Toolbox sync",
        "execution_policy": "safe_auto_execute",
        "legacy": False,
        "active": True,
    }
    review_key = {
        "id": "zyxwvutsrqponmlkjihgfedc",
        "name": "Manual CLI",
        "execution_policy": "review_only",
        "legacy": False,
        "active": True,
    }
    legacy_key = {"active": True, "generation": 1}

    # Named safe_auto_execute key runs even when User.allow_auto_execute is False.
    assert auto_execute.can_execute_external_plan(
        user_mcp_off, remote_mcp=False, credential=auto_key
    )
    # Remote MCP still follows User.allow_auto_execute (stays review-gated).
    assert not auto_execute.can_execute_external_plan(
        user_mcp_off, remote_mcp=True, credential=auto_key
    )
    # Named review_only key stays blocked even when User.allow_auto_execute is True.
    assert not auto_execute.can_execute_external_plan(
        user_mcp_on, remote_mcp=False, credential=review_key
    )
    # Legacy single key falls back to User.allow_auto_execute.
    assert not auto_execute.can_execute_external_plan(
        user_mcp_off, remote_mcp=False, credential=legacy_key
    )
    assert auto_execute.can_execute_external_plan(
        user_mcp_on, remote_mcp=False, credential=legacy_key
    )

    # request_execution records credential_id in DeferredJobSpec.parameters for named keys.
    started = []
    monkeypatch.setattr(execution.database_utility, "create_named_key", lambda *args: "job-key")
    monkeypatch.setattr(execution.Entities, "fetch_one", lambda *args, **kwargs: None)
    monkeypatch.setattr(schema_updates, "prepare_schema_updates", lambda *args, **kwargs: None)
    monkeypatch.setattr(corrections, "approve_correction", lambda *args: None)
    monkeypatch.setattr(
        execution.DeferredJobs,
        "start",
        lambda spec: started.append(spec) or (SimpleNamespace(idempotency_key=spec.idempotency_key, status="queued"), None),
    )

    report = _make_report(user_mcp_off, origin="api")
    fp = report.agent_manifest["proposal_fingerprint"]
    execution.request_execution(
        report,
        user_mcp_off,
        operation_id="named-key-op-1",
        expected_fingerprint=fp,
        remote_mcp=False,
        external_execution=True,
        credential=auto_key,
    )
    assert started[0].parameters == {
        "external_execution": True,
        "remote_mcp": False,
        "credential_id": auto_key["id"],
    }

    # ReportExecutionAdapter re-verifies credential_id on live worker checks.
    live_state = {"cred": dict(auto_key)}
    monkeypatch.setattr(
        agent_auth,
        "get_active_credential_for_user",
        lambda ident, u: live_state["cred"] if ident == auto_key["id"] else None,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.deferred_jobs.adapters.reports.Entities.fetch_one",
        lambda *args, **kwargs: user_mcp_off,
    )
    adapter = ReportExecutionAdapter()
    ctx = SimpleNamespace(
        actor=user_mcp_off,
        parameters=started[0].parameters,
        ensure_active=lambda: None,
    )
    adapter._ensure_execution_active(ctx)

    # Downgrading key to review_only immediately blocks in-flight execution.
    live_state["cred"] = {**auto_key, "execution_policy": "review_only"}
    with pytest.raises(exceptions.ValidationError, match="no longer allowed"):
        adapter._ensure_execution_active(ctx)

    # Revoking key immediately blocks in-flight execution.
    live_state["cred"] = None
    with pytest.raises(exceptions.ValidationError, match="no longer allowed"):
        adapter._ensure_execution_active(ctx)


def test_notify_validation_and_async_failure_notification(monkeypatch):
    from lagniappe.core.tools.ai.external.definitions import CONTRACT_VERSION
    from lagniappe.core.tools.notifications import service as notification_service

    actor = _make_user(allow_auto_execute=True)
    report = _make_report(actor, origin="api")
    base_proposal = {
        "summary": "Sync health row",
        "confidence": 1,
        "actions": [],
    }

    # notify="on_failure" without execute=true is rejected.
    errors = submission_validation_errors(
        {
            "contract_version": CONTRACT_VERSION,
            "proposal": base_proposal,
            "file_usage": [],
            "notify": "on_failure",
        },
        report,
        actor,
    )
    assert any(err["code"] == "invalid_notify" for err in errors)

    # notify="on_failure" with execute=true + operation_id passes envelope validation.
    valid_errors = submission_validation_errors(
        {
            "contract_version": CONTRACT_VERSION,
            "proposal": base_proposal,
            "file_usage": [],
            "execute": True,
            "operation_id": "sync-2026-12-26",
            "notify": "on_failure",
        },
        report,
        actor,
    )
    assert valid_errors == []

    # ReportExecutionAdapter.failure emits an ordinary notification for notify='on_failure' API runs.
    report.agent_manifest = {
        "credential_id": "abcdefghijklmnopqrstuvwx",
        "credential_name": "Toolbox sync",
        "notify": "on_failure",
    }
    report.deferred_job = {"key": "job-1", "previous_status": "ready"}
    report.properties = SimpleNamespace(
        process=SimpleNamespace(restore_after_execution_failure=lambda *a, **kw: None)
    )
    notified = []
    monkeypatch.setattr(
        "lagniappe.core.tools.deferred_jobs.adapters.reports._reload_owned_report",
        lambda ctx, ignore_superseded=False: report,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.deferred_jobs.adapters.reports._external_snapshot",
        lambda rep: None,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.deferred_jobs.adapters.reports._save_report",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        notification_service,
        "create_ordinary_notification",
        lambda user, *, identifier, body, target=None, **kw: notified.append(
            (user, identifier, body, target)
        )
        or (None, True),
    )

    adapter = ReportExecutionAdapter()
    ctx = SimpleNamespace(
        actor=actor,
        job=SimpleNamespace(urlsafe_key="job-1"),
        parameters={},
    )
    adapter.failure(ctx, RuntimeError("Target page missing"))
    assert len(notified) == 1
    assert notified[0][1] == f"connector-fail-{report.urlsafe_key}"
    assert "Toolbox sync" in notified[0][2]
    assert "Target page missing" in notified[0][2]
    assert notified[0][3] is report


def test_decoupled_external_api_auto_execute_works_without_builtin_ai(monkeypatch):
    monkeypatch.setattr(CONFIG, "AI_ENABLED", False)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXPERIMENTS_ENABLED", False)
    monkeypatch.setattr(
        auto_execute,
        "runtime_ai_settings",
        lambda config=CONFIG: {"AI_AUTO_EXECUTE": True},
    )
    user = _make_user(allow_auto_execute=True)
    auto_key = {
        "id": "abcdefghijklmnopqrstuvwx",
        "name": "Health sync",
        "execution_policy": "safe_auto_execute",
        "legacy": False,
        "active": True,
    }
    assert auto_execute.site_auto_execute_enabled() is True
    assert auto_execute.can_execute_external_plan(
        user, remote_mcp=False, credential=auto_key
    )
    assert auto_execute.can_execute_external_plan(user, remote_mcp=True)
    assert auto_execute.can_auto_execute_onsite_plan(user) is False

    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", False)
    assert auto_execute.site_auto_execute_enabled() is False
    assert not auto_execute.can_execute_external_plan(
        user, remote_mcp=False, credential=auto_key
    )



