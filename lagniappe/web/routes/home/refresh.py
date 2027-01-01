"""Batched collection refresh with cached-fingerprint comparisons."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

from flask import g, get_template_attribute, request

from lagniappe.core import exceptions
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.polling.refresh import (
    FINGERPRINTED_INDEXES,
    MAX_REFRESH_ROWS,
    RefreshFallback,
    load_refresh_collection,
    load_refresh_view,
    resolve_refresh_delta,
)
from lagniappe.web import responses
from lagniappe.web.auth import _is_local_identifier, authenticated_user, logged_in

from . import internal


MAX_REFRESH_TARGETS = 32


def _fallback(target):
    target_id = target.get("id") if isinstance(target, dict) else None
    return {"id": target_id, "fallback": True}


def _render_upserts(collection, entities):
    if collection.kind == "page-tasks":
        render = get_template_attribute("pages/tasks.html", "task")
        return [
            {
                "key": entity.urlsafe_key,
                "html": render(entity, collection.parent).strip(),
            }
            for entity in entities
        ]

    from lagniappe.web.table_renderer import render_table_rows_batch

    targets = [
        entity.user if collection.kind == "user-index" else entity
        for entity in entities
    ]
    rendered = render_table_rows_batch(targets, collection.parent)
    return [
        {"key": entity.urlsafe_key, "html": html}
        for entity, html in zip(entities, rendered, strict=True)
    ]


def _render_empty(collection, order):
    if order:
        return None
    if collection.kind == "page-tasks":
        render = get_template_attribute("pages/tasks.html", "task_empty")
        return render(collection.parent).strip()
    render = get_template_attribute("table.html", "empty_row_index")
    return render(collection.parent).strip()


def _refresh_target(view, target, refresh_view):
    collection = load_refresh_collection(view, target, authenticated_user(), refresh_view)
    delta = resolve_refresh_delta(
        collection, target.get("rows"), authenticated_user(),
        reauthorize=refresh_view.reauthorize,
    )
    return {
        "id": target["id"],
        "fallback": False,
        "upsert": _render_upserts(collection, delta.upsert),
        "remove": list(delta.remove),
        "order": list(delta.order),
        "empty": _render_empty(collection, delta.order),
    }


def _refresh_context():
    """Share bounded refresh view entity and revision keys with session auth."""
    payload = request.get_json(silent=True) or {}
    view = payload.get("view") if isinstance(payload, dict) else None
    targets = payload.get("targets") if isinstance(payload, dict) else None
    if not isinstance(view, dict):
        return {}

    context: dict[str, object] = {}
    key = view.get("key")
    paths: list[str] = []
    if isinstance(key, str) and key:
        if _is_local_identifier(key):
            context["context_entity_keys"] = (key,)
            if isinstance(targets, list) and any(
                isinstance(target, dict) and target.get("id") == "tasks"
                for target in targets
            ):
                paths.append("/tasks/index")
    else:
        view_index = view.get("index")
        if isinstance(view_index, str) and view_index in FINGERPRINTED_INDEXES:
            paths.append(f"/{view_index}/index")

    if paths:
        context["context_keys"] = tuple(
            set(database_utility.site_fingerprint_keys(paths).values())
        )
    return context


@internal.route("/refresh", methods=["POST"])
@logged_in(context=_refresh_context)
def refresh() -> ResponseReturnValue:
    """Return permission-checked row deltas for supported mounted collections."""
    payload = request.get_json(silent=True) or {}
    view = payload.get("view")
    targets = payload.get("targets")
    if (
        not isinstance(view, dict)
        or not isinstance(targets, list)
        or len(targets) > MAX_REFRESH_TARGETS
    ):
        return responses.error("Invalid refresh targets.")

    view_key = view.get("key")
    if isinstance(view_key, str) and view_key and not _is_local_identifier(view_key):
        return responses.json_response(
            {"targets": [_fallback(target) for target in targets]}
        )

    try:
        refresh_view = load_refresh_view(
            view,
            authenticated_user(),
            context_entities=g.get("request_context_entities"),
            context_records=g.get("request_context_records"),
        )
    except RefreshFallback:
        return responses.json_response(
            {"targets": [_fallback(target) for target in targets]}
        )
    except Exception as error:
        exceptions.capture(error, context={"operation": "refresh-view"})
        return responses.json_response(
            {"targets": [_fallback(target) for target in targets]}
        )

    # Form tables use full fragments; their rows cannot change independently
    # of the Forms collection revision.
    if view.get("index") == "forms" and refresh_view.matches(view):
        return responses.json_response(
            {"fingerprint": refresh_view.fingerprint,
             "authorization": refresh_view.authorization,
             "collection_revision": refresh_view.collection_revision, "targets": []}
        )

    refreshed = []
    for target in targets:
        try:
            if not isinstance(target, dict) or not isinstance(target.get("id"), str):
                raise RefreshFallback("Invalid refresh target identity")
            rows = target.get("rows")
            if isinstance(rows, list) and len(rows) > MAX_REFRESH_ROWS:
                raise RefreshFallback("Refresh row limit exceeded")
            refreshed.append(_refresh_target(view, target, refresh_view))
        except RefreshFallback:
            refreshed.append(_fallback(target))
        except Exception as error:
            exceptions.capture(
                error,
                context={
                    "operation": "refresh-target",
                    "component": (
                        target.get("id") if isinstance(target, dict) else None
                    ),
                },
            )
            refreshed.append(_fallback(target))

    return responses.json_response(
        {"fingerprint": refresh_view.fingerprint,
         "authorization": refresh_view.authorization,
         "collection_revision": refresh_view.collection_revision, "targets": refreshed}
    )
