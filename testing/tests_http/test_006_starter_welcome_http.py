"""HTTP contract tests for the Home Starter Workspace card and dismissal route."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lagniappe.core.definitions import AI
from lagniappe.core.tools.site import starter_templates
from lagniappe.web import app
from lagniappe.web.routes.home import main as home_routes

pytestmark = pytest.mark.http


def _fake_user(*, is_owner: bool, ai_create: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        is_authenticated=True,
        is_active=True,
        is_anonymous=False,
        is_public=False,
        is_owner=is_owner,
        is_admin=is_owner,
        hash="ownerhash123" if is_owner else "memberhash456",
        name="Owner" if is_owner else "Member",
        email="owner@example.test" if is_owner else "member@example.test",
        allow_auto_execute=False,
        page=SimpleNamespace(urlsafe_key="page-key-1"),
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(category_edit_restrictions=True),
        ),
        access=lambda level: ai_create and level in {AI.ASK, AI.CREATE},
        has_permission=lambda *a, **k: True,
        authorization_fingerprint="fp-1",
    )


def test_dismiss_starter_welcome_requires_authenticated_owner(monkeypatch):
    # Unauthenticated request is rejected.
    with app.test_client() as client:
        unauth = client.post("/l/starter-welcome/dismiss")
        assert unauth.status_code in {302, 400, 401, 403}

    dismiss_mock = Mock(return_value=True)
    monkeypatch.setattr(starter_templates, "dismiss_starter_welcome", dismiss_mock)
    monkeypatch.setattr(app, "config", {**app.config, "WTF_CSRF_ENABLED": False})

    from lagniappe.web import auth as web_auth

    # Non-owner gets 403.
    member = _fake_user(is_owner=False)
    monkeypatch.setattr(web_auth, "_load_request_context", lambda **kw: (member, None))
    monkeypatch.setattr(home_routes, "authenticated_user", lambda: member)
    with app.test_client() as client:
        forbidden = client.post("/l/starter-welcome/dismiss")
        assert forbidden.status_code == 403
        dismiss_mock.assert_not_called()

    # Owner gets 200 and triggers dismissal.
    owner = _fake_user(is_owner=True)
    monkeypatch.setattr(web_auth, "_load_request_context", lambda **kw: (owner, None))
    monkeypatch.setattr(home_routes, "authenticated_user", lambda: owner)
    with app.test_client() as client:
        ok = client.post("/l/starter-welcome/dismiss")
        assert ok.status_code == 200
        dismiss_mock.assert_called_once_with(owner)


@pytest.mark.parametrize("ai_enabled", [True, False])
def test_starter_welcome_template_renders_links_and_conditional_ai_controls(ai_enabled):
    from flask import render_template_string

    starter_context = {
        "links": [
            {
                "slug": "movies",
                "name": "Movies",
                "kind": "category",
                "url": "/categories/cat-movies",
                "blurb": "Category with a default Page form.",
            },
            {
                "slug": "vehicles",
                "name": "Vehicles",
                "kind": "category",
                "url": "/categories/cat-vehicles",
                "blurb": "Category for your vehicles.",
            },
            {
                "slug": "vehicle-maintenance",
                "name": "Vehicle Maintenance",
                "kind": "project",
                "url": "/projects/proj-vm",
                "blurb": "Project with model tasks.",
            },
            {
                "slug": "housecleaning",
                "name": "Housecleaning",
                "kind": "project",
                "url": "/projects/proj-hc",
                "blurb": "Lightweight project.",
            },
        ],
        "ai_enabled": ai_enabled,
        "plan_suggestions": (
            [
                {"label": "Add my car to Vehicles", "prompt": "Add my car: "},
                {"label": "Add a favorite movie", "prompt": "Add a movie: "},
            ]
            if ai_enabled
            else []
        ),
        "automation_key": "auto-key-1" if ai_enabled else None,
        "automation_name": "What would you like to keep track of?" if ai_enabled else None,
    }

    with app.test_request_context("/"):
        html = render_template_string(
            "{% import 'home/starter.html' as starter %}{{ starter.welcome(ctx) }}",
            ctx=starter_context,
        )

    assert 'data-role="starter-welcome"' in html
    assert 'href="/categories/cat-movies"' in html
    assert 'href="/projects/proj-vm"' in html
    assert 'data-role="dismiss-starter-welcome"' in html
    if ai_enabled:
        assert 'data-role="starter-ai-suggestions"' in html
        assert 'data-role="starter-plan-prompt"' in html
        assert 'data-role="starter-open-automation"' in html
        assert "What would you like to keep track of?" in html
        assert 'data-role="starter-manual-tip"' not in html
    else:
        assert 'data-role="starter-ai-suggestions"' not in html
        assert 'data-role="starter-manual-tip"' in html
