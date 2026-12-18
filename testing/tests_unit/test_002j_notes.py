"""Unit coverage for note visibility, queries, and mutation ownership."""

from datetime import datetime, timedelta, UTC
import json
import re
from types import SimpleNamespace
from typing import Any

import pytest

from lagniappe.core.definitions import (
    Action,
    Fetch,
    MutationEffectType,
    MutationOperation,
)
from lagniappe.core.entities import Entities
from lagniappe.core.entities import entity as entity_module
from lagniappe.core.mutations import executor as mutation_executor
from lagniappe.core.mutations.delete import DeleteCollector
from lagniappe.core.mutations import plan_mutation
from lagniappe.core.tools.cache import add as cache_add
from lagniappe.core.tools.cache import utility as cache_utility
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import notifications as notification_database
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.unit


def test_empty_notes_hint_is_bound_to_the_page_revision(monkeypatch):
    page = TestEntities.get("PAGE", {"name": "Empty notes", "hash": "empty-notes"})
    saved = []
    monkeypatch.setattr(Entities, "save_root", lambda entity, **kwargs: saved.append(
        (dict(entity.db), kwargs["property_mask"])
    ))
    assert page.has_notes is True  # absent/legacy never means empty
    page.db.pop("modified", None)
    page.remember_empty_notes()
    assert saved == []

    revision = datetime.now(UTC)
    page.db["modified"] = revision
    page.remember_empty_notes()
    assert page.has_notes is False
    assert saved[0][1] == ("has_notes", "notes_checked_revision")
    assert saved[0][0]["notes_checked_revision"] == revision
    assert page.modified == revision
    page.remember_empty_notes()
    assert len(saved) == 1
    assert {"has_notes", "notes_checked_revision"} <= page.exclude_from_index

    # Note save/delete and ordinary Page saves already advance this authority.
    # Old hints, including a late masked write from the old snapshot, fail open.
    page.modified = revision + timedelta(seconds=1)
    assert page.has_notes is True
    page.db["has_notes"] = False
    page.db["notes_checked_revision"] = revision
    assert page.has_notes is True
    page.db["has_notes"] = "false"
    page.db["notes_checked_revision"] = page.modified
    assert page.has_notes is True


def _user(name, key, *, owner=False, admin=False, permissions=None):
    user = TestEntities.get(
        "USER",
        {
            "name": name,
            "hash": key,
            "owner": owner,
            "permissions": permissions or {},
        },
    )
    if admin:
        user.is_admin = True
    return user


def _note(parent, author, *, visibility="private", scope="home", body="Note"):
    note = TestEntities.get(
        "NOTE",
        {
            "hash": f"note-{author.key}-{scope}-{visibility}",
            "parent": parent,
            "user": author,
        },
    )
    note.body = body
    note.visibility = visibility
    note.scope = scope
    return note


def test_note_create_persists_body_photo_visibility_and_scope(monkeypatch):
    author = _user("Author", "note-create-author")
    photo = SimpleNamespace(filename="note.jpg")

    monkeypatch.setattr(
        entity_module.database_utility,
        "create_key",
        lambda kind, parent=None: f"created-{kind}",
    )
    monkeypatch.setattr(
        Entities.NOTE,
        "save_asset",
        lambda self, value, name, asset_type: {
            "filename": value.filename,
            "name": name,
            "type": asset_type,
        },
    )

    note = Entities.NOTE.create(
        {
            "parent": author,
            "user": author,
            "body": "Body and photo",
            "photo": photo,
            "visibility": "everyone",
            "scope": "home",
        }
    )

    assert note.body == "Body and photo"
    assert note.visibility == "everyone"
    assert note.scope == "home"
    assert note.properties.parent.key == author.key
    assert note.properties.user.key == author.key
    assert note.photo == {"filename": "note.jpg", "name": "photo", "type": "image"}

    defaulted = Entities.NOTE.create({"user": author})
    assert defaulted.properties.parent.key == author.key
    assert defaulted.properties.user.key == author.key
    assert defaulted.visibility == "private"
    assert defaulted.scope == "home"

    with pytest.raises(ValueError, match="parent and author"):
        Entities.NOTE.create({"parent": author})


def test_note_visibility_and_scope_validate_values():
    author = _user("Author", "note-values-author")
    note = _note(author, author)

    assert note.visibility == "private"
    assert note.scope == "home"

    note.visibility = "everyone"
    note.scope = "page"
    assert note.db["visibility"] == "everyone"
    assert note.db["scope"] == "page"

    with pytest.raises(ValueError, match="visibility"):
        note.visibility = "friends"
    with pytest.raises(ValueError, match="scope"):
        note.scope = "category"


