"""3.0.0 data migration: backfill indexed completed_on and created timestamps on TaskHistory rows."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from google.cloud.datastore import Entity as DatastoreEntity

from ..core import KINDS
from .base import (
    MigrationChange,
    MigrationContext,
    MigrationResult,
    _result,
    scan_kind,
)

_EPOCH_UTC = datetime(1970, 1, 1, tzinfo=UTC)


def _normalize_timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        try:
            parsed = datetime.fromisoformat(cleaned)
        except ValueError:
            return None
        return parsed.astimezone(UTC) if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return None


def _normalize_task_history_timestamps(row: DatastoreEntity) -> MigrationChange:
    raw_completed = row.get("completed_on")
    raw_created = row.get("created")
    completed = _normalize_timestamp(raw_completed)
    created = _normalize_timestamp(raw_created)
    repairs: list[str] = []

    if completed is None and created is not None:
        completed = created
        repairs.append("Backfilled missing completed_on from created")
    elif created is None and completed is not None:
        created = completed
        repairs.append("Backfilled missing created from completed_on")
    elif completed is None and created is None:
        fallback = _normalize_timestamp(row.get("modified")) or _EPOCH_UTC
        completed = fallback
        created = fallback
        if fallback == _EPOCH_UTC:
            repairs.append("Backfilled missing task history timestamps with UTC epoch")
        else:
            repairs.append("Backfilled missing task history timestamps from modified")

    changed = False
    if raw_completed != completed or type(raw_completed) is not datetime:
        row["completed_on"] = completed
        changed = True
    if raw_created != created or type(raw_created) is not datetime:
        row["created"] = created
        changed = True

    for prop in ("completed_on", "created"):
        if prop in row.exclude_from_indexes:
            row.exclude_from_indexes.discard(prop)
            changed = True

    return MigrationChange(changed=changed, repairs=tuple(repairs))


def migrate_task_history_timestamps(context: MigrationContext) -> MigrationResult:
    """Ensure every TaskHistory row has indexed UTC completed_on and created timestamps."""
    result = _result("THS-001", "Backfill task history timestamps")
    scan_kind(
        result,
        context,
        KINDS.history,
        lambda row: row.get("type") == "task_history",
        _normalize_task_history_timestamps,
    )
    return result
