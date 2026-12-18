"""``SubmissionProperty`` and input edge cases (``004e_submission_behavior.json``).

Not ``Form`` entity lifecycle (``Form.update`` / ``Form.save``); uses attached forms
only to load schemas for submission fields.
"""

import json
from types import SimpleNamespace

import pytest

from lagniappe.core.mixins import SearchMixin
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.properties.form_table import Table
from lagniappe.core.properties.base_submission import SubmissionProperty
from testing.utility.test_entities import TestEntities
from testing.utility.mock_submission import WebFormSubmission


class _BooleanSearchField(SearchMixin):
    label = "Flag"
    value = True


class _BlankSearchField(SearchMixin):
    label = "Empty"
    value = ""


class _ScalarSearchSubmission(SubmissionProperty):
    @property
    def fields(self):
        return {"flag": _BooleanSearchField()}


class _BlankSearchSubmission(SubmissionProperty):
    @property
    def fields(self):
        return {"empty": _BlankSearchField()}


def _submission_page(schema_name, name="Submission behavior"):
    entity = TestEntities.get(
        "PAGE",
        {
            "name": name,
            "hash": name.lower().replace(" ", "_"),
            "form": {
                "name": f"{name} Form",
                "hash": f"{name.lower().replace(' ', '_')}_form",
                "schema": schema_name,
            },
        },
    )
    return entity


@pytest.mark.unit
def test_submission_db_value_omits_unset_number_field(get_test_entities, get_schema):
    """``SubmissionProperty.db_value`` drops keys whose ``db_value`` is ``None``."""
    for entity in get_test_entities():
        entity.form.schema = get_schema("submission_two_numbers")
        entity.form_submission(WebFormSubmission({"num_a": "1"}))
        assert entity.properties.submission.db_value == {"num_a": 1.0}


@pytest.mark.unit
def test_missing_stored_checkbox_is_unset_and_omitted(get_schema):
    entity = _submission_page("checkbox_only", "Missing checkbox")
    entity.form.schema = get_schema("checkbox_only")

    field = entity.properties.submission.fields["checkbox-ab12"]

    assert field.is_set is False
    assert field.value is None
    assert field.form_value is None
    assert field.filter_value is None
    assert field.db_value is None
    assert entity.properties.submission.db_value == {}


@pytest.mark.unit
def test_full_form_submit_missing_checkbox_persists_explicit_false(get_schema):
    entity = _submission_page("checkbox_only", "Unchecked checkbox")
    entity.form.schema = get_schema("checkbox_only")

    entity.form_submission(WebFormSubmission({}))

    saved = json.loads(entity.db["submission"])
    field = entity.properties.submission.fields["checkbox-ab12"]
    assert saved == {"checkbox-ab12": False}
    assert field.value is False
    assert field.filter_value is False
    assert field.db_value is False


@pytest.mark.unit
def test_stored_explicit_checkbox_false_survives_load_save(get_schema):
    entity = _submission_page("checkbox_only", "Stored false checkbox")
    entity.form.schema = get_schema("checkbox_only")
    entity.db["submission"] = json.dumps({"checkbox-ab12": False})

    field = entity.properties.submission.fields["checkbox-ab12"]
    assert field.value is False
    assert field.db_value is False

    entity.save_submission()

    assert json.loads(entity.db["submission"]) == {"checkbox-ab12": False}


@pytest.mark.unit
def test_stored_null_checkbox_normalizes_away_on_resave(get_schema):
    entity = _submission_page("checkbox_only", "Null checkbox")
    entity.form.schema = get_schema("checkbox_only")
    entity.db["submission"] = json.dumps({"checkbox-ab12": None})

    field = entity.properties.submission.fields["checkbox-ab12"]
    assert field.is_set is False
    assert field.value is None
    assert entity.properties.submission.db_value == {}

    entity.save_submission()

    assert "submission" not in entity.db


@pytest.mark.unit
def test_empty_submission_pops_submission_db_key(get_schema):
    entity = _submission_page("text_input_only", "Empty submission")
    entity.form.schema = get_schema("text_input_only")
    entity.db["submission"] = json.dumps({"input-textab12": "old"})

    entity.form_submission(WebFormSubmission({}))

    assert "submission" not in entity.db


@pytest.mark.unit
def test_html_field_is_ignored_by_form_submission(get_schema):
    entity = _submission_page("complex_types", "HTML field ignored")
    entity.form.schema = get_schema("complex_types")

    entity.form_submission(
        WebFormSubmission({"html-instructqr": "<p>Do not save me</p>"})
    )

    html_field = entity.properties.submission.fields["html-instructqr"]
    assert html_field.db_value is None
    assert html_field.form_value is None
    assert "submission" not in entity.db
    assert "html-instructqr" not in entity.assets


