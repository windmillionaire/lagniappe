"""Typed persisted properties for personal AI Automations."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
import re
from typing import cast

from .base_db import DBProperty


AUTOMATION_TRIGGERS = frozenset({"manual", "daily", "weekly", "monthly"})
AUTOMATION_INPUTS = frozenset({"location", "voice", "text", "image"})
AUTOMATION_EXECUTION_MODES = frozenset({"auto_execute", "review", "answer_only"})
AUTOMATION_TARGET_KINDS = frozenset({"filter", "page", "category", "project"})
AUTOMATION_STATUSES = frozenset(
    {"idle", "running", "executed", "needs_review", "skipped", "failed"}
)
WEEKDAY_VALUES = frozenset({0, 1, 2, 3, 4, 5, 6})
TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
MAX_PROMPT_LENGTH = 8000
MAX_PLACEHOLDER_LENGTH = 160
MAX_COMPLETED_SUMMARY_LENGTH = 1500
MAX_SLUG_LENGTH = 40
RESERVED_AUTOMATION_SLUGS = frozenset(
    {"note", "ai", "help", "admin", "postmaster", "mailer-daemon"}
)
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_target_kind(value: object) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip().casefold()
    if not normalized:
        return None
    if normalized not in AUTOMATION_TARGET_KINDS:
        raise ValueError(
            "Automation target kind must be filter, page, category, or project."
        )
    return normalized


def normalize_slug(value: object, *, allow_reserved: bool = False) -> str | None:
    if value is None:
        return None
    cleaned = _SLUG_NON_ALNUM_RE.sub("-", str(value).strip().casefold()).strip("-")
    if not cleaned:
        return None
    cleaned = cleaned[:MAX_SLUG_LENGTH].rstrip("-")
    if not cleaned:
        return None
    if not allow_reserved and cleaned in RESERVED_AUTOMATION_SLUGS:
        raise ValueError(
            f"The email trigger slug '{cleaned}' is reserved. Choose another slug."
        )
    return cleaned


def normalize_trigger(value: object) -> str:
    normalized = str(value or "manual").strip().casefold()
    if normalized not in AUTOMATION_TRIGGERS:
        raise ValueError(
            "Automation trigger must be manual, daily, weekly, or monthly."
        )
    return normalized


def normalize_execution_mode(value: object) -> str:
    normalized = str(value or "review").strip().casefold()
    if normalized == "auto":
        normalized = "auto_execute"
    elif normalized == "answer":
        normalized = "answer_only"
    if normalized not in AUTOMATION_EXECUTION_MODES:
        raise ValueError(
            "Automation execution mode must be auto_execute, review, or answer_only."
        )
    return normalized


def normalize_inputs(value: object) -> dict[str, object]:
    """Normalize runtime input flags and optional input metadata."""
    if not value:
        return {
            "types": [],
            "text_placeholder": "",
            "keep_voice_file": False,
        }
    raw_types: list[object] = []
    text_placeholder = ""
    keep_voice_file = False
    if isinstance(value, Mapping):
        raw_types = list(value.get("types") or [])
        text_placeholder = str(value.get("text_placeholder") or "").strip()[
            :MAX_PLACEHOLDER_LENGTH
        ]
        keep_voice_file = bool(value.get("keep_voice_file", False))
    elif isinstance(value, (list, tuple, set)):
        raw_types = list(value)
    else:
        raise ValueError("Automation inputs must be a mapping or list of input names.")

    ordered_types: list[str] = []
    for item in raw_types:
        token = str(item or "").strip().casefold()
        if token in AUTOMATION_INPUTS and token not in ordered_types:
            ordered_types.append(token)
    return {
        "types": ordered_types,
        "text_placeholder": text_placeholder,
        "keep_voice_file": keep_voice_file,
    }


def normalize_schedule(
    value: object, *, trigger: str | None = None
) -> dict[str, object]:
    """Normalize local-time recurrence details for scheduled automations."""
    raw = value if isinstance(value, Mapping) else {}
    time_str = str(raw.get("time") or "08:00").strip()
    if not TIME_PATTERN.fullmatch(time_str):
        raise ValueError("Schedule time must use 24-hour HH:MM format.")

    raw_weekdays = raw.get("weekdays")
    weekdays: list[int] = []
    if isinstance(raw_weekdays, (list, tuple, set)):
        for day in raw_weekdays:
            if isinstance(day, bool):
                continue
            try:
                parsed = int(day)
            except (TypeError, ValueError):
                continue
            if parsed in WEEKDAY_VALUES and parsed not in weekdays:
                weekdays.append(parsed)
    weekdays.sort()
    if trigger == "weekly" and not weekdays:
        weekdays = [0]

    last_day = bool(raw.get("last_day_of_month", False))
    day_of_month_raw = raw.get("day_of_month")
    day_of_month = 1
    if day_of_month_raw is not None and not isinstance(day_of_month_raw, bool):
        try:
            day_of_month = max(1, min(28, int(day_of_month_raw)))
        except (TypeError, ValueError):
            day_of_month = 1

    return {
        "time": time_str,
        "weekdays": weekdays,
        "day_of_month": day_of_month,
        "last_day_of_month": last_day,
    }


def normalize_delivery(value: object) -> dict[str, bool]:
    raw = value if isinstance(value, Mapping) else {}
    return {
        "notify": bool(raw.get("notify", True)),
        "email_self": bool(raw.get("email_self", False)),
        "skip_if_empty": bool(raw.get("skip_if_empty", False)),
    }


class Prompt(DBProperty[str]):
    """Saved natural-language instruction executed by REPORT_AI."""

    _id = "prompt"

    @property
    def value(self) -> str:
        return str(self._read_db_value() or "")

    @value.setter
    def value(self, value: object) -> None:
        cleaned = str(value or "").strip()
        if not cleaned:
            raise ValueError("Automation prompt is required.")
        if len(cleaned) > MAX_PROMPT_LENGTH:
            raise ValueError(
                f"Automation prompt cannot exceed {MAX_PROMPT_LENGTH} characters."
            )
        self._write_db_value(cleaned)


class Enabled(DBProperty[bool]):
    """Whether a scheduled automation is active (manual Play stays available)."""

    _id = "enabled"

    @property
    def value(self) -> bool:
        stored = self._read_db_value()
        return True if stored is None else bool(stored)

    @value.setter
    def value(self, value: object) -> None:
        self._write_db_value(bool(value))


class Trigger(DBProperty[str]):
    """Trigger cadence: manual, daily, weekly, or monthly."""

    _id = "trigger"

    @property
    def value(self) -> str:
        return str(self._read_db_value() or "manual")

    @value.setter
    def value(self, value: object) -> None:
        self._write_db_value(normalize_trigger(value))


class Schedule(DBProperty[dict[str, object]]):
    """Recurrence configuration in the owner's local timezone."""

    _id = "schedule"
    json = True

    @property
    def value(self) -> dict[str, object]:
        stored = self._read_db_value()
        return normalize_schedule(stored)

    @value.setter
    def value(self, value: object) -> None:
        self._write_db_value(normalize_schedule(value))


