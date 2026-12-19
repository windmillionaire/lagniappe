"""3.0.0 data migration: backfill persisted Page.linked_pages from submissions."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from google.cloud.datastore import Key

from .base import (
    MigrationContext,
    MigrationDataError,
    MigrationResult,
    _result,
    scan_kind,
)
from ..core import KINDS
from ..get import datastore_key


def _iter_submission_links(submission: Mapping[str, object]):
    for value in submission.values():
        if not isinstance(value, dict):
            continue
        if value.get("kind") in {"page", "user"} and isinstance(value.get("id"), str):
            yield value
            continue
        rows = value.get("rows")
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                for cell in row.values():
                    if (
                        isinstance(cell, dict)
                        and cell.get("kind") in {"page", "user"}
                        and isinstance(cell.get("id"), str)
                    ):
                        yield cell


def _extract_linked_page_keys(
    raw_submission: object,
    *,
    self_key: Key | None,
    live_pages: set[Key],
    user_pages: Mapping[Key, Key],
) -> list[Key]:
    if not raw_submission:
        return []
    if isinstance(raw_submission, str):
        try:
            parsed = json.loads(raw_submission)
        except json.JSONDecodeError as error:
            raise MigrationDataError("Page submission JSON is malformed") from error
    elif isinstance(raw_submission, dict):
        parsed = raw_submission
    else:
        return []
    if not isinstance(parsed, dict):
        return []

    linked: list[Key] = []
    seen: set[Key] = set()
    for link in _iter_submission_links(parsed):
        target_key = datastore_key(link.get("id"))
        if target_key is None:
            continue
        if target_key in user_pages:
            target_key = user_pages[target_key]
        if (
            target_key not in live_pages
            or target_key == self_key
            or target_key in seen
        ):
            continue
        seen.add(target_key)
        linked.append(target_key)
    return linked


def migrate_page_links(context: MigrationContext) -> MigrationResult:
    """Backfill indexed ``linked_pages`` on Page rows from submission links."""
    result = _result("PLK-001", "Backfill page linked_pages")
    live_pages: set[Key] = {
        row.key
        for row in context.query_factory(KINDS.instances).fetch_iter()
        if row.key is not None
        and row.get("type") == "page"
        and row.get("active", True)
    }
    user_pages: dict[Key, Key] = {}
    for row in context.query_factory(KINDS.users).fetch_iter():
        if row.key is None or row.get("type") != "user":
            continue
        page_key = row.get("page")
        if page_key is not None and page_key in live_pages:
            user_pages[row.key] = page_key

    def transform(row):
        desired = _extract_linked_page_keys(
            row.get("submission"),
            self_key=row.key,
            live_pages=live_pages,
            user_pages=user_pages,
        )
        existing = list(row.get("linked_pages") or ())
        excluded = "linked_pages" in row.exclude_from_indexes
        if existing == desired and not excluded:
            return False
        if desired:
            row["linked_pages"] = desired
        else:
            row.pop("linked_pages", None)
        row.exclude_from_indexes.discard("linked_pages")
        return True

    scan_kind(
        result,
        context,
        KINDS.instances,
        lambda row: row.get("type") == "page" and row.get("active", True),
        transform,
    )
    return result
