"""AI-assisted authoring and revision of structured personal Automations."""

from __future__ import annotations

from collections.abc import Mapping
import json
from typing import TYPE_CHECKING, cast

from lagniappe.core.definitions import AI
from lagniappe.core.entities.automation import MAX_TITLE_LENGTH
from lagniappe.core.exceptions import AIException
from lagniappe.core.properties.automation import (
    normalize_delivery,
    normalize_execution_mode,
    normalize_inputs,
    normalize_schedule,
    normalize_trigger,
)
from lagniappe.core.tools.ai.auto_execute import can_auto_execute_onsite_plan
from lagniappe.core.tools.ai.core import ai_model
from lagniappe.core.tools.ai.function_definitions.list_resources import (
    build_workspace_resource_inventory,
)
from lagniappe.core.tools.ai.prompt import Prompt
from lagniappe.core.tools.email.automations import automation_email_available

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User


AUTOMATION_DRAFT_SCHEMA: dict[str, object] = {
    "type": "object",
    "required": [
        "title",
        "prompt",
        "trigger",
        "schedule",
        "inputs",
        "execution_mode",
        "delivery",
        "unsupported_requests",
    ],
    "properties": {
        "title": {"type": "string"},
        "prompt": {"type": "string"},
        "trigger": {
            "type": "string",
            "enum": ["manual", "daily", "weekly", "monthly"],
        },
        "schedule": {
            "type": "object",
            "properties": {
                "time": {"type": "string"},
                "weekdays": {"type": "array", "items": {"type": "integer"}},
                "day_of_month": {"type": "integer"},
                "last_day_of_month": {"type": "boolean"},
            },
        },
        "inputs": {
            "type": "object",
            "properties": {
                "types": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["location", "voice", "text", "image"],
                    },
                },
                "text_placeholder": {"type": "string"},
                "keep_voice_file": {"type": "boolean"},
            },
        },
        "execution_mode": {
            "type": "string",
            "enum": ["auto_execute", "review", "answer_only"],
        },
        "delivery": {
            "type": "object",
            "properties": {
                "notify": {"type": "boolean"},
                "email_self": {"type": "boolean"},
                "skip_if_empty": {"type": "boolean"},
            },
        },
        "target_ref": {
            "type": "string",
            "description": (
                "Optional exact hash:... reference of one Saved Filter, Category, "
                "or Project from the inventory if the automation specifically focuses on it."
            ),
        },
        "unsupported_requests": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
}


def _capability_summary(user: User) -> str:
    can_create = user.access(AI.CREATE)
    can_auto = can_auto_execute_onsite_plan(user)
    email_ready = automation_email_available()
    lines = [
        "Supported triggers: manual (Play button), daily, weekly (weekdays 0=Mon..6=Sun), monthly (day_of_month 1..28 or last_day_of_month=true). Local 24-hour HH:MM time.",
        "Supported runtime inputs (for manual Play runs only; scheduled runs must have inputs.types=[]):",
        "- location: high-accuracy browser GPS + Places Nearby lookup (great for 'where I am now').",
        "- voice: browser microphone recording uploaded as temporary evidence by default (set keep_voice_file=true only if user asks to attach the audio file).",
        "- text: optional 1-line text input shown on Play (set text_placeholder to a helpful hint).",
        "- image: required single image upload on Play (supports choosing or taking a photo on mobile, or choosing, dropping, or pasting a screenshot on desktop). Use when the automation should inspect, identify, extract info from, attach, set as a Page Image, or embed a photo or screenshot.",
        "Supported workspace capabilities at runtime: reading Pages/Tasks/Projects/Categories/Forms/Files, checking the user's open/due-today/due-soon/overdue tasks across the workspace, and Google Search.",
        "Prompt style: write the saved `prompt` in plain, readable natural language describing the user's goal and relevant workspace Categories/Forms—never reference internal tool or function names.",
        (
            "Workspace mutations: ALLOWED (create/update/complete Pages, Tasks, Notes on Home or Pages, Page Documents, Projects, Categories, Forms, and Artifacts). "
            "Use execution_mode='auto_execute' for low-risk captures or routines (like logging an idea, note, or place) when permitted, "
            "'review' for multi-item recommendations or changes the user should approve first, or 'answer_only' for read-only digests."
            if can_create
            else "Workspace mutations: NOT ALLOWED for this user (AI.ASK only). Always set execution_mode='answer_only' and explain in unsupported_requests if they asked to create/edit workspace records."
        ),
        f"Auto-execute allowed (manual and scheduled): {can_auto} (destructive or schema-changing proposals still pause for browser review).",
        (
            "Email delivery: ALLOWED to the automation creator only (delivery.email_self=true). "
            "Set delivery.skip_if_empty=true for alert-style checks (e.g., overdue tasks) so empty runs skip emailing."
            if email_ready
            else "Email delivery: NOT CONFIGURED on this installation. Keep delivery.email_self=false and add a note to unsupported_requests if the user asked for email."
        ),
        "Unsupported capabilities (always report clearly in unsupported_requests rather than pretending they work): SMS/text messaging, emailing other people, external third-party calendars/webhooks/APIs, background geofencing, sub-daily schedules (like every 15 minutes or hourly), or automatic deletion of records.",
    ]
    return "\n".join(lines)


