"""Durable ordinary-notification aggregate contracts."""

from types import SimpleNamespace

from google.api_core import exceptions as google_exceptions
import pytest

from lagniappe.core import exceptions as core_exceptions
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import notifications as notification_database
from lagniappe.core.tools.database import transactions
from lagniappe.core.tools.email.notifications import capture as email_capture
from lagniappe.core.tools.notifications import service as notification_service
from testing.utility.messaging_fakes import MemoryDatastore, managed_user


pytestmark = pytest.mark.unit


def test_ordinary_notification_service_mutates_aggregate_once(monkeypatch):
    store = MemoryDatastore()
    monkeypatch.setattr(notification_database.DATA, "_datastore_client", store)
    user = managed_user("notice-user", "Notice User")
    aggregate = notification_database.new_aggregate(
        notification_database.aggregate_key(user)
    )
    store.put(aggregate)
    monkeypatch.setattr(Entities, "fetch_one", lambda row, request: row)
    email_attempts = []
    email_errors = []

    def fail_email_capture(*args, **kwargs):
        email_attempts.append((args, kwargs))
        raise RuntimeError("email capture unavailable")

    monkeypatch.setattr(email_capture, "record_notification_event", fail_email_capture)
    monkeypatch.setattr(
        core_exceptions,
        "capture",
        lambda *args, **kwargs: email_errors.append((args, kwargs)),
    )

    first, created = notification_service.create_ordinary_notification(
        user,
        identifier="notice-one",
        body="<em>First</em>",
    )
    replay, replay_created = notification_service.create_ordinary_notification(
        user,
        identifier="notice-one",
        body="<em>First</em>",
    )
    assert created is True
    assert replay_created is False
    assert replay.key == first.key
    assert first["body"] == "First"
    assert aggregate["ordinary_count"] == 1
    assert len(email_attempts) == 1
    assert email_errors[0][1]["context"] == {
        "operation": "notification-email-capture"
    }

    second, _created = notification_service.create_ordinary_notification(
        user,
        identifier="notice-two",
        body="Second",
    )
    assert aggregate["ordinary_count"] == 2
    assert notification_service.delete_ordinary_notification(user, first.key)
    assert aggregate["ordinary_count"] == 1
    assert notification_service.clear_ordinary_notifications(user, [second.key]) == 1
    assert aggregate["ordinary_count"] == 0

    mutation = SimpleNamespace(
        parent=user,
        notification_type="ordinary",
        _notification_count_delta=1,
    )
    projected = notification_service.apply_ordinary_mutations(upserts=[mutation])
    assert projected[user.urlsafe_key]["ordinary_count"] == 1
    revision = projected[user.urlsafe_key]["aggregate_revision"]
    mutation._notification_count_delta = 0
    projected = notification_service.apply_ordinary_mutations(upserts=[mutation])
    assert projected[user.urlsafe_key]["ordinary_count"] == 1
    assert projected[user.urlsafe_key]["aggregate_revision"] == revision + 1
    assert projected[user.urlsafe_key]["message_revision"] == 0

    repair_user = managed_user("repair-user", "Repair User")
    repaired = notification_database.repair_notification_aggregate(
        repair_user, ordinary_count=2
    )
    assert repaired["ordinary_count"] == 2
    assert notification_database.ensure_notification_aggregate(repair_user) is repaired

    attempts = []
    monkeypatch.setattr(transactions.time, "sleep", lambda delay: attempts.append(delay))

    @transactions.retry_aborted
    def contended():
        if len(attempts) < 2:
            raise google_exceptions.Aborted("retry")
        return "done"

    assert contended() == "done"
    assert attempts == [0.05, 0.1]

    captured = []
    monkeypatch.setattr(
        core_exceptions,
        "capture",
        lambda *args, **kwargs: captured.append((args, kwargs)),
    )
    from lagniappe.core.tools import cache as notification_cache

    monkeypatch.setattr(
        notification_cache,
        "publish_notification_aggregate",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("cache down")),
    )
    notification_service.publish_notification_aggregate(user, aggregate)
    assert captured and captured[0][1]["context"] == {
        "operation": "notification-aggregate-publish"
    }