@pytest.mark.unit
def test_autofill_preview_validates_draft_without_saving_or_changing_cached_fields():
    entity = _submission_page("draft snapshot", "Saved title")
    entity.form.schema = [
        {"id": "subject", "type": "input", "input": "text", "title": "Subject"},
        {"id": "quantity", "type": "input", "input": "number", "title": "Quantity"},
    ]
    entity.properties.submission.value = {"subject": "Saved answer"}
    before = dict(entity.db)
    saved_field = entity.properties.submission.fields["subject"]

    preview = entity.preview_form_submission(
        WebFormSubmission({"subject": "Draft answer", "quantity": "42"}),
        actor=SimpleNamespace(),
    )

    assert preview["answers"] == {"subject": "Draft answer", "quantity": 42.0}
    assert preview["values"]["subject"] == "Draft answer"
    assert preview["ai_values"]["subject"] == "Draft answer"
    assert entity.db == before
    assert entity.properties.submission.fields["subject"] is saved_field
    assert saved_field.db_value == "Saved answer"


@pytest.mark.unit
def test_default_entity_fields_are_not_duplicated_in_submission_search_cache():
    entity = _submission_page("default field search", "Original page name")
    entity.description = "Original page description"
    entity.form.schema = [
        {"id": "name", "type": "input", "input": "text", "title": "Name"},
        {"id": "description", "type": "textarea", "title": "Description"},
        {"id": "headline", "type": "input", "input": "text", "title": "Headline"},
    ]

    entity.form_submission(
        WebFormSubmission(
            {
                "name": "Submitted page name",
                "description": "Submitted page description",
                "headline": "Submitted headline",
            }
        )
    )

    cache = entity.to_cache

    assert cache["name"] == "Submitted page name"
    assert cache["desc"] == "Submitted page description"
    assert cache["keys"] == ["Headline"]
    assert cache["values"] == ["Submitted headline"]
    assert entity.name == "Submitted page name"
    assert entity.description == "Submitted page description"


@pytest.mark.unit
def test_unset_submission_fields_do_not_erase_entity_filter_metadata():
    entity = _submission_page("unset defaults", "Canonical page name")
    entity.description = "Canonical page description"
    entity.form.schema = [
        {"id": "name", "type": "input", "input": "text", "title": "Heading"},
        {"id": "description", "type": "textarea", "title": "Summary"},
    ]

    values = entity.to_filter_index()

    assert values["name"] == "Canonical page name"
    assert values["description"] == "Canonical page description"


@pytest.mark.unit
def test_submission_search_value_merges_table_column_labels(
    get_test_entities, get_schema, test_submission_values
):
    """Search index merges top-level text labels with ``[table] column`` labels."""
    for entity in get_test_entities():
        entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
        test_submission_values(entity)
        cache = entity.to_cache
        assert {
            "keys": cache["keys"],
            "values": cache["values"],
        } == entity.test_spec["expected_search"]


@pytest.mark.unit
def test_table_search_keys_match_multiple_row_values():
    """Table search labels repeat per populated row value for snippet lookup."""
    table = Table(
        {
            "id": "items",
            "type": "table",
            "title": "Items",
            "columns": [
                {"id": "row_note", "type": "input", "input": "text", "title": "Note"},
                {"id": "row_code", "type": "input", "input": "text", "title": "Code"},
            ],
        },
        entity=SimpleNamespace(entity_kind="page", submission={}),
    )
    table.value = {
        "rows": [
            {"row_note": "Row one", "row_code": "A1"},
            {"row_note": "Row two", "row_code": ""},
        ]
    }

    assert table.search_key == ["[Items] Note", "[Items] Code", "[Items] Note"]
    assert table.search_value == ["Row one", "A1", "Row two"]


@pytest.mark.unit
def test_submission_search_value_accepts_scalar_boolean_values():
    """``SubmissionProperty.search_value`` accepts scalar non-string values."""
    submission = _ScalarSearchSubmission()
    assert submission.search_value == {"keys": ["Flag"], "values": [True]}


@pytest.mark.unit
def test_submission_search_value_omits_blank_search_fields():
    """Blank search fields do not leave key-only cache lists behind."""
    submission = _BlankSearchSubmission()
    assert submission.search_value == {}


