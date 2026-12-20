from types import SimpleNamespace

import pytest

import lagniappe.core.properties.home as home_properties
from lagniappe import CONFIG
from lagniappe.core.entities.home import Home
from testing.utility.mock_restrictions import MockRestrictions
from testing.utility.test_entities import TestEntities


@pytest.mark.unit
@pytest.mark.parametrize("constructor", [Home, home_properties.HomeProperty])
def test_home_requires_explicit_user(constructor):
    with pytest.raises(TypeError, match="user"):
        constructor()
    with pytest.raises(ValueError, match="requires a user"):
        constructor(user=None)


@pytest.mark.unit
def test_home_sections_keep_their_viewer_across_lazy_and_paginated_reads(monkeypatch):
    tasks = [
        TestEntities.get(
            "TASK",
            {
                "hash": f"task-{suffix}",
                "page": {"hash": f"page-{suffix}"},
            },
        )
        for suffix in ("a", "b")
    ]
    pages = [task.page for task in tasks]
    viewers = [
        TestEntities.get(
            "USER",
            {
                "hash": f"viewer-{suffix}",
                "page": {"hash": f"viewer-page-{suffix}"},
                "permissions": {f"page-{suffix}": "VIEW"},
            },
        )
        for suffix in ("a", "b")
    ]
    monkeypatch.setattr(CONFIG, "TEST_CURRENT_USER", None)
    monkeypatch.setattr(
        home_properties.database_get,
        "home_tasks",
        lambda _scope, **_kwargs: SimpleNamespace(
            results=tasks,
            next_cursor="next-task",
        ),
    )
    monkeypatch.setattr(
        home_properties.database_get,
        "recent_pages",
        lambda **_kwargs: SimpleNamespace(
            results=[page.key for page in pages],
            next_cursor="next-page",
        ),
    )
    extra_task_b = TestEntities.get(
        "TASK",
        {
            "hash": "task-b2",
            "page": {"hash": "page-b"},
        },
    )
    extra_task_b.properties.page._value = pages[1]
    monkeypatch.setattr(
        home_properties.Entities,
        "fetch",
        lambda *_args, **_kwargs: (
            list(_args) if _args and hasattr(_args[0], "db") else pages
        ),
    )
    open_by_page = {
        viewers[0].page.key: [tasks[0], tasks[1]],
        viewers[1].page.key: [tasks[0], tasks[1], extra_task_b],
    }
    monkeypatch.setattr(
        home_properties.database_get,
        "user_open_tasks",
        lambda page: open_by_page[page.key],
    )
    first, second = [Home(user=viewer) for viewer in viewers]

    with MockRestrictions().patch_cache():
        assert first.tasks.list == [tasks[0]]
        assert second.tasks.list == [tasks[1]]
        assert first.tasks.count == 1
        assert second.tasks.count == 2
        assert first.pages.list == [pages[0]]
        assert second.pages.list == [pages[1]]
        assert second.section("tasks").list == [tasks[1]]
        next_tasks = first.section("tasks", scope="overdue", cursor="previous-task")
        assert next_tasks.back is True
        assert next_tasks.scope == "overdue"
        assert next_tasks.list == [tasks[0]]
        assert next_tasks.cursor == "next-task"
        next_pages = first.section("pages", cursor="previous-page")
        assert next_pages.back is True
        assert next_pages.list == [pages[0]]
        assert next_pages.cursor == "next-page"
        assert first.tasks.list == [tasks[0]]

    with pytest.raises(TypeError, match="user"):
        first.section("tasks", user=viewers[1])


