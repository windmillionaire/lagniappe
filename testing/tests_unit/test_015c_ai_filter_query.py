"""Focused contracts for AI-driven shared-cache workspace filters."""

from datetime import datetime, time, UTC
from types import SimpleNamespace

import pytest
from google.cloud.datastore import Key

from config.datastore import encode_urlsafe_key

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    Comparator,
    FetchDepth,
    FetchReason,
    FieldType,
    FilterOptions,
)
from lagniappe.core.tools.ai import planner
from lagniappe.core.tools.ai import functions as ai_functions
from lagniappe.core.tools.ai.function_definitions import workspace_filter
from lagniappe.core.tools.filters import ai_query
from lagniappe.core.tools.filters import contract
from testing.utility.test_entities import TestEntities


class _Field:
    def __init__(
        self,
        key,
        field_type,
        options,
        *,
        label=None,
        entity_valued=False,
        choices=None,
        value=None,
    ):
        self.filter_key = key
        self.filter_label = label or key.replace("_", " ").title()
        self.field_type = field_type
        self.field_options = options
        self.is_entity_valued = entity_valued
        self.choices = choices
        self.value = value


class _Entity:
    def __init__(
        self,
        kind,
        hash_value,
        name,
        *,
        allowed=True,
        filters=None,
        active=True,
        modified=None,
        due_date=None,
    ):
        self.kind = kind
        self.hash = hash_value
        self.key = Key(kind, hash_value, project="offline-filter-tests")
        self.urlsafe_key = encode_urlsafe_key(self.key)
        self.name = name
        self.reserved = False
        self.filters = filters or SimpleNamespace(fields={}, entity_fields={})
        self.active = active
        self.modified = modified
        self.due_date = due_date
        self._allowed = allowed
        self.to_ai_users = []

    def allowed(self, _action, user=None):
        return self._allowed

    def to_ai(self, user):
        self.to_ai_users.append(user)
        return {
            "kind": self.kind,
            "hash": f"hash:{self.hash}",
            "name": self.name,
        }


def _workspace_filter_fixture():
    completed = _Field(
        "completed",
        FieldType.BOOLEAN,
        FilterOptions.COMPLETED.value,
        label="Completed",
    )
    due_date = _Field(
        "due_date",
        FieldType.TIMESTAMP,
        FilterOptions.DATE.value,
        label="Due Date",
    )
    name = _Field(
        "name",
        FieldType.STRING,
        FilterOptions.STRING.value,
        label="Task Name",
    )
    total = _Field(
        "input-total",
        FieldType.NUMBER,
        FilterOptions.NUMBER.value,
        label="Total",
    )
    status = _Field(
        "select-status",
        FieldType.STRING,
        FilterOptions.LIST.value,
        label="Status",
        choices={"open": "Open", "paid": "Paid"},
    )
    form = _Entity(
        "form",
        "invoice-form",
        "Invoice",
        filters=SimpleNamespace(
            fields={"input-total": total, "select-status": status},
            entity_fields={},
        ),
    )
    hidden_form = _Entity("form", "hidden-form", "Hidden", allowed=False)
    model = _Entity("model", "invoice-model", "Review Invoice")
    model_field = _Field(
        "model",
        FieldType.STRING,
        FilterOptions.STRING.value,
        entity_valued=True,
        value=model,
    )
    form_field = _Field(
        "form",
        FieldType.STRING,
        FilterOptions.STRING.value,
        entity_valued=True,
        value=form,
    )
    hidden_form_field = _Field(
        "form",
        FieldType.STRING,
        FilterOptions.STRING.value,
        entity_valued=True,
        value=hidden_form,
    )
    project = _Entity(
        "project",
        "project-one",
        "Accounts Payable",
        filters=SimpleNamespace(
            fields={
                "completed": completed,
                "due_date": due_date,
                "name": name,
            },
            entity_fields={
                "invoice-model": model_field,
                "invoice-form": form_field,
                "hidden-form": hidden_form_field,
            },
        ),
    )
    return project, model, form, hidden_form


