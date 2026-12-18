"""Unit regression tests for Wave 2 (3.0.0) cohesion upgrades."""

from __future__ import annotations

import json
from types import SimpleNamespace

from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from config.datastore import encode_urlsafe_key
from lagniappe.core.definitions.asset import ImageAsset
from lagniappe.core.entities import Entities
from lagniappe.core.mutations.delete import DeleteCollector
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import migrations
from lagniappe.core.tools.database.core import KINDS
from lagniappe.core.tools.database.migration_steps.v3_0_page_links import (
    migrate_page_links,
)
from lagniappe.core.tools.forms import filter_impact
from lagniappe.core.tools.site import public_documents

pytestmark = pytest.mark.unit


def _make_key(kind: str, entity_id: str | int) -> Key:
    return Key(kind, entity_id, project="offline-cohesion-wave2")


def _ds_row(kind: str, entity_id: str, data: dict[str, object]) -> DatastoreEntity:
    row = DatastoreEntity(key=_make_key(kind, entity_id))
    row.update(data)
    return row


class _FakeMigrationDatastore:
    def __init__(self, rows=()):
        self.rows = {row.key: row for row in rows}
        self.writes = []

    def query_factory(self, kind):
        kind_name = kind.value if hasattr(kind, "value") else str(kind)

        class _Query:
            def __init__(self, items):
                self._items = items

            def fetch_iter(self):
                return iter(self._items)

        return _Query(
            [row for row in self.rows.values() if row.key.kind == kind_name]
        )

    def write(self, *entities):
        for entity in entities:
            self.rows[entity.key] = entity
            self.writes.append(entity.key)


def test_filter_create_trims_and_caps_optional_name(monkeypatch):
    from lagniappe.core.entities import filter as filter_entity
    from lagniappe.core.tools.database import utility as database_utility

    parent = Entities.CATEGORY(
        _ds_row(
            "models",
            "cat-1",
            {"type": "category", "name": "Ops", "hash": "cat-1-hash"},
        )
    )
    user = Entities.USER(
        _ds_row("users", "u-1", {"type": "user", "name": "Ada", "admin": True})
    )
    monkeypatch.setattr(filter_entity, "current_user", user)
    counter = iter(range(1, 10))
    monkeypatch.setattr(
        database_utility,
        "create_key",
        lambda kind, _parent=None: _make_key(kind, f"flt-{next(counter)}"),
    )
    monkeypatch.setattr(
        database_get,
        "entity",
        lambda key: DatastoreEntity(key=key),
    )
    from lagniappe.core.tools.filters.contract import CompiledFilter

    compiled = CompiledFilter(
        definitions=(),
        contract={"version": 1, "conditions": []},
        related=(),
    )

    named = Entities.FILTER.create(parent, compiled, name="  Open Bugs  ")
    assert named.name == "Open Bugs"

    long_name = "x" * 160
    capped = Entities.FILTER.create(parent, compiled, name=long_name)
    assert len(capped.name or "") == 120

    blank = Entities.FILTER.create(parent, compiled, name="   ")
    assert not blank.name