@pytest.mark.parametrize("clear", [False, True], ids=["dismiss-one", "clear-all"])
def test_dismissal_publishes_committed_counts_and_refreshes_on_noop(monkeypatch, clear):
    from unittest.mock import Mock

    user = managed_user("notice-user", "Notice User")
    committed = {"ordinary_count": 0}
    recent = {"ordinary_count": 2}
    mutation = Mock(side_effect=[(1 if clear else True, committed), (0 if clear else False, None)])
    lookup = Mock(return_value=recent)
    publish = Mock()
    monkeypatch.setattr(notification_database, "get_notification_aggregate", lookup)
    monkeypatch.setattr(notification_service, "publish_notification_aggregate", publish)
    if clear:
        monkeypatch.setattr(notification_database, "clear_ordinary_notification_records", mutation)
        dismiss, target = notification_service.clear_ordinary_notifications, [user.key]
    else:
        monkeypatch.setattr(notification_database, "delete_ordinary_notification_record", mutation)
        dismiss, target = notification_service.delete_ordinary_notification, user.key

    assert dismiss(user, target)
    publish.assert_called_once_with(user, committed)
    lookup.assert_not_called()
    assert not dismiss(user, target)
    lookup.assert_called_once_with(user)
    publish.assert_called_with(user, recent)


def test_lazy_notification_aggregate_repair_and_dead_pipe_get_removed(monkeypatch):
    from lagniappe.core.tools.cache import notifications as notification_cache
    from testing.utility.messaging_fakes import MemoryDatastore

    store = MemoryDatastore()
    user = managed_user("cold-user", "Cold User")
    monkeypatch.setattr(notification_database.DATA, "_datastore_client", store)
    monkeypatch.setattr(notification_database, "_ordinary_count", lambda _u: 0)

    repairs = []
    original_repair = notification_database.repair_notification_aggregate

    def tracked_repair(target_user, **kwargs):
        repairs.append(target_user)
        return original_repair(target_user, **kwargs)

    monkeypatch.setattr(notification_database, "repair_notification_aggregate", tracked_repair)
    monkeypatch.setattr(
        notification_database,
        "ensure_notification_aggregate",
        lambda _u: pytest.fail("notification mutations must not pre-read ensure_notification_aggregate"),
    )

    _row, created, agg = notification_database.create_ordinary_notification_record(
        user, identifier="first", body="Hello"
    )
    assert created is True
    assert agg["ordinary_count"] == 1
    assert repairs == [user]

    # Second write hits warm path with zero repair or ensure pre-reads.
    _row2, created2, agg2 = notification_database.create_ordinary_notification_record(
        user, identifier="second", body="Again"
    )
    assert created2 is True
    assert agg2["ordinary_count"] == 2
    assert repairs == [user]

    # Verify update_notification_projection does not issue dead pipe.get(epoch_key).
    class _Pipe:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def watch(self, *_keys):
            return None

        def hgetall(self, _key):
            return {}

        def get(self, _key):
            raise AssertionError("dead pipe.get(epoch_key) must not be called")

        def multi(self):
            return None

        def incr(self, _key):
            return None

        def expire(self, *_args):
            return None

        def execute(self):
            return [1, True]

    monkeypatch.setattr(
        notification_cache.cache,
        "_redis",
        SimpleNamespace(pipeline=lambda: _Pipe()),
    )
    notification_cache.update_notification_projection(
        upserts=[SimpleNamespace(parent=user, urlsafe_key="n1", notification_type="ordinary")]
    )


def test_clear_and_delete_with_state_return_published_notification_state(monkeypatch):
    user = SimpleNamespace(urlsafe_key="u-state")
    published_state = {"generation": "g1", "revision": 5, "count": 0}
    monkeypatch.setattr(
        notification_database,
        "clear_ordinary_notification_records",
        lambda _u, keys: (len(list(keys)), {"ordinary": 0}),
    )
    monkeypatch.setattr(
        notification_database,
        "delete_ordinary_notification_record",
        lambda _u, _key: (True, {"ordinary": 1}),
    )
    monkeypatch.setattr(
        notification_service,
        "publish_notification_aggregate",
        lambda _u, _agg: published_state,
    )

    cleared, state = notification_service.clear_ordinary_notifications_with_state(user, ["k1", "k2"])
    assert cleared == 2
    assert state == published_state

    deleted, state2 = notification_service.delete_ordinary_notification_with_state(user, "k1")
    assert deleted is True
    assert state2 == published_state