@pytest.mark.unit
def test_describe_filter_fields_exposes_parent_relations_and_form_fields():
    user = object()
    project, model, form, hidden_form = _workspace_filter_fixture()

    schema = ai_query.describe_filter_fields(project, user)

    assert schema["parent"] == {
        "kind": "project",
        "hash": "hash:project-one",
        "name": "Accounts Payable",
    }
    assert schema["result_kind"] == "task"
    fields = {
        (field["source"]["hash"], field["field"]): field
        for field in schema["fields"]
    }
    assert fields[("hash:project-one", "completed")]["comparators"] == [
        "is_false",
        "is_true",
    ]
    assert fields[("hash:project-one", "model")]["comparators"] == ["eq", "in"]
    assert fields[("hash:project-one", "model")]["allowed_values"] == [
        {"kind": "model", "hash": "hash:invoice-model", "name": "Review Invoice"}
    ]
    assert fields[("hash:project-one", "form")]["allowed_values"] == [
        {"kind": "form", "hash": "hash:invoice-form", "name": "Invoice"}
    ]
    assert fields[("hash:invoice-form", "input-total")]["type"] == "number"
    assert fields[("hash:invoice-form", "select-status")]["choices"] == [
        {"value": "open", "label": "Open"},
        {"value": "paid", "label": "Paid"},
    ]
    assert all(
        field["source"]["hash"] != f"hash:{hidden_form.hash}"
        for field in schema["fields"]
    )


@pytest.mark.unit
def test_describe_filter_fields_uses_real_project_and_form_filter_surfaces():
    user = object()
    project = ai_query.Entities.PROJECT(temporary=True)
    project.name = "Real Project"
    project.properties.hash._value = "real-project"
    project.kind = "project"
    form = TestEntities.get(
        "FORM",
        {"name": "Real Form", "hash": "real-form"},
    )
    form.form_type = "task"
    form.schema = [
        {
            "id": "input-amount",
            "type": "input",
            "input": "number",
            "title": "Amount",
        }
    ]
    model = TestEntities.get(
        "MODEL_TASK",
        {"name": "Real Model", "hash": "real-model"},
        project=project,
    )
    model.form = form
    project.properties.model_tasks._value = [model]
    for entity in (project, model, form):
        entity.allowed = lambda _action, user=None: True

    schema = ai_query.describe_filter_fields(project, user)
    fields = {
        (field["source"]["hash"], field["field"]): field
        for field in schema["fields"]
    }

    assert ("hash:real-project", "completed") in fields
    assert fields[("hash:real-project", "categories")]["comparators"] == [
        "contains",
        "contains_any",
    ]
    assert ("hash:real-project", "model") in fields
    assert fields[("hash:real-project", "model")]["allowed_values"][0]["hash"] == (
        "hash:real-model"
    )
    assert fields[("hash:real-project", "form")]["allowed_values"][0]["hash"] == (
        "hash:real-form"
    )
    assert fields[("hash:real-form", "input-amount")]["type"] == "number"


@pytest.mark.unit
def test_compile_filter_definitions_normalizes_dates_numbers_and_booleans(monkeypatch):
    user = object()
    project, _model, form, _hidden_form = _workspace_filter_fixture()
    monkeypatch.setattr(
        contract.dates,
        "user_timezone",
        lambda _user=None: UTC,
    )

    definitions = ai_query.compile_filter_definitions(
        project,
        [
            {"field": "completed", "comparator": "is_false", "values": []},
            {
                "field": "due_date",
                "comparator": "lte",
                "values": ["2026-07-31"],
            },
            {
                "source_id": f"hash:{form.hash}",
                "field": "input-total",
                "comparator": "gt",
                "values": ["100.25"],
            },
            {
                "source_id": form.hash,
                "field": "select-status",
                "comparator": "in",
                "values": ["Paid"],
            },
        ],
        user,
    )

    assert [definition.field for definition in definitions] == [
        "completed",
        "due_date",
        "form",
        "input-total",
        "select-status",
    ]
    assert definitions[0].comparator == Comparator.IS_FALSE
    assert definitions[0].value is None
    expected_end = datetime.combine(
        datetime(2026, 7, 31).date(),
        time.max,
        tzinfo=UTC,
    ).timestamp()
    assert definitions[1].comparator == Comparator.LESS_EQUAL
    assert definitions[1].value == expected_end
    assert definitions[2].value == form.hash
    assert definitions[2].is_entity_valued is True
    assert definitions[3].field_type == FieldType.NUMBER
    assert definitions[3].value == 100.25
    assert definitions[4].value == ["paid"]


