"""Self-chaining Cloud Tasks scheduling for personal AI Automations."""

from __future__ import annotations

import calendar
from datetime import UTC, datetime, time, timedelta
import hashlib
from typing import TYPE_CHECKING

from lagniappe.core import exceptions
from lagniappe.core.tools.dates import user_timezone
from lagniappe.core.tools.email.notifications.links import origin
from lagniappe.core.tools.services import task_queue

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.entities.user import User


# Cloud Tasks limits schedule_time to 30 days ahead; hop at 25 days for longer gaps.
CLOUD_TASKS_HOP_DAYS = 25
CLOUD_TASKS_MAX_DIRECT_DAYS = 29


def _parse_local_time(schedule: dict[str, object]) -> time:
    raw = str(schedule.get("time") or "08:00").strip()
    hour_str, minute_str = raw.split(":", 1)
    return time(hour=int(hour_str), minute=int(minute_str))


def compute_next_run_at(
    automation: Automation,
    tz: ZoneInfo,
    *,
    now: datetime | None = None,
) -> datetime | None:
    """Compute the next scheduled UTC datetime strictly after ``now``."""
    if not automation.enabled or not automation.is_scheduled:
        return None

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    local_now = now_utc.astimezone(tz)
    target_time = _parse_local_time(automation.schedule)
    trigger = automation.trigger

    if trigger == "daily":
        candidate = datetime.combine(local_now.date(), target_time, tzinfo=tz)
        if candidate.astimezone(UTC) <= now_utc:
            candidate = datetime.combine(
                local_now.date() + timedelta(days=1), target_time, tzinfo=tz
            )
        return candidate.astimezone(UTC)

    if trigger == "weekly":
        raw_days = automation.schedule.get("weekdays")
        weekdays = (
            {int(d) for d in raw_days if isinstance(d, int) and 0 <= d < 7}
            if isinstance(raw_days, list)
            else {0}
        ) or {0}
        for offset in range(0, 8):
            day_date = local_now.date() + timedelta(days=offset)
            if day_date.weekday() not in weekdays:
                continue
            candidate = datetime.combine(day_date, target_time, tzinfo=tz)
            if candidate.astimezone(UTC) > now_utc:
                return candidate.astimezone(UTC)
        return None

    if trigger == "monthly":
        last_day_flag = bool(automation.schedule.get("last_day_of_month", False))
        raw_day = automation.schedule.get("day_of_month")
        desired_day = int(raw_day) if isinstance(raw_day, int) else 1
        desired_day = max(1, min(28, desired_day))

        year = local_now.year
        month = local_now.month
        for _ in range(0, 3):
            days_in_month = calendar.monthrange(year, month)[1]
            day = days_in_month if last_day_flag else min(desired_day, days_in_month)
            candidate = datetime(
                year,
                month,
                day,
                target_time.hour,
                target_time.minute,
                tzinfo=tz,
            )
            if candidate.astimezone(UTC) > now_utc:
                return candidate.astimezone(UTC)
            month += 1
            if month > 12:
                month = 1
                year += 1
        return None

    return None


def cancel_scheduled_task(task_name: str | None) -> bool:
    """Best-effort delete of a previously enqueued Cloud Task."""
    if not task_name:
        return True
    try:
        return task_queue.delete_task(task_name)
    except Exception as error:
        exceptions.capture(
            error,
            context={"operation": "automation-task-cancel", "task_name": task_name},
        )
        return False


def _task_id(automation_key: str, generation: int, fire_at: datetime) -> str:
    digest = hashlib.sha256(
        f"{automation_key}:{generation}:{int(fire_at.timestamp())}".encode()
    ).hexdigest()[:32]
    return f"automation-run-{digest}"


def schedule_next_task(
    automation: Automation,
    user: User,
    *,
    now: datetime | None = None,
) -> tuple[datetime | None, str | None]:
    """Compute next_run_at and enqueue the next self-chaining Cloud Task."""
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    tz = user_timezone(user)
    next_run = compute_next_run_at(automation, tz, now=now_utc)
    if next_run is None:
        return None, None

    # Respect Cloud Tasks' 30-day maximum schedule horizon using a clean hop.
    hop_limit = now_utc + timedelta(days=CLOUD_TASKS_MAX_DIRECT_DAYS)
    if next_run > hop_limit:
        fire_at = now_utc + timedelta(days=CLOUD_TASKS_HOP_DAYS)
        is_hop = True
    else:
        fire_at = next_run
        is_hop = False

    generation = automation.schedule_generation
    task_id = _task_id(automation.urlsafe_key, generation, fire_at)
    try:
        task_name = task_queue.create_task(
            f"{origin()}/process/automation-run",
            {
                "automation_key": automation.urlsafe_key,
                "generation": generation,
                "target_run_at": next_run.isoformat(),
                "is_hop": is_hop,
            },
            schedule_at=fire_at,
            task_id=task_id,
        )
    except Exception as error:
        exceptions.capture(
            error,
            context={
                "operation": "automation-schedule-enqueue",
                "automation_key": automation.urlsafe_key,
            },
        )
        task_name = None

    return next_run, task_name


def sync_automation_schedule(
    automation: Automation,
    user: User,
    *,
    now: datetime | None = None,
) -> None:
    """Invalidate any prior scheduled task, bump generation, and schedule next if active."""
    previous_task = automation.scheduled_task_name
    automation.schedule_generation = automation.schedule_generation + 1
    if previous_task:
        cancel_scheduled_task(previous_task)
    if automation.enabled and automation.is_scheduled:
        next_run, task_name = schedule_next_task(automation, user, now=now)
        automation.next_run_at = next_run
        automation.scheduled_task_name = task_name
    else:
        automation.next_run_at = None
        automation.scheduled_task_name = None