def _compact_inventory(user: User) -> str:
    try:
        inventory = build_workspace_resource_inventory(user)
    except Exception:
        return "{}"
    raw_categories = inventory.get("categories")
    raw_projects = inventory.get("projects")
    categories_list = raw_categories if isinstance(raw_categories, list) else []
    projects_list = raw_projects if isinstance(raw_projects, list) else []
    categories_out: list[dict[str, object]] = []
    for item in categories_list[:40]:
        if not isinstance(item, Mapping):
            continue
        raw_forms = item.get("forms")
        form_names = (
            [f.get("name") for f in raw_forms if isinstance(f, Mapping)]
            if isinstance(raw_forms, list)
            else []
        )
        categories_out.append(
            {"name": item.get("name"), "hash": item.get("hash"), "forms": form_names}
        )
    saved_filters_out: list[dict[str, object]] = []
    try:
        from lagniappe.core.tools.filters.ai_query import list_saved_filters

        listed = list_saved_filters(user)
        raw_filters = listed.get("filters")
        if isinstance(raw_filters, list):
            for flt in raw_filters[:25]:
                if not isinstance(flt, Mapping):
                    continue
                parent = flt.get("parent")
                saved_filters_out.append(
                    {
                        "name": flt.get("name"),
                        "hash": flt.get("hash"),
                        "parent": parent.get("name") if isinstance(parent, Mapping) else None,
                    }
                )
    except Exception:
        pass
    compact = {
        "saved_filters": saved_filters_out,
        "categories": categories_out,
        "projects": [
            {"name": item.get("name"), "hash": item.get("hash")}
            for item in projects_list[:40]
            if isinstance(item, Mapping)
        ],
    }
    return json.dumps(compact, ensure_ascii=False)


