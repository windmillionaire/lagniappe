"""Browser-session controls for the user's external-agent API credentials."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

from flask import abort, g, request
from flask_login import current_user

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.tools.ai.auto_execute import site_auto_execute_enabled
from lagniappe.core.tools.auth import agent_api
from lagniappe.core.tools.cache.rate_limit import check_limit, client_ip
from lagniappe.web import responses
from lagniappe.web.auth import authenticated_user, logged_in

from . import users


MULTI_KEY_CHANGE_LIMIT = (20, 60 * 60)


def _enabled_actor():
    if (
        not CONFIG.AI_ENABLED
        or not CONFIG.EXTERNAL_AI_ENABLED
        or getattr(current_user, "is_public", False)
    ):
        abort(403)
    g.NO_CACHE = True
    return authenticated_user()


def _change_limit(actor, *, scope: str = "agent-api-key-rotation", limit: int = 5, window_seconds: int = 60 * 60):
    try:
        state = check_limit(
            scope,
            f"{actor.urlsafe_key}:{client_ip(request)}",
            limit,
            window_seconds,
        )
    except Exception as error:
        exceptions.capture(
            error,
            context={"agent_api": {"phase": "browser_key_rotation_limit"}},
        )
        return responses.json_response(
            {"error": "API key management is temporarily unavailable."},
            503,
        )
    if not state["allowed"]:
        response, status = responses.json_response(
            {"error": "Too many API key changes. Try again later."},
            429,
        )
        response.headers["Retry-After"] = str(max(state["retry_after"], 1))
        return response, status
    return None


def _rotation_limit(actor):
    return _change_limit(actor, scope="agent-api-key-rotation", limit=5, window_seconds=60 * 60)


def _keys_payload(actor) -> dict[str, object]:
    return {
        "credentials": agent_api.list_credentials(actor),
        "max_keys": agent_api.MAX_ACTIVE_KEYS,
        "site_auto_execute": site_auto_execute_enabled(),
    }


@users.route("/me/api-key", methods=["GET", "POST", "DELETE"])
@logged_in
def api_key() -> ResponseReturnValue:
    """Inspect, rotate, or revoke the current user's legacy single API credential."""
    actor = _enabled_actor()
    if request.method == "GET":
        return responses.json_response(
            {"credential": agent_api.credential_status(actor)}
        )

    limited = _rotation_limit(actor)
    if limited:
        return limited
    if request.method == "DELETE":
        return responses.json_response(
            {"credential": agent_api.revoke_credential(actor)}
        )

    token, metadata = agent_api.issue_credential(actor)
    return responses.json_response(
        {
            "credential": metadata,
            "token": token,
            "shown_once": True,
        },
        201,
    )


@users.route("/me/api-keys", methods=["GET", "POST"])
@logged_in
def api_keys() -> ResponseReturnValue:
    """List active named API keys or create a new named key."""
    actor = _enabled_actor()
    if request.method == "GET":
        return responses.json_response(_keys_payload(actor))

    limited = _change_limit(
        actor,
        scope="agent-api-keys-change",
        limit=MULTI_KEY_CHANGE_LIMIT[0],
        window_seconds=MULTI_KEY_CHANGE_LIMIT[1],
    )
    if limited:
        return limited

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return responses.json_response({"error": "Invalid API key request."}, 400)

    policy = data.get("execution_policy", agent_api.EXECUTION_POLICY_REVIEW_ONLY)
    if (
        isinstance(policy, str)
        and policy.strip().casefold() == agent_api.EXECUTION_POLICY_SAFE_AUTO_EXECUTE
        and not site_auto_execute_enabled()
    ):
        return responses.json_response(
            {"error": "Automatic plan execution is disabled for this site."},
            422,
        )

    try:
        token, details = agent_api.create_credential(
            actor,
            name=data.get("name"),
            expiry_preset=data.get("expiry", agent_api.DEFAULT_EXPIRY_PRESET),
            execution_policy=policy,
        )
    except agent_api.AgentAPICredentialError as error:
        return responses.json_response({"error": str(error)}, 422)

    return responses.json_response(
        {
            **_keys_payload(actor),
            "credential": details,
            "token": token,
            "shown_once": True,
        },
        201,
    )


@users.route("/me/api-keys/<key_id>", methods=["PATCH", "DELETE"])
@logged_in
def api_key_item(key_id: str) -> ResponseReturnValue:
    """Update label/execution policy on one named key or revoke one key."""
    actor = _enabled_actor()
    limited = _change_limit(
        actor,
        scope="agent-api-keys-change",
        limit=MULTI_KEY_CHANGE_LIMIT[0],
        window_seconds=MULTI_KEY_CHANGE_LIMIT[1],
    )
    if limited:
        return limited

    if request.method == "DELETE":
        try:
            revoked = agent_api.revoke_credential_by_id(actor, key_id)
        except agent_api.AgentAPICredentialError as error:
            status = 404 if "not found" in str(error).casefold() else 422
            return responses.json_response({"error": str(error)}, status)
        return responses.json_response(
            {
                **_keys_payload(actor),
                "revoked": True,
                "credential": revoked,
            }
        )

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return responses.json_response({"error": "Invalid API key update."}, 400)

    has_name = "name" in data
    has_policy = "execution_policy" in data
    if not has_name and not has_policy:
        return responses.json_response(
            {"error": "Provide a key name or execution policy to update."},
            422,
        )

    policy = data.get("execution_policy") if has_policy else None
    if (
        isinstance(policy, str)
        and policy.strip().casefold() == agent_api.EXECUTION_POLICY_SAFE_AUTO_EXECUTE
        and not site_auto_execute_enabled()
    ):
        return responses.json_response(
            {"error": "Automatic plan execution is disabled for this site."},
            422,
        )

    try:
        updated = agent_api.update_credential(
            actor,
            key_id,
            name=data.get("name") if has_name else None,
            execution_policy=policy,
        )
    except agent_api.AgentAPICredentialError as error:
        status = 404 if "not found" in str(error).casefold() else 422
        return responses.json_response({"error": str(error)}, status)

    return responses.json_response(
        {
            **_keys_payload(actor),
            "credential": updated,
        }
    )
