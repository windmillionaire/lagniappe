"""Datastore read queries for all entity types."""

from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta, UTC
from typing import Literal, Protocol, TypedDict, Unpack, cast, overload

from google.cloud.datastore import Entity, Key

from ...restrictions import QueryHashes, Restriction
from .core import DATA, KINDS
from .filter import Filter, Query, Results
from config.datastore import decode_urlsafe_key, encode_urlsafe_key


class _Keyed(Protocol):
    @property
    def key(self) -> Key | None: ...


type Identifier = Key | _Keyed | str | None


class TaskFilters(TypedDict, total=False):
    project: Identifier
    model: Identifier
    hashes: QueryHashes | None
    completed: bool
    assigned_to: Identifier


def _empty_results() -> Results[Entity]:
    return Results([], None)


_SCAN_CURSOR_PREFIX = "scan:"
_SCAN_MAX_ROUNDS = 10
_SCAN_MAX_ROWS = 500


def _dedupe_hashes(hashes: QueryHashes | None) -> list[str] | None:
    if hashes is None or Restriction.is_unrestricted(hashes):
        return None
    return list(dict.fromkeys(hashes))


def _row_requires_any(row: Entity, hash_set: frozenset[str]) -> bool:
    return any(item in hash_set for item in (row.get("requires") or ()))


def _sort_rows_by_order(rows: list[Entity], order: str) -> list[Entity]:
    descending = order.startswith("-")
    field = order[1:] if descending else order
    present = [row for row in rows if row.get(field) is not None]
    missing = [row for row in rows if row.get(field) is None]
    present.sort(key=lambda row: row[field], reverse=descending)
    return present + missing if descending else missing + present


def _scan_fetch_paginated(
    kind: KINDS,
    base_filter: Filter,
    predicate: Callable[[Entity], bool],
    *,
    order: str,
    limit: int,
    start_cursor: str | None,
) -> Results[Entity]:
    """Paginate an oversized permission set via a bounded scoped Datastore scan."""
    ds_cursor = (
        start_cursor[len(_SCAN_CURSOR_PREFIX) :]
        if start_cursor and start_cursor.startswith(_SCAN_CURSOR_PREFIX)
        else None
    )
    matched: list[Entity] = []
    scanned = 0
    rounds = 0
    while True:
        remaining = limit - len(matched)
        if remaining <= 0 or scanned >= _SCAN_MAX_ROWS:
            break
        if rounds >= _SCAN_MAX_ROUNDS and matched:
            break
        batch = (
            Query(kind)
            .filter(base_filter)
            .order(order)
            .limit(remaining)
            .cursor(ds_cursor)
            .fetch()
        )
        if not batch.results:
            ds_cursor = None
            break
        scanned += len(batch.results)
        rounds += 1
        matched.extend(row for row in batch.results if predicate(row))
        ds_cursor = batch.next_cursor
        if not ds_cursor or len(batch.results) < remaining:
            ds_cursor = None
            break
    next_cursor = f"{_SCAN_CURSOR_PREFIX}{ds_cursor}" if ds_cursor else None
    return Results(matched, next_cursor)


def _chunked_fetch_all(
    kind: KINDS,
    filter_builder: Callable[[list[str]], Filter],
    hashes: list[str],
    *,
    chunk_size: int,
    order: str | None = None,
) -> list[Entity]:
    seen: dict[Key, Entity] = {}
    for offset in range(0, len(hashes), chunk_size):
        chunk = hashes[offset : offset + chunk_size]
        q = Query(kind).filter(filter_builder(chunk))
        if order:
            q.order(order)
        for row in q.fetch_all():
            if row.key is not None:
                seen[row.key] = row
    rows = list(seen.values())
    return _sort_rows_by_order(rows, order) if order else rows


# --- Keys ---


@overload
def urlsafe_key(identifier: Key) -> str: ...


@overload
def urlsafe_key(identifier: object) -> str | None: ...


def urlsafe_key(identifier: object) -> str | None:
    """Convert an identifier to its URL-safe base64 key string."""
    key = datastore_key(identifier)
    if key:
        return encode_urlsafe_key(key)

    return None


def datastore_key(identifier: object) -> Key | None:
    """Resolve a live key, keyed entity, or urlsafe string without rebinding."""
    if identifier is None:
        return None
    elif isinstance(identifier, Key):
        return identifier
    elif hasattr(identifier, "key"):
        # Framework entities and SDK records both expose their own key.
        return cast(_Keyed, identifier).key
    elif isinstance(identifier, str):
        try:
            return decode_urlsafe_key(identifier)
        except (ValueError, UnicodeError):
            return None
    return None


def is_urlsafe_key(identifier: str | bytes) -> bool:
    """Return True if the identifier is a valid URL-safe Datastore key."""
    try:
        decode_urlsafe_key(identifier)
        return True
    except (ValueError, UnicodeError):
        return False


# --- Entities ---


def entity(identifier: Identifier) -> Entity | None:
    """Fetch a single Datastore entity by key, entity, or URL-safe string."""
    if isinstance(identifier, Entity):
        return identifier

    key = datastore_key(identifier)

    return DATA.datastore.get(key) if key else None


def reserved(kind: str | None = None) -> Entity | dict[str, Entity]:
    """Return reserved models, optionally filtered to a single kind by type."""
    results = Query(KINDS.models).filter(Filter().eq("reserved", True)).fetch_all()
    reserved = {m["type"]: m for m in results}
    return reserved[kind] if kind else reserved