@pytest.mark.unit
def test_home_project_list_restrictions_and_cursor(monkeypatch):
    user = SimpleNamespace(
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(project=("project-a", "project-b"))
        )
    )
    model_requests = []
    project_wrapped = []

    def get_models(kind, **kwargs):
        model_requests.append((kind, kwargs))
        return SimpleNamespace(
            results=["project-1", "project-2"], next_cursor="next-page"
        )

    def wrap_project(model):
        project_wrapped.append(model)
        return SimpleNamespace(key=f"wrapped-{model}")

    monkeypatch.setattr(home_properties.database_get, "models", get_models)
    monkeypatch.setattr(home_properties.Entities, "PROJECT", wrap_project)

    section = home_properties.ProjectList(user=user, cursor="start-page")
    projects = section.list

    assert model_requests == [
        (
            "project",
            {
                "start_cursor": "start-page",
                "hashes": ("project-a", "project-b"),
            },
        )
    ]
    assert project_wrapped == ["project-1", "project-2"]
    assert [project.key for project in projects] == [
        "wrapped-project-1",
        "wrapped-project-2",
    ]
    assert section.cursor == "next-page"
    assert section.back is True
    assert section.list is projects


@pytest.mark.unit
def test_home_category_list_restrictions_and_cursor(monkeypatch):
    user = SimpleNamespace(
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(category=("category-a", "category-b"))
        )
    )
    model_requests = []
    fetch_requests = []
    categories = [
        SimpleNamespace(key="category-1"),
        SimpleNamespace(key="category-2"),
    ]

    def get_models(kind, **kwargs):
        model_requests.append((kind, kwargs))
        return SimpleNamespace(
            results=["category-1", "category-2"], next_cursor="category-next"
        )

    def fetch_categories(*models, request):
        fetch_requests.append((models, request))
        return categories

    monkeypatch.setattr(home_properties.database_get, "models", get_models)
    monkeypatch.setattr(home_properties.Entities, "fetch", fetch_categories)

    section = home_properties.CategoryList(user=user, cursor="category-start")
    loaded_categories = section.list

    assert model_requests == [
        (
            "category",
            {
                "start_cursor": "category-start",
                "hashes": ("category-a", "category-b"),
            },
        )
    ]
    assert fetch_requests == [
        (("category-1", "category-2"), home_properties.Fetch.root())
    ]
    assert loaded_categories == categories
    assert section.cursor == "category-next"
    assert section.back is True
    assert section.list is loaded_categories


@pytest.mark.unit
def test_home_page_list_restrictions_and_cursor(monkeypatch):
    class FakePage:
        def __init__(self, key, visible):
            self.key = key
            self.visible = visible
            self.allowed_actions = []

        def allowed(self, action, *, user):
            self.allowed_actions.append((action, user))
            return self.visible

    user = SimpleNamespace(
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(page=("models", "page-a", "category-a"))
        )
    )
    page_requests = []
    load_requests = []
    pages = [
        FakePage("page-1", True),
        FakePage("page-2", False),
        FakePage("page-3", True),
    ]

    def recent_pages(**kwargs):
        page_requests.append(kwargs)
        return SimpleNamespace(results=["page-1", "page-2", "page-3"], next_cursor="p2")

    def load_entities(*keys, request):
        load_requests.append((keys, request))
        return pages

    monkeypatch.setattr(home_properties.database_get, "recent_pages", recent_pages)
    monkeypatch.setattr(home_properties.Entities, "fetch", load_entities)

    section = home_properties.PageList(user=user, cursor="p1")
    visible_pages = section.list

    assert page_requests == [
        {
            "start_cursor": "p1",
            "hashes": ("models", "page-a", "category-a"),
        }
    ]
    assert load_requests == [
        (("page-1", "page-2", "page-3"), home_properties.Fetch.direct())
    ]
    assert visible_pages == [pages[0], pages[2]]
    assert [page.allowed_actions for page in pages] == [
        [(home_properties.Action.VIEW, user)],
        [(home_properties.Action.VIEW, user)],
        [(home_properties.Action.VIEW, user)],
    ]
    assert section.cursor == "p2"
    assert section.back is True
    assert section.list is visible_pages