def test_filter_impact_evaluates_deletes_type_changes_options_and_privacy(monkeypatch):
    form_key = _make_key("models", "form-1")
    source_schema = [
        {"id": "f_drop", "type": "input", "input": "text", "title": "Legacy Code"},
        {"id": "f_type", "type": "input", "input": "text", "title": "Priority"},
        {
            "id": "f_choice",
            "type": "select",
            "title": "Status",
            "options": [
                {"value": "o1", "label": "Open"},
                {"value": "o2", "label": "Closed"},
            ],
        },
        {"id": "f_keep", "type": "input", "input": "text", "title": "Owner"},
    ]
    target_schema = [
        {"id": "f_type", "type": "input", "input": "number", "title": "Priority"},
        {
            "id": "f_choice",
            "type": "radio",
            "title": "Status",
            "options": [{"value": "o1", "label": "Open"}],
        },
        {"id": "f_keep", "type": "input", "input": "text", "title": "Owner"},
    ]
    form = Entities.FORM(
        _ds_row(
            "models",
            "form-1",
            {
                "type": "form",
                "name": "Tracker",
                "hash": "form-hash-1",
                "form_type": "page",
                "schema": source_schema,
            },
        )
    )

    visible_cat = Entities.CATEGORY(
        _ds_row("models", "cat-vis", {"type": "category", "name": "Public Ops"})
    )
    restricted_cat = Entities.CATEGORY(
        _ds_row(
            "models",
            "cat-secret",
            {"type": "category", "name": "Top Secret", "restricted_to": ["sec-grp"]},
        )
    )
    user = Entities.USER(
        _ds_row("users", "editor", {"type": "user", "name": "Editor", "admin": False})
    )
    monkeypatch.setattr(
        visible_cat,
        "allowed",
        lambda action, user=None: True,
    )
    monkeypatch.setattr(
        restricted_cat,
        "allowed",
        lambda action, user=None: False,
    )

    # Filter 1: drops field & prunes one option from choice, survives as update
    f1_contract = {
        "version": 1,
        "conditions": [
            {
                "source_id": "form-hash-1",
                "field": "f_drop",
                "comparator": "CONTAINS",
                "values": ["abc"],
            },
            {
                "source_id": "form-hash-1",
                "field": "f_choice",
                "comparator": "EQUALS",
                "values": ["o1", "o2"],
            },
            {
                "source_id": "form-hash-1",
                "field": "f_keep",
                "comparator": "CONTAINS",
                "values": ["Ada"],
            },
        ],
    }
    f1 = Entities.FILTER(
        _ds_row(
            "filters",
            "flt-1",
            {
                "type": "filter",
                "name": "Open Tracker",
                "parent": visible_cat.key,
                "related": [form_key],
                "definitions": json.dumps(f1_contract),
            },
        )
    )
    f1.properties.parent._value = visible_cat

    # Filter 2: only has incompatible type-changed field -> deleted on cleanup
    f2_contract = {
        "version": 1,
        "conditions": [
            {
                "source_id": "form-hash-1",
                "field": "f_type",
                "comparator": "CONTAINS",
                "values": ["high"],
            }
        ],
    }
    f2 = Entities.FILTER(
        _ds_row(
            "filters",
            "flt-2",
            {
                "type": "filter",
                "name": "Secret Filter Name",
                "parent": restricted_cat.key,
                "related": [form_key],
                "definitions": json.dumps(f2_contract),
            },
        )
    )
    f2.properties.parent._value = restricted_cat

    monkeypatch.setattr(
        database_get,
        "filters_referencing",
        lambda _form: [f1.db, f2.db],
    )
    by_key = {
        f1.key: f1,
        f2.key: f2,
        visible_cat.key: visible_cat,
        restricted_cat.key: restricted_cat,
    }
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *items, request=None, **_kw: [
            by_key[getattr(item, "key", item)]
            for item in items
            if getattr(item, "key", item) in by_key
        ],
    )

    impact = filter_impact.inspect_saved_filter_impact(
        form,
        target_schema,
        actor=user,
    )
    assert impact["affected_total"] == 2
    assert impact["restricted_count"] == 1
    assert len(impact["visible"]) == 1
    visible_entry = impact["visible"][0]
    assert visible_entry["name"] == "Open Tracker"
    assert visible_entry["action"] == "update"
    assert "Legacy Code" in visible_entry["dropped_fields"]
    assert visible_entry["pruned_options"] == ["Status (Closed)"]
    assert "Secret Filter Name" not in json.dumps(impact)
    assert "Top Secret" not in json.dumps(impact)

    saved_items = []
    deleted_items = []
    monkeypatch.setattr(
        Entities, "save", lambda *items, **_kw: saved_items.extend(items)
    )
    monkeypatch.setattr(
        Entities, "delete", lambda *items, **_kw: deleted_items.extend(items)
    )

    cleanup = filter_impact.apply_saved_filter_cleanup(
        form,
        source_schema=source_schema,
        target_schema=target_schema,
    )
    assert cleanup == {"updated": 1, "deleted": 1}
    assert deleted_items == [f2]
    assert f1 in saved_items
    updated_conditions = json.loads(f1.db["definitions"])["conditions"]
    assert [c["field"] for c in updated_conditions] == ["f_choice", "f_keep"]
    assert updated_conditions[0]["values"] == ["o1"]