class Inputs(DBProperty[dict[str, object]]):
    """Runtime inputs captured on Play (location, voice, text, image)."""

    _id = "inputs"
    json = True

    @property
    def value(self) -> dict[str, object]:
        return normalize_inputs(self._read_db_value())

    @value.setter
    def value(self, value: object) -> None:
        self._write_db_value(normalize_inputs(value))


class ExecutionMode(DBProperty[str]):
    """Whether runs auto-execute safe plans, pause for review, or answer only."""

    _id = "execution_mode"

    @property
    def value(self) -> str:
        return str(self._read_db_value() or "review")

    @value.setter
    def value(self, value: object) -> None:
        self._write_db_value(normalize_execution_mode(value))


class Delivery(DBProperty[dict[str, bool]]):
    """Post-run notification and creator-only email preferences."""

    _id = "delivery"
    json = True

    @property
    def value(self) -> dict[str, bool]:
        return normalize_delivery(self._read_db_value())

    @value.setter
    def value(self, value: object) -> None:
        self._write_db_value(normalize_delivery(value))


class ScheduleGeneration(DBProperty[int]):
    """Monotonic generation token invalidating stale queued Cloud Tasks."""

    _id = "schedule_generation"

    @property
    def value(self) -> int:
        raw = self._read_db_value()
        return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) else 0

    @value.setter
    def value(self, value: object) -> None:
        parsed = int(cast(int | str, value or 0))
        if parsed < 0:
            raise ValueError("schedule_generation must be non-negative.")
        self._write_db_value(parsed)


