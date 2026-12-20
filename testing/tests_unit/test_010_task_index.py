import json
from datetime import datetime, UTC
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities.index import Index, TaskHistoryIndex, TaskIndex
from lagniappe.core.tools.database import get as database_get

from testing.utility.test_entities import TestEntities


@pytest.mark.unit
def test_task_query_filter_uses_completed_status_not_active_status():
    incomplete = {
        condition.property_name: condition.value
        for condition in database_get._tasks_filter(completed=False)._conditions
    }
    completed = {
        condition.property_name: condition.value
        for condition in database_get._tasks_filter(completed=True)._conditions
    }

    assert incomplete == {"type": "task", "active": True, "completed": False}
    assert completed == {"type": "task", "active": True, "completed": True}


@pytest.mark.unit
def test_task_query_filter_includes_assignee_visibility_branch():
    assignee = TestEntities.get(
        "PAGE",
        {"name": "Assigned User Page", "hash": "assigned-task-page"},
    )

    restricted = database_get._tasks_filter(
        hashes=["visible-task"],
        assigned_to=assignee,
    )

    assert len(restricted._or_groups) == 2
    assert restricted._or_groups[0]._requires == ["visible-task"]
    assigned_condition = restricted._or_groups[1]._conditions[0]
    assert assigned_condition.property_name == "assigned_to"
    assert assigned_condition.value == assignee.key

    denied = database_get._tasks_filter(hashes=[], assigned_to=assignee)
    conditions = {
        condition.property_name: condition.value for condition in denied._conditions
    }
    assert conditions["assigned_to"] == assignee.key
    assert denied._or_groups == []

    unrestricted = database_get._tasks_filter(
        hashes=database_get.Restriction.UNRESTRICTED,
        assigned_to=assignee,
    )
    assert unrestricted._or_groups == []
    assert unrestricted._requires is None


@pytest.mark.unit
def test_due_tasks_does_not_add_requires_filter_for_unrestricted(monkeypatch):
    captured = {}

    class FakeQuery:
        def __init__(self, kind):
            captured["kind"] = kind

        def filter(self, filter_builder):
            captured["filter"] = filter_builder
            return self

        def order(self, ordering):
            captured["order"] = ordering
            return self

        def fetch_all(self):
            return []

    monkeypatch.setattr(database_get, "Query", FakeQuery)

    assert database_get.due_tasks(database_get.Restriction.UNRESTRICTED) == []

    filter_builder = captured["filter"]
    conditions = {
        condition.property_name: condition.value
        for condition in filter_builder._conditions
    }

    assert conditions["type"] == "task"
    assert conditions["active"] is True
    assert conditions["completed"] is False
    assert filter_builder._requires is None
    assert captured["order"] == "due_date"


@pytest.mark.unit
def test_home_tasks_query_builds_expected_bounds_and_order(monkeypatch):
    from lagniappe.core.tools.database.filter import Results

    captured = []

    class FakeQuery:
        def __init__(self, kind):
            self.record = {"kind": kind, "limit": None, "cursor": None}

        def filter(self, filter_builder):
            self.record["filter"] = filter_builder
            return self

        def order(self, ordering):
            self.record["order"] = ordering
            return self

        def limit(self, value):
            self.record["limit"] = value
            return self

        def cursor(self, value):
            self.record["cursor"] = value
            return self

        def fetch(self):
            captured.append(self.record)
            return Results([], "next-c")

    monkeypatch.setattr(database_get, "Query", FakeQuery)

    today = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    next_week = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)

    res_overdue = database_get.home_tasks(
        "overdue",
        start_cursor="c0",
        limit=10,
        hashes=database_get.Restriction.UNRESTRICTED,
        due_before=today,
    )
    assert res_overdue.next_cursor == "next-c"
    overdue_conds = [
        (c.property_name, c.operator, c.value)
        for c in captured[-1]["filter"]._conditions
    ]
    assert ("due_date", ">=", database_get._TASK_DUE_MIN) in overdue_conds
    assert ("due_date", "<", today) in overdue_conds
    assert captured[-1]["order"] == "due_date"
    assert captured[-1]["limit"] == 10
    assert captured[-1]["cursor"] == "c0"

    database_get.home_tasks(
        "due",
        limit=10,
        hashes=database_get.Restriction.UNRESTRICTED,
        due_after=today,
        due_before=next_week,
    )
    due_conds = [
        (c.property_name, c.operator, c.value)
        for c in captured[-1]["filter"]._conditions
    ]
    assert ("due_date", ">=", today) in due_conds
    assert ("due_date", "<", next_week) in due_conds
    assert captured[-1]["order"] == "due_date"

    database_get.home_tasks(
        "unscheduled",
        limit=10,
        hashes=database_get.Restriction.UNRESTRICTED,
    )
    uns_conds = [
        (c.property_name, c.operator, c.value)
        for c in captured[-1]["filter"]._conditions
    ]
    assert ("due_date", "=", None) in uns_conds
    assert captured[-1]["order"] == "-modified"


