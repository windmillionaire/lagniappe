"""Unit tests for base Entity properties shared across all entity types."""

from datetime import datetime, UTC
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key

from lagniappe.core.definitions import Fetch, MutationIntent, Ordering
from lagniappe.core.entities import Entities
from lagniappe.core.entities import site as site_module
from lagniappe.core.entities.entity import Entity
from lagniappe.core.entities.site import Site
from lagniappe.core.exceptions import PropertyError
from lagniappe.core.mutations import executor as mutation_executor
from lagniappe.core.mixins import ColumnMixin, FilterMixin
from lagniappe.core.properties import common_entity
from lagniappe.core.properties.base_columns import Columns
from lagniappe.core.properties.base_db import DBProperty
from lagniappe.core.properties.base_property import Property
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.unit


class _FakeEntity:
    def __init__(self, key):
        self.key = key

    def __repr__(self):
        return f"{type(self).__name__}({self.key})"

    def __eq__(self, other):
        return type(self) is type(other) and self.key == other.key

    def __hash__(self):
        return hash((type(self), self.key))


class _SiteLazyProperty(Property):
    _id = "lazy"


class _DBBlankProperty(DBProperty):
    _id = "blank"


class _DBKeepListProperty(DBProperty):
    _id = "keep"
    _blank_values = (None,)


class _MissingIdProperty(Property):
    pass


class _ColumnProperty(ColumnMixin, Property):
    _id = "column"


class _MissingFieldType(FilterMixin):
    pass


class _BadColumns(Columns):
    column_fields = (_SiteLazyProperty,)


class _SiteBrokenProperty(Property):
    _id = "broken"

    def __init__(self, *args, **kwargs):
        raise RuntimeError("construction failed")


class _TestSite(Site):
    _kind = "test-site"

    def _get_properties(self):
        return {
            "lazy": _SiteLazyProperty,
            "broken": _SiteBrokenProperty,
        }


class _KeylessEntity(Entity):
    entity_kind = "keyless"


class _MissingKindEntity(Entity):
    pass


class _FakeEntityDB(dict):
    pass


class _SaveOrderProperty:
    def __init__(self, entity, calls, name):
        self.entity = entity
        self.calls = calls
        self.name = name

    def update(self):
        self.calls.append(self.name)
        if self.name == "hash":
            self.entity.db["hash"] = "persisted_hash"
        elif self.name == "requires":
            self.entity.db["requires"] = [self.entity.db.get("hash"), "models"]


class _SaveOrderEntity:
    kind = "category"
    key = "save-order-entity"
    exclude_from_index = frozenset()
    processes = {}

    def __init__(self):
        self.db = _FakeEntityDB()
        self.calls = []
        self.properties = {
            name: _SaveOrderProperty(self, self.calls, name)
            for name in ("hash", "requires")
        }


def _cache_payload(entity):
    cache = entity.to_cache
    if not cache:
        assert cache == {}
    return cache


def test_entity_active(get_test_entities):
    """Test that Active property returns correct boolean value.

    Public-user pages always read as inactive even when db active is True.
    """
    for entity in get_test_entities():
        spec_user = entity.test_spec.get("user")
        if spec_user and spec_user.get("public"):
            entity.active = True
            assert entity.active is False
            assert entity.properties.active.value is False
            continue

        test_value = entity.test_spec.get("active", True)
        entity.active = test_value

        # property value
        assert entity.active == test_value == entity.properties.active.value


def test_entity_active_rejects_non_bool():
    entity = TestEntities.get("PROJECT", {"name": "Active Validation", "hash": "actv"})

    with pytest.raises(TypeError, match="active must be a boolean"):
        entity.active = "yes"


def test_context_exports_authentication_and_filter_index_neutrality():
    entity = TestEntities.get("PROJECT", {"name": "Auth Export", "hash": "authx"})
    anonymous = SimpleNamespace(is_authenticated=False)

    with pytest.raises(PermissionError, match="user must be authenticated"):
        entity.to_ai(user=anonymous)

    assert entity.to_filter_index(user=anonymous)["name"] == "Auth Export"


def test_entity_to_ai_merges_submission_fields_without_nested_duplicate():
    form = TestEntities.get("FORM", {"name": "Contact Form", "hash": "aiform"})
    form.schema = [
        {"id": "name", "type": "input", "input": "text", "title": "Name"},
        {"id": "description", "type": "textarea", "title": "Description"},
        {
            "id": "input-addressab12",
            "type": "input",
            "input": "text",
            "title": "Address",
        },
        {
            "id": "input-notescd34",
            "type": "textarea",
            "title": "Notes",
        },
    ]
    page = TestEntities.get("PAGE", {"name": "Contractor", "hash": "aipage"})
    page.description = "Primary electrical contractor"
    page.form = form
    page.submission = {
        "name": "Contractor",
        "description": "Primary electrical contractor",
        "input-addressab12": "123 Main St",
        "input-notescd34": "Use side entrance.",
    }

    ai_values = page.to_ai()

    assert ai_values["page_name"] == "Contractor"
    assert ai_values["page_description"] == "Primary electrical contractor"
    assert "Name" not in ai_values
    assert "Description" not in ai_values
    assert ai_values["Address"] == "123 Main St"
    assert ai_values["Notes"] == "Use side entrance."
    assert "input-addressab12" not in ai_values
    assert "input-notescd34" not in ai_values
    assert "submission" not in ai_values


