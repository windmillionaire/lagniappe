"""Compact task discovery retains enough context for accurate follow-up reads."""

from datetime import datetime, UTC
from types import SimpleNamespace

import pytest

from lagniappe.core.definitions import Action
from lagniappe.core.tools.ai.function_definitions import (
    get_page_details,
    get_page_tasks,
)


pytestmark = pytest.mark.unit


class Task:
    def __init__(self, number, *, completed=False, visible=True, editable=False):
        self.hash = f"{number:012x}"
        self.name = f"Task {number:03}"
        self.completed = completed
        self.visible = visible
        self.editable = editable
        self.modified = datetime(2026, 9, 8, tzinfo=UTC)
        self.description = "Repair the page navigation."
        self.project = self.model = self.form = None
        self.due_date = self.completed_on = None

    def allowed(self, action, user=None):
        return self.visible and (
            action == Action.VIEW or (action == Action.EDIT and self.editable)
        )

    def _ai_url(self):
        return f"/tasks/task-key-{self.hash}"

    def to_ai(self, user=None):
        pytest.fail("Compact discovery must not serialize task forms or submissions")


class Page:
    hash = "page00000001"
    name = "Home"
    model = None
    files = []

    def __init__(self, tasks):
        self.tasks = [task for task in tasks if not task.completed]
        self.completed_tasks = [task for task in tasks if task.completed]

    def allowed(self, action, user=None):
        return True

    def to_ai(self, user=None):
        return {"page_name": self.name, "page_description": "Homepage work"}


@pytest.fixture
def task_page(monkeypatch):
    user = SimpleNamespace(
        hash="user00000001",
        is_authenticated=True,
        db={"timezone": "America/Los_Angeles"},
    )
    page = Page(
        [Task(1, editable=True), Task(2, completed=True), Task(3, visible=False)]
    )
    monkeypatch.setattr(get_page_tasks.Entities, "PAGE", Page)
    monkeypatch.setattr(
        get_page_tasks.Entities,
        "fetch_one",
        lambda identifier, request: page if identifier == f"hash:{page.hash}" else None,
    )
    return page, user


def read_tasks(page, user, **options):
    return get_page_tasks.execute_get_page_tasks(
        {"id": f"hash:{page.hash}", "compact": True, **options}, user
    )


def read_details(page, user, **options):
    return get_page_details.execute_get_page_details(
        {"id": f"hash:{page.hash}", "compact_tasks": True, **options}, user
    )


def test_compact_tasks_preserve_identity_scope_and_followup_references(task_page):
    page, user = task_page

    class Form:
        hash = "form00000001"
        name = "Bug"
        entity_kind = "form"

        def allowed(self, action, user=None):
            return True

        @property
        def schema(self):
            pytest.fail("Compact lists must not load a form schema")

    page.tasks[0].form = Form()
    page.tasks[0].model = SimpleNamespace(
        allowed=lambda *a, **kw: False, name="Hidden model"
    )
    page.tasks[0].description = "x" * 501
    page.tasks[0].due_date = datetime(2026, 9, 9, 2, tzinfo=UTC)
    page.completed_tasks[0].completed_on = datetime(2026, 9, 8, 1)
    result = read_tasks(page, user)
    assert result["page"] == {"hash": f"hash:{page.hash}", "name": "Home"}
    (row,) = result["tasks"]
    assert row == {
        "hash": "hash:000000000001",
        "kind": "task",
        "name": "Task 001",
        "url": "/tasks/task-key-000000000001",
        "completed": False,
        "description": "x" * 500,
        "description_truncated": True,
        "permissions": {"can_view": True, "can_edit": True},
        "form": {"hash": "hash:form00000001", "kind": "form", "name": "Bug"},
        "due_date": "2026-09-08",
    }
    (completed,) = result["completed_tasks"]
    assert completed["completed"] is True
    assert completed["permissions"] == {"can_view": True, "can_edit": False}
    assert completed["completed_on"] == "2026-09-07"
    assert completed["description_truncated"] is False
    assert result["task_list"] == {
        "scope": "active_and_completed",
        "limit": 25,
        "total_count": 2,
        "active_count": 1,
        "completed_count": 1,
        "returned_count": 2,
        "has_more": False,
        "next_cursor": None,
        "incomplete": False,
    }


