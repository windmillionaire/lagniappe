"""Signed-in, source-backed application reference pages."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

from flask import Blueprint, abort, render_template
from flask_login import current_user

from lagniappe import CONFIG
from lagniappe.reference import get_topic, grouped_topics
from lagniappe.web.auth import logged_in

help_pages = Blueprint("help", __name__)


_EXTERNAL_API_HELP_TOPICS = frozenset(
    {"ai_tools", "external_ai", "external_connectors", "html_artifacts"}
)


def _visible_help_groups():
    groups = grouped_topics()
    visible = []
    is_admin = bool(getattr(current_user, "is_admin", False))
    ai_enabled = bool(getattr(CONFIG, "AI_ENABLED", False))
    external_ai_enabled = bool(getattr(CONFIG, "EXTERNAL_AI_ENABLED", False))
    for category_id, title, description, items in groups:
        if category_id == "site_administration" and not is_admin:
            continue
        if category_id == "ai_and_automation":
            if not ai_enabled and not external_ai_enabled:
                continue
            if not ai_enabled:
                items = [
                    topic for topic in items if topic.id in _EXTERNAL_API_HELP_TOPICS
                ]
                if not items:
                    continue
        visible.append((category_id, title, description, items))
    return visible


@help_pages.route("/")
@logged_in
def index() -> ResponseReturnValue:
    return render_template("help/index.html", groups=_visible_help_groups())


@help_pages.route("/<topic_id>")
@logged_in
def article(topic_id: str) -> ResponseReturnValue:
    try:
        topic = get_topic(topic_id)
    except KeyError:
        abort(404)
    return render_template("help/page.html", topic=topic)