def test_public_document_link_rewriting_and_private_warnings(monkeypatch):
    pub_page = Entities.PAGE(
        _ds_row(
            "instances",
            "pub-pg",
            {
                "type": "page",
                "name": "Published Guide",
                "active": True,
                "public": True,
                "public_id": "pub123",
                "public_settings": json.dumps({"slug": "published-guide"}),
            },
        )
    )
    priv_page = Entities.PAGE(
        _ds_row(
            "instances",
            "priv-pg",
            {
                "type": "page",
                "name": "Internal Roadmap",
                "active": True,
                "public": False,
            },
        )
    )
    pub_file = Entities.FILE(
        _ds_row(
            "files",
            "pub-file",
            {
                "type": "file",
                "name": "Report.pdf",
                "filename": "Report.pdf",
                "mimetype": "application/pdf",
                "page": pub_page.key,
                "active": True,
                "public": True,
                "public_id": "filepub9",
                "public_settings": json.dumps({}),
            },
        )
    )
    pub_file.properties.page._value = pub_page
    monkeypatch.setattr(type(pub_file), "is_publishable", property(lambda _self: True))
    restricted_page = Entities.PAGE(
        _ds_row(
            "instances",
            "sec-pg",
            {
                "type": "page",
                "name": "Board Minutes",
                "active": True,
                "public": False,
                "restricted_to": ["admin"],
            },
        )
    )

    by_key = {
        pub_page.key: pub_page,
        priv_page.key: priv_page,
        pub_file.key: pub_file,
        restricted_page.key: restricted_page,
    }
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *keys, request=None, **_kw: [by_key[k] for k in keys if k in by_key],
    )

    html = (
        f'<p>See <a href="/pages/{pub_page.urlsafe_key}#intro">the guide</a>, '
        f'<a href="/pages/{pub_page.urlsafe_key}?tab=document">example.test/pages/{pub_page.urlsafe_key}?tab=document</a>, '
        f'<a href="https://example.test/files/{pub_file.urlsafe_key}">PDF report</a>, '
        f'<a href="/pages/{priv_page.urlsafe_key}?tab=document">example.test/pages/{priv_page.urlsafe_key}?tab=document</a>, '
        f'<a href="/pages/{restricted_page.urlsafe_key}">minutes</a>, and '
        f'<a href="https://external.example/docs">external</a>.</p>'
    )
    rewritten = public_documents._rewrite_public_document_links(
        html, public_origin="https://example.test"
    )
    assert 'href="/public/published-guide#intro">the guide</a>' in rewritten
    assert 'href="/public/published-guide">Published Guide</a>' in rewritten
    assert 'href="/files/public/filepub9"' in rewritten
    assert f'href="/pages/{priv_page.urlsafe_key}' not in rewritten
    assert restricted_page.urlsafe_key not in rewritten
    assert "minutes" in rewritten
    assert 'href="https://external.example/docs"' in rewritten

    # Private link warnings respect actor Action.VIEW permission and prefer target name over raw pasted URLs.
    actor = Entities.USER(
        _ds_row("users", "member-1", {"type": "user", "name": "Member", "admin": False})
    )
    monkeypatch.setattr(priv_page, "allowed", lambda action, user=None: True)
    monkeypatch.setattr(restricted_page, "allowed", lambda action, user=None: False)

    host_page = SimpleNamespace(
        properties=SimpleNamespace(document=SimpleNamespace(html=html))
    )
    warnings = public_documents.private_internal_links(
        host_page, actor, public_origin="https://example.test"
    )
    assert len(warnings) == 2
    assert warnings[0] == {
        "label": "Internal Roadmap",
        "kind": "page",
        "url": f"/pages/{priv_page.urlsafe_key}",
    }
    assert warnings[1] == {"label": "minutes", "kind": "page", "url": ""}