def test_compact_tasks_paginate_visible_active_and_completed_rows(task_page):
    page, user = task_page
    first = read_tasks(page, user, limit=1)
    assert [row["name"] for row in first["tasks"]] == ["Task 001"]
    assert first["completed_tasks"] == []
    assert first["task_list"]["total_count"] == 2
    assert first["task_list"]["has_more"] is True
    second = read_tasks(page, user, limit=1, cursor=first["task_list"]["next_cursor"])
    assert second["tasks"] == []
    assert [row["name"] for row in second["completed_tasks"]] == ["Task 002"]
    assert second["task_list"]["has_more"] is False
    assert second["task_list"]["next_cursor"] is None


@pytest.mark.parametrize(
    "change", ["revision", "membership", "permission", "page", "user", "scope"]
)
def test_compact_tasks_reject_stale_or_mismatched_cursors(task_page, change):
    page, user = task_page
    cursor = read_tasks(page, user, limit=1)["task_list"]["next_cursor"]
    if change == "revision":
        page.tasks[0].modified = datetime(2026, 9, 9, tzinfo=UTC)
    elif change == "membership":
        page.tasks.append(Task(4))
    elif change == "permission":
        page.completed_tasks[0].visible = False
    elif change == "page":
        page.hash = "page00000002"
    elif change == "user":
        user.hash = "user00000002"
    result = (
        read_details(page, user, task_cursor=cursor)
        if change == "scope"
        else read_tasks(page, user, cursor=cursor)
    )
    assert "Restart this task list without a cursor" in result["error"]


@pytest.mark.parametrize(
    "options",
    [
        {"limit": 0},
        {"limit": 101},
        {"limit": True},
        {"limit": "25"},
        {"cursor": "garbage"},
        {"cursor": "e30="},
        {"cursor": "W10="},
        {"cursor": ""},
        {"cursor": 3},
        {"cursor": "x" * 513},
        {"compact": False, "limit": 1},
    ],
)
def test_compact_tasks_reject_invalid_paging_arguments(task_page, options):
    page, user = task_page
    assert "error" in read_tasks(page, user, **options)


def test_compact_tasks_empty_and_default_bounded_results(task_page):
    page, user = task_page
    page.tasks = []
    page.completed_tasks = []
    empty = read_tasks(page, user)
    assert empty["tasks"] == empty["completed_tasks"] == []
    assert empty["task_list"]["total_count"] == 0
    assert empty["task_list"]["has_more"] is False
    page.tasks = [Task(number) for number in range(26)]
    bounded = read_tasks(page, user)
    assert len(bounded["tasks"]) == 25
    assert bounded["task_list"]["total_count"] == 26
    assert bounded["task_list"]["has_more"] is True


def test_compact_tasks_disclose_partial_failure_without_losing_continuation(task_page):
    page, user = task_page
    page.tasks[0]._ai_url = lambda: (_ for _ in ()).throw(
        ValueError("private submission details")
    )
    result = read_tasks(page, user, limit=1)
    assert result["tasks"] == []
    assert result["task_list"]["incomplete"] is True
    assert result["task_list"]["returned_count"] == 0
    assert result["task_list"]["total_count"] == 2
    assert result["task_list"]["serialization_errors"] == [
        {
            "hash": "hash:000000000001",
            "message": "Task details could not be read. Use get_entities for this task.",
        }
    ]
    next_result = read_tasks(page, user, cursor=result["task_list"]["next_cursor"])
    assert next_result["completed_tasks"][0]["name"] == "Task 002"
    assert next_result["task_list"]["incomplete"] is False
    final = read_tasks(page, user)
    assert final["task_list"]["has_more"] is False
    assert final["task_list"]["incomplete"] is True


def test_compact_tasks_reject_inaccessible_page(task_page):
    page, user = task_page
    assert get_page_tasks.execute_get_page_tasks({}, user) == {
        "error": "id is required"
    }
    assert get_page_tasks.execute_get_page_tasks(
        {"id": "hash:missing", "compact": True}, user
    ) == {"error": "Page not found"}
    page.allowed = lambda *args, **kwargs: False
    assert read_tasks(page, user) == {"error": "Access denied"}