@pytest.mark.unit
def test_compile_filter_definitions_rejects_unknown_fields_comparators_and_values(
    monkeypatch,
):
    user = object()
    project, model, form, _hidden_form = _workspace_filter_fixture()

    with pytest.raises(exceptions.ValidationError, match="unavailable field"):
        ai_query.compile_filter_definitions(
            project,
            [{"field": "imaginary", "comparator": "eq", "values": ["x"]}],
            user,
        )

    with pytest.raises(
        exceptions.ValidationError,
        match=rf"input-total.*hash:{form.hash}",
    ):
        ai_query.compile_filter_definitions(
            project,
            [
                {
                    "source_id": "wrong-source",
                    "field": "input-total",
                    "comparator": "gt",
                    "values": ["100"],
                }
            ],
            user,
        )

    with pytest.raises(exceptions.ValidationError, match="not valid for name"):
        ai_query.compile_filter_definitions(
            project,
            [{"field": "name", "comparator": "not_in", "values": ["x"]}],
            user,
        )

    unrelated = _Entity("model", "other-model", "Other")
    monkeypatch.setattr(
        contract.cache, "get_details_by_hash",
        lambda hashes: {unrelated.hash: {"id": unrelated.urlsafe_key}} if unrelated.hash in hashes else {},
    )
    monkeypatch.setattr(
        ai_query.Entities, "fetch",
        lambda *keys, request: [unrelated] if unrelated.key in keys else [],
    )
    selected = ai_query.compile_filter_definitions(
        project, [{"field": "model", "comparator": "eq", "values": [model.hash]}], user,
    )
    assert selected[0].value == model.hash
    with pytest.raises(exceptions.ValidationError, match="not valid for model"):
        ai_query.compile_filter_definitions(
            project,
            [
                {
                    "field": "model",
                    "comparator": "eq",
                    "values": [unrelated.hash],
                }
            ],
            user,
        )


@pytest.mark.unit
def test_query_workspace_filter_uses_shared_cache_and_permission_filters_results(
    monkeypatch,
):
    user = object()
    project, _model, _form, _hidden_form = _workspace_filter_fixture()
    visible = _Entity(
        "task",
        "visible-task",
        "Visible",
        modified=datetime(2026, 7, 10, tzinfo=UTC),
    )
    older = _Entity(
        "task",
        "older-task",
        "Older",
        modified=datetime(2026, 7, 1, tzinfo=UTC),
    )
    hidden = _Entity(
        "task",
        "hidden-task",
        "Hidden",
        allowed=False,
        modified=datetime(2026, 7, 12, tzinfo=UTC),
    )
    inactive = _Entity(
        "task",
        "inactive-task",
        "Inactive",
        active=False,
        modified=datetime(2026, 7, 11, tzinfo=UTC),
    )
    calls = {}

    class FakeFilterCache:
        def __init__(self, parent, user=None):
            calls["init"] = (parent, user)
            self.cache_key = f"filter:{parent.hash}:all"

        def update(self, queue=True):
            calls["update"] = queue

        def query(self, entity_filter):
            calls["definitions"] = entity_filter.definitions
            return [hidden, older, inactive, visible]

    monkeypatch.setattr(ai_query, "FilterCache", FakeFilterCache)
    visible.page = SimpleNamespace()
    monkeypatch.setattr(ai_query.Entities, "TASK", _Entity)
    monkeypatch.setattr(
        ai_query.Entities,
        "fetch",
        lambda *entities, request: calls.update(
            fetch=(entities, request)
        ) or list(entities),
    )

    result = ai_query.query_workspace_filter(
        project,
        [{"field": "name", "comparator": "substring", "values": ["task"]}],
        user,
        limit=1,
    )

    assert calls["init"] == (project, user)
    assert calls["update"] is False
    assert calls["definitions"][0].field == "name"
    assert result["matched"] == 2
    assert result["returned"] == 1
    assert result["truncated"] is True
    assert result["results"] == [
        {"kind": "task", "hash": "hash:visible-task", "name": "Visible"}
    ]
    assert visible.to_ai_users == [user]
    assert hidden.to_ai_users == []
    assert inactive.to_ai_users == []
    assert calls["fetch"][1].depth is FetchDepth.NESTED
    assert (
        calls["fetch"][1].reason
        is FetchReason.AI_FILTER_RESULT_SERIALIZATION
    )

    with_inactive = ai_query.query_workspace_filter(
        project,
        [{"field": "name", "comparator": "substring", "values": ["task"]}],
        user,
        limit=10,
        sort="name_asc",
        include_inactive=True,
    )

    assert with_inactive["matched"] == 3
    assert with_inactive["returned"] == 3
    assert with_inactive["truncated"] is False
    assert [item["name"] for item in with_inactive["results"]] == [
        "Inactive",
        "Older",
        "Visible",
    ]
    assert hidden.to_ai_users == []


