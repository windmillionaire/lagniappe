"""
Unit tests for Ingress entity and Stage orchestrator.

Tests stage navigation, related-entity fields (project/category/model/form),
and stage finalization.

Full import execution (Ingress.save, production entity creation, and cache-backed
page lookup) is not covered here—see e2e import flows. Local import-row
orchestration is covered with faked entity creation.
Parent wiring uses production Ingress objects so fixture relation overrides do
not replace the behavior under test.
"""

import json
import pytest
from pathlib import Path
from datetime import datetime, UTC
from types import SimpleNamespace

import lagniappe.core.entities.ingress as ingress_module
import lagniappe.core.exceptions.unloaded_relations as unloaded_relations_module
import lagniappe.core.properties.file_ingress as file_ingress
import lagniappe.core.tools.ingress as ingress_service
from lagniappe.core.definitions import (
    Fetch,
    FileConsumerLimitError,
    IngressFormatError,
    IngressStage,
    LARGE_ASSET_BYTES,
)
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import PropertyError, ValidationError
from lagniappe.core.tools.files.validate import create_schema, process_csv
from lagniappe.core.tools.forms.drafts import validate_draft_schema
from lagniappe.core.properties.file_ingress import ProcessCSV, Stage

from testing.utility.test_entities import TestEntities


CSV_DIR = Path(__file__).parent.parent / "files"


@pytest.mark.unit
def test_ingress_rejects_oversized_csv_before_read():
    upload = SimpleNamespace(
        filename="oversized.csv",
        size=LARGE_ASSET_BYTES + 1,
        read=lambda: (_ for _ in ()).throw(
            AssertionError("oversized CSV must not be read")
        ),
    )

    with pytest.raises(
        FileConsumerLimitError,
        match=r"oversized\.csv is too large for CSV import",
    ):
        Entities.INGRESS.create(upload)


@pytest.fixture
def sample_csv_data():
    """Load and process sample CSV data."""
    csv_path = CSV_DIR / "sample_data.csv"
    text = csv_path.read_text()
    return process_csv(text)


@pytest.fixture
def ingress_entity(sample_csv_data):
    """Create a test ingress entity with processed CSV data."""
    test_spec = {
        "hash": "ingress001",
        "name": "Test Import",
        "kind": "ingress",
    }
    ingress = TestEntities.get("INGRESS", test_spec)
    ingress.db["ingress_format"] = 1
    ingress.get_process("workflow").update(
        {
            "current": "PROCESS_CSV",
            "highest_completed": "PROCESS_CSV",
            "configuration_revision": 1,
            "process_csv": {
                "delimiter": sample_csv_data["delimiter"],
                "columns": sample_csv_data["columns"],
                "row_count": sample_csv_data["row_count"],
                "column_count": sample_csv_data["column_count"],
                "complete": True,
            },
        }
    )
    ingress.get_process("execution").update(
        {"status": "idle", "cursor": 0, "total_rows": 2}
    )
    ingress.db["rows"] = sample_csv_data["rows"]
    return ingress


def make_raw_ingress(name="Test Import", entity_type=None):
    """Create a production Ingress instance with no datastore key side effects."""
    ingress = Entities.INGRESS(testing=True)
    ingress.db.update(
        {
            "type": "ingress",
            "hash": f"{name.lower().replace(' ', '_')}_hash",
            "name": name,
            "active": True,
            "requires": ["site"],
            "ingress_format": 1,
        }
    )
    ingress.get_process("workflow").update(
        {
            "current": "PROCESS_CSV",
            "highest_completed": "PROCESS_CSV",
            "configuration_revision": 1,
            "process_csv": {"complete": True},
        }
    )
    ingress.get_process("execution").update(
        {"status": "idle", "cursor": 0, "total_rows": 0}
    )
    if entity_type:
        ingress.properties.choose_type.entity_type = entity_type
    return ingress


def set_ingress_csv_payload(ingress, csv_data):
    ingress.properties.process_csv.columns = csv_data["columns"]
    ingress.properties.process_csv.row_count = csv_data["row_count"]
    ingress.properties.process_csv.column_count = csv_data["column_count"]
    ingress.properties.process_csv.delimiter = csv_data["delimiter"]
    ingress.properties.rows._asset = csv_data["rows"]


def test_stage_returns_property(ingress_entity):
    """ingress.stage returns the Stage orchestrator; name matches Enum member name."""
    stage = ingress_entity.stage

    assert isinstance(stage, Stage)
    assert stage.name == "PROCESS_CSV"
    assert ingress_entity.get_process("workflow")["current"] == "PROCESS_CSV"


def test_stage_set_enum(ingress_entity):
    """Setting stage via IngressStage enum updates db and Stage.name."""
    ingress_entity.properties.stage.value = IngressStage.CHOOSE_TYPE

    assert ingress_entity.stage.name == "CHOOSE_TYPE"
    assert ingress_entity.get_process("workflow")["current"] == "CHOOSE_TYPE"


def test_stage_set_string(ingress_entity):
    """Setting stage with uppercase string key."""
    ingress_entity.properties.stage.value = "CHOOSE_FORM"

    assert ingress_entity.stage.name == "CHOOSE_FORM"
    assert ingress_entity.get_process("workflow")["current"] == "CHOOSE_FORM"


def test_stage_set_invalid_raises(ingress_entity):
    """Invalid stage value raises."""
    with pytest.raises(ValueError, match="Invalid stage"):
        ingress_entity.properties.stage.value = 12345


def test_stage_default():
    """Unversioned ingress rows are rejected instead of guessed."""
    test_spec = {"hash": "ingress002", "name": "New Import", "kind": "ingress"}
    ingress = TestEntities.get("INGRESS", test_spec)
    ingress.db.pop("ingress_format", None)
    ingress.processes.clear()

    with pytest.raises(IngressFormatError, match="unsupported ingress format"):
        _ = ingress.stage.name


def test_back_moves_to_prior_stage(ingress_entity):
    """Stage.back() moves to previous stage (returns None; check db)."""
    ingress_entity.properties.stage.value = IngressStage.CHOOSE_TYPE

    result = ingress_entity.properties.stage.back()

    assert result is None
    assert ingress_entity.get_process("workflow")["current"] == "PROCESS_CSV"
    assert ingress_entity.stage.name == "PROCESS_CSV"


def test_back_at_first_stage_noop(ingress_entity):
    """Stage.back() at first stage returns None and leaves stage unchanged."""
    ingress_entity.properties.stage.value = IngressStage.PROCESS_CSV

    result = ingress_entity.properties.stage.back()

    assert result is None
    assert ingress_entity.get_process("workflow")["current"] == "PROCESS_CSV"


def test_next_advances_after_finalize(ingress_entity):
    """Stage.next() finalizes current stage and advances (returns None; check db)."""
    ingress_entity.properties.stage.value = IngressStage.CHOOSE_TYPE
    ingress_entity.properties.choose_type.entity_type = "page"

    result = ingress_entity.properties.stage.next()

    assert result is None
    assert ingress_entity.get_process("workflow")["current"] == "CHOOSE_PARENT"
    assert ingress_entity.stage.name == "CHOOSE_PARENT"


def test_stage_status(ingress_entity):
    """properties.stage.status(stage) returns the ProcessProperty for that stage."""
    status = ingress_entity.properties.stage.status(IngressStage.PROCESS_CSV)

    assert isinstance(status, ProcessCSV)
    assert status.section_id == "process_csv"


def test_choose_type_update_via_current_stage_property(ingress_entity):
    """Update current stage data through choose_type.update (Stage has no update)."""
    ingress_entity.properties.stage.value = IngressStage.CHOOSE_TYPE
    form_data = {"entity-type": "page"}

    ingress_entity.properties.choose_type.update(form_data)

    assert ingress_entity.properties.choose_type.entity_type == "page"


@pytest.mark.unit
def test_import_wizard_story_restarts_downstream_choices_when_entity_type_changes(
    ingress_entity,
):
    ingress_entity.properties.choose_type.entity_type = "page"
    ingress_entity.properties.choose_parent.section = {
        "parent-choice": "existing-parent",
        "parent-id": "category-key",
    }
    ingress_entity.properties.choose_form.section = {
        "form-choice": "existing-form",
        "form-id": "form-key",
    }
    ingress_entity.properties.assign_columns.section = {"col-name": "name"}
    ingress_entity.properties.verify_import.section = {"index-to": "name"}
    ingress_entity.properties.importing.section = {"complete": True}
    ingress_entity.properties.completed.section = {"complete": True}

    ingress_entity.properties.choose_type.update({"entity-type": "page"})

    assert ingress_entity.properties.choose_parent.parent_choice == "existing-parent"
    assert ingress_entity.properties.choose_form.form_id == "form-key"
    assert ingress_entity.properties.assign_columns.section == {"col-name": "name"}

    ingress_entity.properties.choose_type.update({"entity-type": "task"})

    assert ingress_entity.properties.choose_type.entity_type == "task"
    assert ingress_entity.properties.choose_parent.section == {}
    assert ingress_entity.properties.choose_form.section == {}
    assert ingress_entity.properties.assign_columns.section == {}
    assert ingress_entity.properties.verify_import.section == {}
    assert ingress_entity.properties.importing.section == {}
    assert ingress_entity.properties.completed.section == {}