@pytest.mark.parametrize("kind", ["PAGE", "TASK", "FORM", "FILE", "CATEGORY", "PROJECT"])
def test_entity_to_ai_keeps_browser_urls_separate_from_hash_references(kind):
    entity = TestEntities.get(kind, {"name": "Linked record", "hash": "abc123def456"})

    if kind == "TASK":
        entity.page = TestEntities.get("PAGE", {"name": "Parent", "hash": "linked-parent"})
    values = entity.to_ai()

    assert values["hash"] == "hash:abc123def456"
    assert values["url"] == f"/test/{kind.lower()}/abc123def456"


def test_entity_key_access_without_key_raises_runtime_error():
    entity = _KeylessEntity(testing=True)
    entity._testing = False
    entity._temporary = False
    entity._key = None
    entity._db = {}

    with pytest.raises(RuntimeError, match="no key assigned"):
        _ = entity.urlsafe_key

    with pytest.raises(RuntimeError, match="no key assigned"):
        _ = entity.db


def test_entity_add_mutation_intents_requires_typed_intents_and_dedupes():
    entity = _KeylessEntity(testing=True)
    relation = SimpleNamespace(key="relation-key")
    duplicate = SimpleNamespace(key="relation-key")
    first = MutationIntent.touch(relation, reason="dependent")
    repeated = MutationIntent.touch(duplicate, reason="dependent")

    entity.add_mutation_intents(first, repeated)

    assert entity.mutation_intents == [first]
    with pytest.raises(ValueError, match="must have a key"):
        entity.add_mutation_intents(
            MutationIntent.touch(SimpleNamespace(), reason="missing-key")
        )
    with pytest.raises(TypeError, match="must be MutationIntent"):
        entity.add_mutation_intents(relation)


def test_save_entities_updates_hash_before_requires():
    entity = _SaveOrderEntity()

    with (
        patch.object(mutation_executor.cache, "update") as cache_update,
        patch.object(
            mutation_executor.database_utility, "save_mutations"
        ) as database_save,
    ):
        Entities.save(entity)

    assert entity.calls == ["hash", "requires"]
    assert entity.db["requires"] == ["persisted_hash", "models"]
    cache_update.assert_called_once_with(entity)
    assert list(database_save.call_args.args[0]) == [(entity, None)]


def test_save_preparation_discards_retired_entity_fields():
    for entity_type in ("PAGE", "PROJECT", "CATEGORY"):
        entity = TestEntities.get(
            entity_type,
            {"name": "Retired field", "hash": f"retired-{entity_type.lower()}"},
        )
        entity.db["attributes"] = ["document"]
        effect = SimpleNamespace(
            entity=entity,
            property_mask=None,
            property_updates=(),
            serialize_processes=False,
        )

        mutation_executor._prepare_write(effect)

        assert entity.db["name"] == "Retired field"
        assert "attributes" not in entity.db


def test_save_entities_updates_and_persists_user_before_owned_page():
    class EntityDict(dict):
        pass

    page = TestEntities.get(
        "PAGE",
        {"name": "Owner Page", "hash": "owner-page"},
    )
    user = TestEntities.get(
        "USER",
        {"name": "Owner", "hash": "owner-user", "groups": []},
        page=page,
    )
    page.properties.user._value = user
    page._db = EntityDict(page.db)
    user._db = EntityDict(user.db)

    assert user.db["requires"] == ["users"]
    user.test_spec["groups"] = [
        {"name": "Editors", "hash": "editors"},
    ]

    with (
        patch.object(Entities, "fetch", return_value=[user]),
        patch.object(mutation_executor.cache, "update"),
        patch.object(
            mutation_executor.database_utility, "save_mutations"
        ) as database_save,
    ):
        Entities.save(page, user)

    assert user.db["requires"] == ["users", "editors"]
    assert "editors" in page.db["requires"]
    assert list(database_save.call_args.args[0]) == [(user, None), (page, None)]


def test_entity_requires_subclass_entity_kind():
    with pytest.raises(NotImplementedError, match="requires entity_kind"):
        _MissingKindEntity(testing=True)


def test_entity_preserves_key_from_empty_datastore_entity():
    raw = DatastoreEntity(
        key=Key(
            "instances",
            "empty-record",
            project="entity-constructor-test",
        )
    )

    entity = _KeylessEntity(raw, testing=True)

    assert entity.db is raw
    assert entity.key == raw.key


def test_property_contract_errors_are_explicit():
    entity = SimpleNamespace(entity_kind="fake")

    with pytest.raises(NotImplementedError, match="requires _id"):
        _MissingIdProperty(entity=entity)

    with pytest.raises(ValueError, match="requires entity"):
        _SiteLazyProperty()

    missing_kind = _SiteLazyProperty(entity=SimpleNamespace(entity_kind=None))
    with pytest.raises(NotImplementedError, match="requires kind"):
        _ = missing_kind.kind

    with pytest.raises(NotImplementedError, match="requires icon"):
        _ = _SiteLazyProperty(entity=entity).icon


def test_property_unset_state_is_distinct_from_explicit_values():
    entity = SimpleNamespace(entity_kind="fake")
    prop = _SiteLazyProperty(entity=entity)

    assert prop.is_set is False
    assert prop.value is None
    assert prop.db_value is None

    prop.value = False
    assert prop.is_set is True
    assert prop.value is False
    assert prop.db_value is False

    prop.value = None
    assert prop.is_set is True
    assert prop.value is None
    assert prop.db_value is None

    prop.unset()
    assert prop.is_set is False
    assert prop.value is None


