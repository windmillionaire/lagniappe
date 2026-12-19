"""
Stored Filter entity: definitions and ``Filter.conditions``.

``Filter.conditions`` builds an ``entity_map`` from ``filter.related`` (production:
entities referenced by saved definitions) and materializes each row via
``Condition.create(definition, entity_map)``.

This is **not** the same as ``test_005*`` / ``test_007*`` (``ProjectFilters`` /
``CategoryFilters`` metadata and child ``to_filter_index``), nor ``test_012*``
(``Condition.set_value`` → ``FilterDefinition`` on a live category/project/form).

Fixtures in ``011_filters.json`` use ``related_hashes`` so each test can populate
``filter.related`` the same way production references condition entities before
reading ``Filter.conditions``.
"""

import json
import re
from datetime import datetime, UTC

import pytest

from lagniappe.core.definitions import Action, Comparator, FieldType, FilterDefinition
from lagniappe.core.entities.condition import Condition
from lagniappe.core.entities.filter import Filter as FilterEntity
from lagniappe.core.properties.filter import FilterTable
from lagniappe.core.tools.filters.build import FilterExpression
from testing.utility.test_entities import TestEntities, TestUser as UtilityTestUser


class _FilterTableEntity:
    entity_kind = "filter"

    def __init__(self, parent, related=()):
        self.parent = parent
        self.related = list(related)


def _prepare_saved_filter(filter_entity, entity_map):
    """Match production: ``related`` supplies hashes for ``Filter.conditions``."""
    hashes = filter_entity.test_spec.get("related_hashes", [])
    filter_entity.properties.related.value = [entity_map[h] for h in hashes]
    definitions = [
        FilterDefinition.load(d) for d in filter_entity.test_spec["definitions_input"]
    ]
    filter_entity.definitions = definitions


@pytest.mark.unit
def test_condition_requires_field_for_type_and_definition():
    condition = Condition()

    with pytest.raises(ValueError, match="Field not set"):
        _ = condition.field_type

    with pytest.raises(ValueError, match="Field not set"):
        condition._create_definition()


@pytest.mark.unit
def test_condition_create_skips_missing_entity_reference():
    definition = FilterDefinition(
        "missing-entity",
        "name",
        FieldType.STRING,
        Comparator.EQUALS,
        "Example",
        False,
    )

    assert Condition.create(definition, {}) is None


@pytest.mark.unit
def test_filter_conditions_string(get_test_entities):
    """String field: entity, field object, comparator, value from definition."""
    entities = get_test_entities()
    filters = [e for e in entities if e.entity_kind == "filter"]
    entity_map = {e.hash: e for e in entities if e.entity_kind != "filter"}

    assert filters
    for filter_entity in filters:
        _prepare_saved_filter(filter_entity, entity_map)
        assert filter_entity.test_spec["expected_conditions"]
        assert len(filter_entity.conditions) == len(filter_entity.test_spec["expected_conditions"])

        for i, expected in enumerate(filter_entity.test_spec["expected_conditions"]):
            cond = filter_entity.conditions[i]

            assert cond.entity.hash == expected["entity_hash"]
            assert cond.entity is entity_map[expected["entity_hash"]]

            assert cond.field.filter_key == expected["field"]
            assert cond.field is cond.entity.filters.fields[expected["field"]]

            assert isinstance(cond.comparator, Comparator)
            assert cond.comparator.name == expected["comparator"]

            assert cond.value == expected["value"]


@pytest.mark.unit
def test_filter_conditions_boolean(get_test_entities):
    """Boolean field: comparator only; stored definition omits value."""
    entities = get_test_entities()
    filters = [e for e in entities if e.entity_kind == "filter"]
    entity_map = {e.hash: e for e in entities if e.entity_kind != "filter"}

    assert filters
    for filter_entity in filters:
        _prepare_saved_filter(filter_entity, entity_map)
        assert filter_entity.test_spec["expected_conditions"]
        assert len(filter_entity.conditions) == len(filter_entity.test_spec["expected_conditions"])

        for i, expected in enumerate(filter_entity.test_spec["expected_conditions"]):
            cond = filter_entity.conditions[i]

            assert cond.entity is entity_map[expected["entity_hash"]]
            assert cond.field is cond.entity.filters.fields[expected["field"]]

            assert isinstance(cond.comparator, Comparator)
            assert cond.comparator.name == expected["comparator"]

            assert cond.value is None


