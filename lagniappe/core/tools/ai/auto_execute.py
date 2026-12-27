"""App-wide opt-in automatic plan execution policy and safety-review guards."""

from collections.abc import Callable, Mapping
import re

from config.ai_settings import (
    external_api_enabled,
    plan_execution_surface_enabled,
)
from lagniappe import CONFIG
from lagniappe.core.definitions import AI

from .reporting.contracts.actions import DELETE_TARGETS
from .settings import runtime_ai_settings


OPERATION_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
DELETE_ACTION_TYPES = frozenset({*DELETE_TARGETS, "delete_note"})


def _has_flagged_meta(
    action: Mapping[str, object], action_type: str, meta_key: str, flag: str
) -> bool:
    if action.get("type") != action_type:
        return False
    review_meta = action.get(meta_key)
    return isinstance(review_meta, Mapping) and review_meta.get(flag) is True


_REVIEW_ACTION_RULES: tuple[tuple[Callable[[Mapping[str, object]], bool], str], ...] = (
    (
        lambda a: a.get("type") == "update_form_schema",
        "Paused for browser review because this plan changes a form schema.",
    ),
    (
        lambda a: a.get("type") in DELETE_ACTION_TYPES,
        "Paused for browser review because this plan deletes workspace records.",
    ),
    (
        lambda a: a.get("type") == "remove_page_image",
        "Paused for browser review because this plan removes a page image.",
    ),
    (
        lambda a: _has_flagged_meta(
            a, "set_page_image", "_page_image", "replaces_existing"
        ),
        "Paused for browser review because this plan replaces an existing page image.",
    ),
    (
        lambda a: _has_flagged_meta(
            a, "update_artifact", "_artifact_update", "is_public"
        ),
        "Paused for browser review because this plan updates a published "
        "public HTML artifact.",
    ),
    (
        lambda a: a.get("type") == "needs_review",
        "Paused for browser review because this plan includes items that need manual review.",
    ),
)


def site_auto_execute_enabled(config: object = CONFIG) -> bool:
    """Return True when built-in AI or external API is enabled and the site setting allows auto-execution."""
    if not plan_execution_surface_enabled(config):
        return False
    return bool(runtime_ai_settings(config=config).get("AI_AUTO_EXECUTE", False))


def experiments_execution_allowed(
    user: object,
    *,
    remote_mcp: bool = False,
    config: object = CONFIG,
) -> bool:
    """Designated Administrator agent execution preset for experiments installations."""
    return bool(
        remote_mcp
        and getattr(config, "EXPERIMENTS_ENABLED", False)
        and getattr(config, "EXPERIMENTS_EXECUTION_ENABLED", False)
        and getattr(config, "EXPERIMENTS_PROJECT", None)
        == getattr(config, "GOOGLE_CLOUD_PROJECT", None)
        and external_api_enabled(config)
        and getattr(config, "AGENT_ACCESS_ENABLED", False)
        and user
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_admin", False)
        and not getattr(user, "is_public", False)
        and str(getattr(user, "email", "") or "").strip().casefold()
        == str(getattr(config, "AGENT_ACCESS_EMAIL", "") or "").strip().casefold()
    )


def user_auto_execute_enabled(user: object, *, config: object = CONFIG) -> bool:
    """Return True when both site policy and this non-public user allow auto-execution."""
    return bool(
        user
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", True)
        and not getattr(user, "is_public", False)
        and getattr(user, "allow_auto_execute", False)
        and site_auto_execute_enabled(config=config)
    )


def can_execute_external_plan(
    user: object,
    *,
    remote_mcp: bool = False,
    credential: Mapping[str, object] | None = None,
    credential_id: str | None = None,
    config: object = CONFIG,
) -> bool:
    """Return True when an authenticated API or remote-MCP caller may trigger plan execution."""
    if not external_api_enabled(config):
        return False
    if experiments_execution_allowed(user, remote_mcp=remote_mcp, config=config):
        return True
    if not (
        user
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", True)
        and not getattr(user, "is_public", False)
        and site_auto_execute_enabled(config=config)
    ):
        return False
    if not remote_mcp:
        from lagniappe.core.tools.auth import agent_api as agent_auth

        if isinstance(credential_id, str) and credential_id.strip():
            loaded = agent_auth.get_active_credential_for_user(
                credential_id, user
            )
            if loaded is None:
                return False
            if loaded.get("legacy") is False:
                return (
                    loaded.get("execution_policy")
                    == agent_auth.EXECUTION_POLICY_SAFE_AUTO_EXECUTE
                )
            return bool(getattr(user, "allow_auto_execute", False))
        if isinstance(credential, Mapping) and credential.get("legacy") is False:
            return (
                credential.get("execution_policy")
                == agent_auth.EXECUTION_POLICY_SAFE_AUTO_EXECUTE
            )
    return bool(getattr(user, "allow_auto_execute", False))


def can_auto_execute_onsite_plan(user: object, *, config: object = CONFIG) -> bool:
    """Return True when an on-site Create a Plan request may auto-run safe proposals.

    The user's saved ``allow_auto_execute`` sets the checkbox default on Home and
    gates unattended external API/MCP execution; an explicit on-site checkbox
    selection is honored whenever site auto-execution and ``AI.CREATE`` are active.
    """
    if not (
        getattr(config, "AI_ENABLED", False)
        and user
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", True)
        and not getattr(user, "is_public", False)
    ):
        return False
    access = getattr(user, "access", None)
    if not (callable(access) and access(AI.CREATE)):
        return False
    return site_auto_execute_enabled(config=config)


def review_required_reason(proposal: Mapping[str, object] | None) -> str | None:
    """Return a human-readable pause reason if the proposal must stop for browser review."""
    if not isinstance(proposal, Mapping):
        return None
    actions = proposal.get("actions")
    if isinstance(actions, list):
        active_actions = [
            action
            for action in actions
            if isinstance(action, Mapping) and action.get("skip") is not True
        ]
        for predicate, reason in _REVIEW_ACTION_RULES:
            if any(predicate(action) for action in active_actions):
                return reason
    issues = proposal.get("issues")
    if isinstance(issues, list) and any(str(item or "").strip() for item in issues):
        return (
            "Paused for browser review because the planner flagged issues to check."
        )
    return None


def plan_requires_review(report: object, *, enforce_safety_pause: bool = True) -> str | None:
    """Return why a Plan cannot execute automatically, or None if eligible."""
    manifest = getattr(report, "agent_manifest", None)
    if isinstance(manifest, Mapping) and manifest.get("require_review") is True:
        return "This plan was marked for browser review before running."
    if enforce_safety_pause:
        return review_required_reason(getattr(report, "proposal", None))
    return None