def test_db_property_blanks_pop_but_explicit_false_persists():
    entity = SimpleNamespace(entity_kind="fake", db={})
    prop = _DBBlankProperty(entity=entity)

    assert prop.value is None
    assert prop.is_set is False

    prop.value = False
    assert prop.is_set is True
    assert prop.value is False
    assert entity.db["blank"] is False

    prop.value = []
    assert prop.is_set is False
    assert "blank" not in entity.db

    prop.value = {"nested": "value"}
    assert prop.value == {"nested": "value"}
    assert entity.db["blank"] == {"nested": "value"}

    prop.value = {}
    assert prop.is_set is False
    assert "blank" not in entity.db


def test_db_property_custom_blank_values_can_keep_empty_lists():
    entity = SimpleNamespace(entity_kind="fake", db={})
    prop = _DBKeepListProperty(entity=entity)

    prop.value = []
    assert prop.is_set is True
    assert prop.value == []
    assert entity.db["keep"] == []

    prop.value = None
    assert prop.is_set is False
    assert "keep" not in entity.db


@pytest.mark.parametrize("parent_name", ["page", "form"])
def test_restricted_to_effective_projection_does_not_alias_sources(parent_name):
    stored = ["stored-group", "stored-group"]
    direct = common_entity.RestrictedTo(
        entity=SimpleNamespace(entity_kind="form", db={"restricted_to": stored})
    )

    assert direct.stored == stored
    assert direct.stored is not stored
    assert direct.value == {"page_form": ["stored-group"]}
    assert direct.value["page_form"] is not stored
    assert stored == ["stored-group", "stored-group"]

    inherited = ["inherited-group", "inherited-group"]
    entity = TestEntities.get("TASK", {"hash": "inheritance-task"},
                              page=TestEntities.get("PAGE", {"hash": "inheritance-page"}))
    parent = entity.page if parent_name == "page" else TestEntities.get("FORM", {"hash": "inheritance-form"})
    parent.db["restricted_to"] = inherited
    if parent_name == "form":
        entity.form = parent
    from_parent = entity.properties.restricted_to
    source = "page" if parent_name == "page" else "task_form"
    assert from_parent.value == {source: ["inherited-group"]}
    assert from_parent.value[source] is not inherited
    assert inherited == ["inherited-group", "inherited-group"]

@pytest.mark.parametrize("form_type,source", [("page", "page_form"), ("task", "task_form")])
def test_form_restrictions_keep_local_storage_and_select_source(form_type, source):
    form = TestEntities.get("FORM", {"hash": "typedform", "restricted_to": ["b", "a", "b"]})
    form.form_type = form_type

    assert form.restricted_to == {source: ["a", "b"]}
    assert form.properties.restricted_to.stored == ["b", "a", "b"]
    assert form.db["restricted_to"] == ["b", "a", "b"]


@pytest.mark.parametrize("kind", ["PAGE", "FORM"])
@pytest.mark.parametrize("admin_only", [False, True])
def test_direct_fetch_materializes_local_restrictions_from_attached_groups(
    monkeypatch, kind, admin_only,
):
    groups = [
        TestEntities.get("USER_GROUP", {"name": name, "hash": name, "permissions": {}})
        for name in ("groupb", "groupa")
    ]
    row = DatastoreEntity(key=Key(
        "instances" if kind == "PAGE" else "models", "local-policy-source",
        project="test-project",
    ))
    row.update({
        "type": kind.lower(),
        "name": "Local policy source", "hash": f"attach{kind.lower()}",
        "restricted_to": ["admin"] if admin_only else ["oldgroup"],
    })
    source = getattr(Entities, kind)(row)
    if kind == "PAGE":
        source.form = TestEntities.get("FORM", {
            "name": "Inherited policy", "hash": "attachedform", "restricted_to": ["inherited"],
        })
    source.db["groups"] = [groups[0].key, groups[1].key, groups[0].key]
    source.properties.groups.unset()
    before = source.restricted_to
    calls = []

    def load(keys):
        if keys:
            calls.append(set(keys))
        return [group for group in groups if group.key in keys]

    monkeypatch.setattr("lagniappe.core.entities.database_get.entities", load)
    assert Entities.fetch(source, request=Fetch.direct()) == [source]
    assert calls == [{group.key for group in groups}]
    expected = ["admin"] if admin_only else ["groupa", "groupb"]
    clause = "page" if kind == "PAGE" else "page_form"
    effective = {clause: expected}
    original = {clause: ["admin"] if admin_only else ["oldgroup"]}
    if kind == "PAGE":
        effective["page_form"] = original["page_form"] = ["inherited"]
        assert source.form.db["restricted_to"] == ["inherited"]
    assert source.db["restricted_to"] == expected
    assert source.restricted_to == effective
    assert before == original
    assert source.properties.groups.keys == [groups[0].key, groups[1].key, groups[0].key]


@pytest.mark.parametrize("kind", ["PAGE", "FORM"])
@pytest.mark.parametrize("groups_loaded", [False, True])
def test_admin_only_replaces_local_groups_without_restoring_them(kind, groups_loaded):
    group = TestEntities.get("USER_GROUP", {
        "name": "Local group", "hash": "replacedgroup", "permissions": {},
    })
    source = TestEntities.get(kind, {"hash": f"adminreplace{kind.lower()}"})
    source.groups = [group]
    source.properties.restricted_to.materialize(admin_only=False)
    if not groups_loaded:
        source.properties.groups.unset()

    source.properties.restricted_to.materialize(admin_only=True)

    assert source.properties.restricted_to.stored == ["admin"]
    assert source.groups == []
    assert source.properties.groups.keys == []
    assert "groups" not in source.db

    source.properties.restricted_to.materialize(admin_only=False)

    assert source.properties.restricted_to.stored == []
    assert source.groups == []
    assert "groups" not in source.db


