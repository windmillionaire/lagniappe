"""``SubmitterMixin`` import, AI, patch, and save behavior.

PAGE (and similar) entities with ``SubmitterMixin`` plus an attached form for schema.
``save_submission`` writes ``entity.db`` submission JSON and copies the schema
version and submission generation from ``entity.form`` — distinct from ``Form.save()`` in
``lagniappe/core/entities/form.py``.
"""

import json
from types import SimpleNamespace

import pytest

from lagniappe.core.definitions import Fetch
from lagniappe.core.exceptions import ValidationError
from testing.utility.test_entities import TestEntities
from testing.utility.mock_submission import WebFormSubmission


class _MinimalImportProcess:
    """``import_submission`` requires ``fuzzy_match`` and ``separator``."""

    def __init__(self, fuzzy_fields=None):
        self.fuzzy_fields = set(fuzzy_fields or [])

    def fuzzy_match(self, field_id):
        return field_id in self.fuzzy_fields

    separator = ","


def _internal_link_entity(identifier, *, request):
    assert request == Fetch.direct()
    return SimpleNamespace(
        details={
            "id": identifier,
            "name": f"Page-{identifier}",
            "hash": identifier,
            "kind": "page",
        }
    )


def _links_import_entity(get_schema, name, hash_suffix):
    entity = TestEntities.get(
        "PAGE",
        {
            "name": name,
            "hash": f"link_import_{hash_suffix}",
            "form": {
                "name": "Links",
                "hash": f"link_import_form_{hash_suffix}",
                "schema": "submission_integration_links",
            },
        },
    )
    entity.form.schema = get_schema("submission_integration_links")
    return entity


@pytest.mark.unit
def test_patch_submission_merges_multiple_fields(get_test_entities, get_schema):
    for entity in get_test_entities():
        entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
        spec = entity.test_spec
        entity.form_submission(WebFormSubmission(spec["initial_submission"]))
        for field_id, field_value in spec["patch_payload"].items():
            entity.properties.submission.patch(field_id, field_value)
        entity.save_submission()
        assert json.loads(entity.db["submission"]) == spec["expected_submission"]


@pytest.mark.unit
def test_save_submission_discards_legacy_defaults_and_keeps_current_answers(get_schema):
    task = TestEntities.get(
        "TASK",
        {
            "name": "Discard legacy submission defaults",
            "hash": "reconcile_defaults",
            "page": {"name": "Parent", "hash": "reconcile_defaults_parent"},
            "form": {"name": "Inputs", "hash": "reconcile_defaults_form"},
        },
    )
    task.form.schema = get_schema("basic_inputs")
    task.db["default_submission"] = json.dumps(
        {
            "input-textab12": "unchanged",
            "input-datecd34": "2026-07-17",
            "input-numgh78": 42,
        }
    )
    task.properties.submission.value = {
        "input-textab12": "unchanged",
        "input-numgh78": 7,
    }
    task.db["pre_migration"] = json.dumps({"input-numgh78": {"value": "Before"}})
    task.save_submission()

    assert "default_submission" not in task.db
    assert "pre_migration" not in task.db
    assert task.submission == {"input-textab12": "unchanged", "input-numgh78": 7}


@pytest.mark.unit
def test_import_submission_validation_error_includes_field_and_payload(
    get_test_entities, get_schema
):
    for entity in get_test_entities():
        spec = entity.test_spec
        entity.form.schema = get_schema(spec["form"]["schema"])
        with pytest.raises(ValidationError) as excinfo:
            entity.import_submission(
                spec["import_submission"],
                _MinimalImportProcess(),
            )
        msg = str(excinfo.value)
        assert spec["expected_error_substring"] in msg
        assert "Row length does not match number of columns" in msg


@pytest.mark.unit
def test_import_submission_space_joins_input_list_values():
    entity = TestEntities.get(
        "PAGE", {"name": "Import list page", "hash": "implist"}
    )
    form = TestEntities.get("FORM", {"name": "F", "hash": "implistf"})
    form.schema = [
        {
            "id": "name",
            "type": "input",
            "input": "text",
            "title": "Name",
        }
    ]
    entity.form = form

    entity.import_submission(
        {"name": ["Ada", "", None, "Lovelace"]},
        _MinimalImportProcess(),
    )

    assert json.loads(entity.db["submission"]) == {"name": "Ada Lovelace"}
    assert entity.name == "Ada Lovelace"