@pytest.mark.unit
def test_query_workspace_filter_reports_bounded_row_serialization_errors():
    user = object()
    good = _Entity("task", "good-task", "Good")
    broken = []
    for index in range(ai_query.MAX_SERIALIZATION_ERRORS + 2):
        item = _Entity("task", f"broken-{index}", f"Broken {index}")
        item.to_ai = lambda _user: (_ for _ in ()).throw(
            exceptions.PropertyError("legacy relation")
        )
        broken.append(item)

    serialized, errors = ai_query._serialize_results([good, *broken], user)

    assert serialized == [
        {"kind": "task", "hash": "hash:good-task", "name": "Good"}
    ]
    # Repeated attached Form schemas are hoisted once into top-level schemas.
    form_schema = [{"id": "f1", "type": "input", "title": "Field"}]
    row_a = _Entity("page", "page-a", "Page A")
    row_b = _Entity("page", "page-b", "Page B")
    row_a.to_ai = lambda _user: {
        "hash": "hash:page-a",
        "Form": {"hash": "hash:form-shared", "form_name": "Shared", "schema": form_schema},
    }
    row_b.to_ai = lambda _user: {
        "hash": "hash:page-b",
        "Form": {"hash": "hash:form-shared", "form_name": "Shared", "schema": form_schema},
    }
    hoisted_schemas = {}
    hoisted_rows, hoisted_errors = ai_query._serialize_results([row_a, row_b], user, schemas=hoisted_schemas)
    assert hoisted_errors == []
    assert hoisted_schemas == {"hash:form-shared": form_schema}
    assert all("schema" not in row["Form"] for row in hoisted_rows)
    assert len(errors) == ai_query.MAX_SERIALIZATION_ERRORS + 1
    assert all(
        error["code"] == "unrepresentable_result"
        for error in errors[:-1]
    )
    assert errors[-1] == {
        "code": "additional_unrepresentable_results",
        "count": 2,
        "message": "Additional matching records could not be represented.",
    }


