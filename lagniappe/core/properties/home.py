from collections.abc import Iterable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from google.cloud.datastore import Entity as DatastoreEntity
    from ..entities.entity import Entity
    from ..entities.user import User

from ..definitions import Action, Fetch, FetchReason
from ..entities import Entities
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.tasks import scheduling
from .base_property import UNSET


type _List[T] = list[T]


class HomeProperty[Cursor: str | int = str]:
    """Base class for home page list sections.

    Each section (projects, categories, tasks, starred) is a paginated
    list with an HTML template renderer. Subclasses define ``list``
    to load their entities.
    """

    _id = "home"
    _label: str
    _list: _List[Entity]

    def __init__(self, *args: object, user: User, cursor: Cursor | None = None, **kwargs: object) -> None:
        if user is None:
            raise ValueError("Home section requires a user")
        self._user = user
        self._cursor = cursor
        self._back = bool(self._cursor)

    @property
    def id(self) -> str:
        return self._id

    @property
    def value(self) -> Self:
        return self

    @property
    def label(self) -> str:
        return self._label

    @property
    def back(self) -> bool:
        return self._back

    @property
    def cursor(self) -> Cursor | None:
        return self._cursor

    @cursor.setter
    def cursor(self, value: Cursor | None) -> None:
        self._cursor = value

    @property
    def list(self) -> object:
        return getattr(self, "_list", UNSET)


class ProjectList(HomeProperty):
    _id = "projects"
    _label = "Projects"
    entity_kind = "project"

    @property
    def list(self) -> _List[Entity]:
        if super().list is not UNSET:
            return self._list

        hashes = self._user.properties.restrictions.project
        db = database_get.models(
            "project",
            start_cursor=self.cursor,
            hashes=hashes,
        )

        self._list = [Entities.PROJECT(p) for p in db.results]
        self.cursor = db.next_cursor

        return self._list

class CategoryList(HomeProperty):
    _id = "categories"
    _label = "Categories"
    entity_kind = "category"

    @property
    def list(self) -> _List[Entity]:
        if super().list is not UNSET:
            return self._list

        hashes = self._user.properties.restrictions.category
        db = database_get.models(
            "category",
            start_cursor=self.cursor,
            hashes=hashes,
        )
        self._list = Entities.fetch(*db.results, request=Fetch.root())
        self.cursor = db.next_cursor

        return self._list

class PageList(HomeProperty):
    _id = "pages"
    _label = "Pages"

    @property
    def list(self) -> _List[Entity]:
        if super().list is not UNSET:
            return self._list

        hashes = self._user.properties.restrictions.page
        db = database_get.recent_pages(start_cursor=self.cursor, hashes=hashes)
        self._list = [
            page
            for page in Entities.fetch(*db.results, request=Fetch.direct())
            if page.allowed(Action.VIEW, user=self._user)
        ]
        self.cursor = db.next_cursor

        return self._list


TASK_SCOPES = frozenset({"overdue", "due", "unscheduled"})
HOME_TASK_PAGE_SIZE = 10
HOME_TASK_MAX_FETCH_ROUNDS = 5


def normalize_task_scope(value: str | None) -> str:
    normalized = (value or "").strip().casefold()
    return normalized if normalized in TASK_SCOPES else "due"


def visible_user_task_count(user: User) -> int:
    """Count active incomplete tasks on or assigned to ``user.page`` that ``user`` can view."""
    viewer_page = getattr(user, "page", None)
    if viewer_page is None:
        return 0
    if getattr(user, "is_admin", False):
        return database_get.user_task_count(viewer_page)

    rows = database_get.user_open_tasks(viewer_page)
    if not rows:
        return 0

    task_pages = [
        viewer_page if page_key == viewer_page.key else page_key
        for row in rows
        if (page_key := getattr(row, "db", row).get("page"))
    ]
    return sum(
        1
        for task in Entities.fetch(*rows, *task_pages, request=Fetch.direct())
        if getattr(task, "kind", None) == "task"
        and task.allowed(Action.VIEW, user=user)
    )


