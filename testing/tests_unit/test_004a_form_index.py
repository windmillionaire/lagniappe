"""Form list index UI ([lagniappe/core/entities/index.py](lagniappe/core/entities/index.py) ``FormIndex``).

Exercises table columns and ``entity.column()`` for forms in a listing context.
Does **not** cover ``Form.update``, ``Form.save``, or ``SchemaVersion`` — see
``test_004_form_properties.py`` for the ``Form`` entity.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from lagniappe.core.definitions import Restriction
from testing.utility.test_entities import TestEntities


@pytest.mark.unit
def test_form_index_table(get_test_entities):
    """Test FormIndex.table produces correct column structure for UI.

    FormTable columns: Name, FormType, Categories, Projects, Modified
    (see ``FormTable`` in ``lagniappe/core/properties/index.py``).
    Verifies ``entity.column(field_id)`` returns correct ``column_value``.
    """
    from lagniappe.core.entities.index import FormIndex

    forms = get_test_entities()

    for form in forms:
        form.name = form.test_spec["name"]
        form.form_type = form.test_spec["form_type"]
        # The JSON helper materializes these fixture relations lazily.
        _ = form.categories
        _ = form.projects

    form_index = FormIndex()
    form_index._forms = forms

    table = form_index.table

    assert table.columns == [
        {
            "field": "name",
            "title": "Name",
            "icon": "text",
            "ordering": "lexical",
            "selected": True,
            "link": True,
            "parent": True,
            "schema": {"type": "input", "input": "text"},
        },
        {
            "field": "form_type",
            "title": "Form Type",
            "icon": "form",
            "ordering": "categorical",
            "selected": True,
            "link": True,
            "parent": True,
            "schema": None,
        },
        {
            "field": "categories",
            "title": "Categories",
            "icon": "category",
            "ordering": "categorical",
            "selected": True,
            "link": True,
            "parent": True,
            "schema": None,
        },
        {
            "field": "projects",
            "title": "Projects",
            "icon": "project",
            "ordering": "categorical",
            "selected": True,
            "link": True,
            "parent": True,
            "schema": None,
        },
        {
            "field": "modified",
            "title": "Modified",
            "icon": "date",
            "ordering": "date",
            "selected": True,
            "link": True,
            "parent": True,
            "schema": None,
        },
    ]
    assert table.selected == [
        "name",
        "form_type",
        "categories",
        "projects",
        "modified",
    ]

    for form in forms:
        expected = form.test_spec["expected_columns"]
        assert form.column("name").column_value == expected["name"]
        assert form.column("form_type").column_value == expected["form_type"]
        assert form.column("categories").column_value == expected["categories"]
        assert form.column("projects").column_value == expected["projects"]


@pytest.mark.unit
def test_form_index_filters_inaccessible_primary_and_secondary_categories():
    """FormIndex.forms applies Action.VIEW to both primary and secondary categories."""
    from lagniappe.core.entities.index import FormIndex

    viewer = SimpleNamespace(
        properties=SimpleNamespace(restrictions=SimpleNamespace(form=Restriction.UNRESTRICTED))
    )
    form = TestEntities.get("FORM", {"name": "Shared Form", "hash": "frm001"})
    visible_primary = TestEntities.get("CATEGORY", {"name": "Visible Primary", "hash": "cat001"})
    hidden_primary = TestEntities.get("CATEGORY", {"name": "Hidden Primary", "hash": "cat002"})
    visible_secondary = TestEntities.get(
        "CATEGORY", {"name": "Visible Secondary", "hash": "cat003"}
    )
    hidden_secondary = TestEntities.get(
        "CATEGORY", {"name": "Hidden Secondary", "hash": "cat004"}
    )

    visible_primary.properties.form._value = form
    visible_primary.db["form"] = form.key
    hidden_primary.properties.form._value = form
    hidden_primary.db["form"] = form.key
    visible_secondary.properties.form._value = None
    visible_secondary.db["forms"] = [form.key]
    hidden_secondary.properties.form._value = None
    hidden_secondary.db["forms"] = [form.key]

    form.allowed = lambda action, user=None: True
    visible_primary.allowed = lambda action, user=None: True
    hidden_primary.allowed = lambda action, user=None: False
    visible_secondary.allowed = lambda action, user=None: True
    hidden_secondary.allowed = lambda action, user=None: False

    with (
        patch(
            "lagniappe.core.entities.index.database_get.forms",
            return_value=SimpleNamespace(results=[form], next_cursor=None),
        ),
        patch(
            "lagniappe.core.entities.index.database_get.form_users",
            return_value=[visible_primary, hidden_primary, visible_secondary, hidden_secondary],
        ),
        patch(
            "lagniappe.core.entities.index.Entities.fetch",
            return_value=[
                form,
                visible_primary,
                hidden_primary,
                visible_secondary,
                hidden_secondary,
            ],
        ),
    ):
        index = FormIndex(user=viewer)
        forms = index.forms

    assert forms == [form]
    assert form.categories == [visible_primary, visible_secondary]