class NextRunAt(DBProperty[datetime]):
    """Next scheduled UTC execution timestamp."""

    _id = "next_run_at"


class ScheduledTaskName(DBProperty[str]):
    """Most recently enqueued Cloud Tasks resource name for best-effort cleanup."""

    _id = "scheduled_task_name"


class ActiveReportKey(DBProperty[str]):
    """Urlsafe key of an in-flight automation AIReport (overlap guard)."""

    _id = "active_report_key"


class LastRunAt(DBProperty[datetime]):
    """Timestamp of the most recent run start or completion."""

    _id = "last_run_at"


class LastScheduledRunAt(DBProperty[datetime]):
    """Target time of the latest claimed wakeup, independent of manual runs."""

    _id = "last_scheduled_run_at"


class LastStatus(DBProperty[str]):
    """Latest visible outcome: idle, running, executed, needs_review, skipped, failed."""

    _id = "last_status"

    @property
    def value(self) -> str:
        return str(self._read_db_value() or "idle")

    @value.setter
    def value(self, value: object) -> None:
        normalized = str(value or "idle").strip().casefold()
        if normalized not in AUTOMATION_STATUSES:
            raise ValueError(f"Unsupported automation status: {value!r}")
        self._write_db_value(normalized)


class LastReportKey(DBProperty[str]):
    """Urlsafe key of the most recent completed/review/failed AIReport."""

    _id = "last_report_key"


class LastSummary(DBProperty[str]):
    """Short plain-text summary of the latest run outcome."""

    _id = "last_summary"


class ConsecutiveFailures(DBProperty[int]):
    """Count of consecutive failed scheduled runs (auto-pauses at 3)."""

    _id = "consecutive_failures"

    @property
    def value(self) -> int:
        raw = self._read_db_value()
        return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) else 0

    @value.setter
    def value(self, value: object) -> None:
        parsed = int(cast(int | str, value or 0))
        self._write_db_value(max(0, parsed))


class LastCompletedRunAt(DBProperty[datetime]):
    """UTC timestamp of the last non-skipped, non-failed completed/review run."""

    _id = "last_completed_run_at"


class LastCompletedSummary(DBProperty[str]):
    """Bounded prior-run summary fed into subsequent runs for stateful continuity."""

    _id = "last_completed_summary"

    @property
    def value(self) -> str | None:
        raw = self._read_db_value()
        if raw is None:
            return None
        text = str(raw).strip()
        return text or None

    @value.setter
    def value(self, value: object) -> None:
        if value is None:
            self._write_db_value(None)
            return
        cleaned = str(value).strip()[:MAX_COMPLETED_SUMMARY_LENGTH]
        self._write_db_value(cleaned or None)


class TargetKey(DBProperty[str]):
    """Optional urlsafe key of a bound Saved Filter, Page, Category, or Project."""

    _id = "target_key"

    @property
    def value(self) -> str | None:
        raw = self._read_db_value()
        if not isinstance(raw, str):
            return None
        cleaned = raw.strip()
        return cleaned or None

    @value.setter
    def value(self, value: object) -> None:
        if value is None:
            self._write_db_value(None)
            return
        cleaned = str(value).strip()
        self._write_db_value(cleaned or None)


class TargetKind(DBProperty[str]):
    """Entity kind for TargetKey (filter, page, category, or project)."""

    _id = "target_kind"

    @property
    def value(self) -> str | None:
        raw = self._read_db_value()
        if not isinstance(raw, str):
            return None
        normalized = raw.strip().casefold()
        return normalized if normalized in AUTOMATION_TARGET_KINDS else None

    @value.setter
    def value(self, value: object) -> None:
        self._write_db_value(normalize_target_kind(value))


class Slug(DBProperty[str]):
    """Normalized per-user slug for inbound email plus-addressing (ai+<slug>@)."""

    _id = "slug"

    @property
    def value(self) -> str | None:
        raw = self._read_db_value()
        if not isinstance(raw, str):
            return None
        cleaned = raw.strip().casefold()
        return cleaned or None

    @value.setter
    def value(self, value: object) -> None:
        self._write_db_value(normalize_slug(value))