class TaskList(HomeProperty):
    _id = "tasks"
    _label = "Tasks"

    def __init__(
        self,
        *args: object,
        user: User,
        cursor: str | None = None,
        scope: str | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, user=user, cursor=cursor, **kwargs)
        self._scope = normalize_task_scope(scope)

    @property
    def scope(self) -> str:
        return self._scope

    @property
    def list(self) -> _List[Entity]:
        if super().list is not UNSET:
            return self._list

        hashes = self._user.properties.restrictions.task
        viewer_page = self._user.page
        today_start, due_soon_end = scheduling.home_task_window_bounds(self._user)
        due_after: datetime | None = None
        due_before: datetime | None = None
        if self._scope == "overdue":
            due_before = today_start
        elif self._scope == "due":
            due_after = today_start
            due_before = due_soon_end

        loaded: _List[Entity] = []
        next_cursor = self.cursor

        for _ in range(HOME_TASK_MAX_FETCH_ROUNDS):
            remaining = HOME_TASK_PAGE_SIZE - len(loaded)
            if remaining <= 0:
                break
            batch = database_get.home_tasks(
                self._scope,
                start_cursor=next_cursor,
                limit=remaining,
                hashes=hashes,
                assigned_to=viewer_page,
                due_after=due_after,
                due_before=due_before,
            )
            next_cursor = batch.next_cursor
            if not batch.results:
                next_cursor = None
                break

            task_pages = [
                viewer_page if viewer_page and page_key == viewer_page.key else page_key
                for row in batch.results
                if (page_key := getattr(row, "db", row).get("page"))
            ]
            loaded.extend(
                t
                # Task permission checks inherit restrictions from both the Task's
                # Form and its parent Page's Form. Treat the Pages as direct roots
                # so routine list rendering does not require a nested request.
                for t in Entities.fetch(
                    *batch.results, *task_pages, request=Fetch.direct()
                )
                if getattr(t, "kind", None) == "task"
                and t.allowed(Action.VIEW, user=self._user)
            )
            if next_cursor is None or len(batch.results) < remaining:
                break

        self._list = loaded
        self.cursor = next_cursor
        return self._list

    @property
    def count(self) -> int:
        return visible_user_task_count(self._user)


class StarredList(HomeProperty[str | int]):
    _id = "starred"
    _label = "Starred"

    @property
    def list(self) -> _List[Entity]:
        if super().list is not UNSET:
            return self._list

        starred_keys = self._user.properties.starred.keys
        cursor = int(self.cursor) if self.cursor else 0

        if not self.cursor:
            starred = starred_keys[:10]
            next_cursor = 1 if len(starred_keys) > 10 else None
        elif len(starred_keys) > cursor * 10:
            starred = starred_keys[cursor * 10 : (cursor + 1) * 10]
            next_cursor = cursor + 1 if len(starred_keys) > (cursor + 1) * 10 else None
        else:
            starred = []
            next_cursor = None

        loaded = list(Entities.fetch(*starred, request=Fetch.direct()))
        needs_nested = [
            entity
            for entity in loaded
            if isinstance(entity, (Entities.TASK, Entities.FILE))
        ]
        if needs_nested:
            Entities.fetch(
                *needs_nested,
                request=Fetch.nested(
                    because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION,
                ),
            )

        loaded_by_key = {entity.key: entity for entity in loaded}
        self._list = []
        self._items: list[dict[str, object]] = []
        for key in starred:
            entity = loaded_by_key.get(key)
            urlsafe_key = database_get.urlsafe_key(key)
            if entity is None:
                item: dict[str, object] = {
                    "key": urlsafe_key,
                    "state": "missing",
                    "message": "This starred item no longer exists.",
                }
                self._items.append(item)
            elif entity.allowed(Action.VIEW, user=self._user):
                self._list.append(entity)
                self._items.append({"entity": entity, "key": urlsafe_key})
            else:
                kind = str(getattr(entity, "kind", None) or "item").replace(
                    "_", " "
                )
                item = {
                    "key": urlsafe_key,
                    "state": "inaccessible",
                    "message": f"This {kind} is no longer accessible.",
                }
                self._items.append(item)
        self._cursor = next_cursor
        return self._list

    @property
    def items(self) -> _List[dict[str, object]]:
        if super().list is UNSET:
            _ = self.list
        return self._items

    @property
    def count(self) -> int:
        return len(self._user.properties.starred.keys)


class NoteList(HomeProperty):
    _id = "notes"
    _label = "Notes"

    @property
    def list(self) -> _List[Entity]:
        if super().list is not UNSET:
            return self._list

        notes = database_get.notes(self._user)
        self._list = Entities.fetch(*notes, request=Fetch.direct())
        return self._list


