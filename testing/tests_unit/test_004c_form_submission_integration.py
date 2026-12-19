"""``FormSubmission`` integration: cached ``fields`` and derived links.

Targets PAGE entities with an **attached** form (schema from JSON). Does **not**
exercise ``Form.save()`` or ``SchemaVersion``; ``save_submission`` updates the
**page** ``db`` submission and form metadata keys, not the ``Form`` entity record.
See ``004c_form_submission_integration.json``.
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from lagniappe.core.definitions import Fetch
from testing.utility.mock_submission import WebFormSubmission
from testing.utility.test_entities import TestEntities


@pytest.mark.unit
def test_submission_fields_stale_when_db_submission_changes(
    get_test_entities, get_schema
):
    """``fields`` is cached; mutating ``db['submission']`` alone does not refresh field values."""
    for entity in get_test_entities():
        spec = entity.test_spec
        entity.form.schema = get_schema(spec["form"]["schema"])
        entity.db["submission"] = json.dumps(spec["initial_submission_json"])
        submission = entity.properties.submission
        assert submission.fields["note"].db_value == spec["expected_initial_note"]
        entity.db["submission"] = json.dumps(spec["mutated_submission_json"])
        assert submission.fields["note"].db_value == spec["expected_stale_note"]


@pytest.mark.unit
def test_submission_links_internal_top_level_and_table_row(
    get_test_entities, get_schema
):
    for entity in get_test_entities():
        spec = entity.test_spec
        entity.form.schema = get_schema(spec["form"]["schema"])
        fetch_requests = []
        key_requests = []

        def _fake_entities_get(identifier, *, request, fetch_requests=fetch_requests):
            fetch_requests.append((identifier, request))
            return SimpleNamespace(
                key=f"key:{identifier}",
                details={
                    "id": identifier,
                    "name": f"Page-{identifier}",
                    "hash": identifier,
                    "kind": "page",
                },
            )

        def _fake_entities_fetch(*keys, request):
            return [
                SimpleNamespace(
                    key=key,
                    details={
                        "id": str(key).removeprefix("key:"),
                        "name": f"Page-{str(key).removeprefix('key:')}",
                        "hash": str(key).removeprefix("key:"),
                        "kind": "page",
                    },
                )
                for key in keys
            ]

        def _fake_datastore_key(identifier, *, key_requests=key_requests):
            key_requests.append(identifier)
            return f"key:{identifier}"

        submitted = spec["submission_json"]
        with (
            patch(
                "lagniappe.core.properties.form_links.Entities.fetch_one",
                side_effect=_fake_entities_get,
            ),
            patch(
                "lagniappe.core.entities.page.Entities.fetch",
                side_effect=_fake_entities_fetch,
            ),
            patch(
                "lagniappe.core.mixins.submitter.database_get.datastore_key",
                side_effect=_fake_datastore_key,
            ),
        ):
            entity.form_submission(
                WebFormSubmission(
                    {
                        "top_link": submitted["top_link"],
                        "with_rows": json.dumps(submitted["with_rows"]),
                    }
                )
            )

            assert entity.derived_page_keys == spec["expected_derived_page_keys"]

        assert fetch_requests == [(submitted["top_link"], Fetch.direct())]
        assert set(key_requests) == {submitted["top_link"]}

        submission = entity.properties.submission
        # Top-level internal links resolve to entity details dicts; table row
        # links keep stored ids as strings until separately validated.
        def _internal_hash(link):
            return link.get("hash") if isinstance(link, dict) else link

        hashes = [_internal_hash(link) for link in submission.links]
        assert hashes == spec["expected_link_hashes"]


@pytest.mark.unit
def test_submission_internal_link_missing_target_clears_value(get_schema):
    entity = TestEntities.get(
        "PAGE",
        {
            "name": "Missing link target",
            "hash": "missing_link_pg",
            "form": {
                "name": "Links",
                "hash": "missing_link_form",
                "schema": "submission_integration_links",
            },
        },
    )
    entity.form.schema = get_schema("submission_integration_links")
    fetch_requests = []

    def missing_target(identifier, *, request):
        fetch_requests.append((identifier, request))
        return None

    with patch(
        "lagniappe.core.properties.form_links.Entities.fetch_one",
        side_effect=missing_target,
    ):
        entity.form_submission(WebFormSubmission({"top_link": "missing_target"}))

    assert fetch_requests == [("missing_target", Fetch.direct())]
    assert entity.properties.submission.fields["top_link"].value is None
    assert "submission" not in entity.db