@pytest.mark.unit
@pytest.mark.parametrize("form_type", ["page", "task"])
@pytest.mark.parametrize("inferred_type", ["string", "number", "categorical"])
def test_generated_import_schema_preserves_reserved_page_fields(form_type, inferred_type):
    columns = {
        "c-name": {"id": "c-name", "label": "Name", "type": inferred_type},
        "c-description": {"id": "c-description", "label": "Description", "type": inferred_type},
    }
    rows = [{"c-name": "007", "c-description": "First line\nSecond line"}]
    schema, _ = create_schema(columns, rows, form_type=form_type)
    assert validate_draft_schema(schema, form_type) == schema
    if form_type == "page":
        assert schema == [
            {"title": "Name", "id": "name", "type": "input", "input": "text"},
            {"title": "Description", "id": "description", "type": "textarea"},
        ]
    else:
        assert len(schema) == 1
        assert schema[0]["title"] == "Description"
        assert schema[0]["id"] not in {"name", "description"}


@pytest.mark.unit
def test_import_wizard_story_builds_or_selects_the_submission_form(
    sample_csv_data, monkeypatch
):
    created_form = TestEntities.get(
        "FORM", {"hash": "created_form", "name": "Created Form"}
    )
    existing_form = TestEntities.get(
        "FORM", {"hash": "existing_form", "name": "Existing Form"}
    )
    old_form = TestEntities.get("FORM", {"hash": "old_form", "name": "Old Form"})
    category = TestEntities.get(
        "CATEGORY", {"hash": "category_form_parent", "name": "People"}
    )
    created_forms = []
    loaded_forms = []

    class FormFactory:
        def __call__(self, form_id):
            loaded_forms.append(form_id)
            return existing_form

        def create(self, data):
            created_forms.append(data)
            created_form.form_type = data["form-type"]
            created_form.set_schema(data["schema"])
            return created_form

    monkeypatch.setattr(file_ingress.Entities, "FORM", FormFactory())

    page_ingress = make_raw_ingress("People Import", "page")
    page_ingress.category = category
    set_ingress_csv_payload(page_ingress, sample_csv_data)
    page_ingress.properties.choose_form.update(
        {
            "form-choice": "use-columns",
            "form-name": "People Import Form",
            "set-default-form": "on",
        }
    )

    page_ingress.properties.choose_form.process()

    assert len(created_forms) == 1
    assert created_forms[0]["name"] == "People Import Form"
    assert created_forms[0]["form-type"] == "page"
    assert any(field["title"] == "email" for field in created_forms[0]["schema"])
    assert page_ingress.form is created_form
    assert category.form is created_form
    assert any(field["title"] == "email" for field in created_form.schema)
    assert page_ingress.properties.choose_form.separator is None

    task_ingress = make_raw_ingress("Task Import", "task")
    task_ingress.form = old_form
    cleared = []
    task_ingress.clear_form_stages = lambda: cleared.append(True)
    task_ingress.properties.choose_form.update(
        {
            "form-choice": "existing-form",
            "form-id": "existing_form",
        }
    )

    task_ingress.properties.choose_form.process()

    assert loaded_forms == ["existing_form"]
    assert task_ingress.form is existing_form
    assert cleared == [True]


def test_related_entities_project():
    """Setting project establishes parent for project-only import target."""
    project = TestEntities.get("PROJECT", {"hash": "proj001", "name": "Test Project"})
    ingress = make_raw_ingress()

    ingress.parent = project

    assert ingress.project == project
    assert ingress.parent is project
    assert ingress.db["project"] == project.key
    assert ingress.form is None


def test_related_entities_category_and_form():
    """Selecting a category inherits its form and persists both relation keys."""
    form = TestEntities.get("FORM", {"hash": "form002", "name": "Test Form"})
    category = TestEntities.get("CATEGORY", {"hash": "cat001", "name": "Test Category"})
    category.properties.form._value = form
    ingress = make_raw_ingress()

    ingress.parent = category

    assert ingress.category == category
    assert ingress.form == form
    assert ingress.parent is category
    assert ingress.db["category"] == category.key
    assert ingress.db["form"] == form.key


def test_related_entities_model_project_form():
    """Selecting a model inherits its project/form; clearing removes all wiring."""
    form = TestEntities.get("FORM", {"hash": "form003", "name": "Test Form"})
    project = TestEntities.get("PROJECT", {"hash": "proj002", "name": "Test Project"})
    model = TestEntities.get(
        "MODEL_TASK",
        {"hash": "model001", "name": "Test Model", "project": "proj002"},
        project=project,
    )
    model.properties.form._value = form
    ingress = make_raw_ingress()

    ingress.parent = model

    assert ingress.model == model
    assert ingress.project == project
    assert ingress.form == form
    assert ingress.parent is model
    assert ingress.db["model"] == model.key
    assert ingress.db["project"] == project.key
    assert ingress.db["form"] == form.key

    ingress.parent = None
    assert ingress.parent is None
    assert all(ingress.db.get(key) is None for key in ("model", "project", "category", "form"))


@pytest.mark.unit
def test_related_entity_setter_rejects_values_without_key():
    ingress = make_raw_ingress("Invalid Relation", "page")

    with pytest.raises(ValueError, match="Value must have a key"):
        ingress.category = SimpleNamespace()


def test_finalize_sets_choose_type_complete(ingress_entity):
    """Stage.finalize() runs finalize path on current stage ProcessProperty."""
    ingress_entity.properties.stage.value = IngressStage.CHOOSE_TYPE
    ingress_entity.properties.choose_type.entity_type = "page"

    ingress_entity.properties.stage.finalize()

    assert ingress_entity.properties.choose_type.complete is True


def test_stage_clear():
    """clear() on a ProcessProperty resets section-backed fields."""
    test_spec = {"hash": "ingress_clear", "name": "Import", "kind": "ingress"}
    ingress = TestEntities.get("INGRESS", test_spec)
    ingress.db["stage"] = "CHOOSE_TYPE"

    ingress.properties.choose_type.entity_type = "page"
    ingress.properties.choose_type.complete = True

    assert ingress.properties.choose_type.entity_type == "page"
    assert ingress.properties.choose_type.complete is True

    ingress.properties.choose_type.clear()

    assert ingress.properties.choose_type.entity_type is None
    assert ingress.properties.choose_type.complete is None


@pytest.mark.unit
def test_import_wizard_story_reports_stage_errors_without_advancing(
    ingress_entity, monkeypatch
):
    captured = []
    ingress_entity.properties.stage.value = IngressStage.PROCESS_CSV
    ingress_entity.mimetype = "application/pdf"
    ingress_entity.properties.choose_type.entity_type = "page"

    def capture_error(error, context=None):
        captured.append((str(error), context))

    monkeypatch.setattr(ingress_service.exceptions, "capture", capture_error)

    ingress_entity.properties.stage.next()

    assert ingress_entity.stage.name == "PROCESS_CSV"
    assert "CSV" in ingress_entity.properties.process_csv.error
    assert ingress_entity.properties.process_csv.complete is None
    assert ingress_entity.properties.choose_type.entity_type == "page"
    assert captured == []


@pytest.mark.unit
def test_import_wizard_story_parses_the_uploaded_csv_into_rows_and_columns(
    sample_csv_data,
):
    ingress = TestEntities.get(
        "INGRESS", {"hash": "ingress_csv_process", "name": "CSV Import"}
    )
    saved_assets = {}
    csv_text = (CSV_DIR / "sample_data.csv").read_text()
    ingress.mimetype = "text/csv"
    ingress.properties.text._asset = csv_text

    def save_asset(content, name, asset_type, visibility="private"):
        saved_assets[name] = {
            "content": content,
            "type": asset_type,
            "visibility": visibility,
        }
        return SimpleNamespace(get=lambda: content)

    ingress.save_asset = save_asset

    ingress.properties.process_csv.process()

    assert ingress.properties.process_csv.delimiter == ","
    assert ingress.properties.process_csv.row_count == 10
    assert ingress.properties.process_csv.column_count == 7
    assert ingress.properties.process_csv.columns == sample_csv_data["columns"]
    assert saved_assets == {
        "rows": {
            "content": sample_csv_data["rows"],
            "type": "json",
            "visibility": "private",
        }
    }