@pytest.mark.unit
def test_import_submission_internal_link_exact_match(get_schema, monkeypatch):
    entity = _links_import_entity(get_schema, "Import exact link", "exact")
    calls = []

    def find_page(value, match_field_label="Name", fuzzy=False, error_label=None):
        calls.append((value, match_field_label, fuzzy, error_label))
        return {"id": "target_a", "warnings": [], "errors": []}

    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.find_page", find_page
    )
    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.Entities.fetch_one",
        _internal_link_entity,
    )

    entity.import_submission(
        {"top_link": "Target Page"},
        _MinimalImportProcess(),
    )

    assert calls == [("Target Page", "Name", False, "Top link")]
    assert json.loads(entity.db["submission"]) == {
        "top_link": {
            "id": "target_a",
            "name": "Page-target_a",
            "hash": "target_a",
            "kind": "page",
        }
    }


@pytest.mark.unit
def test_ai_submission_internal_link_plaintext_resolves(get_schema, monkeypatch):
    entity = _links_import_entity(get_schema, "AI exact link", "ai_exact")
    calls = []

    def find_page(value, match_field_label="Name", fuzzy=False, error_label=None):
        calls.append((value, match_field_label, fuzzy, error_label))
        return {"id": "target_ai", "warnings": [], "errors": []}

    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.find_page", find_page
    )
    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.Entities.fetch_one",
        _internal_link_entity,
    )
    entity.ai_submission({"top_link": "Target Page"})

    assert calls == [("Target Page", "Name", None, "Top link")]
    assert json.loads(entity.db["submission"]) == {
        "top_link": {
            "id": "target_ai",
            "name": "Page-target_ai",
            "hash": "target_ai",
            "kind": "page",
        }
    }


@pytest.mark.unit
def test_ai_submission_internal_link_falls_back_to_value_setter(
    get_schema,
    monkeypatch,
):
    entity = _links_import_entity(get_schema, "AI id fallback link", "ai_id")
    calls = []

    def find_page(value, match_field_label="Name", fuzzy=False, error_label=None):
        calls.append((value, match_field_label, fuzzy, error_label))
        return {"id": None, "warnings": [], "errors": ["No page match."]}

    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.find_page", find_page
    )
    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.Entities.fetch_one",
        _internal_link_entity,
    )
    entity.ai_submission({"top_link": "target_ai_id"})

    assert calls == [("target_ai_id", "Name", None, "Top link")]
    assert json.loads(entity.db["submission"]) == {
        "top_link": {
            "id": "target_ai_id",
            "name": "Page-target_ai_id",
            "hash": "target_ai_id",
            "kind": "page",
        }
    }


@pytest.mark.unit
def test_import_submission_internal_link_fuzzy_match_warning(
    get_schema, monkeypatch
):
    entity = _links_import_entity(get_schema, "Import fuzzy link", "fuzzy")

    def find_page(value, match_field_label="Name", fuzzy=False, error_label=None):
        assert fuzzy is True
        return {
            "id": "target_a",
            "warnings": ["Weak match for Top link: 'Target Page'"],
            "errors": [],
        }

    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.find_page", find_page
    )
    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.Entities.fetch_one",
        _internal_link_entity,
    )

    entity.import_submission(
        {"top_link": "Targt Page"},
        _MinimalImportProcess(fuzzy_fields={"top_link"}),
    )

    field = entity.properties.submission.fields["top_link"]
    assert field.warnings == ["Weak match for Top link: 'Target Page'"]
    assert field.value["hash"] == "target_a"