@pytest.mark.parametrize("stored", [[], ["storedgroup"]])
def test_materialize_preserves_hashes_until_groups_are_attached(monkeypatch, stored):
    form = TestEntities.get("FORM", {"name": "Unresolved groups", "hash": "unresolvedform"})
    form.db["groups"] = ["unresolved-group-key"]
    if stored:
        form.db["restricted_to"] = list(stored)
    form.properties.groups.unset()
    monkeypatch.setattr(
        "lagniappe.core.mixins.related.capture_unloaded_relation",
        lambda *_args, **_kwargs: pytest.fail("materialize read unresolved Groups.value"),
    )

    form.properties.restricted_to.materialize()

    assert form.properties.restricted_to.stored == stored
    assert form.properties.groups.is_set is False


def test_task_file_restrictions_use_stored_hashes_without_group_reads(monkeypatch):
    page_form = TestEntities.get("FORM", {
        "name": "Page form", "hash": "hashpageform", "restricted_to": ["groupa"],
    })
    task_form = TestEntities.get("FORM", {
        "name": "Task form", "hash": "hashtaskform", "restricted_to": ["groupb"],
    })
    page = TestEntities.get("PAGE", {"name": "Policy page", "hash": "hashpage"})
    page.form = page_form
    task = TestEntities.get("TASK", {"name": "Policy task", "hash": "hashtask"}, page=page)
    task.form = task_form
    file = TestEntities.get("FILE", {"name": "Policy file", "hash": "hashfile"})
    file.task = task
    # Attaching an empty display relation must not erase stored hash policies.
    page_form.properties.groups.attach({})
    task_form.properties.groups.attach({})
    for source in (page_form, task_form, page):
        source.db["groups"] = [f"{source.hash}-unloaded-group"]
        source.properties.groups.unset()
    monkeypatch.setattr(
        "lagniappe.core.mixins.related.capture_unloaded_relation",
        lambda *_args, **_kwargs: pytest.fail("permission projection read unresolved groups"),
    )
    monkeypatch.setattr(
        "lagniappe.core.entities.database_get.entities",
        lambda *_args, **_kwargs: pytest.fail("permission projection fetched entities"),
    )

    assert task.restricted_to == file.restricted_to == {
        "page_form": ["groupa"], "task_form": ["groupb"],
    }
    assert page.properties.restricted_to.stored == []
    assert page_form.db["restricted_to"] == ["groupa"]
    assert task_form.db["restricted_to"] == ["groupb"]
    assert all(not source.properties.groups.is_set for source in (page_form, task_form, page))

    changed_group = TestEntities.get("USER_GROUP", {
        "name": "Changed Page group", "hash": "groupc", "permissions": {},
    })
    page_form.db["groups"] = [changed_group.key]
    page_form.properties.groups.attach({changed_group.key: changed_group})
    assert page_form.db["restricted_to"] == ["groupc"]
    assert page.restricted_to == {"page_form": ["groupc"]}
    assert task.restricted_to == file.restricted_to == {
        "page_form": ["groupc"], "task_form": ["groupb"],
    }
    projected = file.restricted_to
    projected["page_form"].append("unrelated")
    assert file.restricted_to["page_form"] == task.restricted_to["page_form"] == ["groupc"]


def test_restricted_to_add_preserves_first_seen_order():
    stored = ["group-two", "group-one", "group-two"]
    entity = SimpleNamespace(
        entity_kind="form",
        db={"restricted_to": stored},
    )
    restricted_to = common_entity.RestrictedTo(entity=entity)

    restricted_to.add("group-three")

    assert entity.db["restricted_to"] == [
        "group-two",
        "group-one",
        "group-three",
    ]
    assert stored == ["group-two", "group-one", "group-two"]
    assert restricted_to.value == {"page_form": ["group-one", "group-three", "group-two"]}


def test_restriction_fields_keep_source_boundaries():
    from lagniappe.core.tools.auth.restrictions import normalize_restrictions, restriction_fields

    original = {"task_form": ["c", "b", "b"], "page": ["b", "a"], "page_form": []}
    normalized = normalize_restrictions(original)
    assert normalized == {"page": ["a", "b"], "task_form": ["b", "c"]}
    assert restriction_fields(original) == {
        "restricted_to_page": "a,b", "restricted_to_task_form": "b,c",
    }
    normalized["page"].append("other")
    assert original["page"] == ["b", "a"]
    assert restriction_fields({}) == {}

    page = TestEntities.get("PAGE", {"hash": "clausepage", "restricted_to": ["b", "a"]})
    task = TestEntities.get("TASK", {"hash": "clausetask"}, page=page)
    task.form = TestEntities.get("FORM", {"hash": "clauseform", "restricted_to": ["c", "b", "b"]})
    cached = task.to_cache
    assert cached["restricted_to_page"] == "a,b"
    assert cached["restricted_to_task_form"] == "b,c"
    assert "restricted_to_page_form" not in cached
    assert "restricted_to" not in cached