@pytest.mark.unit
def test_home_task_list_restrictions_visibility_and_count(monkeypatch):
    class FakeTask:
        def __init__(self, key, visible):
            self.key = key
            self.kind = "task"
            self.visible = visible
            self.allowed_actions = []

        def allowed(self, action, *, user):
            self.allowed_actions.append((action, user))
            return self.visible

    viewer_page = SimpleNamespace(key="page-1")
    user = SimpleNamespace(
        page=viewer_page,
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(task=("task-a", "task-b"))
        ),
    )
    due_requests = []
    load_requests = []
    count_requests = []
    tasks = [
        FakeTask("task-1", True),
        FakeTask("task-2", False),
        FakeTask("task-3", True),
    ]

    stored_tasks = [
        {"id": "task-1", "page": "page-1"},
        {"id": "task-2", "page": "page-2"},
        {"id": "task-3", "page": "page-3"},
    ]

    def home_tasks(scope, **kwargs):
        due_requests.append((scope, kwargs))
        return SimpleNamespace(results=stored_tasks, next_cursor=None)

    def load_entities(*keys, request):
        load_requests.append((keys, request))
        return tasks

    def user_open_tasks(page):
        count_requests.append(page)
        return stored_tasks

    monkeypatch.setattr(home_properties.database_get, "home_tasks", home_tasks)
    monkeypatch.setattr(home_properties.Entities, "fetch", load_entities)
    monkeypatch.setattr(
        home_properties.database_get, "user_open_tasks", user_open_tasks
    )

    section = home_properties.TaskList(user=user)
    visible_tasks = section.list

    assert len(due_requests) == 1
    scope_arg, query_kwargs = due_requests[0]
    assert scope_arg == "due"
    assert query_kwargs["start_cursor"] is None
    assert query_kwargs["limit"] == home_properties.HOME_TASK_PAGE_SIZE
    assert query_kwargs["hashes"] == ("task-a", "task-b")
    assert query_kwargs["assigned_to"] is viewer_page
    assert query_kwargs["due_after"] is not None
    assert query_kwargs["due_before"] is not None
    assert load_requests == [
        (
            (
                *stored_tasks,
                viewer_page,
                "page-2",
                "page-3",
            ),
            home_properties.Fetch.direct(),
        )
    ]
    assert visible_tasks == [tasks[0], tasks[2]]
    assert [task.allowed_actions for task in tasks] == [
        [(home_properties.Action.VIEW, user)],
        [(home_properties.Action.VIEW, user)],
        [(home_properties.Action.VIEW, user)],
    ]
    assert section.cursor is None
    assert section.back is False
    assert section.list is visible_tasks
    assert section.count == 2
    assert count_requests == [viewer_page]


@pytest.mark.unit
def test_visible_user_task_count_uses_fast_path_for_admin_and_filters_for_member(
    monkeypatch,
):
    admin_page = SimpleNamespace(key="admin-page")
    admin = SimpleNamespace(page=admin_page, is_admin=True)
    member_page = SimpleNamespace(key="member-page")
    member = SimpleNamespace(page=member_page, is_admin=False)

    fast_path_calls = []
    monkeypatch.setattr(
        home_properties.database_get,
        "user_task_count",
        lambda page: fast_path_calls.append(page) or 9,
    )
    monkeypatch.setattr(
        home_properties.database_get,
        "user_open_tasks",
        lambda page: [
            {"id": "visible", "page": page.key},
            {"id": "restricted", "page": page.key},
        ],
    )
    monkeypatch.setattr(
        home_properties.Entities,
        "fetch",
        lambda *_items, **_kwargs: [
            SimpleNamespace(kind="task", allowed=lambda _action, user=None: True),
            SimpleNamespace(kind="task", allowed=lambda _action, user=None: False),
            member_page,
        ],
    )

    assert home_properties.visible_user_task_count(admin) == 9
    assert fast_path_calls == [admin_page]
    assert home_properties.visible_user_task_count(member) == 1
    assert home_properties.visible_user_task_count(SimpleNamespace(page=None)) == 0