@pytest.mark.unit
def test_import_wizard_story_reuses_or_creates_the_parent_before_form_mapping(
    monkeypatch,
):
    category = TestEntities.get(
        "CATEGORY", {"hash": "new_category", "name": "New Category"}
    )
    project = TestEntities.get(
        "PROJECT", {"hash": "existing_project", "name": "Existing Project"}
    )
    model = TestEntities.get(
        "MODEL_TASK",
        {"hash": "new_model", "name": "Imported Tasks", "project": project.hash},
        project=project,
    )
    old_form = TestEntities.get("FORM", {"hash": "old_parent_form", "name": "Old"})
    new_form = TestEntities.get("FORM", {"hash": "new_parent_form", "name": "New"})
    form_category = TestEntities.get(
        "CATEGORY", {"hash": "form_category", "name": "Form Category"}
    )
    form_category.properties.form._value = new_form
    created_categories = []
    created_models = []

    monkeypatch.setattr(
        file_ingress.Entities,
        "CATEGORY",
        SimpleNamespace(
            create=lambda data: created_categories.append(data) or category
        ),
    )
    monkeypatch.setattr(
        file_ingress.Entities,
        "MODEL_TASK",
        SimpleNamespace(
            create=lambda parent, data: created_models.append((parent, data)) or model
        ),
    )
    loaded_parents = []

    def get_parent(parent_id, *, request):
        loaded_parents.append((parent_id, request))
        return project if parent_id == project.key else form_category

    monkeypatch.setattr(file_ingress.Entities, "fetch_one", get_parent)

    page_ingress = make_raw_ingress("Create Category Import", "page")
    page_ingress.properties.choose_parent.update(
        {
            "parent-choice": "create-parent",
            "parent-name": "New Category",
        }
    )
    page_ingress.properties.choose_parent.process()

    assert created_categories == [{"name": "New Category"}]
    assert page_ingress.category is category
    assert page_ingress.project is None
    assert page_ingress.model is None

    task_ingress = make_raw_ingress("Create Model Import", "task")
    task_ingress.properties.choose_parent.update(
        {
            "parent-choice": "existing-parent",
            "parent-id": project.key,
            "create-model": "on",
            "model-name": "Imported Tasks",
        }
    )
    task_ingress.properties.choose_parent.process()

    assert task_ingress.project is project
    assert task_ingress.model is model
    assert created_models == [(project, {"name": "Imported Tasks"})]
    assert loaded_parents == [(project.key, Fetch.direct())]

    reset_ingress = make_raw_ingress("Reset Form Import", "page")
    reset_ingress.form = old_form
    cleared = []
    reset_ingress.clear_form_stages = lambda: cleared.append(True)
    reset_ingress.properties.choose_parent.update(
        {
            "parent-choice": "existing-parent",
            "parent-id": form_category.key,
        }
    )
    reset_ingress.properties.choose_parent.process()

    assert reset_ingress.category is form_category
    assert reset_ingress.form is new_form
    assert cleared == [True]
    assert loaded_parents == [
        (project.key, Fetch.direct()),
        (form_category.key, Fetch.direct()),
    ]


@pytest.mark.unit
def test_import_wizard_existing_model_parent_loads_project_for_required(monkeypatch):
    project = TestEntities.get(
        "PROJECT", {"hash": "existing_model_project", "name": "Existing Project"}
    )
    form = TestEntities.get(
        "FORM", {"hash": "existing_model_form", "name": "Existing Form"}
    )
    model = TestEntities.get(
        "MODEL_TASK",
        {
            "hash": "existing_model_task",
            "name": "Existing Model",
            "project": project.hash,
        },
        project=project,
    )
    model.form = form
    loaded = []

    def get_parent(parent_id, *, request):
        loaded.append((parent_id, request))
        return model

    monkeypatch.setattr(file_ingress.Entities, "fetch_one", get_parent)

    ingress = make_raw_ingress("Existing Model Import", "task")
    ingress.properties.choose_parent.update(
        {
            "parent-choice": "existing-parent",
            "parent-id": model.key,
        }
    )

    ingress.properties.choose_parent.process()

    assert loaded == [(model.key, Fetch.direct())]
    assert ingress.model is model
    assert ingress.project is project
    assert ingress.form is form
    assert model.required == ["models", model.hash, project.hash]


@pytest.mark.unit
def test_model_task_required_reports_unloaded_project_relation(monkeypatch):
    monkeypatch.setattr(
        unloaded_relations_module.CONFIG,
        "STRICT_RELATION_LOADS",
        False,
    )
    model = Entities.MODEL_TASK(testing=True)
    model.db.update(
        {
            "type": "model",
            "hash": "model_missing_project",
            "name": "Missing Project",
            "project": "project_key",
        }
    )

    with pytest.raises(PropertyError, match="requires a loaded project relation"):
        _ = model.required

    with pytest.raises(PropertyError, match="requires a loaded project relation"):
        model.properties.requires.update()


@pytest.mark.unit
def test_import_wizard_story_maps_csv_columns_to_page_task_and_table_fields(
    get_schema,
):
    ingress = TestEntities.get(
        "INGRESS", {"hash": "ingress_assign_columns", "name": "Assign Columns"}
    )
    form = TestEntities.get(
        "FORM", {"hash": "assign_form", "name": "Assign Form"}
    )
    form.schema = get_schema("complex_types")
    ingress.form = form
    ingress.properties.choose_type.entity_type = "task"
    ingress.properties.process_csv.columns = {
        "col-name": {"label": "Name", "icon": "text", "type": "string"},
        "col-email": {"label": "Email", "icon": "email", "type": "string"},
        "col-due": {"label": "Due Date", "icon": "date", "type": "datetime"},
        "col-task-prefix": {
            "label": "Task Prefix",
            "icon": "text",
            "type": "string",
        },
        "col-task-name": {
            "label": "Task Name",
            "icon": "text",
            "type": "string",
        },
        "col-website": {"label": "Website", "icon": "link", "type": "string"},
        "col-ignore": {"label": "Ignore Me", "icon": "text", "type": "string"},
    }
    ingress.properties.assign_columns.update(
        {
            "col-name": "name",
            "col-email": "row-emailef34",
            "col-due": "due_date",
            "col-task-prefix": "task_name",
            "col-task-name": "task_name",
            "ignore-col-ignore": "on",
        }
    )

    assign = ingress.properties.assign_columns

    assert {
        "name",
        "task_name",
        "completed_on",
        "due_date",
        "row-emailef34",
    }.issubset(assign.fields)
    assert "signature-signop" not in assign.fields
    assert "html-instructqr" not in assign.fields
    assert assign.ignore("col-ignore") == "on"
    assert assign.guess_field("col-website")["id"] == "link-externalij"
    # A stored field can have a missing label. Other columns must still match.
    mapping = assign.mapping
    mapping.fields["name"]["label"] = None
    assert mapping.guess_field("col-website")["id"] == "link-externalij"
    assert assign.column_map == {
        "col-name": {
            **assign.fields["name"],
            "index": 0,
        },
        "col-email": {
            **assign.fields["row-emailef34"],
            "index": 1,
        },
        "col-due": {
            **assign.fields["due_date"],
            "index": 2,
        },
        "col-task-prefix": {
            **assign.fields["task_name"],
            "index": 3,
        },
        "col-task-name": {
            **assign.fields["task_name"],
            "index": 4,
        },
    }
    assert assign.field_map == {
        "name": ["col-name"],
        "task_name": ["col-task-prefix", "col-task-name"],
        "due_date": ["col-due"],
        "row-emailef34": ["col-email"],
    }
    assert assign.field("name")["description"] == "{ Name }"
    assert assign.field("task_name")["description"] == (
        "{ Task Prefix } { Task Name }"
    )
    assert assign.field("row-emailef34")["description"] == "{ Email }"


@pytest.mark.unit
def test_import_wizard_stale_form_field_mapping_is_ignored(get_schema):
    ingress = TestEntities.get(
        "INGRESS", {"hash": "ingress_stale_field", "name": "Stale Field"}
    )
    form = TestEntities.get(
        "FORM", {"hash": "stale_field_form", "name": "Stale Field Form"}
    )
    form.schema = get_schema("basic_inputs")
    ingress.form = form
    ingress.properties.choose_type.entity_type = "page"
    ingress.properties.process_csv.columns = {
        "col-name": {"label": "Name", "icon": "text", "type": "string"},
        "col-stale": {"label": "Old Notes", "icon": "text", "type": "string"},
    }
    ingress.properties.assign_columns.update(
        {
            "col-name": "name",
            "col-stale": "textarea-old-notes",
        }
    )

    assign = ingress.properties.assign_columns

    assert assign.field("textarea-old-notes") is None
    assert assign.column_map == {
        "col-name": {
            **assign.fields["name"],
            "index": 0,
        },
    }
    assert assign.field_map == {"name": ["col-name"]}


@pytest.mark.unit
def test_import_wizard_internal_link_fields_offer_fuzzy_import(get_schema):
    ingress = TestEntities.get(
        "INGRESS",
        {"hash": "ingress_internal_link_fuzzy", "name": "Internal Link Fuzzy"},
    )
    form = TestEntities.get(
        "FORM", {"hash": "internal_link_fuzzy_form", "name": "Links Form"}
    )
    form.schema = get_schema("submission_integration_links")
    ingress.form = form
    ingress.properties.choose_type.entity_type = "page"
    ingress.properties.process_csv.columns = {
        "col-top": {"label": "Top Link", "icon": "link", "type": "string"},
        "col-row": {"label": "Row Link", "icon": "link", "type": "string"},
    }
    ingress.properties.assign_columns.update(
        {
            "col-top": "top_link",
            "col-row": "row_rel",
        }
    )

    assign = ingress.properties.assign_columns
    verify = ingress.properties.verify_import
    verify.update(
        {
            "fuzzy-top_link": "on",
            "fuzzy-row_rel": "on",
        }
    )

    assert assign.fields["top_link"]["fuzzy_import"] is True
    assert assign.fields["row_rel"]["fuzzy_import"] is True
    assert verify.fuzzy_match("top_link") is True
    assert verify.fuzzy_match("row_rel") is True