@pytest.mark.unit
def test_import_submission_internal_link_no_match_records_error(
    get_schema, monkeypatch
):
    entity = _links_import_entity(get_schema, "Import missing link", "missing")

    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.find_page",
        lambda *args, **kwargs: {
            "id": None,
            "warnings": [],
            "errors": ["No page found for Top link: 'Missing Page'"],
        },
    )

    entity.import_submission(
        {"top_link": "Missing Page"},
        _MinimalImportProcess(),
    )

    field = entity.properties.submission.fields["top_link"]
    assert field.errors == ["No page found for Top link: 'Missing Page'"]
    assert "submission" not in entity.db


@pytest.mark.unit
def test_import_submission_table_internal_link_exact_match(get_schema, monkeypatch):
    entity = _links_import_entity(get_schema, "Import table exact link", "table_exact")
    calls = []

    def find_page(value, match_field_label="Name", fuzzy=False, error_label=None):
        calls.append((value, match_field_label, fuzzy, error_label))
        return {"id": "target_b", "warnings": [], "errors": []}

    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.find_page", find_page
    )
    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.Entities.fetch_one",
        _internal_link_entity,
    )

    entity.import_submission(
        {"with_rows": [["Target Page"]]},
        _MinimalImportProcess(),
    )

    assert calls == [("Target Page", "Name", False, "[With rows] Related")]
    assert json.loads(entity.db["submission"]) == {
        "with_rows": {
            "rows": [
                {
                    "row_rel": {
                        "id": "target_b",
                        "name": "Page-target_b",
                        "hash": "target_b",
                        "kind": "page",
                    }
                }
            ]
        }
    }


@pytest.mark.unit
def test_import_submission_table_internal_link_fuzzy_match_warning(
    get_schema, monkeypatch
):
    entity = _links_import_entity(get_schema, "Import table fuzzy link", "table_fuzzy")

    def find_page(value, match_field_label="Name", fuzzy=False, error_label=None):
        assert fuzzy is True
        return {
            "id": "target_b",
            "warnings": ["Weak match for [With rows] Related: 'Target Page'"],
            "errors": [],
        }

    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.find_page", find_page
    )
    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.Entities.fetch_one",
        _internal_link_entity,
    )

    entity.import_submission(
        {"with_rows": [["Targt Page"]]},
        _MinimalImportProcess(fuzzy_fields={"row_rel"}),
    )

    field = entity.properties.submission.fields["with_rows"]
    assert field.warnings == ["Weak match for [With rows] Related: 'Target Page'"]
    assert field.value["rows"][0]["row_rel"]["hash"] == "target_b"


@pytest.mark.unit
def test_import_submission_table_internal_link_no_match_records_error(
    get_schema, monkeypatch
):
    entity = _links_import_entity(get_schema, "Import table missing link", "table_missing")

    monkeypatch.setattr(
        "lagniappe.core.properties.form_links.find_page",
        lambda *args, **kwargs: {
            "id": None,
            "warnings": [],
            "errors": ["No page found for [With rows] Related: 'Missing Page'"],
        },
    )

    entity.import_submission(
        {"with_rows": [["Missing Page"]]},
        _MinimalImportProcess(),
    )

    field = entity.properties.submission.fields["with_rows"]
    assert field.errors == ["No page found for [With rows] Related: 'Missing Page'"]
    assert "submission" not in entity.db


@pytest.mark.unit
def test_import_submission_preserves_table_row_lists_during_input_list_normalization(
    get_schema,
):
    entity = TestEntities.get(
        "PAGE", {"name": "Import table page", "hash": "imptbl"}
    )
    form = TestEntities.get("FORM", {"name": "F", "hash": "imptblf"})
    form.schema = get_schema("integration_two_column_table")
    entity.form = form

    entity.import_submission(
        {"tbl": [["Ada", "Lovelace"], [["Grace", "", None, "Brewster"], "Hopper"]]},
        _MinimalImportProcess(),
    )

    assert json.loads(entity.db["submission"]) == {
        "tbl": {"rows": [
            {"a": "Ada", "b": "Lovelace"},
            {"a": "Grace Brewster", "b": "Hopper"},
        ]}
    }