@pytest.mark.unit
def test_task_in_home_scope_respects_user_timezone_boundaries(monkeypatch):
    from lagniappe.core.tools.tasks import scheduling

    # Viewer in America/Chicago (UTC-6 in December) at 2026-12-18 22:00 local (2026-12-19 04:00 UTC).
    monkeypatch.setattr(
        scheduling,
        "user_today",
        lambda _user=None: datetime(
            2026,
            12,
            18,
            0,
            0,
            tzinfo=__import__("zoneinfo").ZoneInfo("America/Chicago"),
        ),
    )

    today_start, due_soon_end = scheduling.home_task_window_bounds()
    assert today_start == datetime(2026, 12, 18, 6, 0, tzinfo=UTC)
    assert due_soon_end == datetime(2026, 12, 26, 6, 0, tzinfo=UTC)

    yesterday_late = datetime(2026, 12, 18, 5, 59, tzinfo=UTC)  # Dec 17 23:59 Chicago
    today_early = datetime(2026, 12, 18, 6, 0, tzinfo=UTC)  # Dec 18 00:00 Chicago
    day_seven_late = datetime(2026, 12, 26, 5, 59, tzinfo=UTC)  # Dec 25 23:59 Chicago
    day_eight_early = datetime(2026, 12, 26, 6, 0, tzinfo=UTC)  # Dec 26 00:00 Chicago

    assert scheduling.task_in_home_scope(yesterday_late, "overdue") is True
    assert scheduling.task_in_home_scope(yesterday_late, "due") is False
    assert scheduling.task_in_home_scope(today_early, "overdue") is False
    assert scheduling.task_in_home_scope(today_early, "due") is True
    assert scheduling.task_in_home_scope(day_seven_late, "due") is True
    assert scheduling.task_in_home_scope(day_eight_early, "due") is False
    assert scheduling.task_in_home_scope(None, "unscheduled") is True
    assert scheduling.task_in_home_scope(today_early, "unscheduled") is False