def test_note_permissions_follow_visibility_scope_and_authorship():
    author = _user("Author", "note-permission-author")
    viewer = _user("Viewer", "note-permission-viewer")
    owner = _user("Owner", "note-permission-owner", owner=True)
    admin = _user("Admin", "note-permission-admin", admin=True)
    anonymous = SimpleNamespace(is_authenticated=False, is_owner=False)

    private_home = _note(author, author)
    assert private_home.allowed(Action.VIEW, author) is True
    assert private_home.allowed(Action.DELETE, author) is True
    assert private_home.allowed(Action.VIEW, owner) is True
    assert private_home.allowed(Action.DELETE, owner) is True
    assert private_home.allowed(Action.DELETE, admin) is True
    assert private_home.allowed(Action.VIEW, viewer) is False
    assert private_home.allowed(Action.VIEW, anonymous) is False

    shared_home = _note(author, author, visibility="everyone")
    assert shared_home.allowed(Action.VIEW, viewer) is True
    assert shared_home.allowed(Action.EDIT, viewer) is False
    assert shared_home.allowed(Action.DELETE, viewer) is False

    page = TestEntities.get("PAGE", {"name": "Notes Page", "hash": "notes-page"})
    page.allowed = lambda action, user=None: user is viewer and action is Action.VIEW
    shared_page = _note(page, author, visibility="everyone", scope="page")
    assert shared_page.allowed(Action.VIEW, viewer) is True

    page.allowed = lambda action, user=None: False
    assert shared_page.allowed(Action.VIEW, viewer) is False


class _RawActivity(dict):
    def __init__(self, key, **values):
        super().__init__(values)
        self.key = key


class _ActivityQuery:
    def __init__(self, rows):
        self.rows = rows
        self.ancestor_key = None
        self.ordering = None
        self.keys_only_requested = False
        self.page_limit = None
        self.start_cursor = None

    def ancestor(self, key):
        self.ancestor_key = key
        return self

    def filter(self, _filter):
        return self

    def order(self, field):
        self.ordering = field
        return self

    def keys_only(self):
        self.keys_only_requested = True
        return self

    def limit(self, value):
        self.page_limit = value
        return self

    def cursor(self, value):
        self.start_cursor = value
        return self

    def fetch_all(self):
        return list(self.rows)


class _ActivityFilter:
    def __init__(self):
        self.calls = []

    def eq(self, field, value):
        self.calls.append(("eq", field, value))
        return self

    def contains(self, field, value):
        self.calls.append(("contains", field, value))
        return self


@pytest.mark.parametrize(
    ("types", "expected_filter"),
    [
        ("notification", ("eq", "type", "notification")),
        (("note", "notification"), ("contains", "type", ["note", "notification"])),
    ],
)
def test_activity_query_filters_requested_types(monkeypatch, types, expected_filter):
    query = _ActivityQuery([_RawActivity("notification", type="notification")])
    activity_filter = _ActivityFilter()
    monkeypatch.setattr(database_get, "datastore_key", lambda _parent: "parent-key")
    monkeypatch.setattr(database_get, "Filter", lambda: activity_filter)
    monkeypatch.setattr(
        database_get,
        "Query",
        lambda kind: query if kind == database_get.KINDS.activity else None,
    )

    results = database_get.activity(object(), types=types)

    assert [item.key for item in results] == ["notification"]
    assert query.ancestor_key == "parent-key"
    assert query.ordering == "-created"
    assert activity_filter.calls == [expected_filter]


def test_notification_page_is_bounded_and_excludes_aggregate_rows(monkeypatch):
    class PageResult(list):
        next_cursor = "next-cursor"

    class PageQuery(_ActivityQuery):
        def fetch(self):
            return PageResult(self.rows[: self.page_limit])

    query = PageQuery([_RawActivity(f"notification-{index}") for index in range(30)])
    activity_filter = _ActivityFilter()
    monkeypatch.setattr(
        notification_database, "datastore_key", lambda _parent: "parent-key"
    )
    monkeypatch.setattr(notification_database, "Filter", lambda: activity_filter)
    monkeypatch.setattr(notification_database, "Query", lambda _kind: query)

    result = notification_database.notifications_page(
        object(), "cursor-a", limit=25
    )

    assert len(result) == 25
    assert result.next_cursor == "next-cursor"
    assert query.ancestor_key == "parent-key"
    assert query.page_limit == 25
    assert query.start_cursor == "cursor-a"
    assert query.ordering == "-created"
    assert activity_filter.calls == [
        ("eq", "type", "notification"),
        ("eq", "notification_type", "ordinary"),
    ]


