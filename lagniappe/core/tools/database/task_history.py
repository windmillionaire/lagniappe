"""Select a task's completion snapshots before loading their related entities."""

from dataclasses import dataclass
from datetime import UTC, date, datetime

from google.cloud.datastore import Entity, Key

from .core import DATA, KINDS


_LOCAL_LIMIT = 100
SERIES_MAX_LIMIT = 2000
_NEWEST = ("-completed_on", "-created", "__key__")
_OLDEST = ("completed_on", "created", "-__key__")


@dataclass(frozen=True, slots=True)
class HistoryCursor:
    read_time: datetime
    total: int
    reverse: bool
    boundary: bytes


@dataclass(frozen=True, slots=True)
class HistoryPagination:
    total: int
    page: int
    total_pages: int
    previous: HistoryCursor | None = None
    following: HistoryCursor | None = None


def sort_key(completed_on: object, created: object) -> tuple[datetime, datetime]:
    """Preserve the legacy ordering for dates, naive timestamps and absent fields."""
    def normalize(value: object) -> datetime:
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day, tzinfo=UTC)
        return datetime.min.replace(tzinfo=UTC)

    return normalize(completed_on), normalize(created)


def _count(key: Key, at: datetime, order: tuple[str, ...] = ()) -> int:
    query = DATA.datastore.query(kind=KINDS.history.value, ancestor=key)
    query.order = list(order)
    query.keys_only()
    result = DATA.datastore.aggregation_query(query).count(alias="total")
    return int(next(result.fetch(read_time=at))[0].value)


def _initial(key: Key, at: datetime) -> tuple[int, list[Entity] | None]:
    """Return the total and any rows that need local sorting."""
    query = DATA.datastore.query(kind=KINDS.history.value, ancestor=key)
    probe = query.fetch(limit=_LOCAL_LIMIT + 1, read_time=at)
    rows = list(probe)
    if len(rows) <= _LOCAL_LIMIT:
        return len(rows), rows

    # Datastore ordering excludes rows missing either timestamp. Only use
    # cursors if the index covers every completion in this snapshot.
    total = _count(key, at)
    if _count(key, at, _NEWEST) == total:
        return total, None

    if len(rows) < total:
        if probe.next_page_token:
            rows.extend(query.fetch(start_cursor=probe.next_page_token, read_time=at))
        else:
            rows = list(query.fetch(read_time=at))
    return len(rows), rows


def fetch_page(
    key: Key, *, page: int, page_size: int, cursor: HistoryCursor | None = None,
) -> tuple[list[Entity], HistoryPagination]:
    """Use one query for short histories and one per cursor step for long ones."""
    if page_size <= 0:
        raise ValueError("History page size must be positive")
    if cursor is None:
        at = datetime.now(UTC)
        total, local_rows = _initial(key, at)
    else:
        at, total = cursor.read_time, cursor.total
        local_rows = None

    pages = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(page, pages))
    start = (page - 1) * page_size
    if local_rows is not None:
        local_rows.sort(key=lambda r: sort_key(r.get("completed_on"), r.get("created")), reverse=True)
        return local_rows[start:start + page_size], HistoryPagination(total, page, pages)

    # Only a direct numbered link without a boundary needs an offset. Exhaust
    # the limited iterator because a single provider batch may be short.
    reverse = cursor is not None and cursor.reverse
    incoming = cursor.boundary if cursor else None
    query = DATA.datastore.query(
        kind=KINDS.history.value, ancestor=key, order=list(_OLDEST if reverse else _NEWEST),
    )
    results = query.fetch(
        limit=page_size, read_time=at, start_cursor=incoming,
        offset=0 if incoming else start,
    )
    selected = list(results)
    before, after = incoming, results.next_page_token
    if reverse:
        selected.reverse()
        before, after = after, before
    return selected, HistoryPagination(
        total, page, pages,
        previous=HistoryCursor(at, total, True, before) if before and page > 1 else None,
        following=HistoryCursor(at, total, False, after) if after and page < pages else None,
    )


def fetch_series_rows(
    key: Key, *, limit: int = SERIES_MAX_LIMIT,
) -> tuple[list[Entity], int, bool]:
    """Fetch up to `limit` newest raw TaskHistory rows without hydrating relations.

    Returns ``(rows, total_count, truncated)`` ordered newest-first. When
    legacy rows lack indexed ``completed_on``/``created`` fields (pre-THS-001),
    falls back cleanly to an unordered bounded scan sorted locally.
    """
    bounded_limit = max(1, min(int(limit), SERIES_MAX_LIMIT))
    at = datetime.now(UTC)

    ordered_query = DATA.datastore.query(
        kind=KINDS.history.value,
        ancestor=key,
        order=list(_NEWEST),
    )
    rows = list(ordered_query.fetch(limit=bounded_limit + 1, read_time=at))
    if len(rows) > bounded_limit:
        total = _count(key, at)
        return rows[:bounded_limit], max(total, bounded_limit + 1), True

    # Verify whether any legacy unindexed history rows were skipped by the
    # composite timestamp index (e.g., before THS-001 migration ran).
    total = _count(key, at)
    if total <= len(rows):
        return rows, len(rows), False

    unordered_query = DATA.datastore.query(
        kind=KINDS.history.value,
        ancestor=key,
    )
    fallback_rows = list(unordered_query.fetch(limit=bounded_limit + 1, read_time=at))
    truncated = len(fallback_rows) > bounded_limit or total > bounded_limit
    fallback_rows.sort(
        key=lambda row: sort_key(row.get("completed_on"), row.get("created")),
        reverse=True,
    )
    return fallback_rows[:bounded_limit], max(total, len(fallback_rows)), truncated