def test_compact_tasks_real_entities_support_focused_schema_and_detail_reads(
    monkeypatch,
):
    from lagniappe.core.tools.ai.function_definitions import get_entity, get_schema
    from testing.utility.test_entities import TestEntities

    page = TestEntities.get("PAGE", {"name": "Home", "hash": "page00000001"})
    form = TestEntities.get("FORM", {"name": "Bug", "hash": "form00000001"})
    form.form_type = "task"
    form.schema = [{"id": "textarea-notes", "type": "textarea", "title": "Notes"}]
    task = TestEntities.get("TASK", {"name": "Navigation", "hash": "task00000001"})
    task.page = page
    task.form = form
    task.submission = {"textarea-notes": "Only fetch these details when needed."}
    page._tasks = [task]
    page._completed = []
    user = SimpleNamespace(
        hash="user00000001",
        is_authenticated=True,
        is_owner=True,
        has_permission=lambda *args, **kwargs: True,
        db={},
    )
    registry = {f"hash:{entity.hash}": entity for entity in (page, form, task)}
    monkeypatch.setattr(
        get_page_tasks.Entities,
        "fetch_one",
        lambda identifier, request: registry[identifier] if isinstance(identifier, str) else identifier,
    )
    monkeypatch.setattr(
        get_entity.Entities, "fetch", lambda *entities, request: list(entities)
    )

    compact = read_tasks(page, user)
    assert compact["task_list"]["incomplete"] is False
    (row,) = compact["tasks"]
    assert row["url"] == task.url
    schema = get_schema.execute_get_schema({"id": row["form"]["hash"]}, user)
    assert schema["schema"] == form.schema
    details = get_entity.execute_get_entity({"id": row["hash"]}, user)
    assert details["task_name"] == "Navigation"
    assert details["Notes"] == "Only fetch these details when needed."


def test_compact_page_details_keep_active_scope_and_page_context(task_page):
    page, user = task_page
    page.tasks.append(Task(4))
    first = read_details(page, user, task_limit=1)
    assert first["page"] == page.to_ai(user)
    assert first["files"] == []
    assert "completed_tasks" not in first
    assert first["task_list"]["scope"] == "active"
    assert first["task_list"]["total_count"] == 2
    assert first["task_list"]["completed_count"] == 0
    assert [row["name"] for row in first["tasks"]] == ["Task 001"]
    second = read_details(page, user, task_cursor=first["task_list"]["next_cursor"])
    assert [row["name"] for row in second["tasks"]] == ["Task 004"]
    assert second["task_list"]["has_more"] is False
    assert "error" in read_details(page, user, task_cursor="invalid")
    assert "error" in read_details(page, user, compact_tasks=False, task_limit=1)


def test_compact_page_details_exclusions_take_precedence(task_page):
    page, user = task_page
    result = read_details(
        page, user, exclude_tasks=True, exclude_files=True, task_cursor="invalid"
    )
    assert result == {"page": page.to_ai(user)}