def test_notification_keys_query_returns_only_ancestor_keys(monkeypatch):
    query = _ActivityQuery(
        [
            _RawActivity("notification-one"),
            _RawActivity("notification-two"),
        ]
    )
    activity_filter = _ActivityFilter()
    monkeypatch.setattr(
        notification_database, "datastore_key", lambda _parent: "parent-key"
    )
    monkeypatch.setattr(notification_database, "Filter", lambda: activity_filter)
    monkeypatch.setattr(notification_database, "Query", lambda _kind: query)

    results = notification_database.notification_keys(object())

    assert results == ["notification-one", "notification-two"]
    assert query.ancestor_key == "parent-key"
    assert query.keys_only_requested is True
    assert activity_filter.calls == [
        ("eq", "type", "notification"),
        ("eq", "notification_type", "ordinary"),
    ]


def test_home_notes_return_only_visible_notes(monkeypatch):
    now = datetime.now(UTC)
    public = _RawActivity(
        "public",
        type="note",
        user="other",
        visibility="everyone",
        created=now,
    )
    own_private = _RawActivity(
        "own-private",
        type="note",
        user="viewer",
        visibility="private",
        created=now - timedelta(minutes=1),
    )
    hidden_private = _RawActivity(
        "hidden-private",
        type="note",
        user="other",
        visibility="private",
        created=now - timedelta(minutes=2),
    )
    rows = [public, own_private, hidden_private]
    queries = []
    filters = []

    def query(_kind):
        queries.append(_ActivityQuery(rows))
        return queries[-1]

    def activity_filter():
        filters.append(_ActivityFilter())
        return filters[-1]

    monkeypatch.setattr(database_get, "Query", query)
    monkeypatch.setattr(database_get, "Filter", activity_filter)
    monkeypatch.setattr(database_get, "datastore_key", lambda user: user.key)

    viewer = SimpleNamespace(key="viewer", is_owner=False)
    assert [item.key for item in database_get.home_notes(viewer)] == [
        "public",
        "own-private",
    ]

    owner = SimpleNamespace(key="owner", is_owner=True)
    assert [item.key for item in database_get.home_notes(owner)] == [
        "public",
        "own-private",
        "hidden-private",
    ]
    assert [query.ordering for query in queries] == ["-created", "-created"]
    assert [activity_filter.calls for activity_filter in filters] == [
        [("eq", "type", "note"), ("eq", "scope", "home")],
        [("eq", "type", "note"), ("eq", "scope", "home")],
    ]


def test_note_save_touches_parent_and_author():
    author = _user("Author", "note-save-author")
    page = TestEntities.get("PAGE", {"name": "Save Notes", "hash": "save-notes"})
    note = _note(page, author, visibility="everyone", scope="page")

    plan = plan_mutation(MutationOperation.SAVE, note, registry=Entities)

    writes = {
        effect.entity.key: effect
        for effect in plan.effects
        if effect.effect is MutationEffectType.UPSERT
    }
    assert set(writes) == {note.key, page.key, author.key}
    assert writes[note.key].property_mask is None
    assert writes[page.key].property_updates == ("modified",)
    assert writes[author.key].property_updates == ("modified",)
    assert writes[page.key].reasons == ("note-list-owner",)
    assert writes[author.key].reasons == ("note-list-owner",)
    effects = {(effect.effect, effect.entity.key) for effect in plan.effects if effect.entity}
    for owner in (page, author):
        assert (MutationEffectType.CACHE_INVALIDATE, owner.key) in effects
        assert (MutationEffectType.CACHE_REFRESH, owner.key) not in effects