@pytest.mark.unit
def test_task_index(get_test_entities):
    """Test TaskIndex produces correct column structure for UI.

    TaskIndex has columns: Completed, Name, Status, Description, Due Date,
    Assigned To, Modified.
    Verifies entity.column(field_id) returns correct column_value for each.
    """
    index_user = TestEntities.get(
        "USER",
        {
            "name": "Index viewer",
            "hash": "idxusr1",
            "page": {"name": "Idx page", "hash": "idxpg1"},
            "owner": True,
        },
    )

    tasks = get_test_entities()
    assert tasks

    # Set properties that need to be set via setter
    for task in tasks:
        task.name = task.test_spec.get("name")
        task.description = task.test_spec.get("description")
        if task.test_spec.get("completed"):
            task.completed = True
            task.completed_on = datetime(2026, 9, 19, 12, tzinfo=UTC)

    task_index = TaskIndex(user=index_user)
    task_index._tasks = tasks

    table = task_index.table

    # 7 columns with required keys
    assert len(table.columns) == 12
    column_keys = {
        "field",
        "title",
        "icon",
        "ordering",
        "selected",
        "link",
        "parent",
        "schema",
    }
    for col in table.columns:
        assert column_keys == col.keys()

    # Verify column field order
    expected_fields = [
        "completed",
        "name",
        "page",
        "status",
        "description",
        "due_date",
        "assigned_to",
        "assigned_by",
        "completed_on",
        "completed_by",
        "created",
        "modified",
    ]
    assert [c["field"] for c in table.columns] == expected_fields

    # Completed, name, due_date, modified selected by default
    assert table.selected == ["completed", "name", "due_date", "modified"]

    # Verify entity.column() returns correct column_value for each task
    for task in tasks:
        # completed - returns boolean
        completed_col = task.column("completed")
        expected_completed = task.test_spec.get("completed", False)
        assert completed_col.column_value == expected_completed

        # name - returns entity details dict
        name_col = task.column("name")
        assert name_col.column_value["hash"] == task.test_spec["hash"]
        assert name_col.column_value["name"] == task.test_spec["name"]

        # description - returns description string or None
        desc_col = task.column("description")
        assert desc_col.column_value == task.test_spec.get("description")

        # assigned_to - stores page; column_value is page details when assigned
        assigned_col = task.column("assigned_to")
        if assignment := task.test_spec.get("assigned_to"):
            assert assigned_col.column_value["hash"] == assignment["page"]["hash"]
            assert assigned_col.column_value["name"] == assignment["page"]["name"]
        else:
            assert assigned_col.column_value is None

        if task.completed:
            assert task.column("completed").editable is True
            assert task.column("name").editable is False


@pytest.mark.unit
def test_task_index_status_column_derives_messages_from_mixed_forms(get_schema):
    """TaskTable exposes one status column that resolves each task's own form."""
    from lagniappe.core.entities.index import TaskIndex

    index_user = TestEntities.get(
        "USER",
        {
            "name": "Status index viewer",
            "hash": "idxsts1",
            "page": {"name": "Status page", "hash": "idxstpg1"},
            "owner": True,
        },
    )

    completed_form = TestEntities.get(
        "FORM", {"name": "Completed Status Form", "hash": "frm010s1"}
    )
    completed_form.schema = get_schema("status_only")
    review_form = TestEntities.get(
        "FORM", {"name": "Review Status Form", "hash": "frm010s2"}
    )
    review_form.schema = [
        {"id": "review-trigger", "type": "checkbox", "title": "Needs Review"},
        {
            "id": "review-status",
            "type": "status",
            "title": "Review Status",
            "status": [
                {
                    "id": "review-trigger",
                    "value": True,
                    "text": "Needs Review",
                }
            ],
        },
    ]
    plain_form = TestEntities.get(
        "FORM", {"name": "Plain Task Form", "hash": "frm010s3"}
    )
    plain_form.schema = get_schema("basic_inputs")

    completed_task = TestEntities.get(
        "TASK",
        {
            "name": "Completed Status Task",
            "hash": "tsk010s1",
            "page": {"name": "Completed Status Page", "hash": "pg010s1"},
        },
    )
    completed_task.properties.form._value = completed_form
    completed_task.db["submission"] = json.dumps({"checkbox-trigger": True})

    review_task = TestEntities.get(
        "TASK",
        {
            "name": "Review Status Task",
            "hash": "tsk010s2",
            "page": {"name": "Review Status Page", "hash": "pg010s2"},
        },
    )
    review_task.properties.form._value = review_form
    review_task.db["submission"] = json.dumps({"review-trigger": True})

    inactive_task = TestEntities.get(
        "TASK",
        {
            "name": "Inactive Status Task",
            "hash": "tsk010s3",
            "page": {"name": "Inactive Status Page", "hash": "pg010s3"},
        },
    )
    inactive_task.properties.form._value = completed_form
    inactive_task.db["submission"] = json.dumps({"checkbox-trigger": False})

    plain_task = TestEntities.get(
        "TASK",
        {
            "name": "Plain Status Task",
            "hash": "tsk010s4",
            "page": {"name": "Plain Status Page", "hash": "pg010s4"},
        },
    )
    plain_task.properties.form._value = plain_form

    task_index = TaskIndex(user=index_user)
    table = task_index.table

    assert [column["field"] for column in table.columns] == [
        "completed",
        "name",
        "page",
        "status",
        "description",
        "due_date",
        "assigned_to",
        "assigned_by",
        "completed_on",
        "completed_by",
        "created",
        "modified",
    ]
    assert table.fields["status"].label == "Status"
    assert table.fields["status"].selected is False
    assert table.selected == ["completed", "name", "due_date", "modified"]

    assert completed_task.column("status").column_value == ["Completed"]
    assert completed_task.column("status").sort_value is True
    assert review_task.column("status").column_value == ["Needs Review"]
    assert review_task.column("status").sort_value is True
    assert inactive_task.column("status").column_value == []
    assert inactive_task.column("status").sort_value is False
    assert plain_task.column("status").column_value is None
    assert plain_task.column("status").sort_value is None