@pytest.mark.unit
def test_task_import_story_chooses_page_lookup_fields_before_rows_are_imported(
    get_schema, monkeypatch
):
    ingress = TestEntities.get(
        "INGRESS", {"hash": "ingress_verify_import", "name": "Verify Import"}
    )
    task_form = TestEntities.get(
        "FORM", {"hash": "verify_task_form", "name": "Task Form"}
    )
    page_form = TestEntities.get(
        "FORM", {"hash": "verify_page_form", "name": "Page Form"}
    )
    task_form.schema = get_schema("basic_inputs")
    page_form.schema = get_schema("basic_inputs")
    ingress.form = task_form
    ingress.properties.choose_type.entity_type = "task"
    ingress.properties.process_csv.columns = {
        "col-name": {"label": "Name", "icon": "text", "type": "string"},
        "col-note": {"label": "Note", "icon": "text", "type": "string"},
        "col-count": {"label": "Count", "icon": "number", "type": "number"},
    }
    ingress.properties.assign_columns.update({"col-name": "name"})
    loaded_forms = []

    monkeypatch.setattr(
        file_ingress.Entities,
        "FORM",
        lambda form_id: loaded_forms.append(form_id) or page_form,
    )

    verify = ingress.properties.verify_import
    verify.process()

    assert verify.index_from == "name"
    assert verify.index_to == "name"
    assert verify.index_field_choice == "name"
    assert verify.fuzzy_page is True
    assert verify.index_from_field == {
        "id": "name",
        "label": "Name",
        "icon": "text",
        "kind": "file",
    }
    assert verify.index_to_field == {
        "id": "name",
        "label": "Name",
        "icon": "text",
        "kind": "page",
    }
    assert verify.file_options == [
        {
            "id": "name",
            "label": "Name",
            "icon": "text",
            "kind": "file",
        },
        {
            "id": "col-note",
            "label": "Note",
            "icon": "csv",
            "kind": "file",
        },
    ]

    verify.update(
        {
            "index-field-choice": "page-form",
            "page-form-id": page_form.key,
            "index-to": "input-textab12",
            "fuzzy-input-textab12": "on",
        }
    )

    assert verify.page_form is page_form
    assert loaded_forms == [page_form.key]
    assert {
        "id": "input-textab12",
        "label": "Text Field",
        "icon": "text",
        "kind": "form",
    } in verify.page_options
    assert verify.fuzzy_match("input-textab12") is True


@pytest.mark.unit
def test_importer_story_processes_page_rows_into_entities_and_results(monkeypatch):
    field = SimpleNamespace(
        label="Title",
        warnings=["trimmed"],
        errors=[ValidationError("Invalid title")],
    )
    verify = SimpleNamespace(
        field_map={"title": ["col-title"]},
        column_map={"col-name": {"id": "name"}},
        fuzzy_match=lambda field_id: False,
    )
    entity = SimpleNamespace(
        form=SimpleNamespace(fields={"title": field}),
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(
                columns={
                    "col-title": {"label": "Title"},
                    "col-name": {"label": "Name"},
                }
            ),
            rows=SimpleNamespace(
                asset=[
                    {"col-title": "Good", "col-name": "Ada"},
                    {"col-title": "Bad", "col-name": "Grace"},
                ]
            ),
            assign_columns=SimpleNamespace(
                field_map={"title": ["col-title"]},
                column_map={"col-name": {"id": "name"}},
            ),
            verify_import=verify,
            choose_type=SimpleNamespace(entity_type="page"),
            choose_form=SimpleNamespace(separator=","),
            results=SimpleNamespace(slots=[]),
        ),
    )
    entity.get_process = lambda process_id: {}

    def create_page(self, to_validate):
        if to_validate["title"] == "Bad":
            raise ValidationError("Bad title")
        return SimpleNamespace(
            details={"id": "page-1", "name": to_validate["name"]}
        )

    monkeypatch.setattr(
        ingress_service.IngressMutationPlanner,
        "_create_page",
        create_page,
    )

    imported = [
        ingress_service.IngressMutationPlanner(entity, row_index=index).plan(row).result
        for index, row in enumerate(entity.properties.rows.asset)
    ]

    assert json.loads(imported[0]["row"]) == {
        "Name": "Ada",
        "Title": "Good",
    }
    assert imported[0]["entity"] == {"id": "page-1", "name": "Ada"}
    assert imported[0]["warnings"] == ["trimmed"]
    assert imported[0]["errors"] == ["Invalid title"]
    assert imported[1]["errors"] == ["Bad title"]
    assert "entity" not in imported[1]


@pytest.mark.unit
def test_importer_rejects_entire_malformed_todo_row(monkeypatch):
    page = TestEntities.get("PAGE", {"hash": "todo_import_page", "name": "Target"})
    form = TestEntities.get("FORM", {"hash": "todo_import_form", "name": "Checklist"})
    form.form_type = "task"
    form.schema = [
        {"id": "input-note", "title": "Note", "type": "input", "input": "text"},
        {"id": "todo-work", "title": "Work", "type": "todo"},
    ]
    field_map = {"input-note": ["note"], "todo-work": ["work"]}
    entity = SimpleNamespace(
        form=form,
        model=None,
        project=None,
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(columns={
                "page": {"label": "Page"},
                "note": {"label": "Note"},
                "work": {"label": "Work"},
            }),
            assign_columns=SimpleNamespace(field_map=field_map, column_map={}),
            verify_import=SimpleNamespace(
                field_map=field_map,
                column_map={},
                index_from="page",
                index_to_field={"label": "Name"},
                fuzzy_page=False,
                fuzzy_match=lambda _field_id: False,
            ),
            choose_type=SimpleNamespace(entity_type="task"),
            choose_parent=SimpleNamespace(task_name="Imported checklist"),
        ),
    )
    created = []

    def create_task(data):
        task = TestEntities.get(
            "TASK",
            {"hash": f"todo_import_task_{len(created)}", "name": data["name"]},
            page=data["page"],
        )
        task.form = data["form"]
        created.append(task)
        return task

    monkeypatch.setattr(
        ingress_service.IngressMutationPlanner,
        "Entities",
        SimpleNamespace(PAGE=lambda _key: page, TASK=SimpleNamespace(create=create_task)),
    )
    monkeypatch.setattr(
        ingress_service.files,
        "find_page",
        lambda *_args, **_kwargs: {"id": page.key, "warnings": [], "errors": []},
    )
    invalid = ingress_service.IngressMutationPlanner(entity, row_index=0).plan({
        "page": "Target",
        "note": "This valid field must not create a partial task",
        "work": {"items": "not-a-list"},
    })

    assert invalid.entities == ()
    assert "entity" not in invalid.result
    assert "history" not in invalid.result
    assert any(
        "todo-work" in error and "items" in error and "list" in error
        for error in invalid.result["errors"]
    )
    assert "submission" not in created[0].db

    valid = ingress_service.IngressMutationPlanner(entity, row_index=1).plan({
        "page": "Target",
        "note": "Keep this row",
        "work": "  First step  ",
    })

    assert valid.entities == (created[1],)
    assert valid.result["entity"] == created[1].details
    assert not valid.result.get("errors")
    assert json.loads(created[1].db["submission"]) == {
        "input-note": "Keep this row",
        "todo-work": {"items": [{"text": "First step", "checked": False}]},
    }


@pytest.mark.unit
def test_importer_story_space_joins_entity_name_fallback(get_schema, monkeypatch):
    form = TestEntities.get("FORM", {"hash": "name_fallback_form", "name": "Form"})
    uncategorized = TestEntities.get(
        "CATEGORY",
        {"hash": "name_fallback_category", "name": "Uncategorized Pages"},
    )
    form.schema = get_schema("text_input_only")
    created_pages = []

    monkeypatch.setattr(
        Entities.CATEGORY,
        "get_uncategorized_pages",
        lambda: uncategorized,
    )

    def create_page(data):
        page = TestEntities.get(
            "PAGE", {"hash": "name_fallback_page", "name": "Original"}
        )
        page.update(data)
        created_pages.append(page)
        return page

    monkeypatch.setattr(
        file_ingress.Entities,
        "PAGE",
        SimpleNamespace(create=create_page),
    )

    entity = SimpleNamespace(form=form, parent=None)
    entity.get_process = lambda process_id: {}

    page = ingress_service.IngressMutationPlanner(entity)._create_page(
        {
            "name": ["Harold", "", None, "Heath"],
            "description": ["General", "Contractor"],
        }
    )

    assert page is created_pages[0]
    assert page.name == "Harold Heath"
    assert page.db["name"] == "Harold Heath"
    assert page.description == "General Contractor"
    assert page.db["description"] == "General Contractor"


