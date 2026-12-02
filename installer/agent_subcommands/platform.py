"""Agent-mode handlers for platform, maintenance, and inspection subcommands.

Covers ``doctor``, ``repair``, ``auth``, ``ai``, ``mcp``, ``secrets migrate``,
``jobs``, ``monitoring``, ``update``, ``upgrade``, and ``development``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from config import SettingsDraft
from config.remote_mcp import mcp_connection_name
from config.secrets import DEFAULT_RUNTIME_SECRET_NAME, uses_secret_manager
from installer.agent_mode import (
    EXIT_ERROR,
    EXIT_OK,
    AgentNeedsInputError,
    MissingField,
    agent_stream_guard,
    as_bool,
    load_agent_answers,
    run_agent_install,
    verify_no_leaked_secrets_on_disk,
)
from installer.errors import SetupError
from installer.state import record_step

EMPTY_ALLOWED_KEYS: frozenset[str] = frozenset()

AI_ALLOWED_KEYS = frozenset(
    {
        "ai_enabled",
        "external_ai_enabled",
        "mcp_name",
        "ai_observability",
        "disable_ai_cache",
        "deploy_now",
    }
)

MCP_ALLOWED_KEYS = frozenset({"deploy_now"})

SECRETS_MIGRATE_ALLOWED_KEYS = frozenset({"secrets_secret_name", "deploy_now"})

UPDATE_ALLOWED_KEYS = frozenset({"deploy_now", "confirm_major_upgrade"})

UPGRADE_ALLOWED_KEYS = frozenset(
    {
        "branch",
        "confirm_upgrade",
        "confirm_major_upgrade",
        "ai_enabled",
        "external_ai_enabled",
        "mcp_name",
        "ai_observability",
        "deploy_now",
    }
)


def _resolve_draft(draft: SettingsDraft | None) -> SettingsDraft:
    if draft is not None:
        return draft
    from config import SETTINGS

    return SETTINGS


def _save_app_settings(draft: SettingsDraft) -> None:
    from config import File

    draft.save(File.APP_SETTINGS_YAML)


def _effective_app_url(settings: Mapping[str, object]) -> str:
    custom_domain = str(settings.get("CUSTOM_DOMAIN") or "").strip()
    if custom_domain:
        return f"https://{custom_domain}"
    return str(settings.get("APP_URL") or "").strip()


def _default_deploy() -> None:
    from installer.deploy import deploy_to_app_engine

    deploy_to_app_engine(print_final_summary=False)


def run_agent_doctor(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    inspect_fn: Callable[[], dict[str, object]] | None = None,
) -> tuple[int, dict[str, object]]:
    """Run read-only installation inspection and emit structured diagnostics."""
    load_agent_answers(answers_path, allowed_keys=EMPTY_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if inspect_fn is not None:
            report = inspect_fn()
        else:
            from installer.doctor import inspect_installation

            report = inspect_installation()
    ok = bool(report.get("ok"))
    payload: dict[str, object] = {
        "status": "ok" if ok else "error",
        "command": "doctor",
        **report,
        "message": (
            "Doctor verified: installation is healthy."
            if ok
            else "Doctor detected local, identity, or provider issues."
        ),
    }
    return (EXIT_OK if ok else EXIT_ERROR), payload


def run_agent_repair(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
) -> tuple[int, dict[str, object]]:
    """Reconcile an existing saved installation non-interactively."""
    # run_agent_install emits its own JSON/text response; we return a sentinel
    # handled directly by dispatch_agent_command.
    code = run_agent_install(
        answers_path=answers_path,
        json_output=json_output,
        draft=draft,
        preserve_secrets_backend=True,
    )
    return code, {"_already_emitted": True}


def run_agent_auth(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    authenticate_fn: Callable[[], int] | None = None,
    draft: SettingsDraft | None = None,
) -> tuple[int, dict[str, object]]:
    """Refresh saved gcloud CLI login and human ADC (opens browser OAuth)."""
    load_agent_answers(answers_path, allowed_keys=EMPTY_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if authenticate_fn is not None:
            code = int(authenticate_fn())
        else:
            from installer.auth import authenticate

            code = int(authenticate())
    active_draft = _resolve_draft(draft)
    return (
        EXIT_OK if code == 0 else EXIT_ERROR,
        {
            "status": "ok" if code == 0 else "error",
            "command": "auth",
            "project_id": str(active_draft.GCLOUD_CONFIG.get("PROJECT") or ""),
            "account": str(active_draft.GCLOUD_CONFIG.get("ACCOUNT") or ""),
            "configuration": str(active_draft.GCLOUD_CONFIG.get("NAME") or ""),
            "message": (
                "Google Cloud CLI and Application Default Credentials are ready."
                if code == 0
                else "Google Cloud authentication did not complete."
            ),
        },
    )


def run_agent_ai(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    prepare_fn: Callable[[], object] | None = None,
    disable_cache_fn: Callable[[], bool] | None = None,
    deploy_fn: Callable[[], None] | None = None,
) -> tuple[int, dict[str, object]]:
    """Configure AI policy, external AI/MCP, observability, and Vertex AI caching."""
    answers = load_agent_answers(answers_path, allowed_keys=AI_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()

    active_draft = _resolve_draft(draft)
    app = active_draft.APP

    if not answers:
        raise AgentNeedsInputError(
            "Provide at least one AI setting to update in your answers file.",
            [
                MissingField(
                    key="ai_enabled",
                    label="Enable built-in AI features",
                    field_type="boolean",
                    default=bool(app.get("AI_ENABLED", True)),
                ),
                MissingField(
                    key="external_ai_enabled",
                    label="Enable external AI / remote MCP",
                    field_type="boolean",
                    default=bool(app.get("EXTERNAL_AI_ENABLED", False)),
                ),
                MissingField(
                    key="ai_observability",
                    label="Enable AI observability (model, token, duration, and tool summaries in Analytics)",
                    field_type="boolean",
                    default=bool(app.get("AI_OBSERVABILITY", True)),
                ),
            ],
            context={
                "ai_enabled": bool(app.get("AI_ENABLED", True)),
                "external_ai_enabled": bool(app.get("EXTERNAL_AI_ENABLED", False)),
                "mcp_name": str(app.get("MCP_NAME") or "") or None,
                "ai_observability": bool(app.get("AI_OBSERVABILITY", False)),
            },
        )

    ai_enabled = as_bool(answers.get("ai_enabled"), bool(app.get("AI_ENABLED", True)))
    app["AI_ENABLED"] = ai_enabled

    if not ai_enabled:
        app["EXTERNAL_AI_ENABLED"] = False
        app["AI_OBSERVABILITY"] = False
    else:
        external_enabled = as_bool(
            answers.get("external_ai_enabled"),
            bool(app.get("EXTERNAL_AI_ENABLED", bool(app.get("MCP_RESOURCE")))),
        )
        app["EXTERNAL_AI_ENABLED"] = external_enabled
        if external_enabled:
            if answers.get("mcp_name"):
                app["MCP_NAME"] = mcp_connection_name(answers["mcp_name"])
            elif not app.get("MCP_NAME"):
                default_name = f"{app.get('GCLOUD_CONFIG') or active_draft.GCLOUD_CONFIG.get('NAME') or 'lagniappe'}-mcp"
                try:
                    app["MCP_NAME"] = mcp_connection_name(default_name)
                except ValueError:
                    app["MCP_NAME"] = "lagniappe-mcp"
        if "ai_observability" in answers:
            app["AI_OBSERVABILITY"] = as_bool(answers.get("ai_observability"), False)

    cache_disabled = False
    if ai_enabled and as_bool(answers.get("disable_ai_cache"), False):
        record_step("disable Vertex AI prompt data caching")
        with agent_stream_guard(json_output):
            if disable_cache_fn is not None:
                ok = bool(disable_cache_fn())
            else:
                from installer import FORMATTER
                from installer.ai import _configure_ai_cache

                f = FORMATTER.initialize()
                with f.progress(text="Disabling AI data caching") as sp:
                    ok = bool(_configure_ai_cache(sp))
        if not ok:
            return EXIT_ERROR, {
                "status": "error",
                "command": "ai",
                "code": "ai_cache_failed",
                "message": "Could not disable Vertex AI prompt data caching.",
            }
        cache_disabled = True

    _save_app_settings(active_draft)
    leaked = verify_no_leaked_secrets_on_disk(app)
    if leaked:
        raise SetupError("Secret keys detected on disk: " + ", ".join(leaked))

    deploy_now = as_bool(answers.get("deploy_now"), True)
    deployed = False
    if deploy_now:
        record_step("deploy AI access policy")
        with agent_stream_guard(json_output):
            (deploy_fn or _default_deploy)()
        deployed = True

    return EXIT_OK, {
        "status": "ok",
        "command": "ai",
        "project_id": str(app.get("GOOGLE_CLOUD_PROJECT") or ""),
        "app_url": _effective_app_url(app),
        "ai_enabled": bool(app.get("AI_ENABLED", False)),
        "external_ai_enabled": bool(app.get("EXTERNAL_AI_ENABLED", False)),
        "mcp_name": str(app.get("MCP_NAME") or "") or None,
        "ai_observability": bool(app.get("AI_OBSERVABILITY", False)),
        "ai_cache_disabled": cache_disabled,
        "deployed": deployed,
        "message": (
            "AI configuration updated and deployed."
            if deployed
            else "AI configuration saved locally (deployment deferred)."
        ),
    }


def run_agent_mcp(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    prepare_fn: Callable[[], object] | None = None,
    deploy_fn: Callable[[], None] | None = None,
) -> tuple[int, dict[str, object]]:
    """Reconcile and deploy the remote MCP service non-interactively."""
    answers = load_agent_answers(answers_path, allowed_keys=MCP_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()

    active_draft = _resolve_draft(draft)
    from installer.mcp import requested

    if not requested(active_draft.APP) and not active_draft.APP.get("MCP_RESOURCE"):
        raise SetupError(
            "External AI is disabled. Enable it with ./setup.sh --agent ai --answers <file> --json first."
        )

    deploy_now = as_bool(answers.get("deploy_now"), True)
    deployed = False
    if deploy_now:
        record_step("deploy app and reconcile MCP service")
        with agent_stream_guard(json_output):
            (deploy_fn or _default_deploy)()
        deployed = True

    return EXIT_OK, {
        "status": "ok",
        "command": "mcp",
        "project_id": str(active_draft.APP.get("GOOGLE_CLOUD_PROJECT") or ""),
        "app_url": _effective_app_url(active_draft.APP),
        "external_ai_enabled": bool(active_draft.APP.get("EXTERNAL_AI_ENABLED", False)),
        "mcp_name": str(active_draft.APP.get("MCP_NAME") or "") or None,
        "mcp_resource": str(active_draft.APP.get("MCP_RESOURCE") or "") or None,
        "mcp_version": str(active_draft.APP.get("MCP_VERSION") or "") or None,
        "deployed": deployed,
        "message": (
            "MCP service reconciled and deployed."
            if deployed
            else "MCP deployment skipped (deploy_now was false)."
        ),
    }


def run_agent_secrets_migrate(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    prepare_fn: Callable[[], object] | None = None,
    migrate_fn: Callable[..., dict[str, object]] | None = None,
    deploy_fn: Callable[[], None] | None = None,
) -> tuple[int, dict[str, object]]:
    """Migrate local_yaml runtime secrets into GCP Secret Manager non-interactively."""
    answers = load_agent_answers(answers_path, allowed_keys=SECRETS_MIGRATE_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()

    active_draft = _resolve_draft(draft)
    secret_name = str(
        answers.get("secrets_secret_name")
        or active_draft.APP.get("SECRETS_SECRET_NAME")
        or DEFAULT_RUNTIME_SECRET_NAME
    ).strip()

    record_step("migrate runtime secrets to GCP Secret Manager")
    with agent_stream_guard(json_output):
        if migrate_fn is not None:
            result = migrate_fn(draft=active_draft, secret_name=secret_name)
        else:
            from installer.secrets import migrate_local_yaml_to_secret_manager

            result = migrate_local_yaml_to_secret_manager(
                draft=active_draft, secret_name=secret_name
            )

    deploy_now = as_bool(answers.get("deploy_now"), True)
    deployed = False
    if deploy_now:
        record_step("deploy Secret Manager runtime configuration")
        with agent_stream_guard(json_output):
            (deploy_fn or _default_deploy)()
        deployed = True

    return EXIT_OK, {
        "status": "ok",
        "command": "secrets migrate",
        "project_id": str(result.get("project_id") or active_draft.APP.get("GOOGLE_CLOUD_PROJECT") or ""),
        "secrets_backend": str(result.get("backend") or "secret_manager"),
        "secret_name": str(result.get("secret_name") or secret_name),
        "deployed": deployed,
        "message": (
            f"Runtime secrets migrated to Secret Manager ({secret_name}) and deployed."
            if deployed
            else f"Runtime secrets migrated to Secret Manager ({secret_name}); deploy when ready."
        ),
    }


def run_agent_jobs(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    prepare_fn: Callable[[], object] | None = None,
    reconcile_fn: Callable[[], object] | None = None,
    draft: SettingsDraft | None = None,
) -> tuple[int, dict[str, object]]:
    """Reconcile deferred-job Cloud Scheduler recovery non-interactively."""
    load_agent_answers(answers_path, allowed_keys=EMPTY_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()
        if reconcile_fn is not None:
            result = reconcile_fn()
        else:
            from installer.gcloud import create_deferred_job_reconciler

            result = create_deferred_job_reconciler()
    ok = result is not False
    active_draft = _resolve_draft(draft)
    return (
        EXIT_OK if ok else EXIT_ERROR,
        {
            "status": "ok" if ok else "error",
            "command": "jobs",
            "project_id": str(active_draft.APP.get("GOOGLE_CLOUD_PROJECT") or ""),
            "message": (
                "Deferred-job Cloud Scheduler recovery reconciled."
                if ok
                else "Deferred-job Cloud Scheduler reconciliation failed."
            ),
        },
    )


def run_agent_monitoring(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    prepare_fn: Callable[[], object] | None = None,
    reconcile_fn: Callable[[], object] | None = None,
    draft: SettingsDraft | None = None,
) -> tuple[int, dict[str, object]]:
    """Reconcile App Engine memory monitoring alert non-interactively."""
    load_agent_answers(answers_path, allowed_keys=EMPTY_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()
        if reconcile_fn is not None:
            reconcile_fn()
        else:
            from installer.monitoring import reconcile_memory_alert

            reconcile_memory_alert()
    active_draft = _resolve_draft(draft)
    return EXIT_OK, {
        "status": "ok",
        "command": "monitoring",
        "project_id": str(active_draft.APP.get("GOOGLE_CLOUD_PROJECT") or ""),
        "message": "App Engine memory monitoring alert reconciled.",
    }


def run_agent_development(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    setup_dev_fn: Callable[[], int] | None = None,
) -> tuple[int, dict[str, object]]:
    """Install local development toolchain and test buckets non-interactively."""
    load_agent_answers(answers_path, allowed_keys=EMPTY_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if setup_dev_fn is not None:
            code = int(setup_dev_fn())
        else:
            from installer.development import setup_development

            code = int(setup_development())
    return (
        EXIT_OK if code == 0 else EXIT_ERROR,
        {
            "status": "ok" if code == 0 else "error",
            "command": "development",
            "message": (
                "Development toolchain and test buckets are ready."
                if code == 0
                else "Development setup did not complete cleanly."
            ),
        },
    )


def run_agent_update(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    activate_fn: Callable[..., object] | None = None,
    apply_update_fn: Callable[..., int] | None = None,
) -> tuple[int, dict[str, object]]:
    """Regenerate configuration, restore live app settings, and optionally deploy."""
    answers = load_agent_answers(answers_path, allowed_keys=UPDATE_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if activate_fn is not None:
            activate_fn(announce=False)
        else:
            from installer.verify import activate_installation

            activate_installation(announce=False)

    active_draft = _resolve_draft(draft)
    from installer.upgrade_notice import post_upgrade_maintenance_required

    installed_version = str(
        active_draft.APP.get("VERSION") or active_draft.NODE.get("version") or ""
    ).strip()
    target_version = str(active_draft.NODE.get("version") or installed_version).strip()
    maintenance_required = (
        post_upgrade_maintenance_required(installed_version, target_version)
        if target_version
        else False
    )
    deploy_now = as_bool(answers.get("deploy_now"), True)

    if (
        maintenance_required
        and deploy_now
        and not as_bool(answers.get("confirm_major_upgrade"), False)
    ):
        raise AgentNeedsInputError(
            f"Deploying {installed_version or 'unknown'} -> {target_version} crosses a major version and requires Owner maintenance after deploy.",
            [
                MissingField(
                    key="confirm_major_upgrade",
                    label="Confirm major-version deployment and post-deploy maintenance",
                    field_type="boolean",
                    default=True,
                    help_text=(
                        "After deployment, the Owner must open Admin → Site Settings → Maintenance, "
                        "run Apply Updates, and then Refresh Cache."
                    ),
                )
            ],
            context={
                "installed_version": installed_version,
                "target_version": target_version,
                "maintenance_required": True,
            },
        )

    with agent_stream_guard(json_output):
        if apply_update_fn is not None:
            code = int(
                apply_update_fn(
                    upgrade=False,
                    installed_version=installed_version,
                    target_version=target_version,
                    maintenance_required=maintenance_required,
                    deploy_now=deploy_now,
                    interactive=False,
                )
            )
        else:
            from installer.upgrade import _apply_update

            code = int(
                _apply_update(
                    upgrade=False,
                    installed_version=installed_version,
                    target_version=target_version,
                    maintenance_required=maintenance_required,
                    deploy_now=deploy_now,
                    interactive=False,
                )
            )

    next_steps: list[str] = []
    if maintenance_required and deploy_now and code == 0:
        next_steps.append(
            "Sign in as Owner/Admin, open Admin → Site Settings → Maintenance, select Apply Updates, and then select Refresh Cache."
        )
    if not uses_secret_manager(active_draft.APP):
        next_steps.append(
            "Consider migrating runtime secrets to Secret Manager: ./setup.sh --agent secrets migrate --json"
        )

    return (
        EXIT_OK if code == 0 else EXIT_ERROR,
        {
            "status": "ok" if code == 0 else "error",
            "command": "update",
            "project_id": str(active_draft.APP.get("GOOGLE_CLOUD_PROJECT") or ""),
            "app_url": _effective_app_url(active_draft.APP),
            "installed_version": installed_version,
            "target_version": target_version,
            "maintenance_required": maintenance_required,
            "deployed": deploy_now and code == 0,
            "next_steps": next_steps,
            "message": (
                f"Update complete for version {target_version}."
                if code == 0
                else "Update did not complete cleanly."
            ),
        },
    )


def run_agent_upgrade(
    *,
    branch: str | None = None,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    activate_fn: Callable[..., object] | None = None,
    fetch_target_fn: Callable[..., Mapping[str, Any] | None] | None = None,
    replace_repo_fn: Callable[..., bool] | None = None,
    refresh_deps_fn: Callable[[], object] | None = None,
    install_frontend_fn: Callable[[Path, Any], object] | None = None,
    apply_update_fn: Callable[..., int] | None = None,
) -> tuple[int, dict[str, object]]:
    """Inspect remote upgrade target, require explicit confirmation, then replace & deploy."""
    answers = load_agent_answers(answers_path, allowed_keys=UPGRADE_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if activate_fn is not None:
            activate_fn(announce=False)
        else:
            from installer.verify import activate_installation

            activate_installation(announce=False)

    active_draft = _resolve_draft(draft)
    from installer import upgrade as upgrade_mod
    from installer.upgrade_notice import post_upgrade_maintenance_required

    selected_branch = str(branch or answers.get("branch") or "main").strip()
    installed_version = str(
        active_draft.APP.get("VERSION") or active_draft.NODE.get("version") or ""
    ).strip()

    with agent_stream_guard(json_output):
        if fetch_target_fn is not None:
            target = fetch_target_fn(branch=selected_branch)
        else:
            from installer import FORMATTER

            f = FORMATTER.initialize()
            with f.progress(
                text="Inspecting upgrade target",
                success_text="Upgrade target verified",
            ) as spinner:
                target = upgrade_mod._fetch_upgrade_target(
                    spinner, branch=selected_branch
                )
    if target is None:
        return EXIT_ERROR, {
            "status": "error",
            "command": "upgrade",
            "code": "upgrade_target_unavailable",
            "message": f"Could not inspect upgrade target for branch '{selected_branch}'.",
        }

    target_version = str(target["version"])
    target_commit = str(target["commit"])
    maintenance_required = post_upgrade_maintenance_required(
        installed_version, target_version
    )
    deploy_now = as_bool(answers.get("deploy_now"), True)

    missing: list[MissingField] = []
    if not as_bool(answers.get("confirm_upgrade"), False):
        missing.append(
            MissingField(
                key="confirm_upgrade",
                label="Confirm replacing tracked repository files",
                field_type="boolean",
                default=True,
                help_text=(
                    f"Replaces tracked files with origin/{selected_branch} ({target_commit[:12]}, "
                    f"version {target_version}) using git reset --hard. App data and generated config are preserved."
                ),
            )
        )
    if maintenance_required and not as_bool(answers.get("confirm_major_upgrade"), False):
        missing.append(
            MissingField(
                key="confirm_major_upgrade",
                label="Confirm major-version upgrade and post-deploy maintenance",
                field_type="boolean",
                default=True,
                help_text=(
                    f"Upgrades {installed_version or 'unknown'} -> {target_version}. "
                    "After deploy, Owner must run Admin → Site Settings → Maintenance → Apply Updates & Refresh Cache."
                ),
            )
        )

    # Check legacy missing AI/MCP settings BEFORE git reset so verify_application_config never prompts.
    if "EXTERNAL_AI_ENABLED" not in active_draft.APP and "external_ai_enabled" not in answers:
        missing.append(
            MissingField(
                key="external_ai_enabled",
                label="Enable external AI / remote MCP",
                field_type="boolean",
                default=False,
                help_text="Legacy installation lacks EXTERNAL_AI_ENABLED; choose whether to enable external AI/MCP.",
            )
        )
    desired_external = (
        as_bool(answers.get("external_ai_enabled"), False)
        if "external_ai_enabled" in answers
        else bool(active_draft.APP.get("EXTERNAL_AI_ENABLED", False))
    )
    if (
        desired_external
        and not active_draft.APP.get("MCP_NAME")
        and not answers.get("mcp_name")
    ):
        default_mcp = f"{active_draft.GCLOUD_CONFIG.get('NAME') or 'lagniappe'}-mcp"
        missing.append(
            MissingField(
                key="mcp_name",
                label="MCP connection name",
                default=default_mcp,
                help_text="Client-facing connection alias shown in the Lagniappe manual.",
            )
        )

    if missing:
        raise AgentNeedsInputError(
            f"Confirm software upgrade to {target_version} ({target_commit[:12]}) before modifying tracked source.",
            missing,
            context={
                "branch": selected_branch,
                "installed_version": installed_version,
                "target_version": target_version,
                "target_commit": target_commit,
                "maintenance_required": maintenance_required,
            },
        )

    # Pre-apply supplied legacy AI/MCP choices before source replacement/update.
    ai_changed = False
    if "ai_enabled" in answers:
        active_draft.APP["AI_ENABLED"] = as_bool(answers["ai_enabled"], True)
        ai_changed = True
    if "external_ai_enabled" in answers:
        active_draft.APP["EXTERNAL_AI_ENABLED"] = (
            as_bool(answers["external_ai_enabled"], False)
            if bool(active_draft.APP.get("AI_ENABLED", True))
            else False
        )
        ai_changed = True
    if answers.get("mcp_name"):
        active_draft.APP["MCP_NAME"] = mcp_connection_name(answers["mcp_name"])
        ai_changed = True
    if "ai_observability" in answers:
        active_draft.APP["AI_OBSERVABILITY"] = as_bool(
            answers["ai_observability"], False
        )
        ai_changed = True
    if ai_changed:
        _save_app_settings(active_draft)

    record_step(f"replace tracked source from origin/{selected_branch}")
    with agent_stream_guard(json_output):
        if replace_repo_fn is not None:
            replaced = bool(
                replace_repo_fn(branch=selected_branch, target_commit=target_commit)
            )
        else:
            from installer import FORMATTER

            f = FORMATTER.initialize()
            with f.progress(
                text="Replacing tracked source",
                success_text="Tracked source replaced",
            ) as spinner:
                replaced = bool(
                    upgrade_mod._update_repository(
                        spinner,
                        branch=selected_branch,
                        target_commit=target_commit,
                    )
                )
        if not replaced:
            return EXIT_ERROR, {
                "status": "error",
                "command": "upgrade",
                "code": "git_reset_failed",
                "message": f"Failed to replace tracked source with origin/{selected_branch}.",
            }
        if refresh_deps_fn is not None:
            refresh_deps_fn()
        else:
            upgrade_mod._refresh_setup_dependencies()
        if "frontend" in target:
            if install_frontend_fn is not None:
                install_frontend_fn(upgrade_mod.REPOSITORY_ROOT, target["frontend"])
            else:
                upgrade_mod.install_files(
                    upgrade_mod.REPOSITORY_ROOT, target["frontend"]
                )

        if apply_update_fn is not None:
            code = int(
                apply_update_fn(
                    upgrade=True,
                    installed_version=installed_version,
                    target_version=target_version,
                    maintenance_required=maintenance_required,
                    deploy_now=deploy_now,
                    interactive=False,
                )
            )
        else:
            code = int(
                upgrade_mod._apply_update(
                    upgrade=True,
                    installed_version=installed_version,
                    target_version=target_version,
                    maintenance_required=maintenance_required,
                    deploy_now=deploy_now,
                    interactive=False,
                )
            )

    next_steps: list[str] = []
    if maintenance_required and deploy_now and code == 0:
        next_steps.append(
            "Sign in as Owner/Admin, open Admin → Site Settings → Maintenance, select Apply Updates, and then select Refresh Cache."
        )

    return (
        EXIT_OK if code == 0 else EXIT_ERROR,
        {
            "status": "ok" if code == 0 else "error",
            "command": "upgrade",
            "branch": selected_branch,
            "installed_version": installed_version,
            "target_version": target_version,
            "target_commit": target_commit,
            "maintenance_required": maintenance_required,
            "deployed": deploy_now and code == 0,
            "next_steps": next_steps,
            "message": (
                f"Upgraded to {target_version} ({target_commit[:12]})."
                if code == 0
                else "Upgrade did not complete cleanly."
            ),
        },
    )