@pytest.mark.unit
def test_filter_conditions_entity_valued(get_test_entities):
    """Entity-valued list field: value hash(es) resolvable from ``related`` map."""
    entities = get_test_entities()
    filters = [e for e in entities if e.entity_kind == "filter"]
    entity_map = {e.hash: e for e in entities if e.entity_kind != "filter"}

    assert filters
    for filter_entity in filters:
        _prepare_saved_filter(filter_entity, entity_map)
        assert filter_entity.test_spec["expected_conditions"]
        assert len(filter_entity.conditions) == len(filter_entity.test_spec["expected_conditions"])

        for i, expected in enumerate(filter_entity.test_spec["expected_conditions"]):
            cond = filter_entity.conditions[i]

            assert cond.entity is entity_map[expected["entity_hash"]]
            assert cond.field is cond.entity.filters.fields[expected["field"]]
            assert cond.field.is_entity_valued

            assert isinstance(cond.comparator, Comparator)
            assert cond.comparator.name == expected["comparator"]

            assert cond.value == expected["value"]

            value_hashes = cond.value if isinstance(cond.value, list) else [cond.value]
            for h in value_hashes:
                assert h in cond.entity_map, f"Value hash {h} not in entity_map"
                assert cond.entity_map[h] is entity_map[h]


@pytest.mark.unit
def test_filter_conditions_multiple_types(get_test_entities):
    """Mixed string, boolean, and entity-valued rows on one filter."""
    entities = get_test_entities()
    filters = [e for e in entities if e.entity_kind == "filter"]
    entity_map = {e.hash: e for e in entities if e.entity_kind != "filter"}

    assert filters
    for filter_entity in filters:
        _prepare_saved_filter(filter_entity, entity_map)
        assert filter_entity.test_spec["expected_conditions"]
        assert len(filter_entity.conditions) == len(filter_entity.test_spec["expected_conditions"])

        for i, expected in enumerate(filter_entity.test_spec["expected_conditions"]):
            cond = filter_entity.conditions[i]

            assert cond.entity is entity_map[expected["entity_hash"]]

            assert cond.field is cond.entity.filters.fields[expected["field"]]

            assert isinstance(cond.comparator, Comparator)
            assert cond.comparator.name == expected["comparator"]

            assert cond.value == expected.get("value")

            if expected.get("is_entity_valued"):
                value_hashes = (
                    cond.value if isinstance(cond.value, list) else [cond.value]
                )
                for h in value_hashes:
                    assert h in cond.entity_map


@pytest.mark.unit
def test_filter_expression_list_contains_accepts_scalar_form_values():
    """List-style contains filters match scalar single-select form submissions."""
    definition = FilterDefinition(
        "form_hash",
        "filter-decision",
        FieldType.LIST,
        Comparator.CONTAINS,
        "approved",
        False,
    )

    expression = FilterExpression([definition]).build()

    assert '@["filter-decision"][?(@=="approved")]' in expression
    assert '@["filter-decision"] == "approved"' in expression


@pytest.mark.unit
@pytest.mark.parametrize("value", ["Dr. Maria Rivera", 'René [a+b] ("x") \\folder ^$.?*|{2}', "quote'\n\t\x00"])
@pytest.mark.parametrize("comparator", [Comparator.EQUALS, Comparator.SUBSTRING])
def test_filter_expression_encodes_field_names_and_literal_regex_values(value, comparator):
    definition = FilterDefinition(
        "source",
        'field["unsafe"]',
        FieldType.STRING,
        comparator,
        value,
        False,
    )

    expression = FilterExpression([definition]).build()

    assert '@["field[\\"unsafe\\"]"]' in expression
    assert "@.field" not in expression
    encoded = expression.split(" =~ ", 1)[1].removesuffix("))].id")
    pattern = json.loads(encoded)
    assert re.fullmatch(pattern, value)
    assert re.fullmatch(pattern, value.upper())
    assert not re.search(pattern, value.replace(value[-1], "different"))
    assert bool(re.search(pattern, f"prefix {value} suffix")) == (comparator == Comparator.SUBSTRING)