def entities(*keys: Identifier | list[Key] | set[Key]) -> list[Entity]:
    """Fetch multiple entities by keys, accepting keys, lists, or sets."""
    if not keys:
        return []

    all_keys = set()
    for key in keys:
        if isinstance(key, list):
            all_keys.update(key)
        elif isinstance(key, set):
            all_keys |= key
        elif key:
            all_keys.add(datastore_key(key))

    valid_keys = [k for k in all_keys if k]
    if not valid_keys:
        return []

    if len(valid_keys) <= 1000:
        return DATA.datastore.get_multi(valid_keys)
    results: list[Entity] = []
    for offset in range(0, len(valid_keys), 1000):
        results.extend(DATA.datastore.get_multi(valid_keys[offset : offset + 1000]))
    return results


# --- Users ---


def user(email: str) -> Entity | None:
    """Fetch a single user entity by email address."""
    return Query(KINDS.users).filter(Filter().eq("email", email)).fetch_one()


def users(start_cursor: str | None = None, hashes: QueryHashes | None = Restriction.UNRESTRICTED, group: Key | None = None, limit: int | None = 25) -> Results[Entity]:
    """Fetch a paginated list of users, optionally filtered by hashes or group."""
    if Restriction.is_denied(hashes):
        return _empty_results()

    hash_list = _dedupe_hashes(hashes)
    if hash_list is not None and len(hash_list) > IN_QUERY_CHUNK_SIZE:
        if not limit:
            rows = _chunked_fetch_all(
                KINDS.users,
                lambda chunk: Filter().contains("hash", chunk),
                hash_list,
                chunk_size=IN_QUERY_CHUNK_SIZE,
                order="-modified",
            )
            return Results(rows, None)
        hash_set = frozenset(hash_list)
        return _scan_fetch_paginated(
            KINDS.users,
            Filter(),
            lambda row: row.get("hash") in hash_set,
            order="-modified",
            limit=limit,
            start_cursor=start_cursor,
        )

    f = Filter()
    if hash_list is not None:
        f.contains("hash", hash_list)
    elif group:
        f.eq("groups", group)

    q = (
        Query(KINDS.users)
        .filter(f)
        .order("-modified")
        .limit(limit)
        .cursor(start_cursor)
    )
    return q.fetch()


def groups(hashes: QueryHashes = Restriction.UNRESTRICTED) -> list[Entity]:
    """Fetch all group models, optionally restricted to the given hashes."""
    if Restriction.is_denied(hashes):
        return []
    hash_list = _dedupe_hashes(hashes)
    if hash_list is not None and len(hash_list) > IN_QUERY_CHUNK_SIZE:
        return _chunked_fetch_all(
            KINDS.models,
            lambda chunk: Filter().eq("type", "group").requires(chunk),
            hash_list,
            chunk_size=IN_QUERY_CHUNK_SIZE,
        )
    return (
        Query(KINDS.models)
        .filter(Filter().eq("type", "group").requires(hash_list if hash_list is not None else hashes))
        .fetch_all()
    )


def public_group() -> Entity | None:
    """Fetch the built-in public group model."""
    public = (
        Query(KINDS.models)
        .filter(Filter().eq("type", "public_group").eq("name", "public"))
        .fetch_one()
    )
    if public:
        return public

    return (
        Query(KINDS.models)
        .filter(Filter().eq("type", "group").eq("name", "public"))
        .fetch_one()
    )


# --- Home ---


@overload
def models(
    model_type: str, start_cursor: str | None = None, limit: Literal[10] = 10,
    hashes: QueryHashes = Restriction.UNRESTRICTED,
) -> Results[Entity]: ...


@overload
def models(
    model_type: str, start_cursor: str | None = None, limit: int | None = 10,
    hashes: QueryHashes = Restriction.UNRESTRICTED,
) -> Results[Entity] | list[Entity]: ...


def models(
    model_type: str, start_cursor: str | None = None, limit: int | None = 10,
    hashes: QueryHashes = Restriction.UNRESTRICTED,
) -> Results[Entity] | list[Entity]:
    """Fetch active models of a given type with optional pagination."""
    if Restriction.is_denied(hashes):
        return _empty_results() if limit else []

    hash_list = _dedupe_hashes(hashes)
    if hash_list is not None and len(hash_list) > IN_QUERY_CHUNK_SIZE:
        if not limit:
            rows = _chunked_fetch_all(
                KINDS.models,
                lambda chunk: Filter().eq("type", model_type).eq("active", True).requires(chunk),
                hash_list,
                chunk_size=IN_QUERY_CHUNK_SIZE,
            )
            return [e for e in rows if not e.get("reserved")]
        hash_set = frozenset(hash_list)
        return _scan_fetch_paginated(
            KINDS.models,
            Filter().eq("type", model_type).eq("active", True),
            lambda row: _row_requires_any(row, hash_set),
            order="-modified",
            limit=limit,
            start_cursor=start_cursor,
        )

    f = Filter().eq("type", model_type).eq("active", True).requires(
        hash_list if hash_list is not None else hashes
    )

    if not limit:
        return [
            e
            for e in Query(KINDS.models).filter(f).fetch_all()
            if not e.get("reserved")
        ]

    return (
        Query(KINDS.models)
        .filter(f)
        .order("-modified")
        .limit(limit)
        .cursor(start_cursor)
        .fetch()
    )