def test_note_delete_repairs_owners_and_parent_cascades(monkeypatch):
    author = _user("Author", "note-delete-author")
    page = TestEntities.get("PAGE", {"name": "Delete Notes", "hash": "delete-notes"})
    note = _note(page, author, visibility="everyone", scope="page")

    note_plan = plan_mutation(MutationOperation.DELETE, note, registry=Entities)
    effects = {(effect.effect, effect.entity.key) for effect in note_plan.effects if effect.entity}
    assert (MutationEffectType.DELETE, note.key) in effects
    assert (MutationEffectType.UNLINK, page.key) in effects
    assert (MutationEffectType.UNLINK, author.key) in effects
    for owner in (page, author):
        assert (MutationEffectType.CACHE_INVALIDATE, owner.key) in effects
        assert (MutationEffectType.CACHE_REFRESH, owner.key) not in effects

    monkeypatch.setattr(database_get, "page_notes", lambda _page: [note])
    monkeypatch.setattr(database_get, "page_files", lambda _page: [])
    monkeypatch.setattr(database_get, "page_tasks_with_history", lambda _page: [])
    monkeypatch.setattr(database_get, "mention_markers", lambda _doc: [])
    monkeypatch.setattr(database_get, "tasks_referencing_page", lambda _page: [])
    monkeypatch.setattr(database_get, "referencing_pages", lambda _page, **_kw: [])
    fetch_requests = []

    def fetch_entities(*entities, request):
        fetch_requests.append((entities, request))
        return [entity for entity in entities if hasattr(entity, "db")]

    monkeypatch.setattr(Entities, "fetch", fetch_entities)

    page_plan = plan_mutation(MutationOperation.DELETE, page, registry=Entities)
    deleted = {
        effect.entity.key
        for effect in page_plan.effects
        if effect.effect is MutationEffectType.DELETE
    }
    assert {page.key, note.key}.issubset(deleted)
    assert fetch_requests[0] == ((note,), Fetch.direct())
    assert all(request == Fetch.direct() for _entities, request in fetch_requests)

    home_note = _note(author, author, body="Delete with author")
    monkeypatch.setattr(database_get, "notes_by_user", lambda _user: [home_note])
    collector = DeleteCollector(Entities)
    collector.user_notes(author)
    assert home_note in collector.to_delete
    assert any(survivor.entity is author for survivor in collector.survivors)
    assert fetch_requests[-1] == ((home_note,), Fetch.direct())