@pytest.mark.unit
def test_home_starred_list_paginates_and_marks_missing_keys(monkeypatch):
    class FakeStarred:
        def __init__(self, keys):
            self.keys = list(keys)
            self.deleted = []

        def delete_starred_keys(self, keys):
            self.deleted.extend(keys)
            self.keys = [key for key in self.keys if key not in keys]

    class FakeUser:
        def __init__(self, starred):
            self.properties = SimpleNamespace(starred=starred)
            self.saved = False

        def save(self):
            self.saved = True

    starred_keys = [f"starred-{index}" for index in range(12)]
    stale_key = "starred-3"
    starred = FakeStarred(starred_keys)
    user = FakeUser(starred)
    loaded_requests = []

    class FakeEntity:
        def __init__(self, key, visible=True):
            self.key = key
            self.visible = visible
            self.allowed_requests = []

        def allowed(self, action, user=None):
            self.allowed_requests.append((action, user))
            return self.visible

    def load_entities(*keys, request):
        loaded_requests.append((keys, request))
        return [FakeEntity(key) for key in keys if key != stale_key]

    monkeypatch.setattr(home_properties.Entities, "fetch", load_entities)
    monkeypatch.setattr(
        home_properties.database_get,
        "urlsafe_key",
        lambda key: f"urlsafe:{key}",
    )

    section = home_properties.StarredList(user=user)
    loaded = section.list

    assert loaded_requests == [
        (tuple(starred_keys[:10]), home_properties.Fetch.direct())
    ]
    assert [entity.key for entity in loaded] == [
        key for key in starred_keys[:10] if key != stale_key
    ]
    missing = [item for item in section.items if "entity" not in item]
    assert len(missing) == 1
    assert missing[0]["key"] == f"urlsafe:{stale_key}"
    assert missing[0]["state"] == "missing"
    assert "no longer exists" in missing[0]["message"]
    assert [item.get("key") for item in section.items] == [
        f"urlsafe:{key}" for key in starred_keys[:10]
    ]
    assert starred.deleted == []
    assert stale_key in starred.keys
    assert section.cursor == 1
    assert section.count == 12
    assert user.saved is False
    assert all(
        entity.allowed_requests == [(home_properties.Action.VIEW, user)]
        for entity in loaded
    )

    next_section = home_properties.StarredList(user=user, cursor="1")
    next_loaded = next_section.list

    assert loaded_requests == [
        (tuple(starred_keys[:10]), home_properties.Fetch.direct()),
        (tuple(starred_keys[10:]), home_properties.Fetch.direct()),
    ]
    assert [entity.key for entity in next_loaded] == starred_keys[10:]
    assert [item["key"] for item in next_section.items] == [
        f"urlsafe:{key}" for key in starred_keys[10:]
    ]
    assert next_section.cursor is None
    assert next_section.count == 12