@pytest.mark.unit
def test_importer_story_creates_tasks_for_matched_pages_and_records_history(
    monkeypatch,
):
    parsed_dates = {
        "2026-01-06": datetime(2026, 1, 6, tzinfo=UTC),
        "2026-01-10": datetime(2026, 1, 10, tzinfo=UTC),
    }
    page = SimpleNamespace(key="page-key", name="Target Page")
    project = SimpleNamespace(key="project-key")
    model = SimpleNamespace(key="model-key")
    form = SimpleNamespace(key="form-key")
    created_tasks = []
    page_queries = []

    class FakeHistory:
        def __init__(self, completed_on=None, name=None, description=None):
            self.completed_on = completed_on
            self.name = name
            self.description = description
            self.imported = []

        def import_submission(self, to_validate, process):
            self.imported.append((to_validate, process))

    class FakeTask:
        def __init__(self):
            self.page = page
            self.name = "Imported Task"
            self.description = "Imported description"
            self.due_date = None
            self.completed = False
            self.completed_on = None
            self.completed_by = None
            self.assigned_to = None
            self.model = model
            self.active = True
            self.histories = []
            self.imported = []
            self.related = []

        @property
        def new_history_created(self):
            return self.histories

        def create_history_entry(self, **overrides):
            history = FakeHistory(
                completed_on=overrides.get("completed_on"),
                name=overrides.get("name", self.name),
                description=overrides.get("description", self.description),
            )
            self.histories.append(history)
            return history

        def uncomplete(self):
            history = self.create_history_entry(completed_on=self.completed_on)
            history.imported = list(self.imported)
            self.completed = False
            self.completed_on = None
            self.completed_by = None
            self.assigned_to = None
            self.due_date = None
            self.imported = []

        def import_submission(self, to_validate, process):
            self.imported.append((to_validate, process))
            self.name = to_validate.get("name", self.name)
            self.description = to_validate.get("description", self.description)

    task = FakeTask()
    entity = SimpleNamespace(
        form=form,
        project=project,
        model=model,
        results=[],
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(columns={}),
            rows=SimpleNamespace(asset=[]),
            assign_columns=SimpleNamespace(
                field_map={
                    "task_name": ["task-name-prefix", "task-name"],
                    "completed_on": ["completed"],
                    "due_date": ["due"],
                }
            ),
            verify_import=SimpleNamespace(
                index_from="page-name",
                index_to_field={"label": "Name"},
                fuzzy_page=False,
                fuzzy_match=lambda field_id: False,
            ),
            choose_type=SimpleNamespace(entity_type="task"),
            choose_form=SimpleNamespace(separator=","),
            choose_parent=SimpleNamespace(task_name="Imported Task"),
            completed=SimpleNamespace(complete=None),
            results=SimpleNamespace(save=lambda: None),
        ),
    )
    entity.get_process = lambda process_id: {}

    monkeypatch.setattr(
        file_ingress.dates,
        "parse_imported_date_as_utc",
        lambda value: parsed_dates[value],
    )
    monkeypatch.setattr(file_ingress.Entities, "PAGE", lambda page_id: page)
    monkeypatch.setattr(
        file_ingress.Entities,
        "TASK",
        SimpleNamespace(
            create=lambda data: created_tasks.append(data) or task
        ),
    )

    def get_task_page(self, map_to_value, field_label, result):
        page_queries.append((map_to_value, field_label, result))
        return page.key

    monkeypatch.setattr(
        ingress_service.IngressMutationPlanner,
        "_get_task_page",
        get_task_page,
    )

    importing = ingress_service.IngressMutationPlanner(entity)
    result = {}
    returned_task = importing._create_task(
        {
            "page-name": "Target Page",
            "task-name-prefix": "Annual",
            "task-name": "Inspection",
            "completed": "2026-01-06",
            "due": "2026-01-10",
        },
        {
            "name": "Imported completion",
            "description": "Imported description",
        },
        result,
    )

    assert returned_task is task
    assert page_queries == [("Target Page", "Name", result)]
    assert created_tasks == [
        {
            "page": page,
            "form": form,
            "name": "Annual Inspection",
            "description": "Imported description",
            "model": model,
            "project": project,
        }
    ]
    assert task.name == "Annual Inspection"
    assert task.due_date == parsed_dates["2026-01-10"]
    assert task.completed is False
    assert task.completed_on is None
    assert len(task.histories) == 1
    assert task.histories[0].completed_on == parsed_dates["2026-01-06"]
    assert task.histories[0].name == "Imported completion"
    assert task.histories[0].description == "Imported description"
    assert task.histories[0].imported == [
        (
            {
                "name": "Imported completion",
                "description": "Imported description",
            },
            importing,
        )
    ]
    assert task.imported == []
    assert result == {}


@pytest.mark.unit
def test_task_import_creates_distinct_tasks_per_row_with_same_row_completion_history(
    monkeypatch,
):
    parsed_dates = {
        "2026-01-06": datetime(2026, 1, 6, tzinfo=UTC),
        "2026-01-10": datetime(2026, 1, 10, tzinfo=UTC),
    }
    model = SimpleNamespace(key="model-key")
    project = SimpleNamespace(key="project-key")
    form = SimpleNamespace(key="form-key")
    created_tasks = []

    class FakeHistory:
        def __init__(self, completed_on=None, name=None, description=None, form=None):
            self.completed_on = completed_on
            self.name = name
            self.description = description
            self.form = form
            self.imported = []

        def import_submission(self, to_validate, process):
            self.imported.append((to_validate, process))

    class FakeTask:
        def __init__(self, data, *, key=None):
            self.key = key
            self.page = data["page"]
            self.name = data["name"]
            self.description = data["description"]
            self.model = data["model"]
            self.project = data["project"]
            self.form = data["form"]
            self.completed = False
            self.completed_on = None
            self.completed_by = None
            self.assigned_to = None
            self.due_date = None
            self.histories = []
            self.imported = []
            self.related = []

        @property
        def new_history_created(self):
            return self.histories

        def create_history_entry(self, **overrides):
            history = FakeHistory(
                completed_on=overrides.get("completed_on"),
                name=overrides.get("name", self.name),
                description=overrides.get("description", self.description),
                form=overrides.get("form"),
            )
            self.histories.append(history)
            return history

        def uncomplete(self):
            history = self.create_history_entry(completed_on=self.completed_on)
            history.imported = list(self.imported)
            self.completed = False
            self.completed_on = None
            self.completed_by = None
            self.assigned_to = None
            self.due_date = None
            self.imported = []

        def import_submission(self, to_validate, process):
            self.imported.append((to_validate, process))

    page = SimpleNamespace(key="page-key", name="Target Page")
    task_data = {
        "page": page,
        "form": form,
        "name": "Imported Task",
        "description": "Imported description",
        "model": model,
        "project": project,
    }
    existing_task = FakeTask(task_data, key="existing-task-key")
    page._tasks = [existing_task]
    page._completed = []

    entity = SimpleNamespace(
        form=form,
        project=project,
        model=model,
        results=[],
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(columns={}),
            rows=SimpleNamespace(asset=[]),
            assign_columns=SimpleNamespace(
                field_map={"completed_on": ["completed-a", "completed-b"]}
            ),
            verify_import=SimpleNamespace(
                index_from="page-name",
                index_to_field={"label": "Name"},
                fuzzy_page=False,
                fuzzy_match=lambda field_id: False,
            ),
            choose_type=SimpleNamespace(entity_type="task"),
            choose_form=SimpleNamespace(separator=","),
            choose_parent=SimpleNamespace(task_name="Imported Task"),
            completed=SimpleNamespace(complete=None),
            results=SimpleNamespace(save=lambda: None),
        ),
    )
    entity.get_process = lambda process_id: {}

    monkeypatch.setattr(
        file_ingress.dates,
        "parse_imported_date_as_utc",
        lambda value: parsed_dates[value],
    )
    monkeypatch.setattr(file_ingress.Entities, "PAGE", lambda page_id: page)

    def create_task(data):
        created_tasks.append(FakeTask(data))
        return created_tasks[-1]

    monkeypatch.setattr(
        file_ingress.Entities,
        "TASK",
        SimpleNamespace(create=create_task),
    )
    page_queries = []
    monkeypatch.setattr(
        ingress_service.IngressMutationPlanner,
        "_get_task_page",
        lambda self, map_to_value, field_label, result: (
            page_queries.append((map_to_value, field_label)) or page.key
        ),
    )

    importing = ingress_service.IngressMutationPlanner(entity)
    result = {}
    rows = [
        {
            "page-name": "Target Page",
            "completed-a": "2026-01-06",
            "completed-b": "2026-01-10",
        }
        for _ in range(2)
    ]
    returned_tasks = [
        importing._create_task(
            row,
            {
                "name": "Imported completion",
                "description": "Imported description",
            },
            result,
        )
        for row in rows
    ]

    assert returned_tasks == created_tasks
    assert returned_tasks[0] is not returned_tasks[1]
    assert page_queries == [("Target Page", "Name"), ("Target Page", "Name")]
    assert existing_task.completed is False
    assert existing_task.histories == []
    assert existing_task.imported == []
    for task in returned_tasks:
        assert task.completed is True
        assert task.completed_on == parsed_dates["2026-01-10"]
        assert task.due_date is None
        assert len(task.histories) == 1
        assert task.histories[0].completed_on == parsed_dates["2026-01-06"]
        assert task.histories[0].imported == [
            (
                {
                    "name": "Imported completion",
                    "description": "Imported description",
                },
                importing,
            )
        ]
        assert task.imported == [
            (
                {
                    "name": "Imported completion",
                    "description": "Imported description",
                },
                importing,
            )
        ]
    assert importing.created_entities == returned_tasks
    assert result == {}


@pytest.mark.unit
def test_importer_records_older_completion_snapshot_text():
    form = SimpleNamespace(key="history-form")
    imported = []
    captured = []
    history = SimpleNamespace(
        import_submission=lambda values, process: imported.append((values, process))
    )
    task = SimpleNamespace(
        form=form,
        create_history_entry=lambda **overrides: captured.append(overrides) or history,
    )
    entity = SimpleNamespace(form=form, get_process=lambda _process_id: {})
    importing = ingress_service.IngressMutationPlanner(entity)
    completed_on = datetime(2025, 4, 3, tzinfo=UTC)
    values = {
        "name": "Historical inspection",
        "description": "Imported historical details",
    }

    assert importing._record_completed_history(task, completed_on, values) is history
    assert captured == [
        {
            "completed_on": completed_on,
            "files": [],
            "submission": None,
            "name": "Historical inspection",
            "description": "Imported historical details",
            "form": form,
        }
    ]
    assert imported == [(values, importing)]