@pytest.mark.unit
def test_filter_parent_sets_parent_hash():
    filter_entity = FilterEntity(testing=True)
    parent = TestEntities.get(
        "PROJECT",
        {"name": "Parent Project", "hash": "parent_project"},
    )
    parent_property = filter_entity.properties.parent

    parent_property.value = parent

    assert parent_property.value is parent
    assert filter_entity.db["parent"] == parent.key
    assert filter_entity.db["parent_hash"] == parent.hash

    parent_property.value = None

    assert parent_property.value is None
    assert "parent" not in filter_entity.db
    assert "parent_hash" not in filter_entity.db


@pytest.mark.unit
def test_filter_fingerprint_uses_loaded_parent_fingerprint():
    filter_entity = FilterEntity(testing=True)
    parent = TestEntities.get(
        "PROJECT",
        {"name": "Fingerprint Parent", "hash": "parent_fingerprint"},
    )
    filter_entity.modified = datetime(2026, 1, 1, tzinfo=UTC)
    filter_entity.parent = parent

    before = filter_entity.fingerprint
    assert filter_entity.fingerprint == before
    parent.modified = datetime(2026, 1, 2, tzinfo=UTC)
    parent_changed = filter_entity.fingerprint
    assert parent_changed != before
    filter_entity.modified = datetime(2026, 1, 3, tzinfo=UTC)
    assert filter_entity.fingerprint != parent_changed


@pytest.mark.unit
def test_filter_related_entities_allowed_checks_referenced_entities():
    filter_entity = FilterEntity(testing=True)
    visible = TestEntities.get("FORM", {"name": "Visible Form", "hash": "visible"})
    hidden = TestEntities.get("FORM", {"name": "Hidden Form", "hash": "hidden"})
    visible.allowed = lambda action, user=None: True
    hidden.allowed = lambda action, user=None: False

    filter_entity.related = [visible]

    assert filter_entity.related_entities_allowed()

    filter_entity.related = [visible, hidden]

    assert not filter_entity.related_entities_allowed()


@pytest.mark.unit
def test_filter_related_entities_allowed_keeps_model_and_form_access_separate():
    viewer = UtilityTestUser(
        owner=False, permissions={"models": "VIEW", "forms": "VIEW"}
    )
    project = TestEntities.get(
        "PROJECT", {"name": "Project", "hash": "filter_project"}
    )
    model = TestEntities.get(
        "MODEL_TASK",
        {
            "name": "Restricted Model",
            "hash": "restricted_model",
            "form": {
                "name": "Restricted Form",
                "hash": "restricted_form",
                "restricted_to": ["restricted_group"],
            },
        },
        project=project,
    )
    _ = model.form
    filter_entity = FilterEntity(testing=True)
    filter_entity.related = [model]

    assert not model.form.allowed(Action.VIEW, user=viewer)
    assert model.allowed(Action.VIEW, user=viewer)
    assert filter_entity.related_entities_allowed(viewer)

    filter_entity.related = [model, model.form]
    assert not filter_entity.related_entities_allowed(viewer)


@pytest.mark.unit
def test_filter_table_derives_parent_fields_and_related_forms(get_schema):
    primary_form = TestEntities.get(
        "FORM",
        {"name": "Primary Form", "hash": "primary_table_form"},
    )
    primary_form.schema = get_schema("integration_one_text")
    related_form = TestEntities.get(
        "FORM",
        {"name": "Related Form", "hash": "related_table_form"},
    )
    related_form.schema = get_schema("number_input_only")
    category = TestEntities.get(
        "CATEGORY",
        {"name": "Parent Category", "hash": "filter_category"},
    )
    category.form = primary_form
    project = TestEntities.get(
        "PROJECT",
        {"name": "Parent Project", "hash": "filter_project"},
    )

    category_table = FilterTable(
        entity=_FilterTableEntity(category, related=[related_form])
    )
    project_table = FilterTable(
        entity=_FilterTableEntity(project, related=[related_form])
    )

    assert category_table.kind == "page"
    assert category_table.fields["name"].parent is False
    assert category_table.fields["name"].selected is True
    assert "note" in category_table.fields
    assert "input-numab12" in category_table.fields
    assert category_table.fields["input-numab12"].selected is False

    assert project_table.kind == "task"
    assert project_table.fields["completed"].selected is True
    assert project_table.fields["name"].parent is True
    assert project_table.fields["name"].selected is True
    assert "due_date" in project_table.fields
    assert "input-numab12" in project_table.fields
    assert project_table.fields["input-numab12"].selected is False