def test_restriction_fingerprint_preserves_source_boundaries():
    from lagniappe.core.definitions.fingerprints import restricted_fingerprint

    baseline = restricted_fingerprint("base", {"page": ["a", "b"]}, form_version="v1")
    assert baseline == restricted_fingerprint(
        "base", {"page_form": [], "page": ["b", "a", "a"]}, form_version="v1",
    )
    assert baseline != restricted_fingerprint(
        "base", {"page": ["a"], "page_form": ["b"]}, form_version="v1",
    )
    assert baseline != restricted_fingerprint("base", {"page": ["a", "b"]}, form_version="v2")


def test_column_and_filter_contract_errors_are_explicit():
    entity = SimpleNamespace(entity_kind="fake")
    column = _ColumnProperty(entity=entity)

    column._ordering = "bad"
    with pytest.raises(TypeError, match="Ordering"):
        _ = column.ordering

    with pytest.raises(TypeError, match="Ordering"):
        column.ordering = "bad"

    column.ordering = Ordering.LEXICAL
    assert column.ordering == Ordering.LEXICAL

    with pytest.raises(NotImplementedError, match="requires _field_type"):
        _ = _MissingFieldType().field_type

    with pytest.raises(TypeError, match="ColumnMixin"):
        _ = _BadColumns(entity=entity).fields


def test_site_missing_key_raises_runtime_error():
    site = _TestSite("missing-site")

    with patch.object(site_module.site_database, "key", return_value=None):
        with pytest.raises(RuntimeError, match="no key assigned"):
            _ = site.urlsafe_key

        with pytest.raises(RuntimeError, match="no key assigned"):
            _ = site.db


def test_entity_requires(get_test_entities):
    """Test Requires property returns list and cache_value is comma-separated.

    Each entity type builds its required list differently:
    - Project/Category: [hash, "models"]
    - Page: [hash, "users", *group_hashes, "models", *category_hashes]
      for user pages with categories, [hash, "models", *category_hashes]
      for categorized pages, or [hash] for standalone pages.
    - Task: delegates to page.required
    - User: ["users", *group_hashes]
    - ModelTask: [project.hash, "models"]
    - Form: ["forms"]
    - File: [hash, "models", *pages_requires...]
    - Filter: [hash, entity.hash, creator.hash]
    - UserGroup: [hash, "users"]
    - PublicGroup/Ingress: [hash, "site"]
    """
    for entity in get_test_entities():
        expected = set(entity.test_spec["should_match"])
        expected_cache = set(entity.test_spec.get("cache_should_match", expected))

        assert set(entity.required) == expected
        assert set(entity.properties.requires.value) == expected

        if cache := _cache_payload(entity):
            assert set(cache["requires"].split(",")) == expected_cache

        assert set(entity.details["requires"]) == expected


def test_entity_hash(get_test_entities):
    """Test that Hash property returns correct value."""
    for entity in get_test_entities():
        test_value = entity.test_spec.get("hash")

        # property value
        assert entity.properties.hash.value == entity.hash == test_value

        # DetailsMixin - details_value
        assert entity.details["hash"] == test_value

        # FilterMixin - filter_key is "cache_key"
        assert entity.to_filter_index()["cache_key"] == test_value

        # AIMixin - AI gets an explicit hash token instead of a long entity id.
        assert entity.to_ai()["hash"] == f"hash:{test_value}"
        assert "id" not in entity.to_ai()

        # CacheMixin - cache output uses the hash value
        if cache := _cache_payload(entity):
            assert cache["hash"] == test_value


@pytest.mark.parametrize("kind", ["PAGE", "TASK", "PROJECT", "CATEGORY"])
def test_entity_description_preserves_whitespace(kind):
    entity = getattr(Entities, kind)(testing=True)
    description = "  First line\n\n  Indented\ttext  with spaces\nLast line\n"

    for value in (description, f"<p>{description}</p><script>discard()</script>"):
        entity.description = value
        assert entity.description == description
        assert entity.db["description"] == description
        entity.properties.description.unset()
        assert entity.description == description

    entity.description = None
    assert entity.description is None


def test_entity_name(get_test_entities):
    """Test Name property with all mixins: Cache, Column, Details, AI, Filter.

    Name has special behavior:
    - sort_value strips a leading "The " and lowercases; filter_value keeps the name
    - column_value returns entity.details (not just the name)
    - cache_value returns the name for search indexing
    - ai_key is usually {entity_kind}_name; File uses display_name
    """
    for entity in get_test_entities():
        test_value = entity.test_spec["name"]
        expected_sort = entity.test_spec["expected_sort"]
        expected_ai_key = entity.test_spec["expected_ai_key"]

        assert entity.properties.name.value == test_value == entity.name
        assert entity.properties.name.sort_value == expected_sort
        assert entity.details["name"] == test_value
        assert entity.to_filter_index()["name"] == test_value
        if cache := _cache_payload(entity):
            assert cache.get("name") == test_value
        assert entity.to_ai()[expected_ai_key] == test_value
        assert entity.column("name").column_value == entity.details


def test_entity_name_list_values_normalized_on_write_and_import():
    entity = TestEntities.get("PAGE", {"name": "Original", "hash": "name_list"})

    entity.name = ["Ada", "", None, "Lovelace"]

    assert entity.name == "Ada Lovelace"
    assert entity.db["name"] == "Ada Lovelace"

    entity.properties.name.validate_import(["Grace", None, "", "Hopper"])

    assert entity.name == "Grace Hopper"
    assert entity.db["name"] == "Grace Hopper"


