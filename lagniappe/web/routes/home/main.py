from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

import json

from flask import abort, request, g, make_response

from flask_login import current_user
from lagniappe.core.definitions import Action, Fetch, FetchReason, Resource
from lagniappe.core.properties.activity import NOTE_VISIBILITIES
from lagniappe.core.properties.home import ToolsList
from lagniappe.core.entities import Entities
from lagniappe.core import exceptions
from lagniappe.core.properties.notification_aggregate import counts as aggregate_counts
from lagniappe.core.tools import cache, collaboration
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import notifications as database_notifications
from lagniappe.core.tools.database import site as database_site
from lagniappe.core.tools.notifications import service as notification_service
from lagniappe.core.tools.polling.projections import (
    render_operation_statuses,
)
from lagniappe.core.tools.site import starter_templates
from lagniappe.web.ai_display import home_ai_context_keys
from lagniappe.web.auth import authenticated_user, home_permission, logged_in
from lagniappe.web import responses

from ..pages.notes import create_scoped_note
from . import home, internal


def _home_poll_channels(kind: str | None) -> tuple[str, ...]:
    if kind is None:
        return ("home-notes", "tasks")
    return (
        {
            "notes": "home-notes",
            "tools": "tool-reports",
            "automations": "tool-reports",
        }.get(kind, kind),
    )


def _home_context_keys():
    keys = list(home_ai_context_keys())
    if not request.if_none_match:
        starter_key = database_site.key("starter-templates")
        g.home_starter_templates_key = starter_key
        keys.append(starter_key)
    return tuple(keys)


@home.route("/")
@home_permission(
    anonymous_endpoint="home.public_directory", poll_channels=_home_poll_channels,
    context_keys=_home_context_keys,
)
def home_page(*, poll_revisions: dict[str, str]) -> ResponseReturnValue:
    user = authenticated_user()
    home = Entities.HOME(user=user)
    starter_key = g.get("home_starter_templates_key")
    records = g.get("request_context_records")
    if starter_key is not None and records is not None:
        starter_welcome = starter_templates.starter_welcome_context(
            user, marker=records.get(starter_key)
        )
    else:
        starter_welcome = starter_templates.starter_welcome_context(user)
    return responses.home_page(
        home, poll_revisions, starter_welcome=starter_welcome
    )


@internal.route("/starter-welcome/dismiss", methods=["POST"])
@logged_in
def dismiss_starter_welcome() -> ResponseReturnValue:
    user = authenticated_user()
    if not getattr(user, "is_owner", False):
        abort(403)
    starter_templates.dismiss_starter_welcome(user)
    return responses.ok()


@internal.route("/get/<kind>")
@home_permission(poll_channels=_home_poll_channels)
def get(kind: str, *, poll_revisions: dict[str, str]) -> ResponseReturnValue:
    if kind == "tools" and getattr(current_user, "is_public", False):
        abort(403)
    if kind == "automations":
        from lagniappe import CONFIG
        from lagniappe.core.definitions import AI

        if (
            not getattr(CONFIG, "AI_ENABLED", False)
            or getattr(current_user, "is_public", False)
            or not current_user.access(AI.ASK)
        ):
            abort(403)
    if kind == "ingress" and not Resource.SITE.allowed(Action.EDIT):
        abort(403)
    home = Entities.HOME(user=authenticated_user())
    raw_filters = request.args.get("filters") if kind == "tools" else None
    filters = (
        [item.strip() for item in raw_filters.split(",") if item.strip()]
        if raw_filters is not None
        else None
    )
    raw_connectors = (
        str(request.args.get("connectors") or "").strip().casefold()
        if kind == "tools"
        else ""
    )
    include_connectors = raw_connectors in {"1", "true", "yes"}
    scope = request.args.get("scope") if kind == "tasks" else None
    section = home.section(
        kind,
        cursor=request.args.get("cursor"),
        filters=filters,
        scope=scope,
        include_connectors=include_connectors,
    )
    if isinstance(section, ToolsList):
        render_operation_statuses(section.list, authenticated_user())

    response = make_response(responses.home_section(section))
    (channel, revision), = poll_revisions.items()
    response.headers["X-Lagniappe-Poll-Channel"] = channel
    response.headers["X-Lagniappe-Poll-Revision"] = revision
    return response


