"""Offline HTTP template tests for the polished permissions form and Back control."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import render_template_string
from flask_login import login_user

from lagniappe.web import app


pytestmark = pytest.mark.http


class _FakeAdminUser:
    email = "owner@example.test"
    name = "Owner"
    hash = "owner-hash"
    urlsafe_key = "owner-key"
    is_authenticated = True
    is_active = True
    is_anonymous = False
    is_public = False
    is_admin = True
    is_owner = True
    invalidate_cache = False

    def get_id(self) -> str:
        return self.email


def _render_permissions_macro(template: str, **context: object) -> str:
    with app.test_request_context("/users/index"):
        login_user(_FakeAdminUser())
        return render_template_string(template, **context)


def test_group_and_public_permissions_render_segmented_pills_and_remove_buttons():
    group = SimpleNamespace(
        urlsafe_key="group-key-1",
        fingerprint="fp-group-1",
        hash="group-hash-1",
        name="Johanna",
    )
    sections = {
        "models": {
            "title": "Models",
            "kind": "model",
            "levels": ["NONE", "VIEW", "EDIT", "DELETE", "CREATE"],
            "permission": {"id": "models", "level": "NONE"},
        },
        "categories": {
            "title": "Categories",
            "kind": "category",
            "levels": ["VIEW", "EDIT", "PUBLISH", "DELETE", "CREATE"],
            "select": {
                "id": "categories",
                "index": "category",
                "kind": "category",
                "placeholder": "add category access...",
            },
            "permissions": [
                {"id": "cat-1", "name": "Pettis", "level": "CREATE"},
            ],
        },
    }
    html = _render_permissions_macro(
        "{% from 'users/tools.html' import group_permissions %}{{ group_permissions(group, sections) }}",
        group=group,
        sections=sections,
    )

    assert "lp-permissions" in html
    assert "divide-y" not in html
    assert "lp-permissions-seg" in html
    assert 'value="NONE"' in html
    assert "<span>None</span>" in html
    assert 'value="CREATE"' in html
    assert "<span>Create</span>" in html
    assert 'data-role="remove-permission"' in html
    assert 'aria-label="Remove Pettis"' in html
    assert 'type="checkbox"' not in html

    public_sections = {
        "public": {
            "title": "Public Users Allowed",
            "kind": "default",
            "levels": ["FALSE", "TRUE"],
            "permission": {"id": "public", "level": "FALSE"},
        }
    }
    public_html = _render_permissions_macro(
        "{% from 'users/tools.html' import public_permissions %}{{ public_permissions(group, sections) }}",
        group=group,
        sections=public_sections,
    )
    assert 'value="FALSE"' in public_html
    assert "<span>Off</span>" in public_html
    assert 'value="TRUE"' in public_html
    assert "<span>On</span>" in public_html


def test_nested_panel_reset_control_uses_back_arrow():
    html = _render_permissions_macro(
        "{% import 'controls.html' as controls %}{{ controls.reset('Back to groups') }}"
    )
    assert 'lp-control="reset"' in html
    assert 'aria-label="Back to groups"' in html
    assert 'title="Back to groups"' in html
    assert 'data-icon="back"' in html
    assert 'data-icon="reset"' not in html


def test_general_permission_sections_include_default_models_kind_and_descriptors():
    from lagniappe.core.definitions import General

    models_cfg = General.MODELS.config({})
    forms_cfg = General.FORMS.config({})
    users_cfg = General.USERS.config({})

    assert models_cfg["kind"] == "default"
    assert models_cfg["description"] == "All categories, projects, pages, and tasks"
    assert forms_cfg["kind"] == "form"
    assert forms_cfg["description"] == "Form templates and field definitions"
    assert users_cfg["kind"] == "user"
    assert users_cfg["description"] == "All user accounts and user groups"

    html = _render_permissions_macro(
        "{% import 'users/permissions.html' as permissions %}{{ permissions.sections(sections) }}",
        sections={"models": models_cfg, "forms": forms_cfg, "users": users_cfg},
    )
    assert "All categories, projects, pages, and tasks" in html
    assert "Form templates and field definitions" in html
    assert "All user accounts and user groups" in html


def test_filter_conditions_render_segmented_pills_and_compact_range_symbols():
    from lagniappe.core.definitions.filters import (
        CompletedOptions,
        DateOptions,
        FieldType,
        StringOptions,
    )

    bool_field = SimpleNamespace(
        filter_key="completed",
        default="IS_TRUE",
        field_options=list(CompletedOptions),
    )
    string_field = SimpleNamespace(
        filter_key="name",
        default="SUBSTRING",
        field_options=list(StringOptions),
    )
    range_field = SimpleNamespace(
        filter_key="due_date",
        default="EQUALS",
        field_type=FieldType.TIMESTAMP,
        field_options=list(DateOptions),
    )

    bool_html = _render_permissions_macro(
        "{% from 'filters.html' import boolean_condition %}{{ boolean_condition(field) }}",
        field=bool_field,
    )
    assert "lp-filter-seg" in bool_html
    assert "<span>completed</span>" in bool_html
    assert "<span>in progress</span>" in bool_html

    string_html = _render_permissions_macro(
        "{% from 'filters.html' import string_condition %}{{ string_condition(field) }}",
        field=string_field,
    )
    assert "lp-filter-seg" in string_html
    assert "<span>contains</span>" in string_html
    assert "<span>matches</span>" in string_html

    range_html = _render_permissions_macro(
        "{% from 'filters.html' import range_condition %}{{ range_condition(field) }}",
        field=range_field,
    )
    assert "lp-filter-seg" in range_html
    assert 'title="is before"' in range_html
    assert 'aria-label="is before"' in range_html
    assert ">&lt;<" in range_html
    assert ">≤<" in range_html
    assert ">=<" in range_html
    assert ">&gt;<" in range_html
    assert ">≥<" in range_html
    assert ">Between<" in range_html
    assert 'title="is between"' in range_html


def _perm_http_key(kind: str, ident: int | str):
    from google.cloud.datastore import Key

    return Key(kind, ident, project="test-permissions-http")


def _perm_http_group(ident: int, name: str, group_hash: str):
    from google.cloud.datastore import Entity as DatastoreEntity
    from lagniappe.core.entities.group import UserGroup

    row = DatastoreEntity(_perm_http_key("models", f"grp-{ident}"))
    row.update({"type": "group", "name": name, "hash": group_hash})
    return UserGroup(row)


def _perm_http_user(
    ident: int,
    *,
    name: str = "Casey",
    email: str = "casey@example.com",
    is_owner: bool = False,
    is_admin: bool = False,
    groups=None,
):
    from datetime import UTC, datetime
    from google.cloud.datastore import Entity as DatastoreEntity
    from lagniappe.core.definitions import AI
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.user import User

    page_row = DatastoreEntity(_perm_http_key("instances", f"up-{ident}"))
    page_row.update(
        {"type": "page", "name": name, "hash": f"uphash{ident:04d}", "active": True}
    )
    user_row = DatastoreEntity(_perm_http_key("users", f"u-{ident}"))
    user_row.update(
        {
            "name": name,
            "email": email,
            "hash": f"uhash{ident:04d}",
            "active": True,
            "owner": is_owner,
            "admin": is_admin or is_owner,
            "public": False,
            "page": page_row.key,
            "ai_access": AI.CREATE.name,
            "last_login": datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
        }
    )
    user = User(user_row)
    user._testing = True
    user.properties.groups._value = list(groups or [])
    user.properties.permissions._value = {}
    belongs = [g.hash for g in (groups or []) if g.hash]
    user.properties.restrictions._state = {
        "version": user.properties.restrictions._session_version,
        "fingerprint": "fp",
        "value": [],
        "belongs_to": belongs,
        "pages_by_category": {},
        "can_initiate_messages": True,
        "search": [],
        "task": [],
        "form": [],
        "project": [],
        "models": [],
        "page": [],
        "users": [],
        "category": [],
        "user_assign": [],
        "category_edit": [],
        "user_message": [],
    }
    user.properties.restrictions._value = []
    page_row["user"] = user.key
    page = Page(page_row)
    page.properties.user._value = user
    user.properties.page._value = page
    return user, page


@pytest.mark.http
def test_entity_access_summary_hides_unrelated_groups_from_non_admins():
    from google.cloud.datastore import Entity as DatastoreEntity
    from lagniappe.core.entities.file import File
    from lagniappe.core.entities.page import Page
    from lagniappe.web import access_display

    g_ops = _perm_http_group(1, "Operations", "hash_ops")
    g_exec = _perm_http_group(2, "Executive Secret", "hash_exec")

    admin, _ = _perm_http_user(1, name="Admin", email="admin@example.com", is_admin=True)
    member, _ = _perm_http_user(
        2, name="Ops Member", email="ops@example.com", groups=[g_ops]
    )
    outsider, _ = _perm_http_user(3, name="Other", email="other@example.com", groups=[])

    page_row = DatastoreEntity(_perm_http_key("instances", "p-secret"))
    page_row.update(
        {
            "type": "page",
            "name": "Quarterly Plan",
            "hash": "pagehash9",
            "active": True,
            "restricted_to": ["hash_ops", "hash_exec"],
            "groups": [g_ops.key, g_exec.key],
        }
    )
    page = Page(page_row)
    page.properties.groups._value = [g_ops, g_exec]
    page.properties.form._value = None

    admin_summary = access_display.entity_access_summary(page, viewer=admin)
    assert admin_summary["restricted"] is True
    assert {g["name"] for g in admin_summary["sources"][0]["groups"]} == {
        "Operations",
        "Executive Secret",
    }

    member_summary = access_display.entity_access_summary(page, viewer=member)
    assert member_summary["restricted"] is True
    assert [g["name"] for g in member_summary["sources"][0]["groups"]] == ["Operations"]
    assert member_summary["sources"][0]["hidden_restriction"] is False

    outsider_summary = access_display.entity_access_summary(page, viewer=outsider)
    assert outsider_summary["restricted"] is True
    assert outsider_summary["sources"][0]["groups"] == []
    assert outsider_summary["sources"][0]["hidden_restriction"] is True

    # Inherited File summary reflects owner Page restrictions.
    file_row = DatastoreEntity(_perm_http_key("files", "f-secret"))
    file_row.update(
        {
            "type": "file",
            "name": "Budget.pdf",
            "hash": "filehash9",
            "active": True,
            "page": page.key,
        }
    )
    file_entity = File(file_row)
    file_entity.properties.page._value = page
    file_entity.properties.task._value = None
    file_summary = access_display.entity_access_summary(file_entity, viewer=member)
    assert file_summary["is_inherited"] is True
    assert file_summary["restricted"] is True
    assert [g["name"] for g in file_summary["sources"][0]["groups"]] == ["Operations"]


@pytest.mark.http
def test_group_permissions_partial_renders_lazy_members_and_restricted_items(
    monkeypatch, authenticated_http_client
):
    from bs4 import BeautifulSoup
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools import groups as group_tools
    from lagniappe.web import auth as web_auth

    admin, _ = _perm_http_user(
        30, name="Owner", email="owner@example.com", is_owner=True
    )
    group = _perm_http_group(30, "Field Team", "hash_field")
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (admin, group)
    )
    client = authenticated_http_client(admin)

    monkeypatch.setattr(Entities, "fetch_one", lambda *_a, **_k: group)
    monkeypatch.setattr(
        group_tools,
        "group_member_summary",
        lambda _g: {
            "total_count": 1,
            "members": [
                {
                    "name": "Sam",
                    "email": "sam@example.com",
                    "url": "/pages/sam",
                    "is_admin": False,
                }
            ],
        },
    )
    monkeypatch.setattr(
        group_tools,
        "group_restricted_items",
        lambda _g: [{"kind": "page", "name": "Pump Room", "url": "/pages/pump"}],
    )

    resp = client.get(f"/users/group-permissions/{group.urlsafe_key}")
    assert resp.status_code == 200
    soup = BeautifulSoup(resp.get_data(as_text=True), "html.parser")
    assert soup.select_one("[data-role='group-members']") is not None
    assert "Sam" in soup.select_one("[data-role='group-members']").get_text()
    assert soup.select_one("[data-role='group-restricted-items']") is not None
    assert (
        "Pump Room"
        in soup.select_one("[data-role='group-restricted-items']").get_text()
    )


@pytest.mark.http
def test_public_permissions_omits_entity_polling_when_unsaved_and_disables_hidden_sections(
    monkeypatch, authenticated_http_client
):
    from bs4 import BeautifulSoup
    from google.cloud.datastore import Entity as DatastoreEntity
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import utility as database_utility
    from lagniappe.web import auth as web_auth

    admin, _ = _perm_http_user(
        41, name="Owner", email="owner@example.com", is_owner=True
    )
    monkeypatch.setattr(
        web_auth, "_load_request_context", lambda *_a, **_kw: (admin, None)
    )
    client = authenticated_http_client(admin)

    monkeypatch.setattr(database_utility, "site_fingerprint", lambda *_a, **_k: None)
    raw_public = DatastoreEntity(_perm_http_key("public_group", 41))
    raw_public.update(
        {
            "name": "public",
            "kind": "public_group",
            "hash": "pubhash",
            "active": False,
            "permissions": {"public": "FALSE"},
        }
    )
    unsaved_public = Entities.PUBLIC_GROUP(raw_public)
    monkeypatch.setattr(
        Entities.PUBLIC_GROUP, "get", classmethod(lambda cls: unsaved_public)
    )

    resp = client.get("/users/public-permissions")
    assert resp.status_code == 200
    soup = BeautifulSoup(resp.get_data(as_text=True), "html.parser")
    form = soup.select_one("form[data-widget='PublicPermissions']")
    assert form is not None
    assert form.get("lp-entity") is None
    assert form.get("data-active") == "false"
    models_section = form.select_one("[data-section='models']")
    assert models_section is not None
    assert models_section.get("data-visible") == "false"
    assert all(inp.has_attr("disabled") for inp in models_section.select("input"))


@pytest.mark.http
def test_effective_permissions_uses_disclosure_chevron_and_kind_colored_chips(
    monkeypatch, authenticated_http_client
):
    from bs4 import BeautifulSoup
    from lagniappe.web import access_display

    member, page = _perm_http_user(
        52, name="Volunteer", email="volunteer@example.com", groups=[]
    )
    app = authenticated_http_client(member).application
    monkeypatch.setattr(
        member.properties.permissions,
        "permissions_form",
        lambda: {
            "sections": {
                "models": {
                    "title": "Models",
                    "kind": "default",
                    "permission": {"level": "NONE"},
                },
                "forms": {
                    "title": "Forms",
                    "kind": "form",
                    "permission": {"level": "VIEW"},
                },
                "users": {
                    "title": "Users",
                    "kind": "user",
                    "permission": {"level": "NONE"},
                },
                "categories": {
                    "title": "Categories",
                    "kind": "category",
                    "permissions": [
                        {"label": "Adoptable Pets", "level": "VIEW"},
                    ],
                },
                "groups": {
                    "title": "User Groups",
                    "kind": "group",
                    "permissions": [
                        {"label": "Reviewers", "level": "ASSIGN"},
                    ],
                },
            }
        },
    )

    summary = access_display.user_effective_permissions(member)
    assert [g["kind"] for g in summary["general"]] == ["default", "form", "user"]
    assert [g["active"] for g in summary["general"]] == [False, True, False]
    assert [s["kind"] for s in summary["specific"]] == ["category", "group"]

    with app.test_request_context("/"):
        macro = app.jinja_env.get_template("pages/info.html").module.user_settings
        html = macro(
            page,
            is_own_page=True,
            is_admin_viewer=False,
            is_owner_viewer=False,
            is_owner_page=False,
            view_permissions=False,
        )

    soup = BeautifulSoup(html, "html.parser")
    details = soup.select_one("details[data-role='effective-permissions']")
    assert details is not None
    assert "group" in (details.get("class") or [])
    assert details.select_one("summary [data-icon='down']") is not None
    assert details.select(".rounded-full:not([aria-hidden='true'])") == []

    forms_chip = details.select_one("[data-kind='form'].lp-badge")
    assert forms_chip is not None
    assert "Forms:" in forms_chip.get_text()
    assert "View" in forms_chip.get_text()
    assert forms_chip.select_one("[data-icon='form']") is not None

    category_chip = details.select_one("[data-kind='category'].lp-badge")
    assert category_chip is not None
    assert "Adoptable Pets" in category_chip.get_text()
    assert category_chip.select_one("[data-icon='category']") is not None

    group_chip = details.select_one("[data-kind='group'].lp-badge")
    assert group_chip is not None
    assert "Reviewers" in group_chip.get_text()
    assert group_chip.select_one("[data-icon='group']") is not None


# @template pages/restrictions.html::restrict_access
# @template forms/restrictions.html::restrict_access
# @template forms/access_restrictions.html::fields
def test_restrict_access_cards_align_header_and_avoid_empty_list_or_double_label_gaps():
    from bs4 import BeautifulSoup

    group = SimpleNamespace(urlsafe_key="grp-1", name="Reviewers")
    empty_entity = SimpleNamespace(
        urlsafe_key="entity-empty",
        groups=[],
        properties=SimpleNamespace(restricted_to=SimpleNamespace(stored=[])),
    )
    populated_entity = SimpleNamespace(
        urlsafe_key="entity-pop",
        groups=[group],
        properties=SimpleNamespace(restricted_to=SimpleNamespace(stored=["h1"])),
    )

    page_html = _render_permissions_macro(
        "{% from 'pages/restrictions.html' import restrict_access %}{{ restrict_access(entity) }}",
        entity=empty_entity,
    )
    page_soup = BeautifulSoup(page_html, "html.parser")
    page_card = page_soup.select_one("[data-role='restrict-access']")
    assert page_card is not None

    header = page_card.find("div", recursive=False)
    assert header is not None
    header_classes = set(header.get("class") or [])
    assert {"flex", "items-center"}.issubset(header_classes)
    assert "flow-root" not in header_classes
    header_icon = header.select_one("[data-icon='group']")
    assert header_icon is not None
    assert "float-left" not in (header_icon.get("class") or [])

    group_input = page_card.select_one("[data-role='restrict-group-input']")
    assert group_input is not None
    group_label = group_input.find_parent("label")
    assert group_label is not None
    assert "gap-1" not in (group_label.get("class") or [])

    empty_list = page_card.select_one("ul[data-role='restricted-group-list']")
    assert empty_list is not None
    assert "empty:hidden" in (empty_list.get("class") or [])
    assert list(empty_list.contents) == []

    populated_html = _render_permissions_macro(
        "{% from 'pages/restrictions.html' import restrict_access %}{{ restrict_access(entity) }}",
        entity=populated_entity,
    )
    populated_list = BeautifulSoup(populated_html, "html.parser").select_one(
        "ul[data-role='restricted-group-list']"
    )
    assert populated_list is not None
    assert [child.name for child in populated_list.contents] == ["li"]

    form_html = _render_permissions_macro(
        "{% from 'forms/restrictions.html' import restrict_access %}{{ restrict_access(entity) }}",
        entity=empty_entity,
    )
    form_soup = BeautifulSoup(form_html, "html.parser")
    form_card = form_soup.select_one("form[data-role='restrict-access']")
    assert form_card is not None
    form_classes = set(form_card.get("class") or [])
    assert "gap-4" in form_classes
    assert "gap-6" not in form_classes
    form_empty_list = form_card.select_one("ul[data-role='restricted-group-list']")
    assert form_empty_list is not None
    assert list(form_empty_list.contents) == []
    assert form_card.select_one("[data-role='access-summary']") is None

    populated_form_html = _render_permissions_macro(
        "{% from 'forms/restrictions.html' import restrict_access %}{{ restrict_access(entity) }}",
        entity=populated_entity,
    )
    populated_form_soup = BeautifulSoup(populated_form_html, "html.parser")
    assert populated_form_soup.select_one("[data-role='access-summary']") is None
