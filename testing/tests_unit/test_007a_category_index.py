"""Unit tests for CategoryTable via PageIndex with in-memory pages.

``PageIndex.pages`` and route integration hit the database/Flask stack—covered in e2e
(e.g. testing/tests_e2e/test_007_category_index.py), not here.
"""

import pytest


@pytest.mark.unit
def test_category_index(get_test_entities):
    """Test CategoryTable produces correct column structure for UI.

    CategoryTable has columns: Image, Name, AttachedForm, Description, Modified.
    Verifies entity.column(field_id) returns correct column_value for each.
    """
    entities = get_test_entities()
    categories = [e for e in entities if e.entity_kind == "category"]
    pages = [e for e in entities if e.entity_kind == "page"]
    assert categories and pages

    # Set properties that need to be set via setter
    for category in categories:
        category.name = category.test_spec.get("name")

    for page in pages:
        page.name = page.test_spec.get("name")
        page.description = page.test_spec.get("description")

    for category in categories:
        # Attach pages to category as their model
        for page in pages:
            page.model = category

        page_index = category.index()
        page_index._pages = pages

        table = page_index.table

        assert [
            (c["field"], c["title"], c["icon"], c["ordering"], c["selected"])
            for c in table.columns
        ] == [
            ("image", "Image", "image", "exists", False),
            ("name", "Name", "text", "lexical", True),
            ("form", "Form", "form", "categorical", False),
            ("description", "Description", "textarea", None, False),
            ("modified", "Modified", "date", "date", True),
        ]
        assert table.selected == ["name", "modified"]
        assert table.fields["name"].link is True
        assert table.fields["name"].parent is False

        # Verify entity.column() returns correct column_value for each page
        for page in pages:
            # image - returns asset URL if exists, None otherwise
            image_col = page.column("image")
            if page.assets.get("image"):
                assert image_col.column_value == "https://test.example/test.jpg"
            else:
                assert image_col.column_value is None

            # name - returns entity details dict
            name_col = page.column("name")
            assert {key: name_col.column_value[key] for key in ("name", "hash", "kind")} == {
                "name": page.test_spec["name"], "hash": page.test_spec["hash"], "kind": "page",
            }

            # form — assert own fixture form; pages without one may inherit category form
            form_col = page.column("form")
            if page.test_spec.get("form"):
                assert {key: form_col.column_value[key] for key in ("name", "hash", "kind")} == {
                    "name": "Page Form", "hash": "pgform1", "kind": "form",
                }
            elif page.model and page.model.form:
                assert {key: form_col.column_value[key] for key in ("name", "hash", "kind")} == {
                    "name": "Category Form", "hash": "catform", "kind": "form",
                }

            # description - returns description string
            desc_col = page.column("description")
            assert desc_col.column_value == page.test_spec.get("description")


@pytest.mark.unit
def test_page_index_bounded_lazy_pagination_limits():
    """PageIndex opts into lazy pagination and uses bounded continuation limits."""
    from types import SimpleNamespace
    from unittest.mock import patch

    from google.cloud import datastore

    from lagniappe.core.entities import Entities
    from lagniappe.core.entities.index import (
        FormIndex,
        PageIndex,
        TaskIndex,
        UserIndex,
    )

    raw_cat = datastore.Entity(datastore.Key("models", 101, project="test"))
    raw_cat["name"] = "Movies"
    raw_cat["hash"] = "cat101"
    category = Entities.CATEGORY(raw_cat)

    raw_user = datastore.Entity(datastore.Key("user", 1, project="test"))
    raw_user["email"] = "viewer@example.com"
    raw_user["admin"] = True
    viewer = Entities.USER(raw_user)

    assert PageIndex.lazy_pagination is True
    assert TaskIndex.lazy_pagination is False
    assert FormIndex.lazy_pagination is False
    assert UserIndex.lazy_pagination is False

    initial = PageIndex(entity=category, user=viewer)
    assert initial.limit == PageIndex.INITIAL_LIMIT == 25

    continuation = PageIndex(entity=category, cursor="cur-1", user=viewer)
    assert continuation.limit == PageIndex.CONTINUATION_LIMIT == 100

    explicit = PageIndex(entity=category, cursor="cur-1", limit=50, user=viewer)
    assert explicit.limit == 50

    unbounded = PageIndex(entity=category, cursor="cur-1", limit=None, user=viewer)
    assert unbounded.limit is None

    with (
        patch(
            "lagniappe.core.entities.index.database_get.pages",
            return_value=SimpleNamespace(results=[], next_cursor="cur-2"),
        ) as query_pages,
        patch(
            "lagniappe.core.entities.index.url_for",
            return_value="/categories/test/rows?cursor=cur-2",
        ),
    ):
        assert continuation.pages == []

    assert query_pages.call_count == 1
    assert query_pages.call_args.kwargs["start_cursor"] == "cur-1"
    assert query_pages.call_args.kwargs["limit"] == PageIndex.CONTINUATION_LIMIT
    assert continuation.append == "/categories/test/rows?cursor=cur-2"