def recent_pages(start_cursor: str | None = None, limit: int = 10,
                 hashes: QueryHashes = Restriction.UNRESTRICTED) -> Results[Entity]:
    """Fetch recent active pages with optional permission restrictions."""
    if Restriction.is_denied(hashes):
        return _empty_results()

    hash_list = _dedupe_hashes(hashes)
    if hash_list is not None and len(hash_list) > IN_QUERY_CHUNK_SIZE:
        if not limit:
            rows = _chunked_fetch_all(
                KINDS.instances,
                lambda chunk: Filter().eq("type", "page").eq("active", True).requires(chunk),
                hash_list,
                chunk_size=IN_QUERY_CHUNK_SIZE,
                order="-modified",
            )
            return Results(rows, None)
        hash_set = frozenset(hash_list)
        return _scan_fetch_paginated(
            KINDS.instances,
            Filter().eq("type", "page").eq("active", True),
            lambda row: _row_requires_any(row, hash_set),
            order="-modified",
            limit=limit,
            start_cursor=start_cursor,
        )

    return (
        Query(KINDS.instances)
        .filter(
            Filter()
            .eq("type", "page")
            .eq("active", True)
            .requires(hash_list if hash_list is not None else hashes)
        )
        .order("-modified")
        .limit(limit)
        .cursor(start_cursor)
        .fetch()
    )


def category_by_name(name: str) -> Entity | None:
    """Fetch an active category model by exact name."""
    return (
        Query(KINDS.models)
        .filter(Filter().eq("type", "category").eq("name", name).eq("active", True))
        .fetch_one()
    )


def all_models() -> Iterator[Entity]:
    """Iterate over all active models."""
    return Query(KINDS.models).filter(Filter().eq("active", True)).fetch_iter()


def all_instances() -> Iterator[Entity]:
    """Iterate over all active instances."""
    return Query(KINDS.instances).fetch_iter()


def all_files() -> Iterator[Entity]:
    """Iterate over all file entities."""
    return Query(KINDS.files).fetch_iter()


def public_files(public_id: str) -> list[Entity]:
    """Fetch file records matching a public_id."""
    return (
        Query(KINDS.files)
        .filter(Filter().eq("public_id", public_id))
        .fetch_all()
    )


def discoverable_file_rows() -> list[Entity]:
    """Fetch candidate public file rows; callers enforce active/file/settings."""
    return (
        Query(KINDS.files)
        .filter(Filter().eq("public", True))
        .fetch_all()
    )


def all_users() -> Iterator[Entity]:
    """Iterate over all user entities."""
    return Query(KINDS.users).fetch_iter()


# --- Pages ---


def public_pages(public_id: str) -> list[Entity]:
    """Fetch all page instances sharing a public_id."""
    return (
        Query(KINDS.instances)
        .filter(Filter().eq("type", "page").eq("public_id", public_id))
        .fetch_all()
    )


def discoverable_page_rows() -> list[Entity]:
    """Fetch candidate public rows; callers enforce active/type/page settings."""
    return (
        Query(KINDS.instances)
        .filter(Filter().eq("public", True))
        .fetch_all()
    )


@overload
def pages(category_key: Key, form: _Keyed | None = None, start_cursor: str | None = None,
          limit: int | None = 25, hashes: QueryHashes = Restriction.UNRESTRICTED) -> Results[Entity]: ...

@overload
def pages(category_key: object, form: _Keyed | None = None, start_cursor: str | None = None,
          limit: Literal[25] = 25, hashes: QueryHashes = Restriction.UNRESTRICTED) -> Results[Entity]: ...

@overload
def pages(category_key: object, form: _Keyed | None = None, start_cursor: str | None = None,
          limit: int | None = 25, hashes: QueryHashes = Restriction.UNRESTRICTED) -> Results[Entity] | list[Entity]: ...

def pages(
    category_key: object,
    form: _Keyed | None = None,
    start_cursor: str | None = None,
    limit: int | None = 25,
    hashes: QueryHashes = Restriction.UNRESTRICTED,
) -> Results[Entity] | list[Entity]:
    """Fetch paginated pages belonging to a category."""
    if Restriction.is_denied(hashes):
        return _empty_results()

    if not limit and not category_key:
        return (
            Query(KINDS.instances)
            .filter(Filter().eq("active", True).eq("type", "page"))
            .fetch_all()
        )

    category_key = datastore_key(category_key)
    form_key = form.key if form else None

    def _base_filter() -> Filter:
        return Filter().any_of(
            Filter()
            .eq("active", True)
            .eq("type", "page")
            .eq("form", form_key)
            .eq("categories", category_key),
            Filter()
            .eq("active", True)
            .eq("type", "page")
            .eq("model", category_key)
            .eq("form", form_key),
        )

    hash_list = _dedupe_hashes(hashes)
    page_hash_budget = IN_QUERY_CHUNK_SIZE // 2
    if hash_list is not None and len(hash_list) > page_hash_budget:
        if not limit:
            rows = _chunked_fetch_all(
                KINDS.instances,
                lambda chunk: _base_filter().requires(chunk),
                hash_list,
                chunk_size=page_hash_budget,
                order="-modified",
            )
            return Results(rows, None)
        hash_set = frozenset(hash_list)
        return _scan_fetch_paginated(
            KINDS.instances,
            _base_filter(),
            lambda row: _row_requires_any(row, hash_set),
            order="-modified",
            limit=limit,
            start_cursor=start_cursor,
        )

    f = _base_filter().requires(hash_list if hash_list is not None else hashes)

    return (
        Query(KINDS.instances)
        .filter(f)
        .order("-modified")
        .limit(limit)
        .cursor(start_cursor)
        .fetch()
    )


# --- Files ---


def page_files(page_key: Identifier) -> list[Entity]:
    """Fetch Files owned directly by the Page."""
    return (
        Query(KINDS.files)
        .filter(Filter().eq("page", datastore_key(page_key)))
        .fetch_all()
    )