class IngressList(HomeProperty):
    _id = "ingress"
    _label = "Import Data"

    @property
    def list(self) -> _List[Entity]:
        if super().list is not UNSET:
            return self._list

        files = database_get.ingress_files()
        self._list = Entities.fetch(*files, request=Fetch.direct())
        return self._list


REPORT_FILTER_NAMES = frozenset({"active", "executed", "answers"})
REPORT_PAGE_SIZE = 10
REPORT_SCAN_BATCH_SIZE = 50
REPORT_MAX_SCAN = 200


def _report_category(report: Entity) -> str:
    output_kind = getattr(report, "output_kind", None)
    if output_kind == "answer":
        return "answers"
    status = getattr(report, "status", None)
    if output_kind == "proposal" and status == "complete":
        return "executed"
    return "active"


def _report_created_sort_key(report: Entity) -> float:
    created = getattr(report, "created", None)
    if created is not None and hasattr(created, "timestamp"):
        try:
            return float(created.timestamp())
        except (TypeError, ValueError, OSError):
            return 0.0
    return 0.0


def _needs_review_automation_reports(user: User) -> list[Entity]:
    """Fetch user's Automation runs currently awaiting browser review (zero new indexes)."""
    if getattr(user, "is_public", False) or getattr(user, "key", None) is None:
        return []
    from ..tools.database import automations as database_automations

    try:
        rows = database_automations.user_automations(user.key)
    except Exception:
        return []
    candidate_keys = list(
        dict.fromkeys(
            str(row.get("last_report_key") or "").strip()
            for row in rows
            if row.get("last_status") == "needs_review"
            and isinstance(row.get("last_report_key"), str)
            and str(row.get("last_report_key")).strip()
        )
    )
    if not candidate_keys:
        return []
    loaded = Entities.fetch(*candidate_keys, request=Fetch.direct())
    ready: list[Entity] = []
    for entity in loaded:
        if not isinstance(entity, Entities.REPORT):
            continue
        if (
            entity.origin == "automation"
            and entity.available
            and entity.status == "ready"
            and bool((entity.proposal or {}).get("actions"))
            and entity.properties.user.key == user.key
        ):
            ready.append(entity)
    return ready


def _merge_reports_by_created(primary: list[Entity], extra: list[Entity]) -> list[Entity]:
    if not extra:
        return primary
    seen = {entity.urlsafe_key for entity in primary if getattr(entity, "urlsafe_key", None)}
    merged = list(primary)
    for item in extra:
        key = getattr(item, "urlsafe_key", None)
        if key and key not in seen:
            seen.add(key)
            merged.append(item)
    merged.sort(key=_report_created_sort_key, reverse=True)
    return merged


