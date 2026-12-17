"""Unit tests for Project entity properties exercised via TestEntity harness.

Covers common mixins wired on ``Project`` in ``lagniappe/core/entities/project.py``:
Description, Document, IsPublic, and ``ProjectFilters`` (conditions,
``entity_fields`` from attached model tasks/forms, and task ``to_filter_index``).

``ProjectFilters`` and ``ModelTasks`` live in ``lagniappe/core/properties/project.py``.
Production ``ModelTasks`` loads from the database; these tests inject ``model_tasks``
through the test entity JSON (see ``005_project_properties.json``).

``ModelTaskProject`` and ``ModelTaskForm`` in ``properties/project.py`` are used on
ModelTask entities; they are not asserted here—see task / model-task test modules.

Out of scope for this file: ``public_id``, ``ai_generated``, ``save`` /
``index``, and the production ``database.get.model_tasks`` path
(covered elsewhere or in e2e).
"""

from datetime import datetime, UTC
from unittest.mock import patch

from google.cloud import datastore
import pytest

from lagniappe import CONFIG
from lagniappe.core.definitions import Action, Fetch, MutationEffectType, MutationOperation
from lagniappe.core.entities import Entities
from lagniappe.core.entities.model_task import ModelTask
from lagniappe.core.entities.project import Project
from lagniappe.core.mutations import plan_mutation

from testing.utility.test_entities import TestEntities, TestUser as UtilityTestUser


def test_model_task_reference_retains_project_without_loading_relations():
    project = Project(testing=True)
    project._key = datastore.Key("models", "link-project", project="test")
    project.db.update({"type": "project", "name": "Link Project", "hash": "link-project"})
    model = ModelTask(testing=True)
    model._key = datastore.Key("models", "link-model", parent=project.key)
    model.db.update({"type": "model", "name": "Link Model", "hash": "link-model", "project": project.key})

    details = model.reference_details
    assert details["id"] == model.urlsafe_key
    assert details["parent"] == {"id": project.urlsafe_key, "kind": "project"}
    assert not model.properties.project.is_set

    model.project = project
    assert model.reference_details["parent"]["id"] == project.urlsafe_key
    assert model.reference_details["parent"]["name"] == "Link Project"
    assert project.reference_details["id"] == project.urlsafe_key


@pytest.mark.unit
def test_project_description(get_test_entities):
    """Description strips markup while preserving text, case, and whitespace."""
    projects = get_test_entities()
    assert projects
    for project in projects:
        expected = project.test_spec["expected_description"]
        if "description" in project.test_spec:
            project.description = project.test_spec["description"]
        assert project.description == expected
        assert project.properties.description.filter_value == expected
        assert project.properties.description.sort_value is bool(expected)
        assert project.properties.description.cache_value == expected
        assert project.column("description").column_value == expected
        if expected is not None:
            assert project.to_filter_index()["description"] == expected
            assert project.to_cache["desc"] == expected
            assert project.to_ai()["description"] == expected


@pytest.mark.unit
def test_project_document(get_test_entities):
    """Test Document property with CacheMixin, FilterMixin, AIMixin.

    Document has special behavior:
    - filter_value is boolean (True if entity.assets has "document")
    - cache_value and ai_value use the document asset text
    - cache_key is "doc"
    - filter_key is "has_document"
    """
    projects = get_test_entities()
    assert projects
    for project in projects:
        document_text = project.test_spec.get("document")

        # FilterMixin - filter_value is boolean
        if document_text:
            assert project.to_filter_index()["has_document"] is True
            # CacheMixin
            assert project.to_cache.get("doc") == document_text
            # AIMixin
            assert project.to_ai()["project_document"] == document_text
        else:
            assert project.to_filter_index()["has_document"] is False


@pytest.mark.unit
def test_project_document_state_uses_markup_when_no_ydoc():
    """Project document state falls back to saved HTML when no YDoc snapshot exists."""
    project = Project(testing=True)
    project.modified = datetime(2026, 6, 30, tzinfo=UTC)
    project.allowed = lambda *_args, **_kwargs: True
    document = project.properties.document
    document._ydoc = None
    document._html = "<p>Readonly project document content marker</p>"

    state = project.state("project:document")

    assert state["ydoc"] is None
    assert state["markup"] == "<p>Readonly project document content marker</p>"


@pytest.mark.unit
def test_document_html_assignment_reads_back_text_and_clears():
    project = Project(testing=True)
    document = project.properties.document
    markup = "<p>Revised</p>"
    with patch.object(project, "save_asset", side_effect=[object(), None]) as save:
        document.html = markup
        assert document.html == markup
        save.assert_called_with(markup, "document", "html")

        document.html = None
        assert document.html is None
        save.assert_called_with(None, "document", "html")