@pytest.mark.unit
def test_importer_task_page_lookup_uses_shared_find_page(monkeypatch):
    calls = []
    entity = SimpleNamespace(
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(columns={}),
            rows=SimpleNamespace(asset=[]),
            assign_columns=SimpleNamespace(field_map={}),
            verify_import=SimpleNamespace(
                fuzzy_page=True,
                fuzzy_match=lambda field_id: False,
            ),
            choose_type=SimpleNamespace(entity_type="task"),
            choose_form=SimpleNamespace(separator=","),
            completed=SimpleNamespace(complete=None),
            results=SimpleNamespace(save=lambda: None),
        ),
        results=[],
    )
    entity.get_process = lambda process_id: {}

    def find_page(value, match_field_label="Name", fuzzy=False, error_label=None):
        calls.append((value, match_field_label, fuzzy, error_label))
        return {
            "id": "page-key",
            "warnings": ["Weak match for Name: 'Target Page'"],
            "errors": [],
        }

    monkeypatch.setattr(ingress_service.files, "find_page", find_page)

    importing = ingress_service.IngressMutationPlanner(entity)
    result = {}

    assert importing._get_task_page("Targt Page", "Name", result) == "page-key"
    assert calls == [("Targt Page", "Name", True, None)]
    assert result == {"warnings": ["Weak match for Name: 'Target Page'"]}


@pytest.mark.unit
def test_completed_ingress_shows_results():
    ingress = TestEntities.get(
        "INGRESS", {"hash": "ingress_completed", "name": "Completed Import"}
    )
    saved_assets = []
    rows = [{"col": "value"}]
    results = [{"row": "{\"Column\": \"value\"}"}]
    ingress.properties.rows._asset = rows

    def save_asset(content, name, asset_type, visibility="private"):
        saved_assets.append((content, name, asset_type, visibility))
        return SimpleNamespace(get=lambda: content)

    ingress.save_asset = save_asset
    ingress.properties.results.value = results
    ingress.get_process("execution")["cursor"] = len(results)

    ingress.properties.completed.process()

    assert ingress.properties.completed.complete is True
    assert ingress.properties.completed.results is results
    assert saved_assets == [(results, "results", "json", "private")]


@pytest.mark.unit
def test_results_asset_loads_stored_json_without_recursing():
    ingress = make_raw_ingress("Stored Results", "page")
    stored_results = [{"row": "{\"Name\": \"Ada\"}", "entity": {"name": "Ada"}}]
    calls = []

    def get_asset(name):
        calls.append(name)
        return SimpleNamespace(get=lambda: stored_results)

    ingress.get_asset = get_asset
    ingress.get_process("execution")["cursor"] = len(stored_results)

    assert ingress.results is stored_results
    assert ingress.properties.results.value is stored_results
    assert calls == ["results"]


@pytest.mark.unit
def test_ingress_results_remove_deleted_imported_entities():
    ingress = make_raw_ingress("Remove Results", "page")
    saved_assets = []
    results = [
        {"entity": {"id": "page-1", "name": "Ada"}},
        {"entity": {"id": "task-1", "name": "Follow Up"}},
        {"row": "{\"Name\": \"Bad\"}", "errors": ["Bad row"]},
    ]
    ingress.properties.results._asset = results
    ingress.get_process("execution")["cursor"] = len(results)

    def save_asset(content, name, asset_type, visibility="private"):
        saved_assets.append((list(content), name, asset_type, visibility))
        return SimpleNamespace(get=lambda: content)

    ingress.save_asset = save_asset

    assert ingress.remove_results_for_entities("page-1") == 1
    assert results == [
        {"entity": {"id": "task-1", "name": "Follow Up"}},
        {"row": "{\"Name\": \"Bad\"}", "errors": ["Bad row"]},
    ]
    assert saved_assets == [(list(results), "results", "json", "private")]


@pytest.mark.unit
def test_ingress_results_prune_missing_entities(monkeypatch):
    ingress = make_raw_ingress("Prune Results", "page")
    page = TestEntities.get("PAGE", {"hash": "page-1", "name": "Ada"})
    saved_assets = []
    results = [
        {"entity": {"id": "page-1", "name": "Ada"}},
        {"entity": {"id": "task-1", "name": "Follow Up"}},
        {"row": "{\"Name\": \"Bad\"}", "errors": ["Bad row"]},
    ]
    ingress.properties.results._asset = results
    ingress.get_process("execution")["cursor"] = len(results)
    ingress.save_asset = (
        lambda content, name, asset_type, visibility="private": saved_assets.append(
            (list(content), name, asset_type, visibility)
        )
        or SimpleNamespace(get=lambda: content)
    )

    monkeypatch.setattr(
        ingress_module.Entities,
        "fetch",
        lambda *ids, request: [page],
    )

    assert ingress.prune_missing_results() == 1
    assert results == [
        {"entity": {"id": "page-1", "name": "Ada"}},
        {"row": "{\"Name\": \"Bad\"}", "errors": ["Bad row"]},
    ]
    assert saved_assets == [(list(results), "results", "json", "private")]


@pytest.mark.unit
def test_ingress_delete_imported_entities_deletes_pages_and_tasks(monkeypatch):
    ingress = make_raw_ingress("Bulk Delete Results", "page")
    page = TestEntities.get("PAGE", {"hash": "page-1", "name": "Ada"})
    task = TestEntities.get("TASK", {"hash": "task-1", "name": "Follow Up"})
    form = TestEntities.get("FORM", {"hash": "form-1", "name": "Unrelated Form"})
    deleted = []
    results = [
        {"entity": {"id": "page-1", "name": "Ada"}},
        {"entity": {"id": "task-1", "name": "Follow Up"}},
        {"entity": {"id": "form-1", "name": "Unrelated Form", "kind": "form"}},
        {"row": "{\"Name\": \"Bad\"}", "errors": ["Bad row"]},
    ]
    ingress.properties.results._asset = results
    ingress.get_process("execution")["cursor"] = len(results)
    ingress.save_asset = lambda content, name, asset_type, visibility="private": (
        SimpleNamespace(get=lambda: content)
    )

    monkeypatch.setattr(
        ingress_module.Entities,
        "fetch",
        lambda *ids, request: [page, task, form],
    )
    monkeypatch.setattr(
        ingress_module.Entities,
        "delete",
        lambda *entities: deleted.extend(entities),
    )

    assert ingress.delete_imported_entities() == 2
    assert deleted == [page, task]
    assert results == [
        {"entity": {"id": "form-1", "name": "Unrelated Form", "kind": "form"}},
        {"row": "{\"Name\": \"Bad\"}", "errors": ["Bad row"]},
    ]


@pytest.mark.unit
def test_csv_import_uses_saved_separator_for_multiple_choices(get_schema):
    from lagniappe.core.tools.ingress import IngressMutationPlanner

    ingress = TestEntities.get("INGRESS", {"name": "Colors", "hash": "importcolors"})
    ingress.properties.choose_form.separator = "|"
    form = TestEntities.get("FORM", {"name": "Colors", "hash": "colorform"})
    form.schema = get_schema("select_only")
    page = TestEntities.get("PAGE", {"name": "Colors", "hash": "colorpage"})
    page.form = form

    page.import_submission({"select-ab12": ["Red|Blue"]}, IngressMutationPlanner(ingress))

    assert page.submission["select-ab12"] == ["red", "blue"]


