#!/usr/bin/env python3
"""Idempotent seeder for Lagniappe UI review personas and fixtures.

Targets the configured local development environment (`FLASK_ENV=development`).
Defaults to `--dry-run` so nothing is written until explicitly passed `--apply` or `--cleanup`.

Usage:
    venv/bin/python testing/site_review/tools/seed_review_fixtures.py --dry-run
    venv/bin/python testing/site_review/tools/seed_review_fixtures.py --apply
    venv/bin/python testing/site_review/tools/seed_review_fixtures.py --cleanup
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import sys
from typing import Any


REVIEW_ROOT = Path(__file__).resolve().parent.parent
APP_ROOT = REVIEW_ROOT.parent.parent
PERSONAS_PATH = REVIEW_ROOT / "personas.json"
DEFAULT_FIXTURES_PATH = APP_ROOT / "reports" / "site-review" / "fixtures.json"

PREFIX = "[Review] "
REVIEW_EMAIL_PREFIX = "review-"
REVIEW_EMAIL_DOMAIN = "@example.com"


def _opts(*labels: str) -> list[dict[str, str]]:
    return [{"label": label, "value": label} for label in labels]


PAGE_ALL_FIELDS_SCHEMA: list[dict[str, Any]] = [
    {"id": "rev-text", "type": "input", "input": "text", "title": "Short Text", "placeholder": "Enter text..."},
    {"id": "rev-tel", "type": "input", "input": "tel", "title": "Phone Number", "placeholder": "(555) 123-4567"},
    {"id": "rev-num", "type": "input", "input": "number", "title": "Quantity", "placeholder": "0"},
    {"id": "rev-email", "type": "input", "input": "email", "title": "Contact Email", "placeholder": "name@example.com"},
    {"id": "rev-date", "type": "input", "input": "date", "title": "Effective Date"},
    {"id": "rev-time", "type": "input", "input": "time", "title": "Check-in Time"},
    {"id": "rev-link-out", "type": "link", "location": "out", "title": "External Website"},
    {"id": "rev-link-in", "type": "link", "location": "in", "title": "Related Internal Page"},
    {"id": "rev-location", "type": "location", "title": "Site Address", "placeholder": "123 Main St"},
    {"id": "rev-textarea", "type": "textarea", "title": "Detailed Notes", "placeholder": "Write notes..."},
    {"id": "rev-bookmark", "type": "bookmark", "title": "Quick Reference"},
    {"id": "rev-checkbox", "type": "checkbox", "title": "Requires Follow-Up"},
    {
        "id": "rev-conditional",
        "type": "input",
        "input": "text",
        "title": "Follow-Up Reason (Conditional)",
        "visibility": [
            {"id": "rev-checkbox", "type": "checkbox", "checked": True, "name": "Requires Follow-Up"}
        ],
    },
    {
        "id": "rev-radio",
        "type": "radio",
        "title": "Priority Tier",
        "options": _opts("Low", "Standard", "Urgent"),
    },
    {
        "id": "rev-select-single",
        "type": "select",
        "title": "Region",
        "placeholder": "Select region...",
        "options": _opts("North", "South", "East", "West"),
    },
    {
        "id": "rev-select-multi",
        "type": "select",
        "title": "Tags",
        "placeholder": "Choose tags...",
        "multiple": True,
        "options": _opts("Verified", "Needs Review", "Public Ready", "Archived"),
    },
    {
        "id": "rev-table",
        "type": "table",
        "title": "Line Items",
        "columns": [
            {"id": "rev-col-item", "type": "input", "input": "text", "title": "Item"},
            {"id": "rev-col-qty", "type": "input", "input": "number", "title": "Qty"},
            {"id": "rev-col-date", "type": "input", "input": "date", "title": "Date"},
            {"id": "rev-col-ok", "type": "checkbox", "title": "Checked"},
        ],
    },
]


TASK_ALL_FIELDS_SCHEMA: list[dict[str, Any]] = [
    {"id": "revt-text", "type": "input", "input": "text", "title": "Inspector Name", "placeholder": "Full name"},
    {"id": "revt-num", "type": "input", "input": "number", "title": "Reading Value", "placeholder": "0"},
    {"id": "revt-date", "type": "input", "input": "date", "title": "Inspection Date"},
    {"id": "revt-time", "type": "input", "input": "time", "title": "Inspection Time"},
    {"id": "revt-link", "type": "link", "location": "out", "title": "Reference Link"},
    {"id": "revt-loc", "type": "location", "title": "Location"},
    {"id": "revt-notes", "type": "textarea", "title": "Observations", "placeholder": "Enter observations..."},
    {"id": "revt-flag", "type": "checkbox", "title": "Escalation Needed"},
    {
        "id": "revt-escalation-note",
        "type": "input",
        "input": "text",
        "title": "Escalation Summary",
        "visibility": [
            {"id": "revt-flag", "type": "checkbox", "checked": True, "name": "Escalation Needed"}
        ],
    },
    {
        "id": "revt-status",
        "type": "status",
        "title": "Inspection Status",
        "status": [
            {
                "id": "revt-flag",
                "type": "checkbox",
                "checked": True,
                "name": "Escalation Needed",
                "text": "Escalation Required",
            }
        ],
    },
    {"id": "revt-radio", "type": "radio", "title": "Pass / Fail", "options": _opts("Pass", "Needs Attention", "Fail")},
    {
        "id": "revt-select",
        "type": "select",
        "title": "Checklist Category",
        "options": _opts("Safety", "Quality", "Operations"),
    },
    {"id": "revt-todo", "type": "todo", "title": "Step Checklist"},
    {
        "id": "revt-table",
        "type": "table",
        "title": "Measurements",
        "columns": [
            {"id": "revt-col-metric", "type": "input", "input": "text", "title": "Metric"},
            {"id": "revt-col-val", "type": "input", "input": "number", "title": "Value"},
            {"id": "revt-col-pass", "type": "checkbox", "title": "Pass"},
        ],
    },
    {"id": "revt-html", "type": "html", "title": "Standard Operating Procedure"},
    {"id": "revt-sig", "type": "signature", "title": "Sign-Off Signature"},
]


def load_personas() -> dict[str, Any]:
    return json.loads(PERSONAS_PATH.read_text(encoding="utf-8"))


def iso_day(offset_days: int = 0) -> str:
    return (datetime.now(UTC) + timedelta(days=offset_days)).strftime("%Y-%m-%d")


def print_dry_run_plan(
    personas_cfg: dict[str, Any], fixtures_path: Path = DEFAULT_FIXTURES_PATH
) -> None:
    print("=== Lagniappe UI Review Seeder — DRY RUN (no writes) ===")
    print(f"Target app root : {APP_ROOT}")
    print(f"Environment     : FLASK_ENV={os.environ.get('FLASK_ENV', 'development')}")
    print("\n1. Review Users (managed_by_seeder=True):")
    for p in personas_cfg["personas"]:
        if p.get("managed_by_seeder"):
            print(
                f"   - {p['name']} <{p['email']}> "
                f"perms={p['permissions']} ai={p['ai_access']} admin={p['is_admin']}"
            )
    print("   - Existing Owner account (read-only lookup via CONFIG.ADMIN_EMAIL)")

    print("\n2. User Group:")
    print(f"   - {PREFIX}Staff Group")

    print("\n3. Forms (100% of Builder component types):")
    print(f"   - {PREFIX}All Field Types (Page) [{len(PAGE_ALL_FIELDS_SCHEMA)} fields]")
    print(f"   - {PREFIX}All Field Types (Task) [{len(TASK_ALL_FIELDS_SCHEMA)} fields]")

    print("\n4. Category & Pages:")
    print(f"   - Category : {PREFIX}UI Audit Category (attached to Page form)")
    print(f"   - Page 1   : {PREFIX}Page — All Fields Populated")
    print(f"   - Page 2   : {PREFIX}Page — Empty & Long Title Wrapping Test for Mobile and Desktop Headers")
    print(f"   - Page 3   : {PREFIX}Public Page (published)")
    print(f"   - Page 4   : {PREFIX}Disposable Page (Safe to Delete)")

    print("\n5. Project, Model Tasks & Multi-State Tasks:")
    print(f"   - Project      : {PREFIX}UI Audit Project")
    print(f"   - Model Task 1 : {PREFIX}Model Task — With Form")
    print(f"   - Model Task 2 : {PREFIX}Model Task — Plain")
    print("   - Tasks        : 8 tasks (Overdue+Populated Form, Due Today+Assigned Creator, Upcoming,")
    print("                    Undated Long-Title Wrap Test, Completed, Empty Form, Personal Editor, Disposable)")
    print(f"\n6. Output Manifest: {fixtures_path}")
    print("\nRun with --apply to create/update these records, or --cleanup to remove them.")


def bootstrap_lagniappe():
    os.environ.setdefault("FLASK_ENV", "development")
    if str(APP_ROOT) not in sys.path:
        sys.path.insert(0, str(APP_ROOT))
    from runner.gcloud import activate_repository_gcloud  # type: ignore[import-not-found]

    activate_repository_gcloud(
        ensure_adc=True,
        allow_runtime_adc=True,
        allow_adc_login=False,
    )
    from lagniappe import CONFIG  # type: ignore[import-not-found]
    from lagniappe.core.definitions import Fetch, FetchReason  # type: ignore[import-not-found]
    from lagniappe.core.entities import Entities  # type: ignore[import-not-found]
    from lagniappe.core.tools.database import get as db_get  # type: ignore[import-not-found]
    from lagniappe.web import app  # type: ignore[import-not-found]

    return app, CONFIG, Entities, Fetch, FetchReason, db_get


_KIND_SPECS: dict[str, tuple[str, str]] = {
    "TASK": ("instances", "task"),
    "MODEL_TASK": ("models", "model"),
    "FILE": ("files", "file"),
    "PAGE": ("instances", "page"),
    "CATEGORY": ("models", "category"),
    "PROJECT": ("models", "project"),
    "FORM": ("models", "form"),
    "USER_GROUP": ("models", "group"),
}


def _iter_raw_by_kind(kind_attr: str) -> list[Any]:
    from lagniappe.core.tools.database.core import KINDS  # type: ignore[import-not-found]
    from lagniappe.core.tools.database.filter import Filter, Query  # type: ignore[import-not-found]

    kind_name, entity_type = _KIND_SPECS[kind_attr]
    datastore_kind = getattr(KINDS, kind_name)
    return list(
        Query(datastore_kind)
        .filter(Filter().eq("type", entity_type))
        .fetch_iter()
    )


def find_by_name(entities_cls: Any, kind_attr: str, name: str) -> Any | None:
    """Idempotent lookup by exact name using the canonical entity registry."""
    from lagniappe.core.definitions import Fetch  # type: ignore[import-not-found]

    for raw in _iter_raw_by_kind(kind_attr):
        if raw.get("name") == name:
            return entities_cls.fetch_one(raw.key, request=Fetch.direct())
    return None


def apply_seed(
    personas_cfg: dict[str, Any], fixtures_path: Path = DEFAULT_FIXTURES_PATH
) -> int:
    app, CONFIG, Entities, Fetch, FetchReason, db_get = bootstrap_lagniappe()
    base_url = personas_cfg.get("base_url_local", "http://127.0.0.1:5050").rstrip("/")

    with app.app_context():
        print(f"Connected to Lagniappe (ADMIN_EMAIL={CONFIG.ADMIN_EMAIL})")

        # 1. Users
        user_entities: dict[str, Any] = {}
        for p in personas_cfg["personas"]:
            if not p.get("managed_by_seeder"):
                continue
            email = p["email"]
            existing_raw = db_get.user(email)
            if existing_raw:
                user = Entities.fetch_one(
                    existing_raw,
                    request=Fetch.nested(because=FetchReason.USER_SAVE_REQUIREMENTS),
                )
            else:
                user = Entities.USER.create(
                    {
                        "name": p["name"],
                        "email": email,
                        "ai_access": p["ai_access"],
                        "admin": bool(p["is_admin"]),
                        "test_user": True,
                    }
                )
            user.name = p["name"]
            user.ai_access = p["ai_access"]
            user.is_admin = bool(p["is_admin"])
            user.is_test_user = True
            if not user.is_admin:
                user.properties.permissions.create(dict(p["permissions"]))
            user.save()
            user_entities[p["id"]] = user
            print(f"  [user] {p['id']}: {email} -> /pages/{user.page.urlsafe_key}")

        owner_raw = db_get.user(CONFIG.ADMIN_EMAIL) if CONFIG.ADMIN_EMAIL else None
        owner_entity = (
            Entities.fetch_one(
                owner_raw,
                request=Fetch.nested(because=FetchReason.USER_SAVE_REQUIREMENTS),
            )
            if owner_raw
            else None
        )

        # 2. User Group
        group_name = f"{PREFIX}Staff Group"
        staff_group = find_by_name(Entities, "USER_GROUP", group_name)
        if not staff_group:
            staff_group = Entities.USER_GROUP.create(group_name)
            staff_group.save()
        print(f"  [group] {group_name} ({staff_group.urlsafe_key})")

        # 3. Forms
        page_form_name = f"{PREFIX}All Field Types (Page)"
        page_form = find_by_name(Entities, "FORM", page_form_name)
        if not page_form:
            page_form = Entities.FORM.create(
                {"name": page_form_name, "form-type": "page", "schema": PAGE_ALL_FIELDS_SCHEMA}
            )
            page_form.save()
        elif page_form.schema != PAGE_ALL_FIELDS_SCHEMA:
            page_form.set_schema(PAGE_ALL_FIELDS_SCHEMA)
            page_form.save()
        print(f"  [form] page: /forms/{page_form.urlsafe_key}")

        task_form_name = f"{PREFIX}All Field Types (Task)"
        task_form = find_by_name(Entities, "FORM", task_form_name)
        if not task_form:
            task_form = Entities.FORM.create(
                {"name": task_form_name, "form-type": "task", "schema": TASK_ALL_FIELDS_SCHEMA}
            )
            task_form.save()
        elif task_form.schema != TASK_ALL_FIELDS_SCHEMA:
            task_form.set_schema(TASK_ALL_FIELDS_SCHEMA)
            task_form.save()
        print(f"  [form] task: /forms/{task_form.urlsafe_key}")

        # 3. Category
        cat_name = f"{PREFIX}UI Audit Category"
        category = find_by_name(Entities, "CATEGORY", cat_name)
        if not category:
            category = Entities.CATEGORY.create({"name": cat_name, "form": page_form})
            category.save()
        print(f"  [category] /categories/{category.urlsafe_key}")

        # 4. Pages
        empty_page_name = f"{PREFIX}Page — Empty & Long Title Wrapping Test for Mobile and Desktop Headers"
        empty_page = find_by_name(Entities, "PAGE", empty_page_name)
        if not empty_page:
            empty_page = Entities.PAGE.create(
                {
                    "name": empty_page_name,
                    "description": "Empty form fields and long page title to test empty read states and header wrapping.",
                    "model": category,
                    "form": page_form,
                    "submission": None,
                }
            )
            empty_page.save()

        pop_page_name = f"{PREFIX}Page — All Fields Populated"
        pop_page = find_by_name(Entities, "PAGE", pop_page_name)
        empty_link_details = {
            k: v for k, v in empty_page.details.items() if k != "parent" and v
        }
        desired_pop_submission = {
            "rev-text": "Lagniappe UI Consistency Benchmark",
            "rev-tel": "(504) 555-0199",
            "rev-num": "42",
            "rev-email": "audit@example.com",
            "rev-date": iso_day(0),
            "rev-time": "09:30",
            "rev-link-out": {"url": "https://example.com/lagniappe", "title": "Reference Spec"},
            "rev-link-in": empty_link_details,
            "rev-location": {"address": "700 Royal St, New Orleans, LA", "name": "700 Royal St, New Orleans, LA"},
            "rev-textarea": "Multi-line description to verify paragraph wrapping, line-height, and read-vs-edit spacing on desktop and mobile.",
            "rev-bookmark": {"url": "https://example.com/lagniappe", "title": "Review Bookmark"},
            "rev-checkbox": True,
            "rev-conditional": "Verify conditional visibility field renders cleanly when checkbox is checked.",
            "rev-radio": "Standard",
            "rev-select-single": "South",
            "rev-select-multi": ["Verified", "Public Ready"],
            "rev-table": [
                {"rev-col-item": "Header alignment", "rev-col-qty": "1", "rev-col-date": iso_day(0), "rev-col-ok": True},
                {"rev-col-item": "Mobile tap targets", "rev-col-qty": "36", "rev-col-date": iso_day(7), "rev-col-ok": False},
            ],
        }
        if not pop_page:
            pop_page = Entities.PAGE.create(
                {
                    "name": pop_page_name,
                    "description": "Reference page with every supported Page Form field populated for read/edit/mobile visual inspection.",
                    "model": category,
                    "form": page_form,
                    "submission": desired_pop_submission,
                }
            )
            pop_page.save()
        elif isinstance(pop_page.submission.get("rev-link-in"), str):
            pop_page.properties.submission.patch("rev-link-in", empty_page.urlsafe_key)
            pop_page.save_submission()
            pop_page.save()

        public_page_name = f"{PREFIX}Public Page"
        public_page = find_by_name(Entities, "PAGE", public_page_name)
        if not public_page:
            public_page = Entities.PAGE.create(
                {
                    "name": public_page_name,
                    "description": "Published review fixture for auditing /public and signed-in vs signed-out public navigation.",
                    "model": category,
                    "form": page_form,
                    "submission": {"rev-text": "Public-facing sample entry"},
                }
            )
            if hasattr(public_page, "is_public"):
                public_page.is_public = True
            public_page.save()

        disposable_page_name = f"{PREFIX}Disposable Page (Safe to Delete)"
        disposable_page = find_by_name(Entities, "PAGE", disposable_page_name)
        if not disposable_page:
            disposable_page = Entities.PAGE.create(
                {
                    "name": disposable_page_name,
                    "description": "Throwaway page safe to delete during Creator/Admin/Owner delete-flow verification.",
                    "model": category,
                }
            )
            disposable_page.save()

        # 5. Project & Model Tasks
        proj_name = f"{PREFIX}UI Audit Project"
        project = find_by_name(Entities, "PROJECT", proj_name)
        if not project:
            project = Entities.PROJECT.create(
                {
                    "name": proj_name,
                    "description": "Project fixture with model tasks and multi-state tasks for filter and layout audits.",
                }
            )
            project.save()

        mt_form_name = f"{PREFIX}Model Task — With Form"
        mt_form = find_by_name(Entities, "MODEL_TASK", mt_form_name)
        if not mt_form:
            mt_form = Entities.MODEL_TASK.create(project, {"name": mt_form_name, "form": task_form})
            mt_form.save()

        mt_plain_name = f"{PREFIX}Model Task — Plain"
        mt_plain = find_by_name(Entities, "MODEL_TASK", mt_plain_name)
        if not mt_plain:
            mt_plain = Entities.MODEL_TASK.create(project, {"name": mt_plain_name, "form": None})
            mt_plain.save()

        # 6. Multi-State Tasks
        editor_page = user_entities["editor"].page
        creator_page = user_entities["creator"].page
        task_specs = [
            {
                "key_name": "overdue_populated",
                "name": f"{PREFIX}Task — Overdue (All Fields Populated)",
                "description": "Overdue task with every TaskForm field populated.",
                "page": pop_page,
                "project": project,
                "model": mt_form,
                "form": task_form,
                "due_date": iso_day(-3),
                "assigned_to": editor_page,
                "submission": {
                    "revt-text": "Review Editor",
                    "revt-num": "98",
                    "revt-date": iso_day(-3),
                    "revt-time": "14:15",
                    "revt-link": {"url": "https://example.com/checklist", "title": "Checklist"},
                    "revt-loc": {"address": "Building B, Floor 2", "name": "Building B, Floor 2"},
                    "revt-notes": "All controls aligned except mobile wrap check.",
                    "revt-flag": True,
                    "revt-escalation-note": "Escalation banner visibility test.",
                    "revt-radio": "Needs Attention",
                    "revt-select": "Quality",
                    "revt-todo": {
                        "items": [
                            {"text": "Verify contrast", "checked": True},
                            {"text": "Check mobile wrap", "checked": False},
                        ]
                    },
                    "revt-table": [{"revt-col-metric": "Contrast", "revt-col-val": "7", "revt-col-pass": True}],
                },
                "complete": False,
            },
            {
                "key_name": "due_today_assigned",
                "name": f"{PREFIX}Task — Due Today (Assigned to Creator)",
                "description": "Due today, assigned to review-creator.",
                "page": pop_page,
                "project": project,
                "model": mt_plain,
                "form": None,
                "due_date": iso_day(0),
                "assigned_to": creator_page,
                "submission": None,
                "complete": False,
            },
            {
                "key_name": "upcoming",
                "name": f"{PREFIX}Task — Upcoming Future Date",
                "description": "Scheduled two weeks ahead for date ordering verification.",
                "page": pop_page,
                "project": project,
                "model": None,
                "form": None,
                "due_date": iso_day(14),
                "assigned_to": None,
                "submission": None,
                "complete": False,
            },
            {
                "key_name": "undated_long_name",
                "name": f"{PREFIX}Task — Undated Active & Very Long Name to Test Active Tasks Table Wrapping Across Desktop and Mobile",
                "description": "Verifies long task title wrapping without colliding with sibling columns.",
                "page": empty_page,
                "project": project,
                "model": None,
                "form": None,
                "due_date": None,
                "assigned_to": None,
                "submission": None,
                "complete": False,
            },
            {
                "key_name": "completed",
                "name": f"{PREFIX}Task — Completed",
                "description": "Completed task fixture for status filters and completed-task disclosure.",
                "page": pop_page,
                "project": project,
                "model": mt_plain,
                "form": None,
                "due_date": iso_day(-1),
                "assigned_to": editor_page,
                "submission": None,
                "complete": True,
            },
            {
                "key_name": "empty_form",
                "name": f"{PREFIX}Task — Empty Form Inputs",
                "description": "Attached to All Field Types (Task) with empty values.",
                "page": pop_page,
                "project": project,
                "model": mt_form,
                "form": task_form,
                "due_date": iso_day(5),
                "assigned_to": None,
                "submission": None,
                "complete": False,
            },
            {
                "key_name": "personal_editor",
                "name": f"{PREFIX}Personal Task — Editor",
                "description": "Personal home task on review-editor's page.",
                "page": editor_page,
                "project": None,
                "model": None,
                "form": None,
                "due_date": iso_day(1),
                "assigned_to": None,
                "submission": None,
                "complete": False,
            },
            {
                "key_name": "disposable",
                "name": f"{PREFIX}Disposable Task (Safe to Delete)",
                "description": "Safe to delete during delete-flow checks.",
                "page": disposable_page,
                "project": None,
                "model": None,
                "form": None,
                "due_date": None,
                "assigned_to": None,
                "submission": None,
                "complete": False,
            },
        ]

        task_urls: dict[str, dict[str, str]] = {}
        for spec in task_specs:
            task = find_by_name(Entities, "TASK", spec["name"])
            if not task:
                task = Entities.TASK.create(
                    {
                        "name": spec["name"],
                        "description": spec["description"],
                        "page": spec["page"],
                        "model": spec["model"],
                        "project": spec["project"],
                        "form": spec["form"],
                        "due_date": spec["due_date"],
                        "assigned_to": spec["assigned_to"],
                        "submission": spec["submission"],
                    }
                )
                task.save()
                if spec["complete"] and hasattr(task, "complete"):
                    task = Entities.fetch_one(
                        task,
                        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
                    )
                    task.complete(user=owner_entity or user_entities["admin"])
                    task.save()
            task_urls[spec["key_name"]] = {"key": task.urlsafe_key, "name": spec["name"]}

        # 7. Sample Uploaded Files on pop_page (for page/ Files tab & file/ viewers)
        from werkzeug.datastructures import FileStorage  # type: ignore[import-not-found]

        test_files_dir = APP_ROOT / "testing" / "files"
        sample_file_specs = [
            ("file_text", f"{PREFIX}Sample Text Notes", test_files_dir / "sample_notes.txt", "text/plain"),
            ("file_image", f"{PREFIX}Sample Image", test_files_dir / "editor_test_image.jpeg", "image/jpeg"),
            ("file_pdf", f"{PREFIX}Sample PDF", test_files_dir / "sample_document.pdf", "application/pdf"),
        ]
        file_urls: dict[str, str] = {}
        for key_name, display_name, src_path, mimetype in sample_file_specs:
            existing_file = find_by_name(Entities, "FILE", display_name)
            if not existing_file and src_path.exists():
                with src_path.open("rb") as fh:
                    storage = FileStorage(stream=fh, filename=src_path.name, content_type=mimetype)
                    existing_file = Entities.FILE.create(
                        page=pop_page,
                        upload=storage,
                        data={
                            "display-name": display_name,
                            "filename": src_path.name,
                            "mimetype": mimetype,
                            "description": f"Review sample fixture ({src_path.name}).",
                        },
                    )
                    if mimetype == "text/plain":
                        existing_file.properties.text.value = src_path.read_text(encoding="utf-8")
                    existing_file.save()
            if existing_file:
                file_urls[key_name] = f"{base_url}/files/{existing_file.urlsafe_key}"
                print(f"  [file] {key_name}: /files/{existing_file.urlsafe_key}")

        fixtures_out = {
            "generated_at": datetime.now(UTC).isoformat(),
            "base_url": base_url,
            "personas": {
                pid: {
                    "email": u.email,
                    "login_url": f"{base_url}/users/login?test_user={u.email}",
                    "user_page_url": f"{base_url}/pages/{u.page.urlsafe_key}",
                    "user_page_key": u.page.urlsafe_key,
                }
                for pid, u in user_entities.items()
            },
            "owner": {
                "email": owner_entity.email if owner_entity else CONFIG.ADMIN_EMAIL,
                "login_url": f"{base_url}/users/login?test_user={owner_entity.email}" if owner_entity else None,
                "user_page_url": f"{base_url}/pages/{owner_entity.page.urlsafe_key}" if owner_entity else None,
            },
            "urls": {
                "home": f"{base_url}/",
                "form_index": f"{base_url}/forms/index",
                "task_index": f"{base_url}/tasks/index",
                "user_index": f"{base_url}/users/index",
                "messages_index": f"{base_url}/messages",
                "analytics_index": f"{base_url}/analytics",
                "admin_index": f"{base_url}/admin",
                "search_page": f"{base_url}/l/search-page",
                "public_index": f"{base_url}/public",
                "manual_index": f"{base_url}/manual",
                "category_all_fields": f"{base_url}/categories/{category.urlsafe_key}",
                "project_review": f"{base_url}/projects/{project.urlsafe_key}",
                "form_page_all_fields": f"{base_url}/forms/{page_form.urlsafe_key}",
                "form_task_all_fields": f"{base_url}/forms/{task_form.urlsafe_key}",
                "page_all_fields_populated": f"{base_url}/pages/{pop_page.urlsafe_key}",
                "page_all_fields_empty": f"{base_url}/pages/{empty_page.urlsafe_key}",
                "page_public": f"{base_url}/pages/{public_page.urlsafe_key}",
                "page_disposable": f"{base_url}/pages/{disposable_page.urlsafe_key}",
                **file_urls,
            },
            "user_group_staff": {"key": staff_group.urlsafe_key, "name": group_name},
            "tasks": task_urls,
        }
        fixtures_path.parent.mkdir(parents=True, exist_ok=True)
        fixtures_path.write_text(json.dumps(fixtures_out, indent=2) + "\n", encoding="utf-8")
        print(f"\nSeed complete. Resolved fixture URLs written to {fixtures_path}")
    return 0


def cleanup_seed(
    personas_cfg: dict[str, Any], fixtures_path: Path = DEFAULT_FIXTURES_PATH
) -> int:
    app, _CONFIG, Entities, Fetch, FetchReason, db_get = bootstrap_lagniappe()
    with app.app_context():
        removed = 0
        delete_fetch = Fetch.nested(because=FetchReason.CASCADE_SAVE_REQUIREMENTS)
        for kind_attr in ("TASK", "MODEL_TASK", "FILE", "PAGE", "CATEGORY", "PROJECT", "FORM", "USER_GROUP"):
            try:
                for raw in _iter_raw_by_kind(kind_attr):
                    name = str(raw.get("name") or "")
                    if not name.startswith(PREFIX):
                        continue
                    item = Entities.fetch_one(raw.key, request=delete_fetch)
                    if item is None:
                        continue
                    Entities.delete(item)
                    removed += 1
                    print(f"  [deleted {kind_attr.lower()}] {name}")
            except Exception as exc:
                print(f"  [warn] skipped {kind_attr}: {exc}", file=sys.stderr)

        for p in personas_cfg["personas"]:
            if not p.get("managed_by_seeder"):
                continue
            email = p["email"]
            if not (email.startswith(REVIEW_EMAIL_PREFIX) and email.endswith(REVIEW_EMAIL_DOMAIN)):
                continue
            raw = db_get.user(email)
            if raw:
                user = Entities.fetch_one(raw.key, request=delete_fetch)
                if user is not None:
                    Entities.delete(user)
                    removed += 1
                    print(f"  [deleted user] {email}")

        if fixtures_path.exists():
            fixtures_path.unlink()
        print(f"\nCleanup complete ({removed} review entities removed).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed or clean up Lagniappe UI review fixtures.")
    parser.add_argument(
        "--fixtures-path",
        type=Path,
        default=DEFAULT_FIXTURES_PATH,
        help="Path for generated fixtures.json (default: reports/site-review/fixtures.json).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Print what would be seeded without writing (default).")
    mode.add_argument("--apply", action="store_true", help="Create/update review personas and fixtures in the local dev environment.")
    mode.add_argument("--cleanup", action="store_true", help="Delete all [Review] entities and review-*@example.com users.")
    args = parser.parse_args()

    fixtures_path = args.fixtures_path.resolve()
    personas_cfg = load_personas()
    if args.apply:
        return apply_seed(personas_cfg, fixtures_path)
    if args.cleanup:
        return cleanup_seed(personas_cfg, fixtures_path)
    print_dry_run_plan(personas_cfg, fixtures_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