def test_get_my_tasks_enforces_assigned_only_hash_refs_ai_url_and_parent_visibility(
    monkeypatch,
):
    from lagniappe.core.definitions import Restriction
    from lagniappe.core.tools.ai.external.presentation import absolute_entity_links
    from lagniappe.core.tools.ai.function_definitions import my_tasks
    from testing.utility.test_entities import TestEntities

    viewer_page = TestEntities.get("PAGE", {"name": "Owner", "hash": "own000000001"})
    hidden_page = TestEntities.get("PAGE", {"name": "Secret Page", "hash": "sec000000001"})
    hidden_project = TestEntities.get(
        "PROJECT", {"name": "Secret Project", "hash": "prj000000001"}
    )
    visible_page = TestEntities.get("PAGE", {"name": "Team Page", "hash": "vis000000001"})
    visible_project = TestEntities.get(
        "PROJECT", {"name": "Team Project", "hash": "prj000000002"}
    )

    assigned_task = TestEntities.get(
        "TASK", {"name": "Assigned On Hidden Parent", "hash": "tsk000000001"}
    )
    assigned_task.properties.page._value = hidden_page
    assigned_task.db["page"] = hidden_page.key
    assigned_task.properties.project._value = hidden_project
    assigned_task.db["project"] = hidden_project.key
    assigned_task.properties.assigned_to._value = viewer_page
    assigned_task.db["assigned_to"] = viewer_page.key
    assigned_task.due_date = datetime(2026, 9, 9, 12, tzinfo=UTC)

    personal_task = TestEntities.get(
        "TASK", {"name": "Personal Task", "hash": "tsk000000002"}
    )
    personal_task.properties.page._value = viewer_page
    personal_task.db["page"] = viewer_page.key
    personal_task.properties.project._value = visible_project
    personal_task.db["project"] = visible_project.key

    unassigned_task = TestEntities.get(
        "TASK", {"name": "Unassigned Workspace Task", "hash": "tsk000000003"}
    )
    unassigned_task.properties.page._value = visible_page
    unassigned_task.db["page"] = visible_page.key
    unassigned_task.properties.project._value = visible_project
    unassigned_task.db["project"] = visible_project.key

    viewer_page.allowed = lambda action, user=None: True
    visible_page.allowed = lambda action, user=None: True
    visible_project.allowed = lambda action, user=None: True
    hidden_page.allowed = lambda action, user=None: False
    hidden_project.allowed = lambda action, user=None: False
    for task in (assigned_task, personal_task, unassigned_task):
        task.allowed = lambda action, user=None: True
        task.db["completed"] = False

    user = SimpleNamespace(
        hash="usr000000001",
        is_authenticated=True,
        page=viewer_page,
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(task=Restriction.UNRESTRICTED)
        ),
        db={"timezone": "UTC"},
    )

    query_calls = []

    class RawRow(dict):
        def __init__(self, entity):
            super().__init__(entity.db)
            self.key = entity.key

    by_key = {
        entity.key: entity
        for entity in (
            assigned_task,
            personal_task,
            unassigned_task,
            viewer_page,
            hidden_page,
            visible_page,
            hidden_project,
            visible_project,
        )
    }

    def fake_open_assigned_tasks(*, hashes, assigned_to):
        query_calls.append((hashes, assigned_to))
        return [RawRow(assigned_task), RawRow(unassigned_task)]

    monkeypatch.setattr(
        my_tasks.database_get, "open_assigned_tasks", fake_open_assigned_tasks
    )
    monkeypatch.setattr(
        my_tasks.database_get, "page_tasks", lambda page: [RawRow(personal_task)]
    )
    monkeypatch.setattr(
        my_tasks.Entities,
        "fetch",
        lambda *items, request: [
            by_key.get(getattr(item, "key", item), item) for item in items
        ],
    )

    assigned_result = my_tasks.execute_get_my_tasks(
        {"scope": "all_open", "assigned_only": True}, user
    )
    assert query_calls[-1] == ([], viewer_page)
    assert [row["name"] for row in assigned_result["tasks"]] == [
        "Assigned On Hidden Parent",
        "Personal Task",
    ]
    assigned_entry, personal_entry = assigned_result["tasks"]
    assert assigned_entry["hash"] == "hash:tsk000000001"
    assert assigned_entry["url"] == assigned_task._ai_url()
    assert "page" not in assigned_entry
    assert "project" not in assigned_entry
    assert personal_entry["page"] == {
        "hash": "hash:own000000001",
        "name": "Owner",
        "kind": "page",
    }
    assert personal_entry["project"] == {
        "hash": "hash:prj000000002",
        "name": "Team Project",
        "kind": "project",
    }

    qualified = absolute_entity_links(
        {
            "tasks": assigned_result["tasks"],
            "instances": [{"entity": "hash:own000000001", "url": "/pages/abc"}],
        },
        origin="https://example.test",
    )
    assert qualified["tasks"][0]["url"] == f"https://example.test{assigned_task._ai_url()}"
    assert qualified["instances"][0]["url"] == "https://example.test/pages/abc"

    all_result = my_tasks.execute_get_my_tasks(
        {"scope": "all_open", "assigned_only": False}, user
    )
    assert query_calls[-1] == (Restriction.UNRESTRICTED, viewer_page)
    assert [row["name"] for row in all_result["tasks"]] == [
        "Assigned On Hidden Parent",
        "Personal Task",
        "Unassigned Workspace Task",
    ]
    assert all_result["has_more"] is False
    assert all_result["next_cursor"] is None