@pytest.mark.unit
def test_importer_allows_unmapped_or_blank_external_url_field(monkeypatch):
    category = TestEntities.get("CATEGORY", {"hash": "movies_cat", "name": "Movies"})
    form = TestEntities.get("FORM", {"hash": "movies_form", "name": "Movies Form"})
    form.form_type = "page"
    form.schema = [
        {"id": "name", "title": "Title", "type": "input", "input": "text"},
        {"id": "input-year", "title": "Year", "type": "input", "input": "number"},
        {"id": "link-trailer", "title": "Trailer", "type": "link", "location": "out"},
    ]

    created_pages = []

    def create_page(data):
        page = TestEntities.get(
            "PAGE",
            {"hash": f"movie_page_{len(created_pages)}", "name": data.get("name", "")},
        )
        page.form = data["form"]
        page.model = data["model"]
        created_pages.append(page)
        return page

    monkeypatch.setattr(
        ingress_service.IngressMutationPlanner,
        "Entities",
        SimpleNamespace(PAGE=SimpleNamespace(create=create_page)),
    )
    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.external.get_link_attributes",
        lambda _url: {"name": "Movie Trailer"},
    )

    unmapped_field_map = {"name": ["title"], "input-year": ["year"]}
    unmapped_ingress = SimpleNamespace(
        form=form,
        parent=category,
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(
                columns={
                    "title": {"label": "Title"},
                    "year": {"label": "Year"},
                }
            ),
            choose_type=SimpleNamespace(entity_type="page"),
            choose_form=SimpleNamespace(separator=","),
            assign_columns=SimpleNamespace(field_map=unmapped_field_map, column_map={}),
            verify_import=SimpleNamespace(
                field_map=unmapped_field_map,
                column_map={},
                fuzzy_page=False,
                fuzzy_match=lambda _field_id: False,
            ),
        ),
    )

    unmapped_plan = ingress_service.IngressMutationPlanner(
        unmapped_ingress, row_index=0
    ).plan({"title": "Murder Party", "year": "2007"})

    assert unmapped_plan.entities == (created_pages[0],)
    assert not unmapped_plan.result.get("errors")
    assert created_pages[0].name == "Murder Party"
    assert json.loads(created_pages[0].db["submission"]) == {
        "name": "Murder Party",
        "input-year": 2007.0,
    }

    mapped_field_map = {
        "name": ["title"],
        "input-year": ["year"],
        "link-trailer": ["trailer"],
    }
    mapped_ingress = SimpleNamespace(
        form=form,
        parent=category,
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(
                columns={
                    "title": {"label": "Title"},
                    "year": {"label": "Year"},
                    "trailer": {"label": "Trailer"},
                }
            ),
            choose_type=SimpleNamespace(entity_type="page"),
            choose_form=SimpleNamespace(separator=","),
            assign_columns=SimpleNamespace(field_map=mapped_field_map, column_map={}),
            verify_import=SimpleNamespace(
                field_map=mapped_field_map,
                column_map={},
                fuzzy_page=False,
                fuzzy_match=lambda _field_id: False,
            ),
        ),
    )

    blank_url_plan = ingress_service.IngressMutationPlanner(
        mapped_ingress, row_index=1
    ).plan({"title": "Lake Mungo", "year": "2008", "trailer": "   "})
    assert not blank_url_plan.result.get("errors")
    assert "link-trailer" not in json.loads(created_pages[1].db["submission"])

    invalid_url_plan = ingress_service.IngressMutationPlanner(
        mapped_ingress, row_index=2
    ).plan({"title": "Bad Link Movie", "year": "2009", "trailer": "not-a-url"})
    assert invalid_url_plan.result["errors"] == [
        "Invalid URL value 'not-a-url' in column '(Trailer)'"
    ]


@pytest.mark.unit
def test_tsv_mimetype_detection_and_parsing_with_commas_in_cells():
    from io import BytesIO
    from lagniappe.core.tools.ai.constants import gemini_mimetype
    from lagniappe.core.tools.files.utility import determine_mimetype

    tsv_bytes = b"Name\tDescription\tNotes\nWidget A\tRed, blue, green\tLine 1, item 2\n"
    detected = determine_mimetype(BytesIO(tsv_bytes), "export.tsv", "text/plain", "utf-8")
    assert detected == "text/tab-separated-values"
    assert gemini_mimetype(detected) == "text/plain"

    tsv_entity = SimpleNamespace(
        mimetype="text/tab-separated-values",
        properties=SimpleNamespace(
            text=SimpleNamespace(asset=tsv_bytes.decode("utf-8")),
        ),
    )
    metadata, rows = ingress_service.IngressParser.parse_entity(tsv_entity)
    assert metadata["delimiter"] == "\t"
    assert metadata["row_count"] == 1
    assert metadata["column_count"] == 3
    labels = {col["label"]: col["id"] for col in metadata["columns"].values()}
    assert rows[0][labels["Name"]] == "Widget A"
    assert rows[0][labels["Description"]] == "Red, blue, green"

    bad_entity = SimpleNamespace(
        mimetype="text/plain",
        properties=SimpleNamespace(text=SimpleNamespace(asset="hello")),
    )
    with pytest.raises(ValidationError, match="File must be a CSV or TSV file."):
        ingress_service.IngressParser.parse_entity(bad_entity)


@pytest.mark.unit
def test_ingress_template_csv_headers_round_trip_through_mapping_guess_field():
    import csv
    import io
    from lagniappe.core.tools.ingress import (
        IngressMapping,
        render_template_csv,
        template_columns,
        template_filename,
    )

    page_form = TestEntities.get(
        "FORM",
        {
            "hash": "tpl_page_form",
            "name": "Equipment Inspection",
        },
    )
    page_form.form_type = "page"
    page_form.schema = [
        {"id": "input-code0001", "type": "input", "input": "text", "title": "Asset Code"},
        {
            "id": "select-tier001",
            "type": "select",
            "title": "Service Tier",
            "options": [{"value": "gold", "label": "Gold"}],
        },
        {
            "id": "table-parts001",
            "type": "table",
            "title": "Parts",
            "columns": [
                {"id": "row-part0001", "type": "input", "input": "text", "title": "Part"},
                {"id": "row-qty00001", "type": "input", "input": "number", "title": "Qty"},
            ],
        },
        {"id": "sig-sign00001", "type": "signature", "title": "Signature"},
        {"id": "html-note0001", "type": "html", "title": "Static Note"},
        {"id": "status-ok0001", "type": "status", "title": "Ready"},
    ]
    assert template_columns(page_form) == [
        "Name",
        "Description",
        "Document",
        "Asset Code",
        "Service Tier",
        "[Parts] Part",
        "[Parts] Qty",
    ]
    assert template_columns(None, entity_type="page") == ["Name", "Description", "Document"]
    assert template_filename("Equipment / Inspection!") == "equipment-inspection-import-template.csv"
    assert template_filename("   ") == "import-template.csv"

    # Verify generated headers parse cleanly and auto-match every field via guess_field.
    header_csv = render_template_csv(page_form)
    parsed_headers = next(csv.reader(io.StringIO(header_csv)))
    assert parsed_headers == template_columns(page_form)
    sample_csv = header_csv + "Chiller 1,Main unit,# Notes,CH-1,Gold,Belt,2\r\n"
    parsed = process_csv(sample_csv)
    ingress = SimpleNamespace(
        form=page_form,
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(columns=parsed["columns"]),
            choose_type=SimpleNamespace(entity_type="page"),
            assign_columns=SimpleNamespace(section={}),
            verify_import=SimpleNamespace(section={}),
        ),
    )
    mapping = IngressMapping(ingress)
    guessed_ids = [
        mapping.guess_field(col_id)["id"]
        for col_id in parsed["columns"]
    ]
    assert guessed_ids == [
        "name",
        "description",
        "document",
        "input-code0001",
        "select-tier001",
        "row-part0001",
        "row-qty00001",
    ]

    # Verify create_schema skips Document column on page imports so it binds to the Page Document.
    inferred_schema, _sep = create_schema(parsed["columns"], parsed["rows"], form_type="page")
    assert all(item["title"].lower() != "document" for item in inferred_schema)

    task_form = TestEntities.get(
        "FORM",
        {
            "hash": "tpl_task_form",
            "name": "Quarterly Check",
        },
    )
    task_form.form_type = "task"
    task_form.schema = [
        {"id": "input-meter001", "type": "input", "input": "number", "title": "Meter"},
        {"id": "sig-sign00002", "type": "signature", "title": "Inspector Sig"},
        {"id": "html-info0002", "type": "html", "title": "Info"},
        {"id": "status-st0002", "type": "status", "title": "Status"},
    ]
    assert template_columns(task_form) == [
        "Name",
        "Task Name",
        "Due Date",
        "Completed On",
        "Meter",
    ]
    task_csv = render_template_csv(task_form) + "Chiller 1,Q1 Check,2026-04-01,2026-04-02,412\r\n"
    task_parsed = process_csv(task_csv)
    task_ingress = SimpleNamespace(
        form=task_form,
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(columns=task_parsed["columns"]),
            choose_type=SimpleNamespace(entity_type="task"),
            assign_columns=SimpleNamespace(section={}),
            verify_import=SimpleNamespace(section={}),
        ),
    )
    task_mapping = IngressMapping(task_ingress)
    assert [
        task_mapping.guess_field(col_id)["id"] for col_id in task_parsed["columns"]
    ] == ["name", "task_name", "due_date", "completed_on", "input-meter001"]


