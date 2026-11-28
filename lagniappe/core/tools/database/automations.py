"""Datastore queries for personal AI Automations and their run history."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .core import KINDS
from .filter import Filter, Query, Results
from .get import datastore_key

if TYPE_CHECKING:
    from google.cloud.datastore import Entity
    from .get import Identifier


def _empty_results() -> Results[Entity]:
    return Results([], None)


def user_automations(
    user_key: Identifier, *, limit: int | None = None
) -> list[Entity]:
    """Fetch all Automations owned by a user, newest first."""
    owner_key = datastore_key(user_key)
    if not owner_key:
        return []
    query = (
        Query(KINDS.automations)
        .filter(Filter().eq("user", owner_key))
        .order("-created")
    )
    if limit is not None:
        return query.limit(limit).fetch().results
    return query.fetch_all()


def count_active_scheduled(
    user_key: Identifier, *, exclude_key: Identifier = None
) -> int:
    """Count enabled scheduled Automations owned by a user."""
    owner_key = datastore_key(user_key)
    if not owner_key:
        return 0
    excluded = datastore_key(exclude_key) if exclude_key is not None else None
    rows = (
        Query(KINDS.automations)
        .filter(Filter().eq("user", owner_key).eq("enabled", True))
        .fetch_all()
    )
    count = 0
    for row in rows:
        if excluded is not None and row.key == excluded:
            continue
        if str(row.get("trigger") or "manual") in {"daily", "weekly", "monthly"}:
            count += 1
    return count


def automation_reports(
    automation_key: Identifier,
    *,
    start_cursor: str | None = None,
    limit: int | None = 20,
) -> Results[Entity]:
    """Fetch paginated AIReport run rows parented under one Automation, newest first."""
    parent_key = datastore_key(automation_key)
    if not parent_key:
        return _empty_results()
    return (
        Query(KINDS.activity)
        .ancestor(parent_key)
        .filter(Filter().eq("type", "report"))
        .order("-created")
        .limit(limit)
        .cursor(start_cursor)
        .fetch()
    )


def all_automation_reports(automation_key: Identifier) -> list[Entity]:
    """Fetch all AIReport run rows parented under one Automation, newest first."""
    parent_key = datastore_key(automation_key)
    if not parent_key:
        return []
    return (
        Query(KINDS.activity)
        .ancestor(parent_key)
        .filter(Filter().eq("type", "report"))
        .order("-created")
        .fetch_all()
    )
