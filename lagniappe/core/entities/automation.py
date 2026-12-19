"""Personal AI Automation entity."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Self, TypedDict, cast

from flask import url_for

from ..definitions import Action
from ..properties import activity
from ..properties import automation as automation_properties
from ..tools.auth.context import current_context_user
from .entity import Entity

if TYPE_CHECKING:
    from ..mixins.field_host import FieldUser
    from . import property_types
    from .entity import EntityProperties
    from .user import User


MAX_TITLE_LENGTH = 100
MAX_ACTIVE_SCHEDULES_PER_USER = 10
MAX_CONSECUTIVE_FAILURES = 3
RUN_HISTORY_RETENTION_LIMIT = 20


class AutomationCreation(TypedDict, total=False):
    name: str
    user: User
    prompt: str
    enabled: bool
    trigger: str
    schedule: dict[str, object]
    inputs: dict[str, object] | list[str]
    execution_mode: str
    delivery: dict[str, bool]
    schedule_generation: int
    next_run_at: datetime | None
    scheduled_task_name: str | None
    target_key: str | None
    target_kind: str | None
    slug: str | None


class Automation(Entity):
    """User-owned reusable AI prompt with optional schedule, live inputs, and delivery."""

    if TYPE_CHECKING:
        user: User | None
        prompt: str
        enabled: bool
        trigger: str
        schedule: dict[str, object]
        inputs: dict[str, object]
        execution_mode: str
        delivery: dict[str, bool]
        schedule_generation: int
        next_run_at: datetime | None
        scheduled_task_name: str | None
        active_report_key: str | None
        last_run_at: datetime | None
        last_scheduled_run_at: datetime | None
        last_completed_run_at: datetime | None
        last_completed_summary: str | None
        last_status: str
        last_report_key: str | None
        last_summary: str | None
        consecutive_failures: int
        target_key: str | None
        target_kind: str | None
        slug: str | None

        @property
        def properties(self) -> property_types.AutomationProperties: ...

    entity_kind = "automation"

    @property
    def exclude_from_index(self) -> frozenset[str]:
        return frozenset(
            {
                "prompt",
                "schedule",
                "inputs",
                "delivery",
                "scheduled_task_name",
                "active_report_key",
                "last_scheduled_run_at",
                "last_completed_run_at",
                "last_completed_summary",
                "last_report_key",
                "last_summary",
                "target_key",
                "target_kind",
                "slug",
            }
        )

    def _get_properties(self) -> EntityProperties:
        properties = super()._get_properties()
        properties.update(
            {
                "user": activity.AttachedUser,
                "prompt": automation_properties.Prompt,
                "enabled": automation_properties.Enabled,
                "trigger": automation_properties.Trigger,
                "schedule": automation_properties.Schedule,
                "inputs": automation_properties.Inputs,
                "execution_mode": automation_properties.ExecutionMode,
                "delivery": automation_properties.Delivery,
                "schedule_generation": automation_properties.ScheduleGeneration,
                "next_run_at": automation_properties.NextRunAt,
                "scheduled_task_name": automation_properties.ScheduledTaskName,
                "active_report_key": automation_properties.ActiveReportKey,
                "last_run_at": automation_properties.LastRunAt,
                "last_scheduled_run_at": automation_properties.LastScheduledRunAt,
                "last_completed_run_at": automation_properties.LastCompletedRunAt,
                "last_completed_summary": automation_properties.LastCompletedSummary,
                "last_status": automation_properties.LastStatus,
                "last_report_key": automation_properties.LastReportKey,
                "last_summary": automation_properties.LastSummary,
                "consecutive_failures": automation_properties.ConsecutiveFailures,
                "target_key": automation_properties.TargetKey,
                "target_kind": automation_properties.TargetKind,
                "slug": automation_properties.Slug,
            }
        )
        return properties

    @property
    def is_scheduled(self) -> bool:
        return self.trigger in {"daily", "weekly", "monthly"}

    @property
    def input_types(self) -> list[str]:
        raw = self.inputs.get("types")
        if isinstance(raw, list):
            return [str(item) for item in raw]
        return []

    @property
    def text_placeholder(self) -> str:
        return str(self.inputs.get("text_placeholder") or "")

    @property
    def keep_voice_file(self) -> bool:
        return bool(self.inputs.get("keep_voice_file", False))

    @property
    def url(self) -> str:
        return url_for("automations.view", key=self.urlsafe_key)

    @property
    def required(self) -> list[str]:
        user = self.user
        if user is None:
            raise AttributeError(f"{type(self).__name__} requires an attached user")
        return [user.hash]

    def allowed(self, action: Action, user: FieldUser = None) -> bool:
        actor = current_context_user(user)
        if not actor or not getattr(actor, "is_authenticated", False):
            return False
        if getattr(actor, "is_public", False):
            return False
        if getattr(actor, "is_demo_guest", False) and action.value > Action.VIEW.value:
            return False
        owner_key = self.properties.user.key
        actor_key = getattr(actor, "key", None)
        return bool(owner_key and actor_key and owner_key == actor_key)

    @property
    def schedule_label(self) -> str:
        if not self.is_scheduled:
            return "Manual"
        sched = self.schedule
        time_str = str(sched.get("time") or "08:00")
        hour_str, minute_str = time_str.split(":", 1)
        hour = int(hour_str)
        suffix = "AM" if hour < 12 else "PM"
        hour12 = hour % 12 or 12
        formatted_time = f"{hour12}:{minute_str} {suffix}"
        if self.trigger == "daily":
            return f"Daily · {formatted_time}"
        if self.trigger == "weekly":
            day_names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
            raw_days = sched.get("weekdays")
            days = (
                [day_names[d] for d in raw_days if isinstance(d, int) and 0 <= d < 7]
                if isinstance(raw_days, list)
                else []
            )
            if days == ["Mon", "Tue", "Wed", "Thu", "Fri"]:
                day_label = "Weekdays"
            elif days == ["Sat", "Sun"]:
                day_label = "Weekends"
            else:
                day_label = ", ".join(days) if days else "Weekly"
            return f"{day_label} · {formatted_time}"
        if self.trigger == "monthly":
            if sched.get("last_day_of_month"):
                return f"Last day of month · {formatted_time}"
            day = sched.get("day_of_month") or 1
            return f"Monthly (day {day}) · {formatted_time}"
        return "Manual"

    def to_payload(self) -> dict[str, object]:
        return {
            "key": self.urlsafe_key,
            "name": self.name,
            "prompt": self.prompt,
            "enabled": self.enabled,
            "trigger": self.trigger,
            "schedule": self.schedule,
            "schedule_label": self.schedule_label,
            "inputs": self.inputs,
            "input_types": self.input_types,
            "text_placeholder": self.text_placeholder,
            "keep_voice_file": self.keep_voice_file,
            "execution_mode": self.execution_mode,
            "delivery": self.delivery,
            "last_status": self.last_status,
            "last_summary": self.last_summary,
            "last_completed_run_at": (
                self.last_completed_run_at.isoformat()
                if self.last_completed_run_at
                else None
            ),
            "last_completed_summary": self.last_completed_summary,
            "last_report_key": self.last_report_key,
            "active_report_key": self.active_report_key,
            "consecutive_failures": self.consecutive_failures,
            "target_key": self.target_key,
            "target_kind": self.target_kind,
            "slug": self.slug,
            "url": self.url,
        }

    @classmethod
    def create(cls, **kwargs: object) -> Self:
        data = cast(AutomationCreation, kwargs)
        user = data.get("user")
        if not user:
            raise ValueError("Automation requires an owning user.")
        title = str(data.get("name") or "").strip()[:MAX_TITLE_LENGTH]
        if not title:
            raise ValueError("Automation title is required.")

        item = cls()
        item.kind = cls.entity_kind
        item.name = title
        item.user = user
        item.prompt = str(data.get("prompt") or "")
        item.trigger = str(data.get("trigger") or "manual")
        item.schedule = automation_properties.normalize_schedule(
            data.get("schedule"), trigger=item.trigger
        )
        item.inputs = automation_properties.normalize_inputs(data.get("inputs"))
        item.execution_mode = str(data.get("execution_mode") or "review")
        item.delivery = automation_properties.normalize_delivery(data.get("delivery"))
        item.enabled = bool(data.get("enabled", True))
        item.schedule_generation = int(data.get("schedule_generation", 1))
        item.next_run_at = data.get("next_run_at")
        item.scheduled_task_name = data.get("scheduled_task_name")
        item.target_key = data.get("target_key")
        item.target_kind = data.get("target_kind")
        if data.get("slug") is not None:
            item.slug = data.get("slug")
        item.last_status = "idle"
        item.consecutive_failures = 0
        return item