@internal.route("/activity")
@home_permission()
def activity() -> ResponseReturnValue:
    home = Entities.HOME(user=authenticated_user())
    return responses.activity(home.section("notes"))


@internal.route("/notifications")
@logged_in
def notifications() -> ResponseReturnValue:
    page = database_notifications.notifications_page(
        authenticated_user(),
        start_cursor=request.args.get("cursor"),
        limit=25,
    )
    notification_keys = [row.key for row in page]
    aggregate = database_notifications.repair_notification_aggregate(
        authenticated_user(),
    )

    try:
        state = cache.seed_notification_state(
            authenticated_user(),
            notification_keys=notification_keys,
            aggregate_loader=lambda _user: aggregate,
            repair=True,
        )
        responses.publish_notification_state(state)
    except Exception as error:
        exceptions.capture(error, context={"operation": "notification-state-repair"})
    target_keys = [row.get("target") for row in page if row.get("target")]
    loaded = Entities.fetch(
        *page,
        authenticated_user(),
        *target_keys,
        request=Fetch.direct(),
    )
    notifications = [
        entity for entity in loaded if isinstance(entity, Entities.NOTIFICATION)
    ]
    g.NO_CACHE = True
    return responses.notifications(
        notifications,
        aggregate=aggregate_counts(aggregate),
        cursor=page.next_cursor,
        can_message=collaboration.can_initiate_messages(authenticated_user()),
    )


@internal.route("/notifications", methods=["DELETE"])
@logged_in
def clear_notifications() -> ResponseReturnValue:
    notification_keys = database_notifications.notification_keys(authenticated_user())
    _cleared, state = notification_service.clear_ordinary_notifications_with_state(
        authenticated_user(), notification_keys
    )
    if state is not None:
        responses.publish_notification_state(state)

    return responses.ok()


@internal.route("/activity/notes", methods=["POST"])
@logged_in
def create_note() -> ResponseReturnValue:
    return create_scoped_note(
        authenticated_user(),
        scope="home",
        require_site_edit_for_everyone=True,
    )


@internal.route("/notes/<key>", methods=["PATCH"])
@logged_in
def update_note(key: str) -> ResponseReturnValue:
    actor = authenticated_user()
    note = Entities.fetch_one(key, request=Fetch.direct())
    if not isinstance(note, Entities.NOTE):
        return responses.not_found("Note not found")

    if not note.allowed(Action.EDIT, user=actor):
        abort(403)
    if (
        note.scope == "page"
        and not (getattr(actor, "is_admin", False) or getattr(actor, "is_owner", False))
        and note.parent is not None
        and not note.parent.allowed(Action.VIEW, user=actor)
    ):
        abort(403)

    payload = request.get_json(silent=True) if request.is_json else request.form
    if not isinstance(payload, dict) and not hasattr(payload, "get"):
        payload = {}

    raw_body = payload.get("body")
    body = raw_body.strip() if isinstance(raw_body, str) else ""
    has_photo = bool(note.properties.photo.value)
    if not body and not has_photo:
        return responses.error("Add a note before saving.")

    raw_visibility = payload.get("visibility")
    visibility = (
        raw_visibility.strip()
        if isinstance(raw_visibility, str) and raw_visibility.strip()
        else (note.visibility or "private")
    )
    if visibility not in NOTE_VISIBILITIES:
        return responses.error("Choose who can see this note.")
    if (
        note.scope == "home"
        and visibility == "everyone"
        and not Resource.SITE.allowed(Action.EDIT, user=actor)
    ):
        abort(403)

    note.body = body
    note.visibility = visibility
    Entities.save(note)

    surface = "page" if note.scope == "page" else "home"
    return responses.entity_response(
        responses.new_note(note, surface=surface),
        note,
    )


@internal.route("/activity/<key>", methods=["DELETE"])
@logged_in
def delete_activity(key: str) -> ResponseReturnValue:
    activity = Entities.fetch_one(key, request=Fetch.direct())
    if not isinstance(activity, (Entities.NOTE, Entities.NOTIFICATION)):
        return responses.not_found("Activity item not found")

    if activity.kind == "note" and not activity.allowed(
        Action.DELETE, user=current_user
    ) or (
        activity.kind == "notification"
        and activity.properties.parent.key != current_user.key
    ):
        abort(403)

    if activity.kind == "notification":
        if activity.notification_type != "ordinary":
            abort(403)
        if activity.key is None:
            return responses.not_found("Activity item not found")
        _deleted, state = notification_service.delete_ordinary_notification_with_state(
            authenticated_user(), activity.key
        )
        if state is not None:
            responses.publish_notification_state(state)
    else:
        Entities.delete(activity)

    return responses.ok()