def test_public_page_preview_image_choices_and_fail_closed_resolution(monkeypatch):
    page = Entities.PAGE(
        _ds_row(
            "instances",
            "og-page",
            {
                "type": "page",
                "name": "Release Overview",
                "active": True,
                "public": True,
                "public_id": "ogpage1",
                "public_settings": json.dumps({"preview_image_asset": "page:photo"}),
            },
        )
    )
    photo_asset = ImageAsset(
        {
            "path": "pages/og-page/photo.jpg",
            "visibility": "private",
            "fingerprint": "fp-photo-123456",
        },
        name="image",
        entity=page,
    )
    custom_asset = ImageAsset(
        {
            "path": "pages/og-page/preview.jpg",
            "visibility": "private",
            "fingerprint": "fp-custom-654321",
        },
        name=public_documents.PAGE_PREVIEW_ASSET_NAME,
        entity=page,
    )
    monkeypatch.setattr(ImageAsset, "url", property(lambda self: f"/assets/{self.name}"))
    monkeypatch.setattr(
        page,
        "get_asset",
        lambda name: photo_asset
        if name == "image"
        else (custom_asset if name == public_documents.PAGE_PREVIEW_ASSET_NAME else None),
    )

    attached_img = Entities.FILE(
        _ds_row(
            "files",
            "img-1",
            {
                "type": "file",
                "name": "Diagram.png",
                "filename": "Diagram.png",
                "mimetype": "image/png",
                "active": True,
                "page": page.key,
            },
        )
    )
    attached_img.properties.page._value = page
    attached_img.properties.file._value = ImageAsset(
        {
            "path": "files/img-1/diagram.png",
            "visibility": "private",
            "fingerprint": "fp-file-999999",
        },
        name="file",
        entity=attached_img,
    )
    from lagniappe.core.properties.file_entity import Preview as FilePreviewProp

    monkeypatch.setattr(
        FilePreviewProp, "value", property(lambda _self: "/assets/diagram")
    )
    restricted_img = Entities.FILE(
        _ds_row(
            "files",
            "img-sec",
            {
                "type": "file",
                "name": "Secret.png",
                "filename": "Secret.png",
                "mimetype": "image/png",
                "active": True,
                "page": page.key,
                "restricted_to": ["admin"],
            },
        )
    )
    restricted_img.properties.page._value = page
    page.properties.files._value = [attached_img, restricted_img]
    monkeypatch.setattr(public_documents, "document_images", lambda _page, **_kw: [])

    choices = public_documents.page_preview_images(page)
    choice_names = [c["name"] for c in choices]
    assert choice_names == [
        public_documents.PAGE_PREVIEW_ASSET_REF,
        public_documents.PAGE_PHOTO_PREVIEW_REF,
        f"{public_documents.PAGE_FILE_PREVIEW_PREFIX}{attached_img.urlsafe_key}",
    ]

    # Page Photo resolves
    resolved_photo = public_documents.resolve_page_preview_image(page)
    assert resolved_photo is not None
    assert resolved_photo.asset is photo_asset

    # Uploaded custom preview resolves
    page.public_settings = {
        "preview_image_asset": public_documents.PAGE_PREVIEW_ASSET_REF
    }
    resolved_custom = public_documents.resolve_page_preview_image(page)
    assert resolved_custom is not None
    assert resolved_custom.asset is custom_asset

    # Attached unrestricted image file resolves; restricted fails closed
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda key, **_kw: attached_img
        if key == attached_img.urlsafe_key
        else (restricted_img if key == restricted_img.urlsafe_key else None),
    )
    page.public_settings = {
        "preview_image_asset": f"{public_documents.PAGE_FILE_PREVIEW_PREFIX}{attached_img.urlsafe_key}"
    }
    resolved_file = public_documents.resolve_page_preview_image(page)
    assert resolved_file is not None
    assert resolved_file.content_type == "image/png"

    page.public_settings = {
        "preview_image_asset": f"{public_documents.PAGE_FILE_PREVIEW_PREFIX}{restricted_img.urlsafe_key}"
    }
    assert public_documents.resolve_page_preview_image(page) is None