@pytest.mark.unit
def test_home_starred_list_hides_but_retains_inaccessible_keys(monkeypatch):
    class FakeEntity:
        def __init__(self, key, visible):
            self.key = key
            self.visible = visible

        def allowed(self, action, user=None):
            assert action is home_properties.Action.VIEW
            assert user is viewer
            return self.visible

    class FakeStarred:
        keys = ["visible", "restricted", "missing"]

        def __init__(self):
            self.deleted = []

        def delete_starred_keys(self, keys):
            self.deleted.extend(keys)
            self.keys = [key for key in self.keys if key not in keys]

    starred = FakeStarred()
    viewer = SimpleNamespace(
        properties=SimpleNamespace(starred=starred),
        save=lambda: None,
    )
    visible = FakeEntity("visible", True)
    restricted = FakeEntity("restricted", False)
    load_requests = []

    def load_entities(*keys, request):
        load_requests.append((keys, request))
        return [visible, restricted]

    monkeypatch.setattr(
        home_properties.Entities,
        "fetch",
        load_entities,
    )
    monkeypatch.setattr(
        home_properties.database_get,
        "urlsafe_key",
        lambda key: f"urlsafe:{key}",
    )

    section = home_properties.StarredList(user=viewer)

    assert section.list == [visible]
    placeholders = [item for item in section.items if "entity" not in item]
    assert [(item["key"], item["state"]) for item in placeholders] == [
        ("urlsafe:restricted", "inaccessible"),
        ("urlsafe:missing", "missing"),
    ]
    assert "no longer accessible" in placeholders[0]["message"]
    assert "no longer exists" in placeholders[1]["message"]
    assert [item.get("entity", item.get("key")) for item in section.items] == [
        visible,
        "urlsafe:restricted",
        "urlsafe:missing",
    ]
    assert starred.deleted == []
    assert starred.keys == ["visible", "restricted", "missing"]
    assert section.count == 3
    assert load_requests == [
        (("visible", "restricted", "missing"), home_properties.Fetch.direct())
    ]


@pytest.mark.unit
def test_home_note_ingress_and_tool_lists_load_database_entities(monkeypatch):
    user = SimpleNamespace(email="owner@example.com")
    load_requests = []
    notes_requests = []
    ingress_requests = []
    ai_report_requests = []

    def get_notes(requested_user):
        notes_requests.append(requested_user)
        return ["note-1", "note-2"]

    def get_ingress_files():
        ingress_requests.append(True)
        return ["ingress-1"]

    def get_ai_reports(requested_user, **kwargs):
        ai_report_requests.append((requested_user, kwargs))
        return SimpleNamespace(results=["report-1"], next_cursor="reports-next")

    def load_entities(*keys, request):
        load_requests.append((keys, request))
        return [key if key is user else SimpleNamespace(key=key) for key in keys]

    monkeypatch.setattr(home_properties.database_get, "notes", get_notes)
    monkeypatch.setattr(
        home_properties.database_get, "ingress_files", get_ingress_files
    )
    monkeypatch.setattr(home_properties.database_get, "ai_reports", get_ai_reports)
    monkeypatch.setattr(home_properties.Entities, "fetch", load_entities)

    note_section = home_properties.NoteList(user=user)
    ingress_section = home_properties.IngressList(user=user)
    tools_section = home_properties.ToolsList(user=user, cursor="reports-page-1")
    notes = note_section.list
    ingress_files = ingress_section.list
    reports = tools_section.list

    assert notes_requests == [user]
    assert ingress_requests == [True]
    assert ai_report_requests == [(user, {"start_cursor": "reports-page-1"})]
    assert load_requests == [
        (("note-1", "note-2"), home_properties.Fetch.direct()),
        (("ingress-1",), home_properties.Fetch.direct()),
        (("report-1", user), home_properties.Fetch.direct()),
    ]
    assert [note.key for note in notes] == ["note-1", "note-2"]
    assert [ingress.key for ingress in ingress_files] == ["ingress-1"]
    assert [report.key for report in reports] == ["report-1"]
    assert note_section.list is notes
    assert ingress_section.list is ingress_files
    assert tools_section.list is reports
    assert tools_section.cursor == "reports-next"
    assert tools_section.back is True
    assert tools_section.label == "Plans & Reports"