def test_get_my_tasks_cursor_pagination_and_stale_rejection(monkeypatch):
    from lagniappe.core.definitions import Restriction
    from lagniappe.core.tools.ai.function_definitions import my_tasks
    from testing.utility.test_entities import TestEntities

    viewer_page = TestEntities.get("PAGE", {"name": "Owner", "hash": "own000000009"})
    viewer_page.allowed = lambda action, user=None: True

    tasks = []
    for index in range(5):
        task = TestEntities.get(
            "TASK",
            {"name": f"Open Task {index:02d}", "hash": f"tsk00000001{index}"},
        )
        task.properties.page._value = viewer_page
        task.db["page"] = viewer_page.key
        task.db["completed"] = False
        task.allowed = lambda action, user=None: True
        tasks.append(task)

    user = SimpleNamespace(
        hash="usr000000009",
        is_authenticated=True,
        page=viewer_page,
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(task=Restriction.UNRESTRICTED)
        ),
        db={"timezone": "UTC"},
    )

    class RawRow(dict):
        def __init__(self, entity):
            super().__init__(entity.db)
            self.key = entity.key

    by_key = {entity.key: entity for entity in (viewer_page, *tasks)}
    active_tasks = list(tasks)

    monkeypatch.setattr(
        my_tasks.database_get,
        "open_assigned_tasks",
        lambda *, hashes, assigned_to: [RawRow(task) for task in active_tasks],
    )
    monkeypatch.setattr(my_tasks.database_get, "page_tasks", lambda page: [])
    monkeypatch.setattr(
        my_tasks.Entities,
        "fetch",
        lambda *items, request: [
            by_key.get(getattr(item, "key", item), item) for item in items
        ],
    )

    first = my_tasks.execute_get_my_tasks(
        {"scope": "all_open", "assigned_only": False, "limit": 2}, user
    )
    assert [row["name"] for row in first["tasks"]] == ["Open Task 00", "Open Task 01"]
    assert first["total_count"] == 5
    assert first["returned_count"] == 2
    assert first["has_more"] is True
    assert first["truncated"] is True
    assert isinstance(first["next_cursor"], str)

    second = my_tasks.execute_get_my_tasks(
        {
            "scope": "all_open",
            "assigned_only": False,
            "limit": 2,
            "cursor": first["next_cursor"],
        },
        user,
    )
    assert [row["name"] for row in second["tasks"]] == ["Open Task 02", "Open Task 03"]
    assert second["has_more"] is True
    assert second["truncated"] is True
    assert isinstance(second["next_cursor"], str)

    third = my_tasks.execute_get_my_tasks(
        {
            "scope": "all_open",
            "assigned_only": False,
            "limit": 2,
            "cursor": second["next_cursor"],
        },
        user,
    )
    assert [row["name"] for row in third["tasks"]] == ["Open Task 04"]
    assert third["total_count"] == 5
    assert third["returned_count"] == 1
    assert third["has_more"] is False
    assert third["truncated"] is False
    assert third["next_cursor"] is None

    # Invalid cursor format rejected cleanly.
    invalid = my_tasks.execute_get_my_tasks(
        {"scope": "all_open", "assigned_only": False, "cursor": "not-valid-base64!"},
        user,
    )
    assert "error" in invalid

    # Switching query scope invalidates the previous cursor.
    wrong_scope = my_tasks.execute_get_my_tasks(
        {
            "scope": "all_open",
            "assigned_only": True,
            "limit": 2,
            "cursor": first["next_cursor"],
        },
        user,
    )
    assert "error" in wrong_scope

    # Mutating the underlying task list invalidates the cursor.
    active_tasks.pop()
    stale = my_tasks.execute_get_my_tasks(
        {
            "scope": "all_open",
            "assigned_only": False,
            "limit": 2,
            "cursor": first["next_cursor"],
        },
        user,
    )
    assert "error" in stale