class ToolsList(HomeProperty):
    _id = "tools"
    _label = "Plans & Reports"

    def __init__(
        self,
        *args: object,
        user: User,
        cursor: str | None = None,
        filters: Iterable[str] | None = None,
        include_connectors: bool = False,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, user=user, cursor=cursor, **kwargs)
        self._filters: frozenset[str] | None = (
            None
            if filters is None
            else frozenset(
                str(item).strip().casefold()
                for item in filters
                if str(item).strip().casefold() in REPORT_FILTER_NAMES
            )
        )
        self._include_connectors = bool(include_connectors)
        self._hidden_connector_count = 0
        self._server_filtered = False
        self._counts: dict[str, int] | None = None
        self._deletable_counts: dict[str, int] | None = None
        self._total_count: int | None = None
        self._has_more_reports = False
        self._snapshot_at: str | None = None

    @property
    def include_connectors(self) -> bool:
        return self._include_connectors

    @property
    def hidden_connector_count(self) -> int:
        if super().list is UNSET:
            _ = self.list
        return self._hidden_connector_count

    @property
    def server_filtered(self) -> bool:
        if super().list is UNSET:
            _ = self.list
        return self._server_filtered

    @property
    def counts(self) -> dict[str, int] | None:
        if super().list is UNSET:
            _ = self.list
        return self._counts

    @property
    def deletable_counts(self) -> dict[str, int] | None:
        if super().list is UNSET:
            _ = self.list
        return self._deletable_counts

    @property
    def has_more_reports(self) -> bool:
        if super().list is UNSET:
            _ = self.list
        return self._has_more_reports

    @property
    def snapshot_at(self) -> str | None:
        if super().list is UNSET:
            _ = self.list
        return self._snapshot_at

    @property
    def total_count(self) -> int | None:
        if super().list is UNSET:
            _ = self.list
        return self._total_count

    @property
    def filters_param(self) -> str | None:
        if self._filters is None:
            return None
        return ",".join(sorted(self._filters))

    @property
    def list(self) -> _List[Entity]:
        if super().list is not UNSET:
            return self._list

        if self._filters is None:
            db = database_get.ai_reports(self._user, start_cursor=self.cursor)
            loaded = (
                [
                    entity
                    for entity in Entities.fetch(
                        *db.results, self._user, request=Fetch.direct()
                    )
                    if entity is not self._user
                ]
                if db.results
                else []
            )
            if not self.cursor:
                loaded = _merge_reports_by_created(
                    loaded, _needs_review_automation_reports(self._user)
                )
            self._list = loaded
            self._snapshot_at = datetime.now(UTC).isoformat()
            self.cursor = db.next_cursor
            return self._list

        offset = 0
        if isinstance(self._cursor, str) and self._cursor.isdigit():
            offset = int(self._cursor)

        raw_rows: list[DatastoreEntity] = []
        scan_cursor: str | None = None
        has_more_scan = False
        while len(raw_rows) < REPORT_MAX_SCAN:
            batch_limit = min(REPORT_SCAN_BATCH_SIZE, REPORT_MAX_SCAN - len(raw_rows))
            db = database_get.ai_reports(
                self._user, start_cursor=scan_cursor, limit=batch_limit
            )
            if not db.results:
                has_more_scan = False
                break
            raw_rows.extend(db.results)
            scan_cursor = db.next_cursor
            if not scan_cursor or len(db.results) < batch_limit:
                has_more_scan = False
                break
            has_more_scan = True

        loaded = (
            [
                entity
                for entity in Entities.fetch(*raw_rows, self._user, request=Fetch.direct())
                if entity is not self._user
            ]
            if raw_rows
            else []
        )
        loaded = _merge_reports_by_created(
            loaded, _needs_review_automation_reports(self._user)
        )
        from ..tools.ai.report_history import (
            is_report_deletable_in_tab,
            is_routine_quiet_connector_report,
        )

        hidden_connector_count = sum(
            1 for report in loaded if is_routine_quiet_connector_report(report)
        )
        self._hidden_connector_count = hidden_connector_count
        visible_loaded = (
            loaded
            if self._include_connectors
            else [
                report
                for report in loaded
                if not is_routine_quiet_connector_report(report)
            ]
        )

        counts = {"active": 0, "executed": 0, "answers": 0}
        deletable_counts = {"active": 0, "executed": 0, "answers": 0}
        for report in visible_loaded:
            category = _report_category(report)
            counts[category] += 1
            if isinstance(report, Entities.REPORT) and is_report_deletable_in_tab(
                report, category, check_migration=False
            ):
                deletable_counts[category] += 1
        self._counts = counts
        self._deletable_counts = deletable_counts
        self._total_count = len(visible_loaded)
        self._has_more_reports = has_more_scan
        self._snapshot_at = datetime.now(UTC).isoformat()

        if len(loaded) <= REPORT_PAGE_SIZE and not has_more_scan:
            self._server_filtered = False
            self._list = loaded
            self._cursor = None
            self._back = False
            return self._list

        self._server_filtered = True
        matching = [
            report
            for report in visible_loaded
            if _report_category(report) in self._filters
        ]
        if offset >= len(matching):
            offset = 0
        page_items = matching[offset : offset + REPORT_PAGE_SIZE]
        next_offset = offset + len(page_items)
        has_more = next_offset < len(matching) or (
            has_more_scan and len(page_items) == REPORT_PAGE_SIZE
        )
        self._list = page_items
        self._cursor = str(next_offset) if has_more else None
        self._back = offset > 0
        return self._list


class AutomationsList(HomeProperty):
    _id = "automations"
    _label = "Automations"

    @property
    def list(self) -> _List[Entity]:
        if super().list is not UNSET:
            return self._list

        from ..tools.database import automations as database_automations

        rows = database_automations.user_automations(self._user)
        self._list = (
            [
                entity
                for entity in Entities.fetch(*rows, self._user, request=Fetch.direct())
                if entity is not self._user
            ]
            if rows
            else []
        )
        return self._list