@pytest.mark.unit
def test_filter_tool_handlers_load_viewable_parents_and_return_validation_errors(
    monkeypatch,
):
    user = object()
    project, _model, _form, _hidden_form = _workspace_filter_fixture()
    wrong_kind = _Entity("task", "wrong-kind", "Wrong Kind")
    monkeypatch.setattr(
        workspace_filter.Entities,
        "fetch_one",
        lambda identifier, **_kwargs: {
            project.hash: project,
            wrong_kind.hash: wrong_kind,
        }.get(identifier),
    )
    monkeypatch.setattr(
        workspace_filter,
        "describe_filter_fields",
        lambda parent, current_user: {"parent": parent.hash, "user": current_user},
    )
    query_calls = []

    def query_workspace_filter(parent, conditions, current_user, **options):
        query_calls.append((parent, conditions, current_user, options))
        return {"results": []}

    monkeypatch.setattr(
        workspace_filter,
        "query_workspace_filter",
        query_workspace_filter,
    )

    schema_result = workspace_filter.execute_get_filter_schema(
        {"id": project.hash},
        user,
    )
    assert schema_result == {
        "parent": project.hash,
        "user": user,
    }
    assert workspace_filter.execute_query_workspace_filter(
        {
            "id": project.hash,
            "conditions": [
                {"field": "name", "comparator": "substring", "values": ["tax"]}
            ],
            "limit": 7,
            "sort": "name_asc",
            "include_inactive": True,
        },
        user,
    ) == {"results": []}
    assert query_calls == [
        (
            project,
            [{"field": "name", "comparator": "substring", "values": ["tax"]}],
            user,
            {"limit": 7, "sort": "name_asc", "include_inactive": True},
        )
    ]

    monkeypatch.setattr(
        workspace_filter,
        "query_workspace_filter",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            exceptions.ValidationError("bad condition")
        ),
    )
    assert workspace_filter.execute_query_workspace_filter(
        {"id": project.hash, "conditions": []},
        user,
    ) == {"error": "bad condition"}
    assert workspace_filter.execute_get_filter_schema({}, user) == {
        "error": "id is required"
    }
    assert workspace_filter.execute_get_filter_schema(
        {"id": "missing"}, user
    ) == {"error": "Project or category not found"}
    assert workspace_filter.execute_get_filter_schema(
        {"id": wrong_kind.hash}, user
    ) == {"error": "Project or category not found"}

    project._allowed = False
    denied_result = workspace_filter.execute_get_filter_schema(
        {"id": project.hash},
        user,
    )
    assert denied_result == {
        "error": "Access denied"
    }


@pytest.mark.unit
def test_filter_tools_are_registered_for_ask():
    assert (
        ai_functions.DECLARATIONS["get_filter_schema"]
        is workspace_filter.GET_FILTER_SCHEMA
    )
    assert (
        ai_functions.DECLARATIONS["query_workspace_filter"]
        is workspace_filter.QUERY_WORKSPACE_FILTER
    )
    assert (
        ai_functions.HANDLERS["get_filter_schema"]
        is workspace_filter.execute_get_filter_schema
    )
    assert (
        ai_functions.HANDLERS["query_workspace_filter"]
        is workspace_filter.execute_query_workspace_filter
    )
    assert "get_filter_schema" in planner.REPORT_READ_TOOLS
    assert "query_workspace_filter" in planner.REPORT_READ_TOOLS


@pytest.mark.unit
def test_stage_filter_reuses_catalogued_model_without_fetching_it_again(monkeypatch):
    project, model, _, _ = _workspace_filter_fixture()
    lookups = []
    monkeypatch.setattr(contract.cache, "get_details_by_hash", lambda hashes: {
        model.hash: {"id": model.urlsafe_key}
    })

    def fetch(*keys, request):
        lookups.append(keys)
        return [model]

    monkeypatch.setattr(contract.Entities, "fetch", fetch)
    payload = {"version": 1, "conditions": [
        {"source_id": project.hash, "field": "model", "comparator": "eq", "values": [model.hash]},
        {"source_id": project.hash, "field": "completed", "comparator": "is_true", "values": []},
    ]}
    compiled = contract.compile_filter_contract(project, payload, object())
    assert not lookups
    assert compiled.contract == payload
    assert compiled.related == (project, model)