@pytest.mark.unit
def test_task_save_submission_reconciles_top_level_and_table_internal_links_in_one_batch(
    monkeypatch,
):
    page_top = TestEntities.get("PAGE", {"name": "Top Renamed", "hash": "link_rec_top"})
    page_row = TestEntities.get("PAGE", {"name": "Row Renamed", "hash": "link_rec_row"})
    page_deleted = TestEntities.get(
        "PAGE", {"name": "Deleted Page", "hash": "link_rec_del"}
    )
    project = TestEntities.get(
        "PROJECT", {"name": "Project Renamed", "hash": "link_rec_proj"}
    )
    task = TestEntities.get(
        "TASK",
        {
            "name": "Reconcile task",
            "hash": "link_rec_task",
            "page": {"name": "Task Parent", "hash": "link_rec_parent"},
            "form": {"name": "Links Form", "hash": "link_rec_form"},
        },
    )
    task.form.schema = [
        {"id": "top_page", "type": "link", "location": "in", "title": "Top Page"},
        {"id": "deleted_top", "type": "link", "location": "in", "title": "Deleted Top"},
        {"id": "proj_link", "type": "link", "location": "in", "title": "Project"},
        {"id": "ext_link", "type": "link", "location": "out", "title": "External"},
        {
            "id": "items",
            "type": "table",
            "title": "Items",
            "columns": [
                {"id": "note", "type": "input", "input": "text", "title": "Note"},
                {"id": "target", "type": "link", "location": "in", "title": "Target"},
            ],
        },
    ]
    stale_top = {
        "id": page_top.urlsafe_key,
        "name": "Top Old Name",
        "hash": page_top.hash,
        "kind": "page",
    }
    stale_deleted = {
        "id": page_deleted.urlsafe_key,
        "name": "Deleted Page",
        "hash": page_deleted.hash,
        "kind": "page",
    }
    stale_row = {
        "id": page_row.urlsafe_key,
        "name": "Row Old Name",
        "hash": page_row.hash,
        "kind": "page",
    }
    stale_proj = {
        "id": project.urlsafe_key,
        "name": "Project Old Name",
        "hash": project.hash,
        "kind": "project",
    }
    ext_value = {"url": "https://example.com", "title": "Example"}
    task.db["submission"] = json.dumps(
        {
            "top_page": stale_top,
            "deleted_top": stale_deleted,
            "proj_link": stale_proj,
            "ext_link": ext_value,
            "items": {
                "rows": [
                    {"note": "Keep row", "target": stale_row},
                    {"note": "Clear cell only", "target": stale_deleted},
                    {"target": stale_deleted},
                ]
            },
        }
    )

    fetch_calls = []

    def fake_fetch(*identifiers, request):
        fetch_calls.append((identifiers, request))
        by_key = {
            page_top.key: page_top,
            page_row.key: page_row,
            project.key: project,
        }
        return [by_key[key] for key in identifiers if key in by_key]

    key_map = {
        page_top.urlsafe_key: page_top.key,
        page_row.urlsafe_key: page_row.key,
        page_deleted.urlsafe_key: page_deleted.key,
        project.urlsafe_key: project.key,
    }
    monkeypatch.setattr(
        "lagniappe.core.tools.database.get.datastore_key",
        lambda identifier: key_map.get(identifier),
    )
    monkeypatch.setattr("lagniappe.core.entities.task.Entities.fetch", fake_fetch)

    # Reading submission on load must neither fetch nor rewrite stored snapshots.
    assert task.properties.submission.fields["top_page"].value["name"] == "Top Old Name"
    assert fetch_calls == []

    # Saving the active Task submission reconciles in one Fetch.direct() batch.
    task.form_submission(
        WebFormSubmission(
            {
                "top_page": page_top.urlsafe_key,
                "deleted_top": page_deleted.urlsafe_key,
                "proj_link": project.urlsafe_key,
                "ext_link:url": ext_value["url"],
                "ext_link:title": ext_value["title"],
                "items": json.dumps(
                    {
                        "rows": [
                            {"note": "Keep row", "target": stale_row},
                            {"note": "Clear cell only", "target": stale_deleted},
                            {"target": stale_deleted},
                        ]
                    }
                ),
            }
        )
    )

    assert len(fetch_calls) == 1
    fetched_keys, fetch_request = fetch_calls[0]
    assert fetch_request == Fetch.direct()
    assert set(fetched_keys) == {
        page_top.key,
        page_deleted.key,
        page_row.key,
        project.key,
    }

    saved = json.loads(task.db["submission"])
    assert saved["top_page"]["name"] == "Top Renamed"
    assert "deleted_top" not in saved
    assert saved["proj_link"]["name"] == "Project Renamed"
    assert saved["ext_link"] == ext_value
    assert saved["items"] == {
        "rows": [
            {"note": "Keep row", "target": task.properties.submission.fields["items"].rows[0].fields["target"].db_value},
            {"note": "Clear cell only"},
        ]
    }
    assert saved["items"]["rows"][0]["target"]["name"] == "Row Renamed"
    assert task.properties.submission.fields["deleted_top"].value is None
    assert [p.key for p in task.linked_pages] == [page_top.key, page_row.key]
    assert task.db["linked_pages"] == [page_top.key, page_row.key]