def _normalize_draft(
    raw: object,
    user: User,
    *,
    fallback_request: str,
) -> dict[str, object]:
    if not isinstance(raw, Mapping):
        raise AIException("Could not draft automation from the response.")

    unsupported: list[str] = []
    raw_unsupported = raw.get("unsupported_requests")
    if isinstance(raw_unsupported, list):
        for item in raw_unsupported:
            text = str(item or "").strip()
            if text and text not in unsupported:
                unsupported.append(text)

    title = str(raw.get("title") or "").strip()[:MAX_TITLE_LENGTH]
    if not title:
        title = fallback_request.strip()[:MAX_TITLE_LENGTH] or "New automation"

    prompt_text = str(raw.get("prompt") or "").strip() or fallback_request.strip()
    trigger = normalize_trigger(raw.get("trigger"))
    schedule = normalize_schedule(raw.get("schedule"), trigger=trigger)
    inputs = normalize_inputs(raw.get("inputs"))
    if trigger != "manual" and inputs["types"]:
        # Scheduled runs execute unattended without browser sensors.
        unsupported.append(
            "Scheduled automations run unattended and cannot capture live browser inputs (location, voice, text, or image); cleared runtime inputs."
        )
        inputs = normalize_inputs(None)

    execution_mode = normalize_execution_mode(raw.get("execution_mode"))
    can_create = user.access(AI.CREATE)
    if not can_create and execution_mode != "answer_only":
        execution_mode = "answer_only"
        unsupported.append(
            "Your account has Ask AI access only; workspace changes were switched to Answer only."
        )
    elif execution_mode == "auto_execute" and not can_auto_execute_onsite_plan(user):
        execution_mode = "review"
        unsupported.append(
            "Automatic execution is currently disabled for your account or site; set to Review plan first."
        )

    delivery = normalize_delivery(raw.get("delivery"))
    if delivery["email_self"] and not automation_email_available():
        delivery["email_self"] = False
        unsupported.append(
            "Email delivery is not configured on this installation; switched to in-app notification."
        )
        delivery["notify"] = True

    target_key: str | None = None
    target_kind: str | None = None
    target_name: str | None = None
    raw_target_ref = str(raw.get("target_ref") or "").strip()
    if raw_target_ref:
        from lagniappe.core.tools.automations.targets import resolve_target_reference

        resolved = resolve_target_reference(user, raw_target_ref)
        if resolved:
            target_key = resolved["key"]
            target_kind = resolved["kind"]
            target_name = resolved["name"]

    return {
        "name": title,
        "prompt": prompt_text,
        "trigger": trigger,
        "schedule": schedule,
        "inputs": inputs,
        "execution_mode": execution_mode,
        "delivery": delivery,
        "target_key": target_key,
        "target_kind": target_kind,
        "target_name": target_name,
        "unsupported_requests": unsupported,
    }


def draft_automation(
    description: str,
    user: User,
    *,
    existing: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Compile a plain-English request (or revision) into a validated Automation draft."""
    cleaned = str(description or "").strip()
    if not cleaned:
        raise ValueError("Describe what you want the automation to do.")

    prompt = (
        Prompt(
            "You configure personal AI Automations for Lagniappe. "
            "Translate the user's plain-English request into a clean, self-contained, "
            "structured Automation configuration using ONLY supported capabilities. "
            "Write a clear, reusable runtime `prompt` that references exact existing "
            "Category, Project, or Saved Filter names from the workspace inventory when they match. "
            "If the automation clearly focuses on one specific Saved Filter, Category, or Project "
            "in the inventory, also set `target_ref` to its exact `hash:...` token; otherwise omit `target_ref`. "
            "If the user requests anything unsupported (like SMS, emailing others, "
            "hourly schedules, or external apps), list it plainly in `unsupported_requests` "
            "and choose the closest supported fallback.",
            user=user,
            type="automation draft",
        )
        .set_output_format("JSON")
        .set_response_schema(AUTOMATION_DRAFT_SCHEMA)
        .set_model_tier("utility")
        .set_thinking_level("LOW")
        .add_context("Site capabilities", _capability_summary(user))
        .add_context("User workspace inventory", _compact_inventory(user))
    )
    if existing:
        prompt.add_context(
            "Current automation configuration to revise",
            json.dumps(dict(existing), ensure_ascii=False),
        )
        prompt.add_instructions(
            f"Revise the current automation according to this request:\n{cleaned}"
        )
    else:
        prompt.add_instructions(
            f"Draft a new automation for this request:\n{cleaned}"
        )

    result = ai_model.generate_content(prompt)
    return _normalize_draft(
        cast(object, result),
        user,
        fallback_request=cleaned,
    )