def test_db_property_write_refreshes_entity_details_and_cache():
    entity = TestEntities.get(
        "PROJECT",
        {"name": "Original Cache Name", "hash": "db_property_cache_refresh"},
    )

    assert entity.details["name"] == "Original Cache Name"
    assert entity.to_cache["details_key"] == entity.hash
    assert entity.to_cache["name"] == "Original Cache Name"
    assert "details" not in entity.to_cache

    entity.name = "Updated Cache Name"

    assert entity.details["name"] == "Updated Cache Name"
    assert entity.to_cache["name"] == "Updated Cache Name"


def test_related_property_writes_refresh_entity_and_column_projections():
    page = TestEntities.get(
        "PAGE",
        {"name": "Related Cache Page", "hash": "related_cache_page"},
    )
    first_model = TestEntities.get(
        "CATEGORY",
        {"name": "First Model", "hash": "related_cache_model_first"},
    )
    second_model = TestEntities.get(
        "CATEGORY",
        {"name": "Second Model", "hash": "related_cache_model_second"},
    )
    first_form = TestEntities.get(
        "FORM",
        {"name": "First Form", "hash": "related_cache_form_first"},
    )
    second_form = TestEntities.get(
        "FORM",
        {"name": "Second Form", "hash": "related_cache_form_second"},
    )
    first_category = TestEntities.get(
        "CATEGORY",
        {"name": "First Category", "hash": "related_cache_category_first"},
    )
    second_category = TestEntities.get(
        "CATEGORY",
        {"name": "Second Category", "hash": "related_cache_category_second"},
    )

    page.model = first_model
    page.form = first_form
    page.categories = [first_model, first_category]

    assert page.details["parent"]["hash"] == first_model.hash
    assert page.to_cache["parent_key"] == first_model.hash
    assert page.properties.form.column_value["hash"] == first_form.hash
    assert {value["hash"] for value in page.properties.categories.column_value} == {
        first_model.hash,
        first_category.hash,
    }

    page.model = second_model
    page.form = second_form
    page.categories = [second_model, second_category]

    assert page.details["parent"]["hash"] == second_model.hash
    assert page.to_cache["parent_key"] == second_model.hash
    assert page.properties.form.column_value["hash"] == second_form.hash
    assert {value["hash"] for value in page.properties.categories.column_value} == {
        second_model.hash,
        second_category.hash,
    }

    page.db["categories"] = [first_category.key]
    page.properties.categories.attach({first_category.key: first_category})

    assert {value["hash"] for value in page.properties.categories.column_value} == {
        second_model.hash,
        first_category.hash,
    }


def test_entity_to_cache_stores_detail_parent_pointers():
    page = TestEntities.get(
        "PAGE",
        {
            "name": "Pointer Page",
            "hash": "cache_pointer_page",
            "model": {"name": "Pointer Category", "hash": "cache_pointer_category"},
        },
    )

    cache = page.to_cache

    assert cache["details_key"] == page.hash
    assert cache["parent_key"] == page.model.hash
    assert "details" not in cache


def test_entity_modified(get_test_entities):
    """Test Modified property with DateMixin, ColumnMixin, FilterMixin.

    Modified stores datetime in UTC but displays in user timezone.
    We mock user_timezone() to test timezone conversion.
    """
    for entity in get_test_entities():
        tz_name = entity.test_spec["timezone"]
        test_tz = ZoneInfo(tz_name)
        stored = datetime.fromisoformat(entity.test_spec["stored"])
        input_local = datetime.fromisoformat(
            entity.test_spec["input_local"]
        ).replace(tzinfo=test_tz)
        entity.modified = stored

        with patch("lagniappe.core.tools.dates.user_timezone", return_value=test_tz):
            assert entity.modified == stored
            assert entity.modified.tzinfo == UTC
            assert entity.properties.modified.value == stored
            # Datetime equality alone accepts the right instant in the wrong zone.
            assert (
                entity.column("modified").column_value.isoformat()
                == entity.test_spec["expected_column"]
            )
            assert entity.to_filter_index()["modified"] == entity.test_spec["filter"]

            entity.modified = input_local

            assert entity.modified.isoformat() == entity.test_spec["expected_stored"]
            assert entity.modified.tzinfo == UTC
            assert (
                entity.column("modified").column_value.isoformat()
                == input_local.isoformat()
            )


def test_entity_created_update_initializes_once():
    entity = TestEntities.get(
        "PROJECT",
        {"name": "Created Project", "hash": "created_project"},
    )
    entity.db.pop("created", None)
    first_created = datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
    later_created = datetime(2024, 6, 7, 8, 9, 10, tzinfo=UTC)

    with patch("lagniappe.core.properties.common_entity.datetime") as mock_datetime:
        mock_datetime.now.return_value = first_created
        entity.properties.created.update()

    assert entity.created == first_created
    assert entity.db["created"] == first_created

    with patch("lagniappe.core.properties.common_entity.datetime") as mock_datetime:
        mock_datetime.now.return_value = later_created
        entity.properties.created.update()

    assert entity.created == first_created
    assert entity.db["created"] == first_created