@pytest.mark.unit
@pytest.mark.parametrize("entity_kind", ["PAGE", "TASK"])
@pytest.mark.parametrize("input_type, valid, invalid", [
    ("email", "ada@example.com", "not-an-email"),
    ("email", "ada@example.com", "ada@example.com trailing"),
    ("time", "09:30", "25:99"),
    ("time", "09:30", "not-a-time"),
    ("date", "2026-09-19", "2026-02-30"),
    ("date", "2026-09-19", "not-a-date"),
    ("number", "0", "not-a-number"),
    ("number", "0", "NaN"),
    ("number", "0", "Infinity"),
    ("number", "0", "1e309"),
])
def test_invalid_typed_browser_submission_preserves_saved_answers(
    entity_kind, input_type, valid, invalid
):
    spec = {
        "name": "Typed answers",
        "hash": "typed-answers",
        "form": {"name": "Typed form", "hash": "typed-form"},
    }
    if entity_kind == "TASK":
        spec["page"] = {"name": "Parent", "hash": "typed-parent"}
    entity = TestEntities.get(entity_kind, spec)
    entity.form.schema = [
        {"id": "note", "type": "input", "input": "text", "title": "Note"},
        {"id": "answer", "type": "input", "input": input_type, "title": "Answer"},
    ]
    entity.form_submission(WebFormSubmission({"note": "Keep this", "answer": valid}))
    saved = entity.db["submission"]
    field = entity.properties.submission.fields["answer"]
    previous_value = field.db_value

    with pytest.raises(ValidationError, match="Answer"):
        entity.form_submission(WebFormSubmission({"note": "Do not save", "answer": invalid}))

    assert entity.db["submission"] == saved
    assert field.db_value == previous_value


@pytest.mark.unit
@pytest.mark.parametrize("input_type, valid", [
    ("email", "Ada+notes@example.com"),
    ("time", "09:30"),
    ("date", "2026-09-19"),
    ("number", "0"),
])
@pytest.mark.parametrize("blank", [None, ""])
def test_typed_browser_submission_accepts_valid_and_blank(input_type, valid, blank):
    entity = _submission_page("typed inputs")
    entity.form.schema = [
        {"id": "answer", "type": "input", "input": input_type, "title": "Answer"},
    ]
    entity.form_submission(WebFormSubmission({"answer": valid}))
    field = entity.properties.submission.fields["answer"]
    assert field.form_value == (0.0 if input_type == "number" else valid)

    entity.form_submission(WebFormSubmission({} if blank is None else {"answer": blank}))

    assert field.value is None
    assert "submission" not in entity.db


@pytest.mark.unit
def test_submission_number_form_accepts_zero(
    get_test_entities, get_schema, test_submission_values
):
    """Numeric zero is truthy enough for ``NumberInput.validate_submission``."""
    for entity in get_test_entities():
        entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
        test_submission_values(entity)


@pytest.mark.unit
def test_form_submission_transitive_visibility_hides_nested_status_trigger():
    import json
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities import Entities

    form_row = DatastoreEntity(Key("models", "frm-cascade", project="test-project"))
    form_row.update(
        type="form",
        hash="frmcasc1",
        name="Cascade Form",
        form_type="task",
        schema=[
            {"id": "a", "type": "checkbox", "title": "Gate A"},
            {
                "id": "b",
                "type": "checkbox",
                "title": "Gate B",
                "visibility": [{"id": "a", "type": "checkbox", "checked": True}],
            },
            {
                "id": "c",
                "type": "checkbox",
                "title": "Gate C",
                "visibility": [{"id": "b", "type": "checkbox", "checked": True}],
            },
            {
                "id": "st",
                "type": "status",
                "status": [
                    {"id": "c", "type": "checkbox", "checked": True, "text": "Escalated"}
                ],
            },
        ],
    )
    form = Entities.FORM(form_row)
    task_row = DatastoreEntity(Key("instances", "tsk-cascade", project="test-project"))
    task_row.update(
        type="task",
        hash="tskcasc1",
        name="Cascade Task",
        submission=json.dumps({"a": False, "b": True, "c": True}),
    )
    task = Entities.TASK(task_row)
    task.properties.form._value = form

    assert task.properties.submission.is_visible("a") is True
    assert task.properties.submission.is_visible("b") is False
    assert task.properties.submission.is_visible("c") is False
    assert task.properties.submission.fields["st"].value == []

    task.properties.submission.value = {"a": True, "b": True, "c": True}
    task.properties.submission._fields = None
    assert task.properties.submission.is_visible("c") is True
    assert task.properties.submission.fields["st"].value == ["Escalated"]