def pages_files(page_keys: Iterable[Identifier]) -> list[Entity]:
    """Fetch Files owned directly by any of the given Pages in IN-chunked batches."""
    keys = list(
        dict.fromkeys(
            k for raw in page_keys if (k := datastore_key(raw)) is not None
        )
    )
    if not keys:
        return []
    if len(keys) == 1:
        return page_files(keys[0])
    rows: list[Entity] = []
    for offset in range(0, len(keys), IN_QUERY_CHUNK_SIZE):
        chunk = keys[offset : offset + IN_QUERY_CHUNK_SIZE]
        rows.extend(
            Query(KINDS.files).filter(Filter().contains("page", chunk)).fetch_all()
        )
    return rows


def ingress_files() -> list[Entity]:
    """Fetch all file entities with type 'ingress'."""
    return Query(KINDS.files).filter(Filter().eq("type", "ingress")).fetch_all()


# --- Projects ---


def model_tasks(project: _Keyed) -> list[Entity]:
    """Fetch all task model entities that are children of a project."""
    return (
        Query(KINDS.models)
        .ancestor(project.key)
        .filter(Filter().eq("type", "model"))
        .fetch_all()
    )


# --- Tasks ---

# Lower bound so ``>=`` matches only instances that have ``due_date`` indexed.
_TASK_DUE_MIN = datetime(1, 1, 1, tzinfo=UTC)


def _tasks_filter(
    project: Identifier = None,
    model: Identifier = None,
    hashes: QueryHashes | None = None,
    completed: bool = False,
    assigned_to: Identifier = None,
) -> Filter:
    f = Filter().eq("type", "task").eq("active", True).eq("completed", completed)
    if model:
        f.eq("model", datastore_key(model))
    elif project:
        f.eq("project", datastore_key(project))

    assigned_to_key = datastore_key(assigned_to)
    if (
        assigned_to_key is not None
        and hashes is not None
        and not Restriction.is_unrestricted(hashes)
    ):
        if Restriction.is_denied(hashes):
            f.eq("assigned_to", assigned_to_key)
        else:
            f.any_of(
                Filter().requires(hashes),
                Filter().eq("assigned_to", assigned_to_key),
            )
    elif hashes is not None:
        f.requires(hashes)
    return f


def _chunked_tasks_fetch(
    hash_list: list[str],
    *,
    project: Identifier = None,
    model: Identifier = None,
    completed: bool = False,
    assigned_to_key: Key | None = None,
    apply_bounds: Callable[[Filter], object] | None = None,
    order: str | None = None,
) -> list[Entity]:
    chunks: list[tuple[list[str], Key | None]] = []
    if assigned_to_key is not None:
        first_limit = IN_QUERY_CHUNK_SIZE - 1
        chunks.append((hash_list[:first_limit], assigned_to_key))
        offset = first_limit
    else:
        offset = 0
    while offset < len(hash_list):
        chunks.append((hash_list[offset : offset + IN_QUERY_CHUNK_SIZE], None))
        offset += IN_QUERY_CHUNK_SIZE

    seen: dict[Key, Entity] = {}
    for chunk, chunk_assigned in chunks:
        f = _tasks_filter(
            project,
            model,
            chunk,
            completed,
            chunk_assigned,
        )
        if apply_bounds is not None:
            apply_bounds(f)
        q = Query(KINDS.instances).filter(f)
        if order:
            q.order(order)
        for row in q.fetch_all():
            if row.key is not None:
                seen[row.key] = row
    rows = list(seen.values())
    return _sort_rows_by_order(rows, order) if order else rows


def _fetch_tasks(
    start_cursor: str | None,
    limit: int | None,
    kwargs: TaskFilters,
    *,
    order: str = "-modified",
    due_date: Literal["any", "present", "missing"] = "any",
    due_after: datetime | None = None,
    due_before: datetime | None = None,
) -> Results[Entity]:
    hashes = kwargs.get("hashes")
    assigned_to_key = datastore_key(kwargs.get("assigned_to"))
    if Restriction.is_denied(hashes) and assigned_to_key is None:
        return _empty_results()

    def _apply_bounds(target: Filter) -> None:
        if due_date == "present":
            lower = due_after if due_after is not None else _TASK_DUE_MIN
            target.ge("due_date", lower)
            if due_before is not None:
                target.lt("due_date", due_before)
        elif due_date == "missing":
            target.is_null("due_date")

    hash_list = _dedupe_hashes(hashes)
    task_hash_budget = (
        IN_QUERY_CHUNK_SIZE - 1 if assigned_to_key is not None else IN_QUERY_CHUNK_SIZE
    )
    if hash_list is not None and len(hash_list) > task_hash_budget:
        if not limit:
            rows = _chunked_tasks_fetch(
                hash_list,
                project=kwargs.get("project"),
                model=kwargs.get("model"),
                completed=kwargs.get("completed", False),
                assigned_to_key=assigned_to_key,
                apply_bounds=_apply_bounds,
                order=order,
            )
            return Results(rows, None)
        base_filter = _tasks_filter(
            kwargs.get("project"),
            kwargs.get("model"),
            hashes=None,
            completed=kwargs.get("completed", False),
            assigned_to=None,
        )
        _apply_bounds(base_filter)
        hash_set = frozenset(hash_list)
        return _scan_fetch_paginated(
            KINDS.instances,
            base_filter,
            lambda row: (
                _row_requires_any(row, hash_set)
                or (
                    assigned_to_key is not None
                    and row.get("assigned_to") == assigned_to_key
                )
            ),
            order=order,
            limit=limit,
            start_cursor=start_cursor,
        )

    f = _tasks_filter(
        kwargs.get("project"),
        kwargs.get("model"),
        hash_list if hash_list is not None else hashes,
        kwargs.get("completed", False),
        kwargs.get("assigned_to"),
    )
    _apply_bounds(f)

    q = Query(KINDS.instances).filter(f).order(order)
    if limit:
        q.limit(limit)
    if start_cursor:
        q.cursor(start_cursor)

    return q.fetch()