@pytest.mark.unit
def test_timestamp_date_only_contract_expands_user_timezone_day_and_displays_is_on():
    from zoneinfo import ZoneInfo

    from lagniappe.core.tools.filters.contract import compile_filter_contract

    viewer = UtilityTestUser(owner=True)
    viewer.db["timezone"] = "America/Los_Angeles"
    category = TestEntities.get(
        "CATEGORY",
        {"name": "Dates Category", "hash": "dates_cat"},
    )
    # 2026-11-25 20:00 PST is 2026-11-26 04:00 UTC (crosses UTC midnight!).
    late_nov_25 = datetime(2026, 11, 26, 4, 0, tzinfo=UTC).timestamp()

    compiled_eq = compile_filter_contract(
        category,
        {
            "version": 1,
            "conditions": [
                {
                    "source_id": category.hash,
                    "field": "modified",
                    "comparator": Comparator["EQUALS"].value,
                    "values": ["2026-11-25"],
                }
            ],
        },
        viewer,
    )
    eq_def = compiled_eq.definitions[0]
    assert eq_def.comparator == Comparator.BETWEEN
    assert eq_def.value[0] <= late_nov_25 <= eq_def.value[1]

    display = Condition.create(eq_def, {category.hash: category})
    assert display is not None
    display.field.user = viewer
    details = display.details
    assert details["text"] == "is on"
    assert details["status"] == "EQUALS"
    assert details["value"].astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat() == "2026-11-25"

    compiled_le = compile_filter_contract(
        category,
        {
            "version": 1,
            "conditions": [
                {
                    "source_id": category.hash,
                    "field": "modified",
                    "comparator": Comparator["LESS_EQUAL"].value,
                    "values": ["2026-11-25"],
                }
            ],
        },
        viewer,
    )
    le_def = compiled_le.definitions[0]
    assert le_def.comparator == Comparator.LESS_EQUAL
    assert late_nov_25 <= le_def.value


def test_condition_details_batches_missing_entity_fetches(monkeypatch):
    from lagniappe.core.entities import Entities
    from lagniappe.core.entities import condition as condition_module

    project = TestEntities.get(
        "PROJECT",
        {"name": "Batch Project", "hash": "batch_proj"},
    )
    page_a = TestEntities.get("PAGE", {"name": "Page A", "hash": "page_a_h"})
    page_b = TestEntities.get("PAGE", {"name": "Page B", "hash": "page_b_h"})

    fetch_calls = []

    def fake_fetch(*identifiers, request):
        fetch_calls.append(identifiers)
        by_id = {page_a.urlsafe_key: page_a, page_b.urlsafe_key: page_b}
        return [by_id[identifier] for identifier in identifiers if identifier in by_id]

    monkeypatch.setattr(
        condition_module.cache,
        "get_details_by_hash",
        lambda hashes: {
            h: {"id": page_a.urlsafe_key if h == page_a.hash else page_b.urlsafe_key}
            for h in sorted(hashes)
        },
    )
    monkeypatch.setattr(Entities, "fetch", fake_fetch)

    condition = Condition()
    condition.entity = project
    condition.field = "assigned_to"
    condition._condition_value = [page_a.hash, page_b.hash]

    details = condition.details
    assert len(fetch_calls) == 1
    assert set(fetch_calls[0]) == {page_a.urlsafe_key, page_b.urlsafe_key}
    assert page_a.hash in condition.entity_map
    assert page_b.hash in condition.entity_map
    assert details is not None

    missing = Condition()
    missing.entity = project
    missing.field = "assigned_to"
    missing._condition_value = ["missing_h"]
    monkeypatch.setattr(
        condition_module.cache,
        "get_details_by_hash",
        lambda _hashes: {"missing_h": {"id": "missing-urlsafe"}},
    )
    monkeypatch.setattr(Entities, "fetch", lambda *identifiers, request: [])
    with pytest.raises(AttributeError, match="Missing referenced filter entity"):
        _ = missing.details