@pytest.mark.unit
def test_task_save_submission_drops_table_when_all_rows_only_had_deleted_links(
    monkeypatch,
):
    deleted = TestEntities.get("PAGE", {"name": "Gone", "hash": "link_empty_gone"})
    task = TestEntities.get(
        "TASK",
        {
            "name": "Deleted table link task",
            "hash": "link_empty_task",
            "page": {"name": "Parent", "hash": "link_empty_parent"},
            "form": {"name": "Table Link Form", "hash": "link_empty_form"},
        },
    )
    task.form.schema = [
        {
            "id": "items",
            "type": "table",
            "title": "Items",
            "columns": [
                {"id": "target", "type": "link", "location": "in", "title": "Target"},
            ],
        },
    ]
    task.db["submission"] = json.dumps(
        {
            "items": {
                "rows": [
                    {
                        "target": {
                            "id": deleted.urlsafe_key,
                            "name": "Gone",
                            "hash": deleted.hash,
                            "kind": "page",
                        }
                    }
                ]
            }
        }
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.database.get.datastore_key",
        lambda identifier: {deleted.urlsafe_key: deleted.key}.get(identifier),
    )
    monkeypatch.setattr(
        "lagniappe.core.entities.task.Entities.fetch",
        lambda *identifiers, request: [],
    )

    task.save_submission()

    assert "submission" not in task.db
    assert task.properties.submission.fields["items"].db_value is None
    assert task.linked_pages == []


@pytest.mark.unit
def test_completed_task_and_history_never_reconcile_internal_links(monkeypatch):
    from datetime import UTC, datetime

    from lagniappe.core.entities.history import TaskHistory

    target = TestEntities.get("PAGE", {"name": "Renamed", "hash": "link_imm_target"})
    stale_snapshot = {
        "id": target.urlsafe_key,
        "name": "Historical Name",
        "hash": target.hash,
        "kind": "page",
    }
    task = TestEntities.get(
        "TASK",
        {
            "name": "Completed task",
            "hash": "link_imm_task",
            "page": {"name": "Parent", "hash": "link_imm_parent"},
            "form": {"name": "Links Form", "hash": "link_imm_form"},
        },
    )
    task.completed = True
    task.form.schema = [
        {"id": "top_page", "type": "link", "location": "in", "title": "Top Page"},
    ]
    task.db["submission"] = json.dumps({"top_page": stale_snapshot})

    history = TaskHistory(testing=True)
    history.created = datetime.now(UTC)
    history.task = task
    history.page = task.page
    history.form = task.form
    history.db["submission"] = json.dumps({"top_page": stale_snapshot})

    def fail_fetch(*_args, **_kwargs):
        raise AssertionError("Immutable task/history must not fetch link targets")

    monkeypatch.setattr("lagniappe.core.entities.task.Entities.fetch", fail_fetch)

    with pytest.raises(ValidationError):
        task.save_submission()
    with pytest.raises(ValidationError):
        history.save_submission()

    assert json.loads(task.db["submission"])["top_page"]["name"] == "Historical Name"
    assert json.loads(history.db["submission"])["top_page"]["name"] == "Historical Name"