@pytest.mark.unit
def test_saved_filter_condition_description_uses_details_and_readable_comparator():
    from lagniappe.core.definitions import Comparator
    from lagniappe.core.tools.filters.ai_query import (
        _describe_saved_filter_conditions,
        _saved_filter_fallback_name,
    )

    text_field = SimpleNamespace(filter_label="Short Text")
    bool_field = SimpleNamespace(filter_label="Checkbox")
    cond_text = SimpleNamespace(
        field=text_field,
        comparator=Comparator.SUBSTRING,
        details={
            "field": text_field,
            "type": "string",
            "text": "contains",
            "status": "SUBSTRING",
            "value": "old",
        },
    )
    cond_bool = SimpleNamespace(
        field=bool_field,
        comparator=Comparator.IS_TRUE,
        details={
            "field": bool_field,
            "type": "boolean",
            "text": "is true",
            "status": "IS_TRUE",
            "value": None,
        },
    )
    saved = SimpleNamespace(conditions=[cond_text, cond_bool])

    described = _describe_saved_filter_conditions(saved)  # type: ignore[arg-type]
    assert described == [
        {"field": "Short Text", "comparator": "contains", "display": "old"},
        {"field": "Checkbox", "comparator": "is", "display": "True"},
    ]
    assert (
        _saved_filter_fallback_name(described, "Wave 1")
        == "Short Text contains old & Checkbox is True"
    )

    form_field = SimpleNamespace(filter_label="Form")
    cond_dict_or = SimpleNamespace(
        field=form_field,
        comparator=Comparator.EQUALS,
        details={
            "field": form_field,
            "type": "entity",
            "text": "is",
            "status": "EQUALS",
            "or": [{"name": "All Field Types (Page)", "kind": "form"}],
        },
    )
    assert _describe_saved_filter_conditions(
        SimpleNamespace(conditions=[cond_dict_or])  # type: ignore[arg-type]
    ) == [{"field": "Form", "comparator": "is", "display": "All Field Types (Page)"}]


@pytest.mark.unit
def test_query_workspace_filter_cursor_pagination_and_include_document(monkeypatch):
    user = SimpleNamespace(hash="viewer-12345")
    project, _model, _form, _hidden_form = _workspace_filter_fixture()
    items = [
        _Entity(
            "page",
            f"page-{idx}",
            f"Page {idx}",
            modified=datetime(2026, 7, 1 + idx, tzinfo=UTC),
        )
        for idx in range(3)
    ]
    for item in items:
        item.to_ai = lambda _user, include_document=True, item=item: {
            "kind": "page",
            "hash": f"hash:{item.hash}",
            "name": item.name,
            **(
                {"page_document": "Long body", "document_images": [{"id": "img-1"}]}
                if include_document
                else {}
            ),
        }

    class FakeFilterCache:
        def __init__(self, parent, user=None):
            pass

        def update(self, queue=True):
            pass

        def query(self, entity_filter):
            return list(items)

    monkeypatch.setattr(ai_query, "FilterCache", FakeFilterCache)

    first = ai_query.query_workspace_filter(
        project,
        [{"field": "name", "comparator": "substring", "values": ["Page"]}],
        user,
        limit=2,
        sort="name_asc",
        include_document=False,
    )
    assert first["matched"] == 3
    assert first["returned"] == 2
    assert first["has_more"] is True
    assert first["truncated"] is True
    assert isinstance(first["next_cursor"], str)
    assert [row["hash"] for row in first["results"]] == ["hash:page-0", "hash:page-1"]
    assert all("page_document" not in row and "document_images" not in row for row in first["results"])

    second = ai_query.query_workspace_filter(
        project,
        [{"field": "name", "comparator": "substring", "values": ["Page"]}],
        user,
        limit=2,
        sort="name_asc",
        include_document=False,
        cursor=first["next_cursor"],
    )
    assert second["matched"] == 3
    assert second["returned"] == 1
    assert second["has_more"] is False
    assert second["truncated"] is False
    assert second["next_cursor"] is None
    assert [row["hash"] for row in second["results"]] == ["hash:page-2"]

    with pytest.raises(exceptions.ValidationError, match="Invalid filter cursor"):
        ai_query.query_workspace_filter(
            project,
            [{"field": "name", "comparator": "substring", "values": ["Page"]}],
            user,
            cursor="not-a-valid-cursor",
        )

    # Changing include_document or underlying modified timestamp invalidates the cursor.
    with pytest.raises(exceptions.ValidationError, match="stale"):
        ai_query.query_workspace_filter(
            project,
            [{"field": "name", "comparator": "substring", "values": ["Page"]}],
            user,
            limit=2,
            sort="name_asc",
            include_document=True,
            cursor=first["next_cursor"],
        )

    items[0].modified = datetime(2026, 8, 1, tzinfo=UTC)
    with pytest.raises(exceptions.ValidationError, match="stale"):
        ai_query.query_workspace_filter(
            project,
            [{"field": "name", "comparator": "substring", "values": ["Page"]}],
            user,
            limit=2,
            sort="name_asc",
            include_document=False,
            cursor=first["next_cursor"],
        )