def test_get_my_tasks_cursor_pagination_reuses_cached_snapshot_until_channels_advance(
    monkeypatch,
):
    from lagniappe.core.definitions import Restriction
    from lagniappe.core.tools.ai.function_definitions import my_tasks
    from testing.utility.test_entities import TestEntities

    viewer_page = TestEntities.get("PAGE", {"name": "Owner", "hash": "own000000010"})
    viewer_page.allowed = lambda action, user=None: True

    tasks = []
    for index in range(5):
        task = TestEntities.get(
            "TASK",
            {"name": f"Cached Task {index:02d}", "hash": f"tsk00000002{index}"},
        )
        task.properties.page._value = viewer_page
        task.db["page"] = viewer_page.key
        task.db["completed"] = False
        task.allowed = lambda action, user=None: True
        tasks.append(task)

    user = SimpleNamespace(
        hash="usr000000010",
        is_authenticated=True,
        page=viewer_page,
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(task=Restriction.UNRESTRICTED)
        ),
        db={"timezone": "UTC"},
    )

    class RawRow(dict):
        def __init__(self, entity):
            super().__init__(entity.db)
            self.key = entity.key

    by_key = {entity.key: entity for entity in (viewer_page, *tasks)}
    active_tasks = list(tasks)
    counters = {"query": 0, "fetch": 0}

    def fake_open_assigned_tasks(*, hashes, assigned_to):
        counters["query"] += 1
        return [RawRow(task) for task in active_tasks]

    def fake_fetch(*items, request):
        counters["fetch"] += 1
        return [by_key.get(getattr(item, "key", item), item) for item in items]

    revisions = {"current": ("cat-1", "proj-1", "page-1", "task-1", "form-1", "user-1")}
    redis_store: dict[str, str] = {}

    class FakeRedis:
        def get(self, key):
            return redis_store.get(key)

        def set(self, key, value, ex=None):
            assert ex == my_tasks.MY_TASKS_SNAPSHOT_TTL
            redis_store[key] = value

    fake_redis = FakeRedis()
    monkeypatch.setattr(
        my_tasks.database_get, "open_assigned_tasks", fake_open_assigned_tasks
    )
    monkeypatch.setattr(my_tasks.database_get, "page_tasks", lambda page: [])
    monkeypatch.setattr(my_tasks.Entities, "fetch", fake_fetch)
    monkeypatch.setattr(my_tasks, "_read_channel_revisions", lambda: revisions["current"])
    monkeypatch.setattr(my_tasks.redis_cache, "_redis", fake_redis)
    monkeypatch.setattr(my_tasks.redis_cache, "get", fake_redis.get)

    # Page 1 computes once and stores the snapshot in Redis.
    first = my_tasks.execute_get_my_tasks(
        {"scope": "all_open", "assigned_only": False, "limit": 2}, user
    )
    assert [row["name"] for row in first["tasks"]] == ["Cached Task 00", "Cached Task 01"]
    assert counters == {"query": 1, "fetch": 1}
    assert len(redis_store) == 1

    # Pages 2 and 3 slice directly from the cached snapshot without re-querying Datastore.
    second = my_tasks.execute_get_my_tasks(
        {
            "scope": "all_open",
            "assigned_only": False,
            "limit": 2,
            "cursor": first["next_cursor"],
        },
        user,
    )
    assert [row["name"] for row in second["tasks"]] == ["Cached Task 02", "Cached Task 03"]
    assert counters == {"query": 1, "fetch": 1}

    third = my_tasks.execute_get_my_tasks(
        {
            "scope": "all_open",
            "assigned_only": False,
            "limit": 2,
            "cursor": second["next_cursor"],
        },
        user,
    )
    assert [row["name"] for row in third["tasks"]] == ["Cached Task 04"]
    assert third["has_more"] is False
    assert counters == {"query": 1, "fetch": 1}

    # Changing an unrelated task bumps the tasks channel revision: falls back to recompute,
    # verifies snapshot still matches, and refreshes the cached snapshot for the new revision.
    revisions["current"] = ("cat-1", "proj-1", "page-1", "task-2", "form-1", "user-1")
    refreshed = my_tasks.execute_get_my_tasks(
        {
            "scope": "all_open",
            "assigned_only": False,
            "limit": 2,
            "cursor": first["next_cursor"],
        },
        user,
    )
    assert [row["name"] for row in refreshed["tasks"]] == ["Cached Task 02", "Cached Task 03"]
    assert counters == {"query": 2, "fetch": 2}

    # Subsequent page at the refreshed revision hits cache again.
    after_refresh = my_tasks.execute_get_my_tasks(
        {
            "scope": "all_open",
            "assigned_only": False,
            "limit": 2,
            "cursor": refreshed["next_cursor"],
        },
        user,
    )
    assert [row["name"] for row in after_refresh["tasks"]] == ["Cached Task 04"]
    assert counters == {"query": 2, "fetch": 2}

    # Mutating a matching task and bumping the channel revision rejects the stale cursor.
    active_tasks.pop()
    revisions["current"] = ("cat-1", "proj-1", "page-1", "task-3", "form-1", "user-1")
    stale = my_tasks.execute_get_my_tasks(
        {
            "scope": "all_open",
            "assigned_only": False,
            "limit": 2,
            "cursor": first["next_cursor"],
        },
        user,
    )
    assert "error" in stale
    assert counters == {"query": 3, "fetch": 3}