def tasks(
    start_cursor: str | None = None, limit: int | None = 25, **kwargs: Unpack[TaskFilters]
) -> Results[Entity]:
    """Fetch paginated task instances with optional model, project, and completion filters."""
    return _fetch_tasks(start_cursor, limit, kwargs)


def tasks_with_due_dates(
    start_cursor: str | None = None, limit: int | None = 25, **kwargs: Unpack[TaskFilters]
) -> Results[Entity]:
    """Paginate incomplete active tasks that have a due date, ordered soonest first."""
    return _fetch_tasks(
        start_cursor, limit, kwargs, order="due_date", due_date="present"
    )


def tasks_without_due_dates(
    start_cursor: str | None = None, limit: int | None = 25, **kwargs: Unpack[TaskFilters]
) -> Results[Entity]:
    """Paginate tasks with no due date, most recently modified first."""
    return _fetch_tasks(start_cursor, limit, kwargs, due_date="missing")


def page_tasks(page: _Keyed) -> list[Entity]:
    """Fetch all tasks linked to, owned by, or assigned to a page."""
    f = Filter().any_of(
        Filter().eq("type", "task").eq("linked_pages", page.key),
        Filter().eq("type", "task").eq("page", page.key),
        Filter().eq("type", "task").eq("assigned_to", page.key),
    )

    return Query(KINDS.instances).filter(f).fetch_all()


def page_tasks_with_history(page: _Keyed) -> list[Entity]:
    """Fetch tasks currently owned by the page and their complete history."""
    f = Filter().eq("type", "task").eq("page", page.key)
    tasks = Query(KINDS.instances).filter(f).fetch_all()
    if not tasks:
        return []
    # A snapshot records the page at completion. Its task ancestor owns it
    # even after the task moves to another page.
    if len(tasks) == 1:
        return tasks + task_history(tasks[0])
    return tasks + tasks_history(task.key for task in tasks if task.key is not None)


def pages_tasks(page_keys: Iterable[Identifier]) -> list[Entity]:
    """Fetch Tasks owned directly by any of the given Pages in IN-chunked batches."""
    keys = list(
        dict.fromkeys(
            k for raw in page_keys if (k := datastore_key(raw)) is not None
        )
    )
    if not keys:
        return []
    rows: list[Entity] = []
    for offset in range(0, len(keys), IN_QUERY_CHUNK_SIZE):
        chunk = keys[offset : offset + IN_QUERY_CHUNK_SIZE]
        rows.extend(
            row
            for row in Query(KINDS.instances)
            .filter(Filter().contains("page", chunk))
            .fetch_all()
            if row.get("type") == "task"
        )
    return rows


def _user_open_tasks_filter(page: _Keyed) -> Filter:
    return Filter().any_of(
        Filter()
        .eq("type", "task")
        .eq("active", True)
        .eq("completed", False)
        .eq("page", page.key),
        Filter()
        .eq("type", "task")
        .eq("active", True)
        .eq("completed", False)
        .eq("assigned_to", page.key),
    )


def user_task_count(page: _Keyed) -> int:
    """Count tasks owned by or assigned to a page."""
    return Query(KINDS.instances).filter(_user_open_tasks_filter(page)).count()


def user_open_tasks(page: _Keyed) -> list[Entity]:
    """Fetch active incomplete tasks owned by or assigned to a page."""
    return Query(KINDS.instances).filter(_user_open_tasks_filter(page)).fetch_all()


def home_tasks(
    scope: str,
    *,
    start_cursor: str | None = None,
    limit: int = 10,
    hashes: QueryHashes = Restriction.UNRESTRICTED,
    assigned_to: Identifier = None,
    due_after: datetime | None = None,
    due_before: datetime | None = None,
) -> Results[Entity]:
    """Fetch one paginated slice of Home tasks for ``overdue``, ``due``, or ``unscheduled``."""
    if Restriction.is_denied(hashes) and assigned_to is None:
        return _empty_results()

    filters: TaskFilters = {
        "hashes": hashes,
        "completed": False,
        "assigned_to": assigned_to,
    }
    if scope == "unscheduled":
        return _fetch_tasks(
            start_cursor,
            limit,
            filters,
            order="-modified",
            due_date="missing",
        )
    if scope == "overdue":
        return _fetch_tasks(
            start_cursor,
            limit,
            filters,
            order="due_date",
            due_date="present",
            due_before=due_before,
        )
    return _fetch_tasks(
        start_cursor,
        limit,
        filters,
        order="due_date",
        due_date="present",
        due_after=due_after,
        due_before=due_before,
    )