@pytest.mark.unit
def test_document_computed_value_and_kind_reject_writes():
    document = Project(testing=True).properties.document
    for field in ("value", "kind"):
        with pytest.raises(AttributeError):
            setattr(document, field, "override")
    assert document.value is document
    assert document.kind == "project"


@pytest.mark.unit
def test_project_is_public(get_test_entities):
    """Test IsPublic property with FilterMixin.

    IsPublic has:
    - filter_value is boolean
    - filter_key is "is_public"
    - Value reads from entity.db["public"]
    """
    entities = get_test_entities()
    assert entities
    for project in entities:
        is_public = project.test_spec.get("public", False)

        # Set public in db if specified in test_spec
        if "public" in project.test_spec:
            project.db["public"] = is_public

        # property value
        assert project.properties.is_public.value == project.is_public == is_public

        # Filter index
        assert project.to_filter_index()["is_public"] is is_public


@pytest.mark.unit
def test_project_filters(get_test_entities, get_schema):
    """Test ProjectFilters produces filter conditions and tasks have correct filter values.

    ProjectFilters filter fields: Name, Categories, AssignedTo, DueDate,
    Completed, HasSignature, HasStatus.
    Plus AttachedModelTask and AttachedForm for each model_task.

    Tests both the project.filters.conditions structure and that tasks attached
    to the project produce correct filter_key/filter_value pairs.
    """
    entities = get_test_entities()
    projects = [e for e in entities if e.entity_kind == "project"]
    tasks = [e for e in entities if e.entity_kind == "task"]
    assert projects and tasks

    # set schema on model task forms
    for project in projects:
        project.name = project.test_spec.get("name")
        for model in project.model_tasks:
            if model.form:
                model.form.schema = get_schema(model.test_spec["form"]["schema"])

    model_tasks = {
        model.hash: model for project in projects for model in project.model_tasks
    }

    # set task properties and schemas on task forms
    for task in tasks:
        task.name = task.test_spec.get("name")
        if "model" in task.test_spec:
            task.properties.model._value = model_tasks.get(
                task.test_spec["model"]["hash"]
            )
        if "due_date" in task.test_spec:
            task.due_date = datetime.fromisoformat(task.test_spec["due_date"])
        if "completed" in task.test_spec:
            task.db["completed"] = task.test_spec["completed"]
        if task.form and "form" in task.test_spec:
            task.form.schema = get_schema(task.test_spec["form"]["schema"])

    for project in projects:
        # attach all tasks to this project
        for task in tasks:
            task.properties.project._value = project

        # verify project.filters.conditions structure
        conditions = project.filters.conditions
        assert [(c["field"], c.get("hash")) for c in conditions] == [
            ("name", None), ("description", None), ("page", None),
            ("categories", None), ("assigned_to", None), ("assigned_by", None),
            ("due_date", None), ("completed", None), ("completed_on", None),
            ("completed_by", None), ("has_signature", None), ("has_status", None),
            ("created", None), ("modified", None),
            *[tuple(item) for item in project.test_spec["expected_entity_fields"]],
        ]

        base_keys = {"field", "label", "kind", "icon"}
        entity_keys = base_keys | {"hash", "key"}
        for cond in conditions:
            assert cond.keys() in (base_keys, entity_keys), (
                f"Unexpected condition keys: {set(cond.keys())}"
            )

        # verify set_field_attributes modifications
        name_field = project.filters.fields["name"]
        assert name_field.filter_label == "Task Name"
        assert name_field.filter_kind == "task"

        signature_field = project.filters.fields["has_signature"]
        assert signature_field.filter_label == "Has Signature"
        assert signature_field.filter_kind == "task"

        status_field = project.filters.fields["has_status"]
        assert status_field.filter_label == "Has Status"
        assert status_field.filter_kind == "task"

        completed_field = project.filters.fields["completed"]
        assert completed_field.filter_label == "Completed"
        assert completed_field.filter_kind == "task"

        # verify model tasks in entity_fields (keyed by entity hash)
        for model in project.model_tasks:
            assert model.hash in project.filters.entity_fields
            model_field = project.filters.entity_fields[model.hash]
            assert model_field.filter_label == model.name

            if model.form:
                assert model.form.hash in project.filters.entity_fields
                form_field = project.filters.entity_fields[model.form.hash]
                assert form_field.filter_label == model.form.name

        # test filter values on tasks
        for task in tasks:
            task_index = task.to_filter_index()

            projected_fields = {
                "name", "categories", "assigned_to", "due_date", "completed",
                "has_signature", "has_status", "model", "form",
            }
            assert {key: value for key, value in task_index.items()
                    if key in projected_fields} == task.test_spec["expected_filter"]