def test_public_id_generation_is_unique_and_persisted():
    entity = TestEntities.get(
        "PROJECT",
        {"name": "Public Project", "hash": "public_project"},
    )

    with (
        patch.object(
            common_entity,
            "short_uuid",
            side_effect=["duplicate-id", "unique-id"],
        ) as short_uuid,
        patch.object(
            common_entity.database_get,
            "public_pages",
            side_effect=[object(), None],
        ) as public_pages,
    ):
        assert entity.properties.public_id.value == "unique-id"
        assert entity.properties.public_id.value == "unique-id"

    assert entity.db["public_id"] == "unique-id"
    assert short_uuid.call_count == 2
    assert [call.args[0] for call in public_pages.call_args_list] == [
        "duplicate-id",
        "unique-id",
    ]

    existing = TestEntities.get(
        "PROJECT",
        {"name": "Existing Public Project", "hash": "existing_public_project"},
    )
    existing.db["public_id"] = "existing-id"

    with patch.object(common_entity, "short_uuid") as short_uuid:
        assert existing.properties.public_id.value == "existing-id"

    short_uuid.assert_not_called()


def test_property_getattribute_wraps_descriptor_attribute_error():
    class BrokenProperty(Property):
        _id = "broken"

        @property
        def fragile(self):
            raise AttributeError("missing nested value")

    entity = _FakeEntity("owner")
    prop = BrokenProperty(entity=entity, user=object())

    with pytest.raises(PropertyError) as error:
        _ = prop.fragile

    assert error.value.entity is entity
    assert isinstance(error.value.__cause__, AttributeError)
    assert "fragile" in str(error.value)
    assert "broken" in str(error.value)
    assert getattr(prop, "missing", "fallback") == "fallback"


def test_site_lazy_properties_database_key_and_error_context():
    site_key = object()
    site_db = {"name": "Site DB"}

    with (
        patch.object(site_module.site_database, "key", return_value=site_key),
        patch.object(site_module.database_get, "urlsafe_key", return_value="safe-site"),
        patch.object(site_module.site_database, "get_or_create", return_value=site_db),
    ):
        site = _TestSite("main")

        lazy_property = site.lazy
        assert lazy_property is site.lazy
        assert isinstance(lazy_property, _SiteLazyProperty)
        assert lazy_property.entity is site

        assert site.key is site_key
        assert site.urlsafe_key == "safe-site"
        assert site.db == site_db

        with pytest.raises(PropertyError) as error:
            _ = site.broken

    assert error.value.entity is site
    assert isinstance(error.value.__cause__, RuntimeError)
    assert "broken" in str(error.value)
    assert "_TestSite" in str(error.value)


def test_entity_kind(get_test_entities):
    """Test Kind property with DetailsMixin, CacheMixin.

    Kind has special behavior:
    - db_key is "type" not "kind" (reads from entity.db["type"])
    - details_value returns "user" for PAGE entities with db["user"], else returns value
    - cache_value returns details_value
    """
    for entity in get_test_entities():
        expected_kind = entity.test_spec["expected_kind"]
        expected_details_kind = entity.test_spec.get(
            "expected_details_kind", expected_kind
        )

        assert entity.kind == entity.properties.kind.value == expected_kind
        assert entity.db["type"] == expected_kind
        assert entity.details["kind"] == expected_details_kind
        if cache := _cache_payload(entity):
            assert cache["kind"] == expected_details_kind


def test_typed_property_interfaces_match_each_registered_entity():
    import ast
    import inspect
    from collections import defaultdict
    from typing import get_args, get_type_hints

    from lagniappe.core.entities import property_types
    from lagniappe.core.entities.types import EntityType
    from lagniappe.core.mixins import AIMixin

    observed = defaultdict(set)
    for member in EntityType.__members__.values():
        entity_type = member.value
        if not issubclass(entity_type, Entity):
            continue
        # UserCategory inherits Category's registry. PublicGroup overrides the
        # permissions implementation exposed by UserGroup's two concrete kinds.
        shape = None
        for owner in entity_type.__mro__:
            if not issubclass(owner, Entity):
                continue
            getters = (
                node for node in ast.walk(ast.parse(inspect.getsource(owner)))
                if isinstance(node, ast.FunctionDef) and node.name == "properties"
            )
            getter = next(getters, None)
            if getter is not None:
                assert isinstance(getter.returns, ast.Attribute), owner.__name__
                assert ast.unparse(getter.returns.value) == "property_types"
                shape = getattr(property_types, getter.returns.attr)
                break
        assert shape is not None, entity_type.__name__
        declarations = get_type_hints(shape)
        entity = object.__new__(entity_type)
        registry = entity._get_properties()._registry
        assert set(declarations) == set(registry), entity_type.__name__
        for key, implementation in registry.items():
            declaration = declarations[key]
            assert implementation in (get_args(declaration) or (declaration,)), key
            observed[declaration].add(implementation)
            if issubclass(implementation, AIMixin):
                # Default AI keys are labels. Custom keys use the property ID
                # or owner kind and are available before any stored value is read.
                field = object.__new__(implementation)
                object.__setattr__(field, "_entity", entity)
                assert isinstance(field.ai_key, str) and field.ai_key, (member, key)

    for declaration, implementations in observed.items():
        assert implementations == set(get_args(declaration) or (declaration,))


def test_property_registry_update_preserves_cached_instances_and_lazy_names():
    from lagniappe.core.entities.entity import EntityProperties

    owner = object()
    properties = EntityProperties(owner, {"display": _SiteLazyProperty})
    assert not properties._instances
    instance = properties.display
    properties.update({"display": _DBBlankProperty, "extra": _DBBlankProperty})
    assert properties["display"] is instance
    assert properties.get("display") is instance
    assert isinstance(properties.extra, _DBBlankProperty)
    assert properties.extra is properties["extra"]
    assert properties.get("missing") is None


