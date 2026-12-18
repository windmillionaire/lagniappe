"""Link, select, and radio submission paths (``003b_submission_links_and_select.json``).

Location field edge cases and Places helpers are in ``test_003d_submission_location.py``.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from lagniappe.core.exceptions import ValidationError
from lagniappe.core.properties.form_links import Link
from lagniappe.core.properties.form_select import Radio, Select
from lagniappe.core.tools.http import OutboundResult, OutboundStatus

pytestmark = pytest.mark.unit


def test_submission_radio(get_test_entities, get_schema, test_submission_values):
    """Test Radio field outputs."""
    for entity in get_test_entities():
        entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
        test_submission_values(entity)


def test_submission_select_single(
    get_test_entities, get_schema, test_submission_values
):
    """Test Select single field outputs."""
    for entity in get_test_entities():
        entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
        test_submission_values(entity)


def test_submission_select_multiple(
    get_test_entities, get_schema, test_submission_values
):
    """Test Select multiple field outputs."""
    for entity in get_test_entities():
        entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
        test_submission_values(entity)


def test_submission_link_external(
    get_test_entities, get_schema, test_submission_values
):
    """Test Link external field outputs with mocked external calls."""
    with patch(
        "lagniappe.core.properties.form_links.external.get_link_attributes",
        return_value={"name": "Mocked Title"},
    ):
        for entity in get_test_entities():
            entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
            test_submission_values(entity)


def test_submission_bookmark(get_test_entities, get_schema, test_submission_values):
    """Test Bookmark field outputs with mocked metadata fetch."""
    with patch(
        "lagniappe.core.properties.form_links.external.get_bookmark_metadata",
        return_value={},
    ):
        for entity in get_test_entities():
            entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
            test_submission_values(entity)


def test_submission_bookmark_replace_flags_update_entity_fields(
    get_test_entities, get_schema, test_submission_values
):
    """Test Bookmark replacement flags update the entity and save fetched image."""
    metadata = {
        "name": "Fetched Bookmark Title",
        "description": "Fetched bookmark description",
        "image": "https://images.example/bookmark.png",
    }
    downloaded = OutboundResult(
        OutboundStatus.OK,
        body=b"image-content",
        media_type="image/png",
        size=len(b"image-content"),
    )

    with (
        patch(
            "lagniappe.core.properties.form_links.external.get_bookmark_metadata",
            return_value=metadata,
        ) as get_metadata,
        patch(
            "lagniappe.core.properties.form_links.download_image",
            return_value=downloaded,
        ) as download_image,
    ):
        for entity in get_test_entities():
            saved_assets = []

            def save_asset(content, name, asset_type, visibility="private", *, saved_assets=saved_assets):
                saved_assets.append((content, name, asset_type, visibility))
                return True

            entity.save_asset = save_asset
            entity.form.schema = get_schema(entity.test_spec["form"]["schema"])

            test_submission_values(entity)

            assert entity.name == metadata["name"]
            assert entity.description == metadata["description"]
            assert len(saved_assets) == 1
            saved_image, saved_name, saved_type, visibility = saved_assets[0]
            assert saved_image.getvalue() == b"image-content"
            assert saved_image.content_type == "image/png"
            assert (saved_name, saved_type, visibility) == (
                "bookmark-ab12",
                "image",
                "private",
            )
            get_metadata.assert_called_once_with(
                {
                    "url": "https://bookmark.example.com",
                    "title": "Original Bookmark",
                    "replace-image": "on",
                    "replace-name": "on",
                    "replace-description": "on",
                }
            )
            download_image.assert_called_once_with(metadata["image"])


def test_submission_location(get_test_entities, get_schema, test_submission_values):
    """Test Location field outputs with mocked place details."""
    # Use side_effect (not return_value) so each validation gets a fresh dict.
    mocked_location = {"id": "mock_place_123", "name": "Mocked Location"}

    def _fresh_place_response(*_a, **_k):
        return mocked_location.copy()

    with (
        patch(
            "lagniappe.core.properties.form_links.location.get_place_details",
            side_effect=_fresh_place_response,
        ),
        patch(
            "lagniappe.core.properties.form_links.location.resolve_location_query",
            side_effect=_fresh_place_response,
        ),
    ):
        for entity in get_test_entities():
            entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
            test_submission_values(entity)


def test_select_fuzzy_lookup_without_a_candidate_and_read_only_options(monkeypatch):
    field = Select(
        {"id": "category", "options": [{"value": "h", "label": "Home"}]},
        entity=SimpleNamespace(entity_kind="page"),
    )
    field.fuzzy_match = True
    monkeypatch.setattr(
        "lagniappe.core.properties.form_select.process.extractOne",
        lambda *_: None,
    )
    field.validate_import(values=["Unknown"])
    assert field.value is None
    assert len(field.warnings) == 1
    assert "No match found" in field.warnings[0]
    with pytest.raises(AttributeError):
        field.choices = {}
    with pytest.raises(AttributeError):
        field.field_type = None


def test_radio_and_select_inline_editable_and_validate_submission():
    entity = SimpleNamespace(entity_kind="page", allowed=lambda *args, **kwargs: True)
    options = [
        {"value": "low", "label": "Low"},
        {"value": "high", "label": "High"},
    ]

    radio = Radio(
        {"id": "radio-prio", "type": "radio", "title": "Priority", "options": options},
        entity=entity,
    )
    assert radio.editable is True
    radio.validate_submission("high")
    assert radio.value == "high"
    radio.validate_submission("")
    assert radio.value is None
    with pytest.raises(ValidationError):
        radio.validate_submission("unknown")
    with pytest.raises(ValidationError):
        radio.validate_submission(["low", "high"])

    single = Select(
        {"id": "select-prio", "type": "select", "title": "Priority", "multiple": False, "options": options},
        entity=entity,
    )
    assert single.editable is True
    single.validate_submission(["low"])
    assert single.value == "low"
    single.validate_submission(None)
    assert single.value is None
    with pytest.raises(ValidationError):
        single.validate_submission("invalid")

    multi = Select(
        {"id": "select-tags", "type": "select", "title": "Tags", "multiple": True, "options": options},
        entity=entity,
    )
    assert multi.editable is True
    multi.validate_submission(["high", "low", "high"])
    assert multi.value == ["high", "low"]
    multi.validate_submission([])
    assert multi.value is None
    with pytest.raises(ValidationError):
        multi.validate_submission(["low", "bogus"])


def test_link_external_validate_import_handles_blank_and_invalid_values():
    entity = SimpleNamespace(entity_kind="page", submission={})
    field = Link(
        {"id": "link-trailer", "type": "link", "location": "out", "title": "Trailer"},
        entity=entity,
    )

    with patch(
        "lagniappe.core.properties.form_links.external.get_link_attributes",
        return_value={"name": "Official Trailer"},
    ) as get_link_attributes:
        for blank in (None, "", "   "):
            field.reset()
            field.validate_import(blank)
            assert field.value is None
            assert field.errors == []

        get_link_attributes.assert_not_called()

        field.reset()
        field.validate_import("  https://example.com/trailer  ")
        assert field.value == {
            "url": "https://example.com/trailer",
            "title": "Official Trailer",
        }
        assert field.errors == []
        get_link_attributes.assert_called_once_with("https://example.com/trailer")

        for invalid in ("not-a-url", "http://", "http://[::1", 123):
            field.reset()
            field.validate_import(invalid)
            assert field.value is None
            assert field.errors == [
                f"Invalid URL value '{invalid}' in column '(Trailer)'"
            ]


def test_link_internal_validate_import_ignores_blank_whitespace():
    entity = SimpleNamespace(entity_kind="page", submission={})
    field = Link(
        {"id": "link-ref", "type": "link", "location": "in", "title": "Related"},
        entity=entity,
    )

    with patch("lagniappe.core.properties.form_links.find_page") as find_page:
        for blank in (None, "", "   "):
            field.reset()
            field.validate_import(blank)
            assert field.value is None
            assert field.errors == []

        find_page.assert_not_called()


@pytest.mark.unit
def test_categorical_validate_import_handles_semicolon_pipe_comma_and_none():
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities.page import Page
    from lagniappe.core.properties.form_select import Select

    schema = {
        "id": "select-tags",
        "type": "select",
        "title": "Tags",
        "multiple": True,
        "options": [
            {"value": "c1", "label": "Classic"},
            {"value": "c2", "label": "Award Winner"},
            {"value": "c3", "label": "Smith, Jane"},
        ],
    }

    # Auto-detect splits exported '; ', external ', ', and '|', while preserving exact comma labels.
    page_row = DatastoreEntity(Key("instances", "pg-sel-1", project="test-project"))
    page_row.update({"type": "page", "name": "Test"})
    field = Select(schema, entity=Page(page_row))
    field.validate_import(["Classic; Award Winner"])
    assert field.value == ["c1", "c2"]

    field.validate_import(["Classic, Award Winner"])
    assert field.value == ["c1", "c2"]

    field.validate_import(["Classic | Award Winner"])
    assert field.value == ["c1", "c2"]

    field.validate_import(["Smith, Jane"])
    assert field.value == ["c3"]

    # Explicit '__none__' disables splitting altogether.
    field.separator = "__none__"
    field.validate_import(["Classic; Award Winner"])
    assert field.value == []
    field.validate_import(["Smith, Jane"])
    assert field.value == ["c3"]