@pytest.mark.unit
def test_task_history_index_includes_attachments_column():
    """Task history tables expose attachments as an optional column."""
    task = TestEntities.get(
        "TASK",
        {
            "name": "History parent",
            "hash": "thidx1",
            "page": {"name": "Parent", "hash": "pgidx1"},
        },
    )

    task_history_index = TaskHistoryIndex(entity=task)
    table = task_history_index.table

    assert [column["field"] for column in table.columns] == [
        "completed_on",
        "name",
        "description",
        "completed_by",
        "files",
    ]
    assert table.fields["files"].label == "Attachments"
    assert table.fields["files"].selected is False


@pytest.mark.unit
def test_task_history_index_includes_snapshot_columns(get_schema):
    """Only completion date and preserved text are selected by default."""
    form = TestEntities.get(
        "FORM", {"name": "History form", "hash": "frmthidx2"}
    )
    form.schema = get_schema("basic_inputs")
    task = TestEntities.get(
        "TASK",
        {
            "name": "History parent",
            "hash": "thidx2",
            "page": {"name": "Parent", "hash": "pgidx2"},
        },
    )
    task.properties.form._value = form

    table = TaskHistoryIndex(entity=task).table

    assert table.selected == ["completed_on", "name", "description"]
    assert all(
        field.selected == (field.id in table.selected)
        for field in table.fields.values()
    )
    assert table.fields["name"].label == "Name"
    assert table.fields["name"].selected is True
    assert table.fields["name"].link is False
    assert table.fields["name"].parent is False
    assert table.fields["description"].label == "Description"
    assert table.fields["description"].selected is True


@pytest.mark.unit
def test_index_base_cursor_limit_user_and_append_state():
    """Base Index stores pagination and user state without owning queries."""

    class DummyIndex(Index):
        def _get_properties(self):
            return {}

    user = SimpleNamespace(name="Index User")
    index = DummyIndex(cursor="start-cursor", limit=7, user=user)

    assert index.cursor == "start-cursor"
    assert index.limit == 7
    assert index.user is user
    assert index.append is False

    index.cursor = "next-cursor"
    index.limit = 3
    index.append = "/rows?cursor=next"

    assert index.cursor == "next-cursor"
    assert index.limit == 3
    assert index.append == "/rows?cursor=next"