@pytest.mark.unit
def test_tools_list_filter_aware_pagination_omits_pagination_when_matching_fits_one_page(
    monkeypatch,
):
    user = SimpleNamespace(email="owner@example.com")
    # 12 newest executed reports + 2 older answers (mirrors live multi-page history).
    reports = [
        SimpleNamespace(
            key=f"exec-{index}",
            output_kind="proposal",
            status="complete",
        )
        for index in range(12)
    ] + [
        SimpleNamespace(
            key=f"ans-{index}",
            output_kind="answer",
            status="complete",
        )
        for index in range(2)
    ]

    def get_ai_reports(requested_user, *, start_cursor=None, limit=10):
        assert requested_user is user
        offset = int(start_cursor) if start_cursor else 0
        chunk = reports[offset : offset + limit]
        next_offset = offset + len(chunk)
        next_cursor = str(next_offset) if next_offset < len(reports) else None
        return SimpleNamespace(results=chunk, next_cursor=next_cursor)

    monkeypatch.setattr(home_properties.database_get, "ai_reports", get_ai_reports)
    monkeypatch.setattr(
        home_properties.Entities,
        "fetch",
        lambda *keys, request: list(keys),
    )

    # Selecting active + answers surfaces the 2 older answers directly on page 1 with NO pagination.
    filtered = home_properties.ToolsList(user=user, filters=["active", "answers"])
    assert [r.key for r in filtered.list] == ["ans-0", "ans-1"]
    assert filtered.server_filtered is True
    assert filtered.counts == {"active": 0, "executed": 12, "answers": 2}
    assert filtered.total_count == 14
    assert filtered.cursor is None
    assert filtered.back is False

    # Selecting only active (0 matching across all pages) has NO pagination even with stale cursor.
    empty_active = home_properties.ToolsList(
        user=user, cursor="10", filters=["active"]
    )
    assert empty_active.list == []
    assert empty_active.cursor is None
    assert empty_active.back is False

    # Selecting executed paginates the 12 executed items cleanly (10 on page 1, 2 on page 2).
    exec_page1 = home_properties.ToolsList(user=user, filters=["executed"])
    assert len(exec_page1.list) == 10
    assert exec_page1.cursor == "10"
    assert exec_page1.back is False

    exec_page2 = home_properties.ToolsList(
        user=user, cursor=exec_page1.cursor, filters=["executed"]
    )
    assert [r.key for r in exec_page2.list] == ["exec-10", "exec-11"]
    assert exec_page2.cursor is None
    assert exec_page2.back is True

    # Small report list (<= 10 total) keeps client-side filtering with zero pagination.
    small = reports[:3]
    monkeypatch.setattr(
        home_properties.database_get,
        "ai_reports",
        lambda requested_user, *, start_cursor=None, limit=10: SimpleNamespace(
            results=small, next_cursor=None
        ),
    )
    small_list = home_properties.ToolsList(user=user, filters=["active", "answers"])
    assert [r.key for r in small_list.list] == [r.key for r in small]
    assert small_list.server_filtered is False
    assert small_list.cursor is None
    assert small_list.back is False


@pytest.mark.unit
def test_starred_list_upgrades_file_and_task_with_nested_permission_fetch(monkeypatch):
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.definitions import FetchReason
    from lagniappe.core.entities import Entities

    def _make_key(kind: str, entity_id: str) -> Key:
        return Key(kind, entity_id, project="offline-home-test")

    file_key = _make_key("instances", "file-1")
    file_row = DatastoreEntity(key=file_key)
    file_row.update(type="file", name="Spec.pdf", active=True)
    file_entity = Entities.FILE(file_row)

    page_key = _make_key("instances", "page-1")
    page_row = DatastoreEntity(key=page_key)
    page_row.update(type="page", name="Overview", active=True)
    page_entity = Entities.PAGE(page_row)

    key_map = {page_key: page_entity, file_key: file_entity}
    fetch_requests = []

    def fake_fetch(*items, request=None, **kwargs):
        fetch_requests.append((list(items), request))
        return [key_map.get(item, item) for item in items]

    monkeypatch.setattr(Entities, "fetch", fake_fetch)

    user_row = DatastoreEntity(key=_make_key("users", "u1"))
    user_row.update(type="user", name="Ada", admin=True, starred=[page_key, file_key])
    user = Entities.USER(user_row)
    starred = home_properties.StarredList(entity=user, user=user)

    items = starred.list
    assert len(items) == 2
    assert len(fetch_requests) == 2
    assert fetch_requests[1][0] == [file_entity]
    assert fetch_requests[1][1].reason == FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION


@pytest.mark.unit
def test_normalize_task_scope_accepts_known_values_and_defaults_to_due():
    assert home_properties.normalize_task_scope(None) == "due"
    assert home_properties.normalize_task_scope("") == "due"
    assert home_properties.normalize_task_scope(" OVERDUE ") == "overdue"
    assert home_properties.normalize_task_scope(" DUE ") == "due"
    assert home_properties.normalize_task_scope("unscheduled") == "unscheduled"
    assert home_properties.normalize_task_scope("all") == "due"
    assert home_properties.normalize_task_scope("bogus") == "due"


@pytest.mark.unit
def test_home_task_list_scopes_bounds_and_permissions(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from google.cloud.datastore import Key
    from lagniappe.core.definitions import Action, Restriction
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import get as database_get

    def _make_key(kind: str, entity_id: str) -> Key:
        return Key(kind, entity_id, project="offline-home-test")

    page = SimpleNamespace(key=_make_key("instances", "user-page-u-1"))
    user = SimpleNamespace(
        key=_make_key("users", "u-1"),
        page=page,
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(task=Restriction.UNRESTRICTED)
        ),
    )

    def _fake_task(
        task_id: str,
        name: str,
        *,
        due_date: datetime | None,
        viewable: bool = True,
    ):
        return SimpleNamespace(
            key=_make_key("instances", task_id),
            kind="task",
            name=name,
            db={
                "type": "task",
                "name": name,
                "due_date": due_date,
                "page": None,
            },
            allowed=lambda action, user=None: viewable and action is Action.VIEW,
        )

    today_start = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    due_soon_end = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(
        home_properties.scheduling,
        "home_task_window_bounds",
        lambda _user=None: (today_start, due_soon_end),
    )

    overdue_task = _fake_task(
        "t-overdue",
        "Overdue check",
        due_date=today_start - timedelta(days=2),
    )
    due_soon = _fake_task(
        "t-soon",
        "Inspect pump",
        due_date=today_start + timedelta(days=1),
    )
    undated = _fake_task(
        "t-undated",
        "Archive manuals",
        due_date=None,
    )
    hidden = _fake_task(
        "t-hidden",
        "Secret task",
        due_date=today_start - timedelta(days=1),
        viewable=False,
    )

    calls = []
    responses = {
        "overdue": SimpleNamespace(results=[overdue_task, hidden], next_cursor=None),
        "due": SimpleNamespace(results=[due_soon], next_cursor="due-c2"),
        "unscheduled": SimpleNamespace(results=[undated], next_cursor=None),
    }

    def fake_home_tasks(scope, **kwargs):
        calls.append((scope, kwargs))
        return responses[scope]

    monkeypatch.setattr(database_get, "home_tasks", fake_home_tasks)
    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(lambda *items, **_kwargs: list(items)),
    )

    overdue_list = home_properties.TaskList(user=user, scope="overdue")
    assert overdue_list.scope == "overdue"
    assert [t.name for t in overdue_list.list] == ["Overdue check"]
    assert overdue_list.cursor is None
    assert calls[-1][0] == "overdue"
    assert calls[-1][1]["due_after"] is None
    assert calls[-1][1]["due_before"] == today_start

    due_list = home_properties.TaskList(user=user, scope="due")
    assert due_list.scope == "due"
    assert [t.name for t in due_list.list] == ["Inspect pump"]
    assert due_list.cursor == "due-c2"
    assert calls[-1][0] == "due"
    assert calls[-1][1]["due_after"] == today_start
    assert calls[-1][1]["due_before"] == due_soon_end

    unscheduled_list = home_properties.TaskList(user=user, scope="unscheduled")
    assert unscheduled_list.scope == "unscheduled"
    assert [t.name for t in unscheduled_list.list] == ["Archive manuals"]
    assert unscheduled_list.cursor is None
    assert calls[-1][0] == "unscheduled"
    assert calls[-1][1]["due_after"] is None
    assert calls[-1][1]["due_before"] is None