@pytest.mark.unit
def test_project_filter_conditions_include_only_viewable_entity_fields(monkeypatch):
    viewer = UtilityTestUser(
        owner=False, permissions={"models": "VIEW", "forms": "VIEW"}
    )
    monkeypatch.setattr(CONFIG, "TEST_CURRENT_USER", viewer)

    project = Project(testing=True)
    project._key = datastore.Key("models", "filter-project", project="test")
    project.db.update(
        {"name": "Filter Project", "hash": "filter_project", "type": "project"}
    )

    visible_form = TestEntities.get(
        "FORM", {"name": "Visible Form", "hash": "visible_form"}
    )
    hidden_form = TestEntities.get(
        "FORM",
        {
            "name": "Hidden Form",
            "hash": "hidden_form",
            "restricted_to": ["restricted_group"],
        },
    )

    visible_model = ModelTask(testing=True)
    visible_model._key = datastore.Key("models", "visible-model", project="test")
    visible_model.db.update(
        {"name": "Visible Model", "hash": "visible_model", "type": "model"}
    )
    visible_model.project = project
    visible_model.form = visible_form

    hidden_model = ModelTask(testing=True)
    hidden_model._key = datastore.Key("models", "hidden-model", project="test")
    hidden_model.db.update(
        {"name": "Hidden Model", "hash": "hidden_model", "type": "model"}
    )
    hidden_model.project = project
    hidden_model.form = hidden_form

    project.properties.model_tasks._value = [visible_model, hidden_model]

    entity_hashes = {
        condition["hash"]
        for condition in project.filters.conditions
        if "hash" in condition
    }

    assert visible_model.hash in entity_hashes
    assert visible_form.hash in entity_hashes
    assert hidden_model.hash in entity_hashes
    assert hidden_form.hash not in entity_hashes


@pytest.mark.unit
def test_model_task_access_is_independent_of_attached_form_restrictions():
    viewer = UtilityTestUser(
        owner=False, permissions={"models": "VIEW", "forms": "VIEW"}
    )
    project = TestEntities.get(
        "PROJECT", {"name": "Restricted Form Project", "hash": "restricted_project"}
    )
    restricted_form = TestEntities.get(
        "FORM",
        {
            "name": "Restricted Form",
            "hash": "restricted_form",
            "restricted_to": ["restricted_group"],
        },
    )
    model = ModelTask(testing=True)
    model._key = datastore.Key("models", "restricted-model", project="test")
    model.db.update(
        {"name": "Restricted Model", "hash": "restricted_model", "type": "model"}
    )
    model.project = project
    model.form = restricted_form

    assert not restricted_form.allowed(Action.VIEW, user=viewer)
    assert model.allowed(Action.VIEW, user=viewer)
    assert not any(field.startswith("restricted_to") for field in model.to_cache)
    assert not model.allowed(
        Action.VIEW,
        user=UtilityTestUser(owner=False, permissions={"forms": "VIEW"}),
    )


@pytest.mark.unit
def test_model_tasks_load_attach_and_order_from_database():
    """ModelTasks lazy-loads project children, attaches parent, and orders appends."""
    project = Project(testing=True)
    project._key = "prj005a"
    project.db.update({"hash": "prj005a", "name": "Project"})
    model_one = ModelTask(testing=True)
    model_one._key = "mdl005a"
    model_one.db.update({"name": "One", "hash": "mdl005a", "type": "model"})
    model_two = ModelTask(testing=True)
    model_two._key = "mdl005b"
    model_two.db.update({"name": "Two", "hash": "mdl005b", "type": "model"})
    non_model = TestEntities.get("PAGE", {"name": "Not a model", "hash": "pg005a"})
    model_one.db["project"] = project.key

    with patch(
        "lagniappe.core.properties.project.database_get.model_tasks",
        return_value=["model-key", "page-key"],
    ) as get_model_tasks:
        def load_entities(*args, **kwargs):
            model_one.attach({project.key: project})
            return [model_one, non_model]

        with patch(
            "lagniappe.core.properties.project.Entities.fetch",
            side_effect=load_entities,
        ) as load:
            models = project.model_tasks

    get_model_tasks.assert_called_once_with(project)
    load.assert_called_once_with(
        "model-key", "page-key", project, request=Fetch.direct()
    )
    assert models == [model_one]
    assert model_one.project is project
    assert project.properties.model_tasks.value is models

    project.properties.model_tasks.add(model_two)

    assert project.model_tasks == [model_one, model_two]
    assert model_two.order == 2