def due_tasks(
    hashes: QueryHashes = Restriction.UNRESTRICTED,
    assigned_to: Identifier = None,
    *,
    before: datetime | None = None,
) -> list[Entity]:
    """Fetch incomplete active tasks due on or before ``before`` (default: next 7 days)."""
    assigned_to_key = datastore_key(assigned_to)
    if Restriction.is_denied(hashes) and assigned_to_key is None:
        return []

    cutoff = before if before is not None else datetime.now(UTC) + timedelta(days=7)
    hash_list = _dedupe_hashes(hashes)
    task_hash_budget = (
        IN_QUERY_CHUNK_SIZE - 1 if assigned_to_key is not None else IN_QUERY_CHUNK_SIZE
    )
    if hash_list is not None and len(hash_list) > task_hash_budget:
        return _chunked_tasks_fetch(
            hash_list,
            completed=False,
            assigned_to_key=assigned_to_key,
            apply_bounds=lambda target: target.ge("due_date", _TASK_DUE_MIN).le(
                "due_date", cutoff
            ),
            order="due_date",
        )

    f = _tasks_filter(
        hashes=hash_list if hash_list is not None else hashes,
        completed=False,
        assigned_to=assigned_to,
    )
    f.ge("due_date", _TASK_DUE_MIN).le("due_date", cutoff)

    return Query(KINDS.instances).filter(f).order("due_date").fetch_all()


def open_assigned_tasks(
    hashes: QueryHashes = Restriction.UNRESTRICTED,
    assigned_to: Identifier = None,
) -> list[Entity]:
    """Fetch all incomplete active tasks assigned to a user page (with or without due dates)."""
    assigned_to_key = datastore_key(assigned_to)
    if Restriction.is_denied(hashes) and assigned_to_key is None:
        return []
    hash_list = _dedupe_hashes(hashes)
    task_hash_budget = (
        IN_QUERY_CHUNK_SIZE - 1 if assigned_to_key is not None else IN_QUERY_CHUNK_SIZE
    )
    if hash_list is not None and len(hash_list) > task_hash_budget:
        return _chunked_tasks_fetch(
            hash_list,
            completed=False,
            assigned_to_key=assigned_to_key,
        )
    f = _tasks_filter(
        hashes=hash_list if hash_list is not None else hashes,
        completed=False,
        assigned_to=assigned_to,
    )
    return Query(KINDS.instances).filter(f).fetch_all()


def task_history(task: _Keyed) -> list[Entity]:
    """Fetch all history entries for a task."""
    return Query(KINDS.history).ancestor(task.key).fetch_all()


def tasks_history(task_keys: Iterable[Identifier]) -> list[Entity]:
    """Fetch all TaskHistory rows owned by any of the given Tasks in IN-chunked batches."""
    keys = list(
        dict.fromkeys(
            k for raw in task_keys if (k := datastore_key(raw)) is not None
        )
    )
    if not keys:
        return []
    if len(keys) == 1:
        return Query(KINDS.history).ancestor(keys[0]).fetch_all()
    seen: dict[Key, Entity] = {}
    for offset in range(0, len(keys), IN_QUERY_CHUNK_SIZE):
        chunk = keys[offset : offset + IN_QUERY_CHUNK_SIZE]
        for row in (
            Query(KINDS.history)
            .filter(Filter().contains("task", chunk))
            .fetch_all()
        ):
            if row.key is not None and row.get("type") in {None, "task_history"}:
                seen[row.key] = row
    return list(seen.values())


def latest_task_history(task: _Keyed) -> Entity | None:
    """Fetch the most recent history entry for a task."""
    return Query(KINDS.history).ancestor(task.key).order("-created").fetch_one()


def document_history(entity: _Keyed) -> list[Entity]:
    """Fetch direct document-history children for an entity."""
    rows = (
        Query(KINDS.history)
        .ancestor(entity.key)
        .filter(Filter().eq("type", "document_history"))
        .fetch_all()
    )
    # Datastore assigns a key to every persisted query result.
    return [row for row in rows if cast(Key, row.key).parent == entity.key]


# --- Filters ---


def filters(entity: Identifier, user_key: Identifier = None) -> list[Entity]:
    """Fetch saved filters for an entity, optionally scoped to a user."""
    entity_key = datastore_key(entity)
    user_key = datastore_key(user_key) or user_key

    if not entity_key:
        return []

    query = Query(KINDS.filters).ancestor(entity_key)
    if user_key:
        query.filter(Filter().eq("creator", user_key))

    return query.fetch_all()


def filters_referencing(entity: Identifier) -> list[Entity]:
    """Fetch saved filters whose conditions reference an entity."""
    entity_key = datastore_key(entity)
    if not entity_key:
        return []

    return Query(KINDS.filters).filter(Filter().eq("related", entity_key)).fetch_all()


def all_saved_filters() -> list[Entity]:
    """Fetch all saved filters across the workspace."""
    return Query(KINDS.filters).fetch_all()


def saved_filter_by_hash(filter_hash: str) -> Entity | None:
    """Fetch one saved filter by its public hash without Redis indexing."""
    raw = str(filter_hash or "").strip()
    if not raw:
        return None
    return Query(KINDS.filters).filter(Filter().eq("hash", raw)).fetch_one()


# --- Forms ---


def forms(start_cursor: str | None = None, limit: int | None = 25) -> Results[Entity]:
    """Fetch a paginated list of active form models."""
    f = Filter().eq("type", "form").eq("active", True)
    return (
        Query(KINDS.models)
        .filter(f)
        .order("-modified")
        .limit(limit)
        .cursor(start_cursor)
        .fetch()
    )


def form_users(*forms: _Keyed) -> list[Entity]:
    """Find categories and models that reference any of the given forms."""
    form_keys = list(dict.fromkeys(f.key for f in forms))
    if not form_keys:
        return []

    parents = {}
    project_keys = set()
    # Two reference properties per Form: keep each OR within 30 disjunctions.
    # Filter types locally so this needs only the existing property indexes.
    for start in range(0, len(form_keys), 15):
        batch = form_keys[start:start + 15]
        references = Filter().any_of(
            Filter().contains("form", batch),
            Filter().contains("forms", batch),
        )
        for model in Query(KINDS.models).filter(references).fetch_iter():
            if model.get("type") not in {"category", "model"}:
                continue
            parents[model.key] = model
            if model.get("type") == "model":
                project_keys.add(cast(Key, model.key).parent)

    return list(parents.values()) + entities(list(project_keys))