@pytest.mark.unit
def test_workspace_filter_handlers_forward_cursor_and_include_document(monkeypatch):
    user = object()
    project, _model, _form, _hidden_form = _workspace_filter_fixture()
    monkeypatch.setattr(
        workspace_filter.Entities,
        "fetch_one",
        lambda identifier, **_kwargs: project if identifier == project.hash else None,
    )
    calls = []
    monkeypatch.setattr(
        workspace_filter,
        "query_workspace_filter",
        lambda parent, conditions, current_user, **options: calls.append(options) or {"results": []},
    )
    workspace_filter.execute_query_workspace_filter(
        {
            "id": project.hash,
            "conditions": [{"field": "name", "comparator": "substring", "values": ["x"]}],
            "cursor": "tok",
            "include_document": "false",
        },
        user,
    )
    assert calls == [
        {
            "limit": None,
            "sort": "modified_desc",
            "include_inactive": False,
            "cursor": "tok",
            "include_document": False,
        }
    ]

    saved_filter = SimpleNamespace(
        parent=project,
        allowed=lambda action, user=None: True,
    )
    saved_calls = []
    monkeypatch.setattr(workspace_filter, "resolve_saved_filter", lambda _id: saved_filter)
    monkeypatch.setattr(
        workspace_filter,
        "run_saved_filter",
        lambda sf, current_user, **options: saved_calls.append(options) or {"results": []},
    )
    workspace_filter.execute_run_saved_filter(
        {"id": "hash:sf1", "cursor": "tok2", "include_document": False},
        user,
    )
    assert saved_calls == [
        {
            "limit": None,
            "sort": "modified_desc",
            "include_inactive": False,
            "cursor": "tok2",
            "include_document": False,
        }
    ]


@pytest.mark.unit
def test_entity_to_ai_respects_include_document_flag(monkeypatch):
    from lagniappe.core.entities.page import Page

    user = SimpleNamespace(is_authenticated=True)
    doc_calls = []

    class FakeDocProp:
        id = "document"
        ai_key = "page_document"

        @property
        def ai_value(self):
            doc_calls.append("doc")
            return "Full document text"

    class FakeNameProp:
        id = "name"
        ai_key = "page_name"
        ai_value = "Sample Page"

    class FakeProps:
        def implementing(self, _mixin):
            return [FakeNameProp(), FakeDocProp()]

        def get(self, _name):
            return None

    page = Page.__new__(Page)
    monkeypatch.setattr(Page, "properties", property(lambda self: FakeProps()))
    monkeypatch.setattr(page, "allowed", lambda action, user=None: True)
    monkeypatch.setattr(page, "get_asset", lambda _name: None)
    monkeypatch.setattr(page, "is_public", False, raising=False)
    monkeypatch.setattr(Page, "url", property(lambda self: "/pages/sample"))
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.page_document.document_image_summaries",
        lambda _entity: doc_calls.append("images") or [{"id": "img-1"}],
    )

    omitted = page.to_ai(user, include_document=False)
    assert omitted["page_name"] == "Sample Page"
    assert "page_document" not in omitted
    assert "document_images" not in omitted
    assert doc_calls == []

    full = page.to_ai(user, include_document=True)
    assert full["page_document"] == "Full document text"
    assert full["document_images"] == [{"id": "img-1"}]
    assert doc_calls == ["doc", "images"]