@pytest.mark.unit
def test_task_index_paginates_dated_then_undated_tasks_with_restrictions():
    """TaskIndex coordinates dated/undated task streams and row append URLs."""
    project = TestEntities.get("PROJECT", {"name": "Project", "hash": "prj010"})
    user = SimpleNamespace(
        is_authenticated=True,
        is_owner=True,
        has_permission=lambda resource, action: True,
        properties=SimpleNamespace(restrictions=SimpleNamespace(task=["cat010"]))
    )
    dated_task = TestEntities.get(
        "TASK",
        {
            "name": "Dated",
            "hash": "tsk010a",
            "page": {"name": "Parent", "hash": "pg010a"},
        },
    )
    undated_task = TestEntities.get(
        "TASK",
        {
            "name": "Undated",
            "hash": "tsk010b",
            "page": {"name": "Parent", "hash": "pg010b"},
        },
    )

    def fake_url_for(endpoint, **kwargs):
        pieces = [endpoint]
        pieces.extend(f"{key}={value}" for key, value in sorted(kwargs.items()))
        return "/" + "&".join(pieces)

    with (
        patch("lagniappe.core.entities.index.url_for", side_effect=fake_url_for),
        patch(
            "lagniappe.core.entities.index.database_get.tasks_with_due_dates",
            return_value=SimpleNamespace(results=["dated-key"], next_cursor=None),
        ) as dated_query,
        patch(
            "lagniappe.core.entities.index.database_get.tasks_without_due_dates"
        ) as undated_query,
        patch(
            "lagniappe.core.entities.index.Entities.fetch",
            return_value=[dated_task],
        ) as load,
    ):
        index = TaskIndex(
            cursor="cursor-1",
            limit=2,
            user=user,
            entity=project,
        )
        tasks = index.tasks

    dated_query.assert_called_once_with(
        start_cursor="cursor-1",
        limit=2,
        project=project,
        hashes=["cat010"],
        assigned_to=None,
    )
    undated_query.assert_not_called()
    load.assert_called_once_with(
        "dated-key", request=Fetch.nested(because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION),
    )
    assert tasks == [dated_task]
    assert index.cursor is None
    assert index.append == "/tasks.rows&undated=1"
    assert index.tasks is tasks

    with (
        patch("lagniappe.core.entities.index.url_for", side_effect=fake_url_for),
        patch(
            "lagniappe.core.entities.index.database_get.tasks_with_due_dates",
            return_value=SimpleNamespace(results=[], next_cursor="ignored"),
        ) as dated_query,
        patch(
            "lagniappe.core.entities.index.database_get.tasks_without_due_dates",
            return_value=SimpleNamespace(
                results=["undated-key"], next_cursor="cursor-2"
            ),
        ) as undated_query,
        patch(
            "lagniappe.core.entities.index.Entities.fetch",
            return_value=[undated_task],
        ) as load,
    ):
        index = TaskIndex(
            cursor="cursor-1",
            limit=2,
            user=user,
            entity=project,
        )
        tasks = index.tasks

    dated_query.assert_called_once_with(
        start_cursor="cursor-1",
        limit=2,
        project=project,
        hashes=["cat010"],
        assigned_to=None,
    )
    undated_query.assert_called_once_with(
        start_cursor=None,
        limit=2,
        project=project,
        hashes=["cat010"],
        assigned_to=None,
    )
    load.assert_called_once_with(
        "undated-key", request=Fetch.nested(because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION),
    )
    assert tasks == [undated_task]
    assert index.cursor == "cursor-2"
    assert index.append == "/tasks.rows&cursor=cursor-2&undated=1"

    # Continuing the undated stream must retain its own cursor and skip dated reads.
    with (
        patch("lagniappe.core.entities.index.database_get.tasks_with_due_dates") as dated_query,
        patch("lagniappe.core.entities.index.database_get.tasks_without_due_dates",
              return_value=SimpleNamespace(results=[], next_cursor=None)) as undated_query,
        patch("lagniappe.core.entities.index.Entities.fetch", return_value=[]),
    ):
        final_page = TaskIndex(cursor="cursor-2", undated=True, limit=2, user=user, entity=project)
        assert final_page.tasks == []
        assert final_page.append is False
    dated_query.assert_not_called()
    undated_query.assert_called_once_with(
        start_cursor="cursor-2", limit=2, project=project,
        hashes=["cat010"], assigned_to=None,
    )