def iter_form_instance_users(form_key: Key) -> Iterator[Entity]:
    """Stream instances referencing a form in Datastore query order."""
    return Query(KINDS.instances).filter(Filter().eq("form", form_key)).fetch_iter()


def form_instance_users(form_key: Key) -> list[Entity]:
    """Fetch all instances that reference a given form."""
    return list(iter_form_instance_users(form_key))


# --- Activity ---


def activity(parent: Identifier, types: str | Iterable[str] | None = ("note", "notification")) -> list[Entity]:
    """Fetch activity items belonging to ``parent``."""
    parent_key = datastore_key(parent)
    if not parent_key:
        return []

    activity_types = [types] if isinstance(types, str) else list(types or [])
    f = Filter()
    if len(activity_types) == 1:
        f.eq("type", activity_types[0])
    elif activity_types:
        f.contains("type", activity_types)

    return (
        Query(KINDS.activity)
        .ancestor(parent_key)
        .filter(f)
        .order("-created")
        .fetch_all()
    )


def home_notes(user: Identifier) -> list[Entity]:
    """Fetch Home-scope notes visible to ``user``."""
    note_filter = Filter().eq("type", "note").eq("scope", "home")
    notes = Query(KINDS.activity).filter(note_filter).order("-created").fetch_all()

    if not (getattr(user, "is_admin", False) or getattr(user, "is_owner", False)):
        user_key = datastore_key(user)
        notes = [
            note
            for note in notes
            if note.get("visibility") == "everyone" or note.get("user") == user_key
        ]

    return notes


def notes(user: Identifier) -> list[Entity]:
    return home_notes(user)


def page_notes(page: Identifier) -> list[Entity]:
    """Fetch notes attached to a Page."""
    return activity(page, types="note")


def pages_notes(page_keys: Iterable[Identifier]) -> list[Entity]:
    """Fetch notes attached to any of the given Pages in IN-chunked batches."""
    keys = list(
        dict.fromkeys(
            k for raw in page_keys if (k := datastore_key(raw)) is not None
        )
    )
    if not keys:
        return []
    if len(keys) == 1:
        return page_notes(keys[0])
    rows: list[Entity] = []
    for offset in range(0, len(keys), IN_QUERY_CHUNK_SIZE):
        chunk = keys[offset : offset + IN_QUERY_CHUNK_SIZE]
        rows.extend(
            row
            for row in Query(KINDS.activity)
            .filter(Filter().contains("parent", chunk))
            .fetch_all()
            if row.get("type") == "note"
        )
    return rows


def notes_by_user(user: Identifier) -> list[Entity]:
    """Fetch notes authored by ``user`` across Home and Page surfaces."""
    user_key = datastore_key(user)
    if not user_key:
        return []
    return [
        item
        for item in Query(KINDS.activity)
        .filter(Filter().eq("user", user_key))
        .fetch_all()
        if item.get("type") == "note"
    ]


def note_by_hash(note_hash: str) -> Entity | None:
    """Fetch one note activity record by its public hash without Redis indexing."""
    raw = str(note_hash or "").strip()
    if not raw:
        return None
    for item in Query(KINDS.activity).filter(Filter().eq("hash", raw)).fetch_all():
        if item.get("type") == "note":
            return item
    return None


def ai_reports(user_key: Identifier, *, start_cursor: str | None = None, limit: int | None = 10) -> Results[Entity]:
    """Fetch paginated AI report activity records belonging to a user."""
    parent_key = datastore_key(user_key)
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


def ai_report_by_hash(user_key: Identifier, report_hash: str) -> Entity | None:
    """Fetch one activity record by public hash beneath the given user."""
    parent_key = datastore_key(user_key)
    report_hash = str(report_hash or "").strip()
    if not parent_key or not report_hash:
        return None
    return (
        Query(KINDS.activity)
        .ancestor(parent_key)
        .filter(Filter().eq("hash", report_hash))
        .fetch_one()
    )


IN_QUERY_CHUNK_SIZE = 30


def task_files(task_key: Identifier) -> list[Entity]:
    return Query(KINDS.files).filter(Filter().eq("task", datastore_key(task_key))).fetch_all()


def tasks_files(task_keys: Iterable[Identifier]) -> list[Entity]:
    keys = list(dict.fromkeys(k for raw in task_keys if (k := datastore_key(raw)) is not None))
    if not keys:
        return []
    if len(keys) == 1:
        return task_files(keys[0])
    rows: list[Entity] = []
    for offset in range(0, len(keys), IN_QUERY_CHUNK_SIZE):
        chunk = keys[offset : offset + IN_QUERY_CHUNK_SIZE]
        rows.extend(Query(KINDS.files).filter(Filter().contains("task", chunk)).fetch_all())
    return rows


def file_references(file_key: Identifier) -> list[Entity]:
    return [row for kind in (KINDS.instances, KINDS.history)
            for row in Query(kind).filter(Filter().eq("files", datastore_key(file_key))).fetch_all()]


