"""Unit tests for ``normalize_submission_values`` and ``FormSubmission.patch`` (``003f_submission_normalize_patch.json``)."""

import json

import pytest

from lagniappe.core.mixins.submitter import normalize_submission_values
from testing.utility.mock_submission import WebFormSubmission


def _assert_normalize_case(entity, get_schema):
    entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
    case = entity.test_spec["normalize_case"]
    fields = entity.properties.submission.fields
    got = normalize_submission_values(WebFormSubmission(case["values"]), fields)
    assert got == case["expected"]


@pytest.mark.unit
def test_normalize_skips_keys_not_in_schema(get_test_entities, get_schema):
    for entity in get_test_entities():
        _assert_normalize_case(entity, get_schema)


@pytest.mark.unit
def test_normalize_multipart_keys_merge_under_field_id(get_test_entities, get_schema):
    for entity in get_test_entities():
        _assert_normalize_case(entity, get_schema)


@pytest.mark.unit
def test_normalize_drops_falsy_entries_in_lists(get_test_entities, get_schema):
    for entity in get_test_entities():
        _assert_normalize_case(entity, get_schema)


@pytest.mark.unit
def test_patch_submission_merges_single_field(get_test_entities, get_schema):
    for entity in get_test_entities():
        entity.form.schema = get_schema(entity.test_spec["form"]["schema"])
        spec = entity.test_spec
        entity.form_submission(WebFormSubmission(spec["initial_submission"]))
        for field_id, field_value in spec["patch_payload"].items():
            entity.properties.submission.patch(field_id, field_value)
        entity.save_submission()
        assert json.loads(entity.db["submission"]) == spec["expected_submission"]