def test_note_delete_completes_with_root_only_owners(monkeypatch):
    earlier = datetime.now(UTC) - timedelta(minutes=5)
    author = _user("Author", "note-root-delete-author")
    author.db["modified"] = earlier
    page = TestEntities.get(
        "PAGE",
        {
            "name": "Note owner",
            "description": "Untouched page description",
            "hash": "note-root-delete-page",
        },
    )
    page.db["modified"] = earlier
    page.db["active"] = True
    page.properties.categories._value = []

    photo_path = "private/notes/note-root-delete-photo.jpeg"
    note = _note(
        page,
        author,
        visibility="private",
        scope="page",
        body="Disposable note with a photo",
    )
    note.test_spec["assets"] = {
        "photo": {
            "name": "photo",
            "type": "image",
            "path": photo_path,
            "visibility": "private",
            "content_type": "image/jpeg",
        }
    }

    original_page = dict(page.db)
    original_author = dict(author.db)

    filter_key = "filter:note-delete-unit:all-v2"
    before_cached = {
        "id": page.urlsafe_key,
        "kind": "page",
        "name": page.name,
        "hash": page.hash,
        "optional_items": [],
    }
    entity_hashes: dict[str, str] = {page.hash: json.dumps(before_cached)}
    filter_entries: dict[tuple[str, str], dict[str, object]] = {
        (filter_key, f"$.{page.hash}"): {
            "cache_key": page.hash,
            "id": page.urlsafe_key,
            "name": "Before",
        }
    }

    class _FakeJsonPipe:
        def set(self, key, path, value, *, xx=False):
            assert xx is True or not xx
            if not xx or (key, path) in filter_entries:
                filter_entries[(key, path)] = value

        def delete(self, key, path):
            filter_entries.pop((key, path), None)

    class _FakePipeline:
        def __init__(self):
            self._json = _FakeJsonPipe()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def lpush(self, *_args, **_kwargs):
            return self

        def ltrim(self, *_args, **_kwargs):
            return self

        def delete(self, *_args, **_kwargs):
            return self

        def hset(self, hash_name, field=None, value=None, mapping=None):
            if (
                hash_name == cache_add.Keys.ENTITY_HASHES.value
                and field is not None
                and value is not None
            ):
                entity_hashes[field] = value
            return self

        def hdel(self, hash_name, *fields):
            if hash_name == cache_add.Keys.ENTITY_HASHES.value:
                for field in fields:
                    entity_hashes.pop(field, None)
            return self

        def eval(self, script, _numkeys, hash_name, *fields):
            assert script == cache_add._INVALIDATE_REVISIONS
            assert hash_name == cache_add.Keys.ENTITY_HASHES.value
            for field in fields:
                raw = entity_hashes.get(field)
                if not raw:
                    continue
                row = json.loads(raw)
                if not row.get("revision_stale"):
                    separator = "," if row else ""
                    entity_hashes[field] = re.sub(
                        r"}\s*$",
                        f'{separator}"revision_stale":true}}',
                        raw,
                        count=1,
                    )
            return self

        def json(self):
            return self._json

        def execute(self):
            return []

    class _FakeCache:
        def pipeline(self):
            return _FakePipeline()

    class _FakeFilterCache:
        def discover_parents(
            self, hashes, *, new_parent_hashes=None, before_search=None
        ):
            if before_search is not None:
                with _FakePipeline() as pipe:
                    before_search(pipe)
            parents = {
                entity_hash: [filter_key]
                for entity_hash in hashes
                if entity_hash == page.hash
            }
            return parents, set()

    saved_writes: list[tuple[Any, tuple[str, ...] | None]] = []
    deleted_entities: list[object] = []
    deleted_blobs: list[tuple[list[str], list[str]]] = []

    def fake_save_mutations(writes, **_options):
        for entity, mask in writes:
            saved_writes.append((entity, mask))

    def fake_delete_entities(entities):
        deleted_entities.extend(entities)

    def fake_delete_blobs(private_paths, public_paths):
        deleted_blobs.append((list(private_paths), list(public_paths)))
        return []

    def unexpected_fetch(*_args, **_kwargs):
        raise AssertionError("Note deletion must not fetch the owner's relations")

    monkeypatch.setattr(Entities, "fetch", unexpected_fetch)
    monkeypatch.setattr(
        mutation_executor.database_utility, "save_mutations", fake_save_mutations
    )
    monkeypatch.setattr(
        mutation_executor.database_utility, "delete_entities", fake_delete_entities
    )
    monkeypatch.setattr(
        mutation_executor.database_utility, "delete_blobs", fake_delete_blobs
    )
    fake_cache = _FakeCache()
    monkeypatch.setattr(cache_add, "cache", fake_cache)
    monkeypatch.setattr(cache_utility, "cache", fake_cache)
    monkeypatch.setattr(cache_add, "filter_cache", _FakeFilterCache())

    outcome = Entities.delete(note)

    assert outcome.durable_committed and outcome.post_commit_complete, outcome.errors
    assert deleted_entities == [note]
    assert deleted_blobs == [([photo_path], [])]
    assert {(entity.key, mask) for entity, mask in saved_writes} == {
        (page.key, ("modified",)),
        (author.key, ("modified",)),
    }
    for entity, old in ((page, original_page), (author, original_author)):
        assert entity.modified > old["modified"]
        assert {k: v for k, v in entity.db.items() if k != "modified"} == {
            k: v for k, v in old.items() if k != "modified"
        }

    after = json.loads(entity_hashes[page.hash])
    assert after == {**before_cached, "revision_stale": True}
    assert after["optional_items"] == []
    assert filter_entries[(filter_key, f"$.{page.hash}")] == {
        "refresh": 1,
        "id": page.urlsafe_key,
        "cache_key": page.hash,
    }

    # A normal authoritative cache refresh repairs the revision marker.
    cache_add.update(page)
    refreshed = json.loads(entity_hashes[page.hash])
    assert "revision_stale" not in refreshed


@pytest.mark.unit
def test_note_ai_readable_by_hides_other_users_private_notes_even_for_admins():
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities.note import Note

    alice = SimpleNamespace(
        key="alice-key",
        is_authenticated=True,
        is_admin=False,
        is_owner=False,
        is_demo_guest=False,
    )
    admin = SimpleNamespace(
        key="admin-key",
        is_authenticated=True,
        is_admin=True,
        is_owner=True,
        is_demo_guest=False,
    )

    private_row = DatastoreEntity(Key("activity", 71, project="test-project"))
    private_row.update(
        {"type": "note", "user": "alice-key", "visibility": "private", "scope": "home"}
    )
    private_note = Note(private_row)
    private_note.properties.user._key = "alice-key"

    assert private_note.ai_readable_by(alice) is True
    assert private_note.ai_readable_by(admin) is False

    shared_row = DatastoreEntity(Key("activity", 72, project="test-project"))
    shared_row.update(
        {"type": "note", "user": "alice-key", "visibility": "everyone", "scope": "home"}
    )
    shared_note = Note(shared_row)
    shared_note.properties.user._key = "alice-key"
    assert shared_note.ai_readable_by(admin) is True