def files_references(file_keys: Iterable[Identifier]) -> list[Entity]:
    keys = list(dict.fromkeys(k for raw in file_keys if (k := datastore_key(raw)) is not None))
    if not keys:
        return []
    if len(keys) == 1:
        return file_references(keys[0])
    seen: dict[Key, Entity] = {}
    for offset in range(0, len(keys), IN_QUERY_CHUNK_SIZE):
        chunk = keys[offset : offset + IN_QUERY_CHUNK_SIZE]
        for kind in (KINDS.instances, KINDS.history):
            for row in Query(kind).filter(Filter().contains("files", chunk)).fetch_all():
                if row.key is not None:
                    seen[row.key] = row
    return list(seen.values())


def restricted_by_group(group: Identifier, *, group_hash: str | None = None) -> list[Entity]:
    """Fetch Page and Form rows referencing ``group`` in groups or restricted_to."""
    group_key = datastore_key(group)
    if not group_key:
        return []
    seen: dict[Key, Entity] = {}
    for kind in (KINDS.instances, KINDS.models):
        for row in Query(kind).filter(Filter().eq("groups", group_key)).fetch_all():
            if row.key is not None and row.get("type") in {"page", "form"}:
                seen[row.key] = row
        if group_hash:
            for row in Query(kind).filter(Filter().eq("restricted_to", group_hash)).fetch_all():
                if row.key is not None and row.get("type") in {"page", "form"}:
                    seen[row.key] = row
    return list(seen.values())


def mention_markers(document: Identifier) -> list[Key]:
    """Return all MentionMarker keys stored beneath a Page or Project document."""
    parent_key = datastore_key(document)
    if not parent_key:
        return []
    return [
        row.key
        for row in Query(KINDS.mention_markers)
        .ancestor(parent_key)
        .keys_only()
        .fetch_all()
        if row.key is not None
    ]


def documents_mention_markers(documents: Iterable[Identifier]) -> list[Key]:
    """Return MentionMarker keys for multiple Page or Project documents in IN-chunked batches."""
    keys = list(
        dict.fromkeys(
            k for raw in documents if (k := datastore_key(raw)) is not None
        )
    )
    if not keys:
        return []
    if len(keys) == 1:
        return mention_markers(keys[0])
    markers: list[Key] = []
    for offset in range(0, len(keys), IN_QUERY_CHUNK_SIZE):
        chunk = keys[offset : offset + IN_QUERY_CHUNK_SIZE]
        markers.extend(
            row.key
            for row in Query(KINDS.mention_markers)
            .filter(Filter().contains("document", chunk))
            .keys_only()
            .fetch_all()
            if row.key is not None
        )
    return markers


def pages_references(
    page_keys: Iterable[Identifier],
) -> tuple[list[Entity], list[Entity]]:
    """Fetch surviving Tasks and Pages referencing any of ``page_keys`` in IN-chunked batches."""
    keys = list(
        dict.fromkeys(
            k for raw in page_keys if (k := datastore_key(raw)) is not None
        )
    )
    if not keys:
        return [], []
    deleting_set = set(keys)
    tasks_seen: dict[Key, Entity] = {}
    pages_seen: dict[Key, Entity] = {}
    for offset in range(0, len(keys), IN_QUERY_CHUNK_SIZE):
        chunk = keys[offset : offset + IN_QUERY_CHUNK_SIZE]
        for row in (
            Query(KINDS.instances)
            .filter(Filter().contains("linked_pages", chunk))
            .fetch_all()
        ):
            if row.key is None:
                continue
            row_type = row.get("type")
            if row_type == "task" and row.get("page") not in deleting_set:
                tasks_seen[row.key] = row
            elif row_type == "page" and row.key not in deleting_set:
                pages_seen[row.key] = row
        for row in (
            Query(KINDS.instances)
            .filter(Filter().contains("assigned_to", chunk))
            .fetch_all()
        ):
            if (
                row.key is not None
                and row.get("type") == "task"
                and row.get("page") not in deleting_set
            ):
                tasks_seen[row.key] = row
    return list(tasks_seen.values()), list(pages_seen.values())


def tasks_referencing_page(page: Identifier) -> list[Entity]:
    """Fetch surviving Task rows linked or assigned to ``page`` from other pages."""
    page_key = datastore_key(page)
    if not page_key:
        return []
    seen: dict[Key, Entity] = {}
    for field in ("linked_pages", "assigned_to"):
        for row in Query(KINDS.instances).filter(Filter().eq(field, page_key)).fetch_all():
            if (
                row.key is not None
                and row.get("type") == "task"
                and row.get("page") != page_key
            ):
                seen[row.key] = row
    return list(seen.values())


def referencing_pages(page: Identifier, *, active_only: bool = True) -> list[Entity]:
    """Fetch Page rows whose ``linked_pages`` references ``page``."""
    page_key = datastore_key(page)
    if not page_key:
        return []
    return [
        row
        for row in Query(KINDS.instances)
        .filter(Filter().eq("linked_pages", page_key))
        .fetch_all()
        if row.key is not None
        and row.key != page_key
        and row.get("type") == "page"
        and (not active_only or row.get("active", True))
    ]


def tasks_by_project(project: Identifier) -> list[Entity]:
    """Fetch Task rows referencing ``project``."""
    project_key = datastore_key(project)
    if not project_key:
        return []
    return [
        row
        for row in Query(KINDS.instances)
        .filter(Filter().eq("project", project_key))
        .fetch_all()
        if row.get("type") == "task"
    ]


def tasks_by_model(model: Identifier) -> list[Entity]:
    """Fetch Task rows referencing ``model``."""
    model_key = datastore_key(model)
    if not model_key:
        return []
    return [
        row
        for row in Query(KINDS.instances)
        .filter(Filter().eq("model", model_key))
        .fetch_all()
        if row.get("type") == "task"
    ]
