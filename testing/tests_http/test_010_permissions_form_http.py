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