def test_page_save_submission_reconciles_links_and_persists_linked_pages(monkeypatch):
    target_page = Entities.PAGE(
        _ds_row(
            "instances",
            "target-1",
            {"type": "page", "name": "Renamed Target", "hash": "tgt1", "active": True},
        )
    )
    deleted_key = _make_key("instances", "deleted-1")
    deleted_urlsafe = encode_urlsafe_key(deleted_key)

    form = Entities.FORM(
        _ds_row(
            "models",
            "link-form",
            {
                "type": "form",
                "name": "Links",
                "form_type": "page",
                "schema": [
                    {
                        "id": "primary_ref",
                        "type": "link",
                        "location": "in",
                        "title": "Primary Ref",
                    },
                    {
                        "id": "stale_ref",
                        "type": "link",
                        "location": "in",
                        "title": "Stale Ref",
                    },
                    {
                        "id": "self_ref",
                        "type": "link",
                        "location": "in",
                        "title": "Self Ref",
                    },
                ],
            },
        )
    )
    source_page = Entities.PAGE(
        _ds_row(
            "instances",
            "source-1",
            {
                "type": "page",
                "name": "Source Page",
                "hash": "src1",
                "active": True,
                "form": form.key,
                "submission": json.dumps(
                    {
                        "primary_ref": {
                            "id": target_page.urlsafe_key,
                            "name": "Old Name",
                            "hash": "tgt1",
                            "kind": "page",
                        },
                        "stale_ref": {
                            "id": deleted_urlsafe,
                            "name": "Gone Page",
                            "hash": "gone1",
                            "kind": "page",
                        },
                        "self_ref": {
                            "id": encode_urlsafe_key(_make_key("instances", "source-1")),
                            "name": "Source Page",
                            "hash": "src1",
                            "kind": "page",
                        },
                    }
                ),
            },
        )
    )
    source_page.properties.form._value = form

    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *keys, request=None, **_kw: [
            target_page for k in keys if k == target_page.key
        ],
    )
    source_page.save_submission()

    saved_sub = json.loads(source_page.db["submission"])
    assert saved_sub["primary_ref"]["name"] == "Renamed Target"
    assert "stale_ref" not in saved_sub
    assert source_page.db["linked_pages"] == [target_page.key]

    # Delete cascade cleans linked_pages on referencing Page
    monkeypatch.setattr(
        database_get,
        "referencing_pages",
        lambda p, **_kw: [source_page.db] if p.key == target_page.key else [],
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *items, request=None, **_kw: [
            source_page for item in items if getattr(item, "key", item) == source_page.key
        ],
    )
    collector = DeleteCollector(Entities)
    collector.page_page_references(target_page)
    assert "linked_pages" not in source_page.db
    assert any(
        s.entity is source_page and "linked_pages" in s.properties
        for s in collector.survivors
    )


def test_plk_001_migration_backfills_page_linked_pages_idempotently():
    assert any(
        entry.id == "PLK-001" and entry.introduced_in == "3.0"
        for entry in migrations.MIGRATION_CATALOG
    )

    target_a = _ds_row(KINDS.instances.value, "pg-a", {"type": "page", "active": True})
    target_b = _ds_row(KINDS.instances.value, "pg-b", {"type": "page", "active": True})
    user_page = _ds_row(KINDS.instances.value, "pg-user", {"type": "page", "active": True})
    user_row = _ds_row(KINDS.users.value, "u-1", {"type": "user", "page": user_page.key})
    deleted_key = _make_key(KINDS.instances.value, "pg-deleted")

    source_key = _make_key(KINDS.instances.value, "pg-src")
    source_page = _ds_row(
        KINDS.instances.value,
        "pg-src",
        {
            "type": "page",
            "active": True,
            "submission": json.dumps(
                {
                    "ref_a": {"id": encode_urlsafe_key(target_a.key), "kind": "page"},
                    "ref_self": {"id": encode_urlsafe_key(source_key), "kind": "page"},
                    "ref_gone": {"id": encode_urlsafe_key(deleted_key), "kind": "page"},
                    "tbl": {
                        "rows": [
                            {
                                "col_b": {
                                    "id": encode_urlsafe_key(target_b.key),
                                    "kind": "page",
                                },
                                "col_u": {
                                    "id": encode_urlsafe_key(user_row.key),
                                    "kind": "user",
                                },
                            }
                        ]
                    },
                }
            ),
        },
    )
    source_page.exclude_from_indexes.add("linked_pages")
    stale_page = _ds_row(
        KINDS.instances.value,
        "pg-stale",
        {
            "type": "page",
            "active": True,
            "linked_pages": [deleted_key],
            "submission": json.dumps({}),
        },
    )

    datastore = _FakeMigrationDatastore(
        [target_a, target_b, user_page, user_row, source_page, stale_page]
    )
    context = migrations.MigrationContext(
        datastore.query_factory, datastore.write, datastore
    )

    first = migrate_page_links(context)
    assert first["failed"] == 0
    assert first["changed"] == 2
    assert datastore.rows[source_page.key]["linked_pages"] == [
        target_a.key,
        target_b.key,
        user_page.key,
    ]
    assert "linked_pages" not in datastore.rows[source_page.key].exclude_from_indexes
    assert "linked_pages" not in datastore.rows[stale_page.key]

    # Idempotent on second run
    second = migrate_page_links(context)
    assert second["failed"] == 0
    assert second["changed"] == 0