def test_property_mixin_descriptor_attribute_error_wraps_in_property_error():
    class FragileMixin:
        @property
        def from_mixin(self):
            raise AttributeError("broken mixin attr")

    class MixedProperty(FragileMixin, Property):
        _id = "mixed"

        @property
        def id(self):
            raise AttributeError("overridden id failed")

    entity = _FakeEntity("owner")
    prop = MixedProperty(entity=entity, user=object())

    with pytest.raises(PropertyError) as mixin_error:
        _ = prop.from_mixin
    assert mixin_error.value.entity is entity
    assert isinstance(mixin_error.value.__cause__, AttributeError)
    assert "from_mixin" in str(mixin_error.value)

    with pytest.raises(PropertyError) as override_error:
        _ = prop.id
    assert override_error.value.entity is entity
    assert isinstance(override_error.value.__cause__, AttributeError)
    assert "id" in str(override_error.value)


def test_reference_details_caches_isolates_copies_and_invalidates_on_mutation():
    page = TestEntities.get("PAGE", {"name": "Initial Name", "hash": "refcachepage"})

    first = page.reference_details
    assert first["name"] == "Initial Name"
    # reference_details must not eagerly instantiate relation or requires properties.
    assert "model" not in page.properties._instances
    assert "requires" not in page.properties._instances

    first["name"] = "Mutated Caller Copy"
    assert page.reference_details["name"] == "Initial Name"

    page.name = "Updated Name"
    assert page.reference_details["name"] == "Updated Name"


def test_legacy_schema_canonicalization_caches_and_invalidates(monkeypatch):
    import json
    from lagniappe.core.properties import schema as schema_module

    legacy_schema = [{"id": "input-1", "type": "input", "input": "text", "title": "Title"}]
    form = TestEntities.get("FORM", {"name": "Legacy Form", "hash": "legacyform"})
    form.db["schema"] = json.dumps(legacy_schema)
    form.db.pop("schema_format", None)
    form.properties.schema.unset()

    calls = 0
    real_canonicalize = schema_module.canonicalize_schema

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_canonicalize(*args, **kwargs)

    monkeypatch.setattr(schema_module, "canonicalize_schema", counted)

    first = form.schema
    second = form.schema
    assert first == second
    assert calls == 1

    form.properties.schema.unset()
    _ = form.schema
    assert calls == 2

    form.schema = [{"id": "input-2", "type": "input", "input": "text", "title": "Next"}]
    assert calls == 3
    assert [field["id"] for field in form.schema] == ["input-2"]
    assert calls == 3


@pytest.mark.unit
def test_safe_base_property_getters_stay_unwrapped_while_overrides_wrap():
    safe_names = (
        "entity",
        "user",
        "id",
        "label",
        "is_set",
        "editable",
        "is_entity_valued",
        "schema",
    )

    class PlainProperty(Property):
        _id = "plain"

    class OverridingProperty(Property):
        _id = "overriding"

        @property
        def schema(self):
            raise AttributeError("broken override")

    for name in safe_names:
        base_prop = Property.__dict__[name]
        assert isinstance(base_prop, property)
        assert base_prop.fget is not None
        assert base_prop.fget.__code__.co_name == name
        assert name not in PlainProperty.__dict__

    # Non-trivial base getters and subclass overrides are still wrapped.
    kind_prop = Property.__dict__["kind"]
    assert kind_prop.fget is not None
    assert kind_prop.fget.__code__.co_name == "checked_getter"

    override_prop = OverridingProperty.__dict__["schema"]
    assert override_prop.fget is not None
    assert override_prop.fget.__code__.co_name == "checked_getter"

    entity = _FakeEntity("owner")
    with pytest.raises(PropertyError, match="broken override"):
        _ = OverridingProperty(entity=entity, user=object()).schema


@pytest.mark.unit
def test_filter_kind_opt_in_inheritance_preserves_domain_kinds():
    from lagniappe.core.properties.common_assets import Document
    from lagniappe.core.properties.common_entity import (
        Description,
        IsPublic,
        Modified,
        Name,
    )
    from lagniappe.core.properties.common_related import Categories
    from lagniappe.core.properties.task_dates import DueDate
    from lagniappe.core.properties.task_related import AssignedTo, TaskCategories

    category = TestEntities.get("CATEGORY", {"name": "Cat", "hash": "fkcat01"})
    page = TestEntities.get("PAGE", {"name": "Page", "hash": "fkpage01"})
    project = TestEntities.get("PROJECT", {"name": "Proj", "hash": "fkproj01"})
    task = TestEntities.get("TASK", {"name": "Task", "hash": "fktask01"})

    # Opt-in generic fields inherit the container filter_kind.
    for prop_cls, owner, assigned in (
        (Name, category, "page"),
        (Description, category, "page"),
        (Modified, category, "page"),
        (IsPublic, category, "page"),
        (Document, page, "task"),
    ):
        field = prop_cls(entity=owner)
        assert field._inherit_filter_kind is True
        assert field.filter_kind == field.kind
        field.filter_kind = assigned
        assert field.filter_kind == assigned

    # Domain-specific fields retain their own _kind even when assigned a container kind.
    for prop_cls, owner, assigned, expected_kind in (
        (DueDate, task, "page", "task"),
        (Categories, category, "page", "category"),
        (TaskCategories, project, "task", "category"),
        (AssignedTo, project, "task", "user"),
    ):
        field = prop_cls(entity=owner)
        assert field._inherit_filter_kind is False
        field.filter_kind = assigned
        assert field.filter_kind == expected_kind