@pytest.mark.unit
def test_page_import_seeds_sanitized_collaborative_document_from_mapped_column(monkeypatch):
    form = TestEntities.get(
        "FORM",
        {
            "hash": "doc_import_form",
            "name": "Notes Form",
        },
    )
    form.form_type = "page"
    form.schema = [
        {"id": "input-tag0001", "type": "input", "input": "text", "title": "Tag"},
    ]
    category = TestEntities.get("CATEGORY", {"hash": "doc_cat", "name": "Knowledge"})
    saved_docs: list[tuple[str, str]] = []
    created_pages = []

    def create_page(data):
        page = TestEntities.get(
            "PAGE", {"hash": f"doc_page_{len(created_pages)}", "name": "Original"}
        )
        page.form = data["form"]
        page.model = data["model"]
        monkeypatch.setattr(
            page.properties.document,
            "save",
            lambda *, html=None, ydoc=None, _p=page, **_kw: saved_docs.append((_p.hash, str(html or ""))),
        )
        created_pages.append(page)
        return page

    monkeypatch.setattr(
        ingress_service.IngressMutationPlanner,
        "Entities",
        SimpleNamespace(PAGE=SimpleNamespace(create=create_page)),
    )

    column_map = {
        "col_name": {"id": "name", "label": "Page Name", "kind": "page", "icon": "text"},
        "col_doc_1": {"id": "document", "label": "Body", "kind": "page", "icon": "document"},
        "col_doc_2": {"id": "document", "label": "Extra", "kind": "page", "icon": "document"},
        "col_tag": {"id": "input-tag0001", "label": "Tag", "kind": "form", "icon": "text"},
    }
    field_map = {
        "name": ["col_name"],
        "document": ["col_doc_1", "col_doc_2"],
        "input-tag0001": ["col_tag"],
    }
    ingress = SimpleNamespace(
        form=form,
        parent=category,
        properties=SimpleNamespace(
            process_csv=SimpleNamespace(
                columns={
                    "col_name": {"label": "Name"},
                    "col_doc_1": {"label": "Body"},
                    "col_doc_2": {"label": "Extra"},
                    "col_tag": {"label": "Tag"},
                }
            ),
            choose_type=SimpleNamespace(entity_type="page"),
            choose_form=SimpleNamespace(separator=","),
            assign_columns=SimpleNamespace(field_map=field_map, column_map=column_map),
            verify_import=SimpleNamespace(
                field_map=field_map,
                column_map=column_map,
                fuzzy_page=False,
                fuzzy_match=lambda _field_id: False,
            ),
        ),
    )

    plan = ingress_service.IngressMutationPlanner(ingress, row_index=0).plan(
        {
            "col_name": "Runbook A",
            "col_doc_1": "## Overview\n\n> [!TIP]\n> Check valves.\n\n<script>alert(1)</script>",
            "col_doc_2": "- Step 1\n- Step 2",
            "col_tag": "ops",
        }
    )
    assert not plan.result.get("errors")
    assert len(saved_docs) == 1
    page_hash, saved_html = saved_docs[0]
    assert page_hash == "doc_page_0"
    assert "<h2>Overview</h2>" in saved_html
    assert 'data-callout="tip"' in saved_html
    assert "<li>Step 1</li>" in saved_html
    assert "<script>" not in saved_html and "alert(1)" not in saved_html

    # Script-only or blank document cells must not persist an empty document asset.
    blank_plan = ingress_service.IngressMutationPlanner(ingress, row_index=1).plan(
        {
            "col_name": "Runbook B",
            "col_doc_1": "<script>alert(2)</script>",
            "col_doc_2": "   ",
            "col_tag": "ops",
        }
    )
    assert not blank_plan.result.get("errors")
    assert len(saved_docs) == 1


@pytest.mark.unit
def test_import_validation_for_checkbox_bookmark_todo_table_and_textarea():
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.properties import form_checkbox, form_links, form_todo
    from lagniappe.core.tools.ingress import planner as ingress_planner

    page_row = DatastoreEntity(key=Key("instances", "p-import", project="test-project"))
    page_row.update(type="page", name="Import Page")
    page = Entities.PAGE(page_row)

    checkbox = form_checkbox.Checkbox({"id": "c1", "label": "Done"}, entity=page)
    for falsy in ("false", "0", "no"):
        checkbox.validate_import(falsy)
        assert checkbox.value is False
    for truthy in ("true", "yes"):
        checkbox.validate_import(truthy)
        assert checkbox.value is True

    bookmark = form_links.Bookmark({"id": "b1", "label": "Site"}, entity=page)
    bookmark.validate_import("https://example.com/docs")
    assert bookmark.value == {
        "url": "https://example.com/docs",
        "title": "https://example.com/docs",
    }

    todo = form_todo.TodoList({"id": "td1", "label": "Steps"}, entity=page)
    todo.validate_import("[x] Draft spec; [ ] Review\n[X] Ship")
    assert todo.value == {
        "items": [
            {"checked": True, "text": "Draft spec"},
            {"checked": False, "text": "Review"},
            {"checked": True, "text": "Ship"},
        ]
    }

    # Table ingress retains rows when an optional sub-column is unmapped,
    # and Textarea merges multiple source columns cleanly.
    form_row = DatastoreEntity(key=Key("models", "form-ing", project="test-project"))
    form_row.update(
        type="form",
        name="Import Form",
        schema=[
            {
                "id": "tbl",
                "type": "table",
                "label": "Items",
                "columns": [
                    {"id": "col_a", "type": "input", "input": "text", "label": "Item"},
                    {"id": "col_b", "type": "input", "input": "text", "label": "Note"},
                ],
            },
            {"id": "notes", "type": "textarea", "label": "Notes"},
        ],
    )
    form = Entities.FORM(form_row)
    ingress_stub = SimpleNamespace(
        form=form,
        properties=SimpleNamespace(
            verify_import=SimpleNamespace(
                field_map={"col_a": ["c1", "c2"], "col_b": [], "notes": ["n1", "n2"]},
                column_map={},
            ),
            assign_columns=SimpleNamespace(field_map={}, column_map={}),
            choose_type=SimpleNamespace(entity_type="page"),
        ),
    )
    planner = ingress_planner.IngressMutationPlanner(ingress_stub, row_index=0)
    result: dict[str, object] = {}
    values = planner._get_to_validate(
        {"c1": "Widget", "c2": "Gadget", "n1": "Hello", "n2": "World"},
        result,
    )
    assert values["tbl"] == [[["Widget"], None], [["Gadget"], None]]
    assert values["notes"] == "Hello World"
    assert not result.get("warnings")


@pytest.mark.unit
def test_choose_form_existing_form_persists_separator_for_planner_multiselect():
    from lagniappe.core.definitions import INGRESS_FORMAT_VERSION
    from lagniappe.core.tools.ingress import IngressMutationPlanner, IngressService

    TestEntities.initialize(Entities)
    form = TestEntities.get("FORM", {"name": "Tagged Assets"})
    form.form_type = "page"
    form.schema = [
        {"id": "name", "type": "input", "input": "text", "title": "Name"},
        {
            "id": "tags",
            "type": "select",
            "title": "Tags",
            "multiple": True,
            "options": [
                {"value": "alpha_one", "label": "Alpha, One"},
                {"value": "beta", "label": "Beta"},
                {"value": "single_combo", "label": "Alpha, One; Beta"},
            ],
        },
    ]

    def _make_ingress(separator_value: str):
        ingress = TestEntities.get(
            "INGRESS",
            {"hash": f"ing-sep-{separator_value}", "name": "assets.csv", "kind": "ingress"},
        )
        ingress.db["ingress_format"] = INGRESS_FORMAT_VERSION
        ingress.get_process("workflow").update(
            {
                "current": IngressStage.CHOOSE_FORM.name,
                "highest_completed": IngressStage.CHOOSE_PARENT.name,
                "configuration_revision": 1,
                "process_csv": {
                    "columns": {
                        "c1": {"label": "Name", "type": "string"},
                        "c2": {"label": "Tags", "type": "string"},
                    }
                },
                "choose_type": {"entity-type": "page"},
                "choose_parent": {"parent-choice": "existing-parent"},
            }
        )
        ingress.get_process("execution").update(
            {"status": "idle", "cursor": 0, "total_rows": 1}
        )
        ingress.properties.form._value = form
        service = IngressService(ingress)
        service.update_stage(
            IngressStage.CHOOSE_FORM,
            {
                "form-choice": "existing-form",
                "form-id": "existing-form-key",
                "separator": separator_value,
            },
            save=False,
        )
        return ingress

    semi_ingress = _make_ingress(";")
    assert semi_ingress.properties.choose_form.separator == ";"
    semi_planner = IngressMutationPlanner(semi_ingress, row_index=0)
    assert semi_planner.separator == ";"
    page_semi = TestEntities.get("PAGE", {"name": "Pump 1"})
    page_semi.properties.form._value = form
    page_semi.import_submission({"tags": ["Alpha, One; Beta"]}, semi_planner)
    assert page_semi.properties.submission.fields["tags"].value == ["alpha_one", "beta"]

    none_ingress = _make_ingress("__none__")
    assert none_ingress.properties.choose_form.separator == "__none__"
    none_planner = IngressMutationPlanner(none_ingress, row_index=0)
    page_none = TestEntities.get("PAGE", {"name": "Pump 2"})
    page_none.properties.form._value = form
    page_none.import_submission({"tags": ["Alpha, One; Beta"]}, none_planner)
    assert page_none.properties.submission.fields["tags"].value == ["single_combo"]


@pytest.mark.unit
def test_select_page_form_sets_page_form_index_choice(monkeypatch):
    from lagniappe.core.definitions import INGRESS_FORMAT_VERSION
    from lagniappe.core.tools.ingress import IngressService

    TestEntities.initialize(Entities)
    ingress = TestEntities.get(
        "INGRESS",
        {"hash": "ing-verify-form", "name": "tasks.csv", "kind": "ingress"},
    )
    ingress.db["ingress_format"] = INGRESS_FORMAT_VERSION
    ingress.get_process("workflow").update(
        {
            "current": IngressStage.VERIFY_IMPORT.name,
            "highest_completed": IngressStage.ASSIGN_COLUMNS.name,
            "configuration_revision": 1,
            "process_csv": {"columns": {}},
            "choose_type": {"entity-type": "task"},
            "verify_import": {},
        }
    )
    ingress.get_process("execution").update(
        {"status": "idle", "cursor": 0, "total_rows": 1}
    )
    service = IngressService(ingress)
    monkeypatch.setattr(service, "save", lambda *_args: None)

    service.select_page_form("page-form-123")
    assert ingress.properties.verify_import.page_form_id == "page-form-123"
    assert ingress.properties.verify_import.index_field_choice == "page-form"

    service.select_page_form("name")
    assert ingress.properties.verify_import.page_form_id is None
    assert ingress.properties.verify_import.index_field_choice == "name"
    assert ingress.properties.verify_import.index_to == "name"