@pytest.mark.unit
def test_project_update_sets_identity_and_description():
    """Project.update owns identity and description normalization."""
    project = Project(testing=True)

    project.update(
        {
            "name": "Updated Project",
            "description": "<p>Safe <strong>description</strong></p>",
        }
    )

    assert project.name == "Updated Project"
    assert project.description == "Safe  description"


@pytest.mark.unit
def test_model_task_entity_create_update_order_and_save_relations():
    """ModelTask.create/update/order/save remain focused on model-task relations."""
    project = Project(testing=True)
    project._key = datastore.Key("models", "prj005b", project="test")
    project.db.update({"hash": "prj005b", "name": "Project"})
    project.properties.model_tasks._value = []
    form = TestEntities.get("FORM", {"name": "Task Form", "hash": "frm005b"})
    created_db = {}

    with (
        patch(
            "lagniappe.core.entities.entity.database_utility.create_key",
            return_value=datastore.Key("models", "model005b", parent=project.key),
        ),
        patch("lagniappe.core.entities.entity.database_get.entity", return_value=None),
        patch(
            "lagniappe.core.entities.entity.database_utility.create_entity",
            return_value=created_db,
        ),
    ):
        model = ModelTask.create(
            project,
            {"name": "Inspection", "form": form},
        )

    assert model.kind == "model"
    assert model.project is project
    assert model.name == "Inspection"
    assert model.form is form
    assert project.model_tasks == [model]
    assert model.order == 1
    assert model.db["order"] == 1

    model.order = "4"
    model.update({"name": "Updated Inspection", "form": None})

    assert model.order == 4
    assert model.name == "Updated Inspection"
    assert model.form is None

    model.form = form
    with patch("lagniappe.core.entities.entity.Entities.save") as save:
        model.save()

    save.assert_called_once_with(model)

    model._key = "model-task-plan-key"
    plan = plan_mutation(MutationOperation.SAVE, model, registry=Entities)
    writes = {
        effect.entity.key: effect
        for effect in plan.effects
        if effect.effect is MutationEffectType.UPSERT
    }
    assert writes[model.key].property_mask is None
    assert writes[project.key].property_mask == ("modified",)
    assert writes[form.key].property_mask == ("modified",)


@pytest.mark.unit
def test_model_task_project_parent_details_and_attach():
    """ModelTaskProject resolves stored project keys for details/attach."""
    project = Project(testing=True)
    project._key = "prj005c"
    project._urlsafe_key = "project-url"
    project.db.update(
        {"hash": "prj005c", "name": "Parent Project", "type": "project"}
    )
    model = ModelTask(testing=True)
    model._key = "mdl005c"
    model._urlsafe_key = "model-url"
    model.db.update(
        {
            "hash": "mdl005c",
            "name": "Model Task",
            "project": project.key,
            "type": "model",
        }
    )

    model.properties.project.attach({project.key: project})

    assert model.project is project
    assert model.properties.project.details_key == "parent"
    assert model.details["parent"] == project.reference_details

    unlinked_model = ModelTask(testing=True)
    unlinked_model.properties.project.attach({project.key: project})

    assert unlinked_model.project is None


@pytest.mark.unit
def test_project_filters_entity_fields_does_not_mutate_project_or_model_db():
    """Reading project.properties.filters.entity_fields must be strictly side-effect-free."""
    project = Project(testing=True)
    project._key = datastore.Key("models", "prj005ro", project="test")
    project.db.update({"name": "Readonly Filters Project", "hash": "prj005ro", "type": "project"})

    form = TestEntities.get("FORM", {"name": "Stage Form", "hash": "frm005ro"})
    model = ModelTask(testing=True)
    model._key = datastore.Key("models", "mdl005ro", parent=project.key)
    model.db.update({"name": "Stage One", "hash": "mdl005ro", "type": "model"})
    model.properties.form._value = form
    project.properties.model_tasks._value = [model]

    before_project_db = dict(project.db)
    before_model_db = dict(model.db)
    cached_project_details = {"sentinel": "project"}
    cached_model_details = {"sentinel": "model"}
    project._details = cached_project_details
    model._details = cached_model_details

    entity_fields = project.properties.filters.entity_fields

    assert set(entity_fields) == {model.hash, form.hash}
    assert entity_fields[model.hash].filter_label == "Stage One"
    assert entity_fields[form.hash].filter_label == "Stage Form"
    assert dict(project.db) == before_project_db
    assert "model" not in project.db
    assert dict(model.db) == before_model_db
    assert "form" not in model.db
    assert project._details is cached_project_details
    assert model._details is cached_model_details