WORKSPACE_PREFETCH_EAGERNESS = "moderate"


def workspace_speculation_rules(eagerness: str = WORKSPACE_PREFETCH_EAGERNESS) -> dict[str, object]:
    """Return a prefetch-only Speculation Rules document for authenticated workspace navigation."""
    return {
        "tag": "workspace-nav-prefetch",
        "prefetch": [
            {
                "where": {
                    "and": [
                        {
                            "or": [
                                {"href_matches": "/"},
                                {"href_matches": "/pages/*"},
                                {"href_matches": "/projects/*"},
                                {"href_matches": "/categories/*"},
                                {"href_matches": "/tasks/*"},
                                {"href_matches": "/forms/*"},
                                {"href_matches": "/users/index"},
                                {"href_matches": "/files/*"},
                                {"href_matches": "/tools/reports/*"},
                                {"href_matches": "/automations/*"},
                                {"href_matches": "/manual"},
                                {"href_matches": "/manual/*"},
                            ]
                        },
                        {"not": {"href_matches": "/l"}},
                        {"not": {"href_matches": "/l/*"}},
                        {"not": {"href_matches": "/api"}},
                        {"not": {"href_matches": "/api/*"}},
                        {"not": {"href_matches": "/oauth"}},
                        {"not": {"href_matches": "/oauth/*"}},
                        {"not": {"href_matches": "/users/logout"}},
                        {"not": {"href_matches": "/users/logout/*"}},
                        {"not": {"href_matches": "/users/login"}},
                        {"not": {"href_matches": "/users/login/*"}},
                        {"not": {"href_matches": "/users/agent-login"}},
                        {"not": {"href_matches": "/users/agent-login/*"}},
                        {"not": {"href_matches": "/files/download/*"}},
                        {"not": {"href_matches": "/files/preview/*"}},
                        {"not": {"href_matches": "/files/*/download"}},
                        {"not": {"href_matches": "/files/*/preview"}},
                        {"not": {"href_matches": "/files/*/artifact"}},
                        {"not": {"selector_matches": "[download]"}},
                        {"not": {"selector_matches": "[rel~=nofollow]"}},
                        {"not": {"selector_matches": "[target=_blank]"}},
                        {"not": {"selector_matches": "[data-no-prefetch]"}},
                    ]
                },
                "eagerness": eagerness,
            }
        ],
    }


@internal.route("/speculation-rules.json")
def speculation_rules() -> ResponseReturnValue:
    """Serve the static prefetch-only Speculation Rules ruleset."""
    response = make_response(
        json.dumps(workspace_speculation_rules(), separators=(",", ":")),
        200,
    )
    response.mimetype = "application/speculationrules+json"
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


@internal.route("/toggle-star/<key>", methods=["PATCH"])
@logged_in
def toggle_star(key: str) -> ResponseReturnValue:
    """Toggle starred status for an entity.

    Removing a stored key mutates only the authenticated user's own starred
    list, so it remains available when the target is inaccessible or missing.
    Adding a key still requires VIEW access to an existing entity.
    """
    stored_key = database_get.datastore_key(key)
    if stored_key in current_user.properties.starred.keys:
        current_user.properties.starred.delete_starred_keys([stored_key])
        starred = False
    else:
        entity = Entities.fetch_one(key, request=Fetch.direct())
        if entity is None:
            abort(404)
        if isinstance(entity, (Entities.TASK, Entities.FILE)):
            Entities.fetch(
                entity,
                request=Fetch.nested(
                    because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION,
                ),
            )
        if not entity.allowed(Action.VIEW, user=current_user):
            abort(403)
        starred = current_user.properties.starred.add(entity)

    current_user.save()

    return responses.json_response(
        {
            "starred": starred,
            "count": len(current_user.properties.starred.keys),
        }
    )