@pytest.mark.unit
def test_time_input_link_out_and_table_subcolumn_filters():
    from datetime import datetime
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.definitions import FilterOptions
    from lagniappe.core.entities import Entities

    # FormFilters exposes Table sub-columns with LIST filter options.
    form_row = DatastoreEntity(key=Key("models", "form-tbl", project="test-project"))
    form_row.update(
        type="form",
        name="Order",
        hash="form-tbl-hash",
        schema=[
            {
                "id": "items",
                "type": "table",
                "label": "Line Items",
                "columns": [
                    {"id": "sku", "type": "input", "input": "text", "label": "SKU"},
                    {"id": "qty", "type": "input", "input": "number", "label": "Qty"},
                ],
            },
            {"id": "start", "type": "input", "input": "time", "label": "Start"},
            {"id": "url", "type": "link", "link": "out", "label": "Website"},
        ],
    )
    form = Entities.FORM(form_row)
    fields = form.properties.filters.fields
    assert "sku" in fields
    assert fields["sku"].field_options is FilterOptions.LIST.value
    assert "qty" in fields

    # TimeInput condition parses HH:MM cleanly via set_value() matching TimeInput.filter_value.
    time_cond = Condition()
    time_cond.entity = form
    time_cond.field = "start"
    time_cond.set_value(["09:30"], default_comparator="EQUALS")
    assert time_cond.value == datetime.strptime("09:30", "%H:%M").timestamp()

    # Link(out) accepts plain string filter terms without throwing TypeError.
    link_cond = Condition()
    link_cond.entity = form
    link_cond.field = "url"
    link_cond.set_value(["example.com"], default_comparator="CONTAINS")
    assert link_cond.value == "example.com"


@pytest.mark.unit
def test_link_in_filter_details_resolves_entities():
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities import Entities

    form_row = DatastoreEntity(key=Key("models", "frm-link-in", project="test-project"))
    form_row.update(
        type="form",
        hash="frmlink1",
        name="Link Form",
        form_type="page",
        schema=[
            {"id": "link-in", "type": "link", "location": "in", "title": "Related Page"},
            {"id": "link-out", "type": "link", "location": "out", "title": "External"},
        ],
    )
    form = Entities.FORM(form_row)

    target_row = DatastoreEntity(key=Key("instances", "pg-files", project="test-project"))
    target_row.update(type="page", hash="pgfiles1", name="Files", active=True)
    target_page = Entities.PAGE(target_row)

    second_row = DatastoreEntity(key=Key("instances", "pg-arch", project="test-project"))
    second_row.update(type="page", hash="pgarch01", name="Architecture", active=True)
    second_page = Entities.PAGE(second_row)

    single = Condition()
    single.entity = form
    single.field = "link-in"
    single.entity_map[target_page.hash] = target_page
    single.set_value([target_page.hash], default_comparator="EQUALS")
    single_details = single.details
    assert single_details["entity"]["name"] == "Files"

    multi = Condition()
    multi.entity = form
    multi.field = "link-in"
    multi.entity_map[target_page.hash] = target_page
    multi.entity_map[second_page.hash] = second_page
    multi.set_value([target_page.hash, second_page.hash], default_comparator="IN")
    multi_details = multi.details
    assert {item["name"] for item in multi_details["or"]} == {"Files", "Architecture"}

    external = Condition()
    external.entity = form
    external.field = "link-out"
    external.set_value(["Alpha Telemetry"], default_comparator="SUBSTRING")
    ext_details = external.details
    assert "entity" not in ext_details
    assert ext_details["value"] == "Alpha Telemetry"


@pytest.mark.unit
def test_filter_create_trims_and_caps_optional_name(monkeypatch):
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities import Entities
    from lagniappe.core.entities import filter as filter_entity
    from lagniappe.core.tools.database import get as database_get
    from lagniappe.core.tools.database import utility as database_utility
    from lagniappe.core.tools.filters.contract import CompiledFilter

    def _make_key(kind: str, entity_id: str) -> Key:
        return Key(kind, entity_id, project="test-project")

    cat_row = DatastoreEntity(key=_make_key("models", "cat-1"))
    cat_row.update({"type": "category", "name": "Ops", "hash": "cat-1-hash"})
    parent = Entities.CATEGORY(cat_row)

    user_row = DatastoreEntity(key=_make_key("users", "u-1"))
    user_row.update({"type": "user", "name": "Ada", "admin": True})
    user = Entities.USER(user_row)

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