@pytest.mark.unit
def test_task_completion_notifies_assigner_and_skips_self_completion(monkeypatch):
    from datetime import UTC, datetime
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.task import Task
    from lagniappe.core.entities.user import User
    from lagniappe.core.tools.database import get as database_get
    from lagniappe.core.tools.database import utility as database_utility

    def _make_key(kind: str, ident: int | str) -> Key:
        return Key(kind, ident, project="test-project")

    def _make_user(ident: int, *, name: str, email: str) -> tuple[User, Page]:
        page_row = DatastoreEntity(_make_key("instances", f"user-page-{ident}"))
        page_row.update(
            {"type": "page", "name": name, "hash": f"upage{ident:04d}", "active": True}
        )
        user_row = DatastoreEntity(_make_key("users", f"user-{ident}"))
        user_row.update(
            {
                "name": name,
                "email": email,
                "hash": f"uhash{ident:04d}",
                "active": True,
                "owner": False,
                "admin": True,
                "public": False,
                "page": page_row.key,
                "groups": [],
                "last_login": datetime(2026, 12, 18, 8, 0, tzinfo=UTC),
            }
        )
        user = User(user_row)
        user._testing = True
        user.properties.groups._value = []
        user.properties.permissions._value = {}
        page_row["user"] = user.key
        page = Page(page_row)
        page.properties.user._value = user
        user.properties.page._value = page
        return user, page

    monkeypatch.setattr(database_get, "entities", lambda *_keys: [])
    monkeypatch.setattr(database_get, "entity", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        database_utility,
        "create_named_key",
        lambda kind, ident, parent=None: Key(
            *(
                (parent.key if hasattr(parent, "key") else parent).flat_path
                if parent is not None
                else ()
            ),
            kind,
            ident,
            project="test-project",
        ),
    )
    assigner, assigner_page = _make_user(10, name="Morgan", email="morgan@example.com")
    completer, completer_page = _make_user(11, name="Casey", email="casey@example.com")
    task_row = DatastoreEntity(_make_key("instances", "task-1"))
    task_row.update(
        {
            "type": "task",
            "name": "Inspect pump",
            "hash": "taskhash001",
            "active": True,
            "completed": False,
            "page": completer_page.key,
            "assigned_by": assigner_page.key,
        }
    )
    task = Task(task_row)
    task.properties.page._value = completer_page
    task.properties.assigned_by._value = assigner_page
    task.properties.form._value = None
    task.properties.project._value = None
    task.properties.model._value = None
    task.properties.groups._value = []
    task.properties.linked_pages._value = []
    task.properties.files._value = []

    task.complete(user=completer)

    intents = [
        intent
        for intent in task.mutation_intents
        if intent.reason == "task-completion-notice"
    ]
    assert len(intents) == 1
    notice = intents[0].entity
    assert notice.parent.key == assigner.key
    assert notice.db["event_type"] == "task_completion"
    assert "Casey completed" in notice.body

    # Self-completion must not create a completion notice.
    task2_row = DatastoreEntity(_make_key("instances", "task-2"))
    task2_row.update(
        {
            "type": "task",
            "name": "Self task",
            "hash": "taskhash002",
            "active": True,
            "completed": False,
            "page": assigner_page.key,
            "assigned_by": assigner_page.key,
        }
    )
    task2 = Task(task2_row)
    task2.properties.page._value = assigner_page
    task2.properties.assigned_by._value = assigner_page
    task2.properties.form._value = None
    task2.properties.project._value = None
    task2.properties.model._value = None
    task2.properties.groups._value = []
    task2.properties.linked_pages._value = []
    task2.properties.files._value = []

    task2.complete(user=assigner)
    assert not [
        intent
        for intent in task2.mutation_intents
        if intent.reason == "task-completion-notice"
    ]