@pytest.mark.unit
def test_home_task_list_paginates_and_fills_restricted_gaps(monkeypatch):
    from datetime import UTC, datetime
    from google.cloud.datastore import Key
    from lagniappe.core.definitions import Action, Restriction
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import get as database_get

    def _make_key(kind: str, entity_id: str) -> Key:
        return Key(kind, entity_id, project="offline-home-test")

    page = SimpleNamespace(key=_make_key("instances", "user-page-fill"))
    user = SimpleNamespace(
        key=_make_key("users", "u-fill"),
        page=page,
        properties=SimpleNamespace(
            restrictions=SimpleNamespace(task=Restriction.UNRESTRICTED)
        ),
    )

    def _task(idx: int, viewable: bool = True):
        return SimpleNamespace(
            key=_make_key("instances", f"task-{idx}"),
            kind="task",
            name=f"Task {idx}",
            db={"type": "task", "name": f"Task {idx}", "page": None},
            allowed=lambda action, user=None: viewable and action is Action.VIEW,
        )

    today_start = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    due_soon_end = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(
        home_properties.scheduling,
        "home_task_window_bounds",
        lambda _user=None: (today_start, due_soon_end),
    )

    # Batch 1 returns 10 rows (7 viewable, 3 restricted); batch 2 fetches only the remaining 3.
    batch_1 = [_task(i, viewable=(i not in {2, 5, 8})) for i in range(1, 11)]
    batch_2 = [_task(11), _task(12), _task(13)]
    calls = []

    def fake_home_tasks(scope, *, start_cursor=None, limit=10, **_kwargs):
        calls.append((scope, start_cursor, limit))
        if start_cursor is None:
            return SimpleNamespace(results=batch_1[:limit], next_cursor="c-1")
        if start_cursor == "c-1":
            return SimpleNamespace(results=batch_2[:limit], next_cursor="c-2")
        return SimpleNamespace(results=[], next_cursor=None)

    monkeypatch.setattr(database_get, "home_tasks", fake_home_tasks)
    monkeypatch.setattr(
        Entities,
        "fetch",
        staticmethod(lambda *items, **_kwargs: list(items)),
    )

    section = home_properties.TaskList(user=user, scope="due")
    items = section.list
    assert len(items) == 10
    assert [t.name for t in items] == [
        "Task 1",
        "Task 3",
        "Task 4",
        "Task 6",
        "Task 7",
        "Task 9",
        "Task 10",
        "Task 11",
        "Task 12",
        "Task 13",
    ]
    assert section.cursor == "c-2"
    assert section.back is False
    assert calls == [
        ("due", None, 10),
        ("due", "c-1", 3),
    ]

    # When every fetched row is restricted, batching stops after HOME_TASK_MAX_FETCH_ROUNDS.
    bounded_calls = []

    def all_hidden(scope, *, start_cursor=None, limit=10, **_kwargs):
        round_num = len(bounded_calls) + 1
        bounded_calls.append((scope, start_cursor, limit))
        return SimpleNamespace(
            results=[_task(round_num * 100 + i, viewable=False) for i in range(limit)],
            next_cursor=f"hidden-{round_num}",
        )

    monkeypatch.setattr(database_get, "home_tasks", all_hidden)
    bounded = home_properties.TaskList(user=user, scope="overdue", cursor="start-c")
    assert bounded.list == []
    assert bounded.back is True
    assert bounded.cursor == f"hidden-{home_properties.HOME_TASK_MAX_FETCH_ROUNDS}"
    assert len(bounded_calls) == home_properties.HOME_TASK_MAX_FETCH_ROUNDS
