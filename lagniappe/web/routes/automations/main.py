"""Routes for personal AI Automations."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, cast

from flask import abort, jsonify, render_template, request, url_for
from flask_login import current_user

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.definitions import AI, Action, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.entities.automation import (
    MAX_ACTIVE_SCHEDULES_PER_USER,
    MAX_TITLE_LENGTH,
    Automation,
)
from lagniappe.core.properties.automation import (
    normalize_delivery,
    normalize_execution_mode,
    normalize_inputs,
    normalize_schedule,
    normalize_trigger,
)
from lagniappe.core.tools.ai.auto_execute import can_auto_execute_onsite_plan
from lagniappe.core.tools.ai.automations import draft_automation
from lagniappe.core.tools.automations import runner as automation_runner
from lagniappe.core.tools.automations import scheduler as automation_scheduler
from lagniappe.core.tools.automations import targets as automation_targets
from lagniappe.core.tools.database import automations as database_automations
from lagniappe.core.tools.email.automations import automation_email_available
from lagniappe.core.tools.services import places as places_service
from lagniappe.web import direct_uploads
from lagniappe.web.auth import ai_access, authenticated_user, logged_in

from . import automations

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue
    from lagniappe.core.entities.ai_report import AIReport


def _require_non_public() -> None:
    if not getattr(CONFIG, "AI_ENABLED", False):
        abort(404)
    if getattr(current_user, "is_public", False):
        abort(403)


def _load_owned_automation(key: str) -> Automation:
    _require_non_public()
    entity = Entities.fetch_one(key, request=Fetch.direct())
    if not isinstance(entity, Entities.AUTOMATION):
        abort(404)
    if not entity.allowed(Action.VIEW, user=authenticated_user()):
        abort(403)
    return entity


def _validate_automation_fields(
    payload: Mapping[str, object],
    *,
    existing: Automation | None = None,
) -> dict[str, object]:
    user = authenticated_user()
    name = str(payload.get("name") or (existing.name if existing else "")).strip()[
        :MAX_TITLE_LENGTH
    ]
    if not name:
        raise ValueError("Automation title is required.")
    prompt = str(payload.get("prompt") or (existing.prompt if existing else "")).strip()
    if not prompt:
        raise ValueError("Automation prompt is required.")

    trigger = normalize_trigger(
        payload.get("trigger") if "trigger" in payload else (existing.trigger if existing else "manual")
    )
    schedule = normalize_schedule(
        payload.get("schedule") if "schedule" in payload else (existing.schedule if existing else None),
        trigger=trigger,
    )
    inputs = normalize_inputs(
        payload.get("inputs") if "inputs" in payload else (existing.inputs if existing else None)
    )
    if trigger != "manual":
        inputs = normalize_inputs(None)

    execution_mode = normalize_execution_mode(
        payload.get("execution_mode")
        if "execution_mode" in payload
        else (existing.execution_mode if existing else "review")
    )
    if execution_mode != "answer_only" and not user.access(AI.CREATE):
        raise PermissionError(
            "AI Create access is required for workspace-changing automations."
        )
    if execution_mode == "auto_execute" and not can_auto_execute_onsite_plan(user):
        execution_mode = "review"

    delivery = normalize_delivery(
        payload.get("delivery") if "delivery" in payload else (existing.delivery if existing else None)
    )
    if delivery["email_self"] and not automation_email_available():
        delivery["email_self"] = False

    enabled = bool(
        payload.get("enabled")
        if "enabled" in payload
        else (existing.enabled if existing else True)
    )
    if enabled and trigger in {"daily", "weekly", "monthly"}:
        active_count = database_automations.count_active_scheduled(
            user.key,
            exclude_key=existing.key if existing else None,
        )
        if active_count >= MAX_ACTIVE_SCHEDULES_PER_USER:
            raise ValueError(
                f"You can have at most {MAX_ACTIVE_SCHEDULES_PER_USER} active scheduled automations."
            )

    if "target_key" in payload or "target_kind" in payload:
        target_key, target_kind = automation_targets.validate_automation_target(
            user,
            payload.get("target_key"),
            payload.get("target_kind"),
        )
    elif existing is not None:
        target_key = existing.target_key
        target_kind = existing.target_kind
    else:
        target_key, target_kind = None, None

    if "slug" in payload:
        slug = automation_targets.resolve_unique_slug(
            user.key,
            payload.get("slug"),
            fallback_name=name,
            exclude_key=existing.key if existing else None,
            explicit=True,
        )
    elif existing is not None:
        slug = existing.slug
    else:
        slug = automation_targets.resolve_unique_slug(
            user.key,
            None,
            fallback_name=name,
            explicit=False,
        )

    return {
        "name": name,
        "prompt": prompt,
        "trigger": trigger,
        "schedule": schedule,
        "inputs": inputs,
        "execution_mode": execution_mode,
        "delivery": delivery,
        "enabled": enabled,
        "target_key": target_key,
        "target_kind": target_kind,
        "slug": slug,
    }


def _automation_trigger_email(slug: str | None) -> str | None:
    if not slug:
        return None
    ai_email = getattr(CONFIG, "AI_EMAIL_PUBLIC", None)
    if not isinstance(ai_email, Mapping) or not ai_email.get("enabled"):
        return None
    addresses = ai_email.get("addresses")
    base = str(addresses.get("ai") or "").strip() if isinstance(addresses, Mapping) else ""
    if "@" not in base:
        return None
    local, domain = base.rsplit("@", 1)
    return f"{local}+{slug}@{domain}"


def _parse_revision(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return 0


def _active_operation_info(
    automation: Automation, user
) -> dict[str, object] | None:
    if automation.last_status != "running" or not automation.active_report_key:
        return None
    active_report = Entities.fetch_one(
        automation.active_report_key, request=Fetch.direct()
    )
    if not isinstance(active_report, Entities.REPORT):
        return None
    raw_job = getattr(active_report, "deferred_job", None)
    job_meta = raw_job if isinstance(raw_job, Mapping) else {}
    job_key = job_meta.get("key")
    if not isinstance(job_key, str) or not job_key:
        return None
    from lagniappe.core.tools.deferred_jobs.service import DeferredJobs

    statuses = DeferredJobs.statuses([job_key], user)
    if statuses:
        st = statuses[0]
        return {
            "key": job_key,
            "revision": _parse_revision(st.get("revision")),
            "phase_label": st.get("phase_label") or "Working",
            "elapsed_seconds": st.get("elapsed_seconds") or 0,
            "recovering": bool(st.get("recovering")),
            "error": st.get("error"),
            "note": active_report.note or "Running automation…",
        }
    return {
        "key": job_key,
        "revision": _parse_revision(job_meta.get("revision")),
        "phase_label": "Working",
        "elapsed_seconds": 0,
        "recovering": False,
        "error": None,
        "note": active_report.note or "Running automation…",
    }


@automations.route("/targets", methods=["GET"])
@logged_in
def list_targets() -> ResponseReturnValue:
    _require_non_public()
    user = authenticated_user()
    query = request.args.get("q") or ""
    return jsonify(
        {
            "ok": True,
            "targets": automation_targets.search_bindable_targets(
                user, query=query, limit=15
            ),
        }
    )


@automations.route("/<key>", methods=["GET"])
@logged_in
def view(key: str) -> ResponseReturnValue:
    automation = _load_owned_automation(key)
    user = authenticated_user()
    page = database_automations.automation_reports(
        automation.key,
        start_cursor=request.args.get("cursor"),
        limit=20,
    )
    runs = [
        cast("AIReport", entity)
        for entity in Entities.fetch(*page.results, request=Fetch.direct())
        if getattr(entity, "entity_kind", None) == "report"
    ]
    bound_target = automation_targets.resolve_automation_target(automation, user)
    return render_template(
        "automations/detail.html",
        automation=automation,
        runs=runs,
        next_cursor=page.next_cursor,
        active_operation=_active_operation_info(automation, user),
        bound_target=bound_target,
        bindable_targets=[],
        trigger_email=_automation_trigger_email(automation.slug),
        can_ask_ai=user.access(AI.ASK),
        can_create_ai=user.access(AI.CREATE),
        can_auto_manual=can_auto_execute_onsite_plan(user),
        can_auto_scheduled=can_auto_execute_onsite_plan(user),
        email_available=automation_email_available(),
    )


@automations.route("/draft", methods=["POST"])
@ai_access(AI.ASK)
def draft() -> ResponseReturnValue:
    _require_non_public()
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, Mapping):
        return jsonify({"ok": False, "error": "Invalid JSON payload."}), 400
    description = str(payload.get("description") or "").strip()
    if not description:
        return jsonify({"ok": False, "error": "Describe what the automation should do."}), 400

    existing_config: Mapping[str, object] | None = None
    existing_key = str(payload.get("automation_key") or "").strip()
    if existing_key:
        existing = _load_owned_automation(existing_key)
        existing_config = existing.to_payload()
    current_config = payload.get("current_config")
    if isinstance(current_config, Mapping):
        merged = dict(existing_config or {})
        merged.update(current_config)
        existing_config = merged

    try:
        drafted = draft_automation(
            description,
            authenticated_user(),
            existing=existing_config,
        )
        return jsonify({"ok": True, "draft": drafted}), 200
    except (ValueError, exceptions.AIException) as error:
        return jsonify({"ok": False, "error": str(error)}), 400


@automations.route("", methods=["POST"])
@ai_access(AI.ASK)
def create() -> ResponseReturnValue:
    _require_non_public()
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, Mapping):
        return jsonify({"ok": False, "error": "Invalid JSON payload."}), 400
    user = authenticated_user()
    try:
        fields = _validate_automation_fields(payload)
        automation = Entities.AUTOMATION.create(user=user, **fields)
        if automation.is_scheduled:
            automation_scheduler.sync_automation_schedule(automation, user)
        Entities.save(automation)
        Entities.touch(user)
        return jsonify({"ok": True, "automation": automation.to_payload()}), 201
    except PermissionError as error:
        return jsonify({"ok": False, "error": str(error)}), 403
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400


@automations.route("/<key>", methods=["POST"])
@logged_in
def update(key: str) -> ResponseReturnValue:
    automation = _load_owned_automation(key)
    user = authenticated_user()
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, Mapping):
        return jsonify({"ok": False, "error": "Invalid JSON payload."}), 400
    try:
        was_enabled = automation.enabled
        fields = _validate_automation_fields(payload, existing=automation)
        automation.name = str(fields["name"])
        automation.prompt = str(fields["prompt"])
        automation.trigger = str(fields["trigger"])
        automation.schedule = cast(dict[str, object], fields["schedule"])
        automation.inputs = cast(dict[str, object], fields["inputs"])
        automation.execution_mode = str(fields["execution_mode"])
        automation.delivery = cast(dict[str, bool], fields["delivery"])
        automation.enabled = bool(fields["enabled"])
        automation.target_key = cast(str | None, fields["target_key"])
        automation.target_kind = cast(str | None, fields["target_kind"])
        automation.slug = cast(str | None, fields["slug"])
        if automation.enabled and not was_enabled:
            automation.consecutive_failures = 0
            if automation.last_status == "failed":
                automation.last_status = "idle"
        previous_task = automation.scheduled_task_name
        automation_scheduler.sync_automation_schedule(automation, user)
        Entities.save(automation)
        if previous_task and previous_task != automation.scheduled_task_name:
            automation_scheduler.cancel_scheduled_task(previous_task)
        Entities.touch(user)
        return jsonify({"ok": True, "automation": automation.to_payload()}), 200
    except PermissionError as error:
        return jsonify({"ok": False, "error": str(error)}), 403
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400


@automations.route("/<key>", methods=["DELETE"])
@logged_in
def delete(key: str) -> ResponseReturnValue:
    automation = _load_owned_automation(key)
    user = authenticated_user()
    automation_runner.delete_automation(automation, user)
    Entities.touch(user)
    return jsonify({"ok": True, "redirect": url_for("home.home_page")}), 200


@automations.route("/<key>/run", methods=["POST"])
@ai_access(AI.ASK)
def run(key: str) -> ResponseReturnValue:
    automation = _load_owned_automation(key)
    user = authenticated_user()
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, Mapping):
        return jsonify({"ok": False, "error": "Invalid JSON payload."}), 400

    place = payload.get("place")
    place_data = place if isinstance(place, Mapping) else None
    quick_text = str(payload.get("quick_text") or "").strip() or None
    raw_manifest = payload.get("upload_manifest")
    try:
        upload_manifest = automation_runner.prepare_automation_upload_manifest(
            raw_manifest
        )
    except exceptions.ValidationError as error:
        return jsonify({"ok": False, "error": str(error)}), 400

    try:
        report, started = automation_runner.start_automation_run(
            automation,
            user,
            trigger_source="manual",
            place=place_data,
            quick_text=quick_text,
            upload_manifest=upload_manifest,
        )
        raw_job = getattr(report, "deferred_job", None)
        job_meta = raw_job if isinstance(raw_job, Mapping) else {}
        op_key = job_meta.get("key") if isinstance(job_meta.get("key"), str) else None
        op_rev = _parse_revision(job_meta.get("revision")) if op_key else 0
        return jsonify(
            {
                "ok": True,
                "started": started,
                "report_key": report.urlsafe_key,
                "report_url": url_for("tools.report", key=report.urlsafe_key),
                "operation_key": op_key,
                "operation_revision": op_rev,
                "automation": automation.to_payload(),
            }
        ), 200
    except PermissionError as error:
        return jsonify({"ok": False, "error": str(error)}), 403
    except exceptions.ValidationError as error:
        return jsonify({"ok": False, "error": str(error)}), 400


@automations.route("/<key>/status", methods=["GET"])
@logged_in
def status(key: str) -> ResponseReturnValue:
    automation = _load_owned_automation(key)
    user = authenticated_user()
    report_key = automation.last_report_key or automation.active_report_key
    operation = _active_operation_info(automation, user)
    return jsonify(
        {
            "ok": True,
            "automation": automation.to_payload(),
            "report_url": url_for("tools.report", key=report_key) if report_key else None,
            "operation": operation,
        }
    ), 200


@automations.route("/nearby-places", methods=["POST"])
@ai_access(AI.ASK)
def nearby_places() -> ResponseReturnValue:
    _require_non_public()
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, Mapping):
        return jsonify({"ok": False, "error": "Invalid JSON payload."}), 400
    coords = places_service.normalize_location_coordinates(payload)
    if not coords:
        return jsonify({"ok": False, "error": "Valid latitude and longitude are required."}), 400
    accuracy = payload.get("accuracy")
    radius = 150.0
    if isinstance(accuracy, (int, float)) and not isinstance(accuracy, bool) and accuracy > 0:
        radius = max(75.0, min(500.0, float(accuracy) * 2.5))
    query = str(payload.get("query") or "").strip()[:120] or None
    places = places_service.search_nearby_places(
        coords["latitude"],
        coords["longitude"],
        radius_meters=radius,
        max_results=5,
        query=query,
    )
    return jsonify({"ok": True, "places": places, "coordinates": coords}), 200


@automations.route("/direct-upload", methods=["POST"])
@ai_access(AI.ASK)
def direct_upload() -> ResponseReturnValue:
    _require_non_public()
    return direct_uploads.direct_upload_response()


@automations.route("/<key>/history", methods=["DELETE"])
@logged_in
def clear_history(key: str) -> ResponseReturnValue:
    automation = _load_owned_automation(key)
    deleted = automation_runner.clear_automation_history(automation)
    Entities.touch(authenticated_user())
    return jsonify({"ok": True, "deleted": deleted, "automation": automation.to_payload()}), 200


@automations.route("/<key>/history/<report_key>", methods=["DELETE"])
@logged_in
def delete_run(key: str, report_key: str) -> ResponseReturnValue:
    automation = _load_owned_automation(key)
    try:
        deleted = automation_runner.delete_automation_run(automation, report_key)
    except exceptions.ValidationError as error:
        return jsonify({"ok": False, "error": str(error)}), 409
    if not deleted:
        return jsonify({"ok": False, "error": "Run not found."}), 404
    Entities.touch(authenticated_user())
    return jsonify({"ok": True, "automation": automation.to_payload()}), 200
