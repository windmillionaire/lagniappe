"""Proposal validation and deterministic schema repair coverage."""

import copy
from datetime import datetime, UTC

import pytest

from lagniappe.core import exceptions
from lagniappe.core.tools.ai import references as ai_references
from lagniappe.core.tools.ai.reporting.proposals import selection
from lagniappe.core.tools.ai.reporting.proposals import (
    validation as proposal_validation,
)


@pytest.mark.unit
@pytest.mark.parametrize("consumer,form_type", [("create_page", "page"), ("create_task", "task")])
def test_schema_repairs_keep_existing_fields_and_complete_unambiguous_structure(consumer, form_type):
    from lagniappe.core.tools.ai.reporting.proposals.repair import _complete_form_schema_fields

    proposal = {"actions": [
        {"id": "form", "type": "create_form", "data": {"name": "Details", "schema": [
            {"id": "input-name", "type": "input", "input": "email", "title": "Original"},
            {"type": "input", "placeholder": "Enter your name"},
            {"type": "input", "title": "Name"},
        ]}},
        {"id": "use", "type": consumer, "data": {"name": "Record", "form_action": "form"}},
        {"id": "schema", "type": "update_form_schema", "data": {"operations": [
            {"op": "add_field", "field": {"type": "checkbox", "label": "Ready"}},
        ]}},
    ]}
    before = copy.deepcopy(proposal)

    repaired = _complete_form_schema_fields(proposal)

    assert proposal == before
    created = repaired["actions"][0]["data"]
    assert created["form_type"] == form_type
    assert created["schema"][0] == before["actions"][0]["data"]["schema"][0]
    assert [field["id"] for field in created["schema"]] == ["input-name", "input-name-2", "input-name-3"]
    assert all(field["input"] == "text" for field in created["schema"][1:])
    field = repaired["actions"][2]["data"]["operations"][0]["field"]
    assert field["id"] == "checkbox-ready" and field["title"] == "Ready"
    assert _complete_form_schema_fields(repaired) is repaired


@pytest.mark.unit
def test_schema_repair_leaves_conflicting_form_usage_for_validation():
    from lagniappe.core.tools.ai.reporting.proposals.repair import _complete_form_schema_fields

    proposal = {"actions": [
        {"id": "form", "type": "create_form", "data": {"name": "Shared", "schema": []}},
        {"id": "page", "type": "create_page", "data": {"form_action": "form"}},
        {"id": "task", "type": "create_task", "data": {"form_action": "form"}},
    ]}
    assert _complete_form_schema_fields(proposal) is proposal
    assert "form_type" not in proposal["actions"][0]["data"]


@pytest.mark.unit
@pytest.mark.parametrize("action_type", ["create_page", "append_page_document", "replace_page_document"])
def test_validate_proposal_renders_page_document_markdown(action_type):
    proposal = {
        "summary": "Create a reference page.",
        "confidence": 0.9,
        "issues": [],
        "actions": [
            {
                "id": "create-reference",
                "type": action_type,
                "data": {
                    **({"name": "Reference"} if action_type == "create_page" else {"page_action": "page"}),
                    "document_markdown": (
                        "# Heading\n\n| Name | Value |\n| --- | --- |\n"
                        "| Safe | <script>alert('no')</script>Yes |"
                    ),
                },
            }
        ],
    }

    if action_type != "create_page":
        proposal["actions"].insert(0, {"id": "page", "type": "create_page", "data": {"name": "Reference"}})
    validated = proposal_validation.validate_proposal(proposal)
    data = validated["actions"][-1]["data"]

    assert "document_markdown" not in data
    assert "<h1>Heading</h1>" in data["document"]
    assert "<table>" in data["document"]
    assert "<script" not in data["document"]


@pytest.mark.unit
@pytest.mark.parametrize(
    "form_type,field",
    [
        (
            "task",
            {"id": "notice", "type": "html", "title": "Notice", "html": "<b>raw</b>"},
        ),
        (
            "task",
            {
                "id": "notice",
                "type": "html",
                "title": "Notice",
                "content_markdown": 3,
            },
        ),
        (
            "page",
            {
                "id": "notice",
                "type": "html",
                "title": "Notice",
                "content_markdown": "Notice",
            },
        ),
    ],
)
def test_validate_proposal_rejects_invalid_static_form_content(form_type, field):
    proposal = {
        "summary": "Create a form.",
        "confidence": 0.9,
        "issues": [],
        "actions": [
            {
                "id": "form",
                "type": "create_form",
                "data": {
                    "name": "Form",
                    "form_type": form_type,
                    "schema": [field],
                },
            }
        ],
    }

    with pytest.raises(exceptions.AIException):
        proposal_validation.validate_proposal(proposal)


@pytest.mark.unit
@pytest.mark.parametrize("field,diagnostic", [
    ({"type": "status"}, "only on task forms"),
    ({"type": "status", "status": None}, "status must be a list"),
    ({"type": "table", "columns": [{"type": "text"}]}, "requires? a non-empty id"),
    ({"type": "table", "columns": [{"id": "col_item", "type": "signature"}]}, "col_item.*unsupported type"),
    ({"type": "table", "columns": [{"id": "col_item", "type": "text"}] * 2}, "duplicate column id 'col_item'"),
    ({"type": "table", "columns": [{"id": "col_item", "type": "input", "input": ["text"]}]}, "unsupported input type"),
    ({"type": "link", "location": ["out"]}, "unsupported link location"),
    ({"type": "select", "options": [{"label": "First", "value": []}]}, "option values must be non-empty strings"),
    ({"type": "select", "options": [{"label": "First", "value": "a"}] * 2}, "Option values must be unique"),
    ({"type": "text", "visibility": [{"id": [], "value": True}]}, "unavailable field"),
    ({"type": "text", "content_markdown": "Notice"}, "only on static HTML fields"),
])
def test_create_form_review_validates_complete_field_definitions(field, diagnostic):
    proposal = {"summary": "Create a form", "confidence": 1, "actions": [
        {"id": "page-form", "type": "create_form", "data": {
            "name": "Details", "form_type": "page", "schema": [{"id": "field_custom", "title": "Details", **field}],
        }},
    ]}
    with pytest.raises(exceptions.AIException, match=diagnostic) as raised:
        proposal_validation.validate_proposal(proposal)
    assert "page-form" in str(raised.value) and "field_custom" in str(raised.value)


@pytest.mark.unit
def test_validate_proposal_accepts_virtual_user_kind_as_personal_page(monkeypatch):
    personal_hash = "abc123def456"
    monkeypatch.setattr(
        ai_references.cache,
        "get_details_by_hash",
        lambda hashes: {
            personal_hash: {
                "id": "personal-page-key",
                "kind": "user",
                "name": "Personal Page",
            }
        },
    )
    proposal = {
        "summary": "Add the requested personal task.",
        "confidence": 1,
        "issues": [],
        "actions": [
            {
                "id": "personal-task",
                "type": "create_task",
                "data": {
                    "name": "Review API access",
                    "page": f"hash:{personal_hash}",
                },
            }
        ],
    }

    validated = proposal_validation.validate_proposal(
        proposal,
        allowed_actions=("create_task",),
        validate_reference_kinds=True,
    )

    assert validated["actions"][0]["data"]["page"] == "personal-page-key"

    wrong_field = copy.deepcopy(proposal)
    wrong_field["actions"][0]["data"]["project"] = f"hash:{personal_hash}"
    with pytest.raises(exceptions.AIException, match="uses user .* as its project"):
        proposal_validation.validate_proposal(
            wrong_field,
            allowed_actions=("create_task",),
            validate_reference_kinds=True,
        )


@pytest.mark.unit
def test_validate_proposal_requires_create_task_page_reference():
    proposal = {
        "summary": "Create a task without a destination Page.",
        "confidence": 0.9,
        "issues": [],
        "actions": [
            {
                "id": "orphan-task",
                "type": "create_task",
                "data": {
                    "name": "Review AI Reports empty state",
                    "page_name": "Lagniappe",
                },
            }
        ],
    }

    with pytest.raises(
        exceptions.AIException,
        match=(
            r"Action orphan-task \(create_task\) requires data\.page "
            r"or data\.page_action\."
        ),
    ):
        proposal_validation.validate_proposal(proposal)


@pytest.mark.unit
def test_validate_proposal_rejects_unsafe_schema_update_operations():
    proposal = {
        "summary": "Delete an existing form field.",
        "confidence": 0.8,
        "issues": [],
        "actions": [
            {
                "id": "delete_payment_reference",
                "type": "update_form_schema",
                "data": {
                    "form": "invoice-form",
                    "operations": [
                        {"op": "delete_field", "schema_id": "input-reference"}
                    ],
                },
            }
        ],
    }

    with pytest.raises(exceptions.AIException, match="unsupported op"):
        proposal_validation.validate_proposal(proposal)


@pytest.mark.unit
def test_validate_proposal_requires_completed_root_task_targets():
    with pytest.raises(
        exceptions.AIException,
        match="target an existing task only for a completed occurrence",
    ):
        proposal_validation.validate_proposal(
            {
                "summary": "Invalid active task target.",
                "actions": [
                    {
                        "id": "active_task",
                        "type": "create_task",
                        "data": {
                            "name": "Lisinopril Prescription",
                            "page": "prescriptions-page",
                            "task": "lisinopril-task",
                        },
                    }
                ],
            }
        )

    proposal = {
        "summary": "Record two occurrences of one prescription.",
        "actions": [
            {
                "id": "lisinopril_current",
                "type": "create_task",
                "data": {
                    "name": "Lisinopril Prescription",
                    "page": "prescriptions-page",
                    "completed_on": "2025-03-01",
                },
            },
            {
                "id": "lisinopril_prior",
                "type": "create_task",
                "data": {
                    "name": "Lisinopril Prescription",
                    "page": "prescriptions-page",
                    "task_action": "lisinopril_current",
                    "completed_on": "2024-03-01",
                },
            },
        ],
    }
    assert (
        proposal_validation.validate_proposal(copy.deepcopy(proposal))["issues"] == []
    )

    proposal["actions"].append(
        {
            "id": "lisinopril_chained",
            "type": "create_task",
            "data": {
                "name": "Lisinopril Prescription",
                "page": "prescriptions-page",
                "task_action": "lisinopril_prior",
                "completed": True,
            },
        }
    )
    with pytest.raises(
        exceptions.AIException,
        match="earlier untargeted completed create_task",
    ):
        proposal_validation.validate_proposal(proposal)


@pytest.mark.unit
def test_validate_proposal_rejects_future_completed_dates(monkeypatch):
    monkeypatch.setattr(
        proposal_validation.dates,
        "user_today",
        lambda _user=None: datetime(2026, 8, 31, tzinfo=UTC),
    )
    proposal = {
        "summary": "Record a completed inspection.",
        "actions": [
            {
                "id": "inspection",
                "type": "create_task",
                "data": {
                    "name": "Hive Inspection",
                    "page": "hive-page",
                    "completed_on": "2026-09-01",
                },
            }
        ],
    }

    with pytest.raises(
        exceptions.AIException,
        match="completion date cannot be in the future",
    ):
        proposal_validation.validate_proposal(copy.deepcopy(proposal))

    proposal["actions"][0]["data"]["completed_on"] = "2026-08-31"
    assert proposal_validation.validate_proposal(proposal)["issues"] == []


@pytest.mark.unit
def test_validate_proposal_treats_action_like_submission_fields_as_content():
    proposal = {
        "summary": "Record contract and compensation details.",
        "issues": [],
        "actions": [
            {
                "id": "contracts_page",
                "type": "create_page",
                "data": {"name": "Contracts"},
            },
            {
                "id": "contract_task",
                "type": "create_task",
                "data": {
                    "name": "Nate Patrin 2021 contract",
                    "page_action": "contracts_page",
                    "submission": {
                        "action": (
                            "4,175.00 in nonemployee compensation. No federal "
                            "or state income tax withholding was reported."
                        ),
                        "payment_action": (
                            "2500 total payment for 100 capsule album reviews."
                        ),
                    },
                },
            },
        ],
    }

    validated = proposal_validation.validate_proposal(copy.deepcopy(proposal))

    assert (
        validated["actions"][1]["data"]["submission"]
        == proposal["actions"][1]["data"]["submission"]
    )


@pytest.mark.unit
def test_validate_proposal_requires_every_report_file_attachment(monkeypatch):
    monkeypatch.setattr(
        ai_references.cache,
        "get_details_by_hash",
        lambda hashes: {
            "aaaaaaaaaaaa": {"id": "first-file-id", "kind": "file"},
            "bbbbbbbbbbbb": {"id": "second-file-id", "kind": "file"},
        },
    )
    proposal = {
        "summary": "Attach one of two files.",
        "confidence": 0.7,
        "issues": [],
        "actions": [
            {
                "id": "attach_first",
                "type": "attach_file",
                "data": {
                    "entity": "existing-page",
                    "file": "hash:aaaaaaaaaaaa",
                },
            },
            {
                "id": "unresolved_second",
                "type": "attach_file",
                "data": {"file": "hash:bbbbbbbbbbbb"},
            },
        ],
    }

    with pytest.raises(
        exceptions.AIException,
        match=r"Missing report_file_ref values: hash:bbbbbbbbbbbb",
    ):
        proposal_validation.validate_proposal(
            proposal,
            required_file_refs=("hash:aaaaaaaaaaaa", "hash:bbbbbbbbbbbb"),
        )

    proposal["actions"][1]["data"]["entity"] = "existing-task"
    proposal["actions"][1]["type"] = "attach_file"

    validated = proposal_validation.validate_proposal(
        proposal,
        required_file_refs=("hash:aaaaaaaaaaaa", "hash:bbbbbbbbbbbb"),
    )
    assert validated["actions"][0]["data"]["file"] == "first-file-id"
    assert validated["actions"][1]["data"]["file"] == "second-file-id"


@pytest.mark.unit
def test_validate_proposal_requires_external_file_summaries(monkeypatch):
    monkeypatch.setattr(
        ai_references.cache,
        "get_details_by_hash",
        lambda hashes: {
            "aaaaaaaaaaaa": {"id": "first-file-id", "kind": "file"},
            "bbbbbbbbbbbb": {"id": "second-file-id", "kind": "file"},
        },
    )
    proposal = {
        "summary": "Attach and summarize two files.",
        "confidence": 0.9,
        "issues": [],
        "actions": [
            {
                "id": "attach_first",
                "type": "attach_file",
                "data": {"entity": "existing-page", "file": "hash:aaaaaaaaaaaa"},
            },
            {
                "id": "attach_second",
                "type": "attach_file",
                "data": {"entity": "existing-task", "file": "hash:bbbbbbbbbbbb"},
            },
        ],
    }
    required = ("hash:aaaaaaaaaaaa", "hash:bbbbbbbbbbbb")

    with pytest.raises(
        exceptions.AIException,
        match=r"Missing report_file_ref values: hash:aaaaaaaaaaaa, hash:bbbbbbbbbbbb",
    ):
        proposal_validation.validate_proposal(
            copy.deepcopy(proposal),
            required_file_refs=required,
            require_file_summaries=True,
        )

    proposal["actions"].extend(
        [
            {
                "id": "summarize_first",
                "type": "summarize_file",
                "data": {
                    "file": "hash:aaaaaaaaaaaa",
                    "summary": "The first source concerns Avery's contact details.",
                    "retrieval_terms": ["Avery", "contacts"],
                    "search": True,
                },
            },
            {
                "id": "summarize_second",
                "type": "summarize_file",
                "data": {
                    "file": "hash:bbbbbbbbbbbb",
                    "summary": "The second source records apiary maintenance.",
                    "retrieval_terms": ["apiary", "maintenance"],
                    "search": True,
                },
            },
        ]
    )

    validated = proposal_validation.validate_proposal(
        copy.deepcopy(proposal),
        required_file_refs=required,
        require_file_summaries=True,
    )
    assert validated["actions"][2]["data"]["file"] == "first-file-id"
    assert validated["actions"][3]["data"]["retrieval_terms"] == [
        "apiary",
        "maintenance",
    ]

    missing_terms = copy.deepcopy(proposal)
    missing_terms["actions"][2]["data"].pop("retrieval_terms")
    with pytest.raises(exceptions.AIException, match="exactly two distinct"):
        proposal_validation.validate_proposal(
            missing_terms,
            required_file_refs=required,
            require_file_summaries=True,
        )

    duplicate = copy.deepcopy(proposal)
    duplicate["actions"].append(
        {
            **copy.deepcopy(duplicate["actions"][3]),
            "id": "summarize_second_again",
        }
    )
    with pytest.raises(exceptions.AIException, match="exactly one summary"):
        proposal_validation.validate_proposal(
            duplicate,
            required_file_refs=required,
            require_file_summaries=True,
        )

    unexpected = copy.deepcopy(proposal)
    unexpected["actions"].append(
        {
            "id": "summarize_other",
            "type": "summarize_file",
            "data": {
                "file": "other-file-id",
                "summary": "This file is not part of the report.",
                "retrieval_terms": ["other", "unrelated"],
            },
        }
    )
    with pytest.raises(exceptions.AIException, match="must target uploads classified as organize"):
        proposal_validation.validate_proposal(
            unexpected,
            required_file_refs=required,
            require_file_summaries=True,
        )


@pytest.mark.unit
def test_toggle_proposal_action_skip_restores_dependencies():
    proposal = {
        "summary": "Create then attach.",
        "confidence": 0.9,
        "actions": [
            {"id": "category", "type": "create_category", "data": {}},
            {
                "id": "page",
                "type": "create_page",
                "data": {"name": "Scanned Page", "category_action": "category"},
            },
            {
                "id": "attachment",
                "type": "attach_file",
                "data": {"entity_action": "page", "file": "scan.pdf"},
            },
            {"id": "other", "type": "needs_review", "data": {}},
        ],
    }

    skipped = selection.toggle_proposal_action_skip(proposal, 0)

    assert skipped == {"changed": [1, 2, 3], "skipped": [1, 2, 3]}
    assert [action.get("skip") for action in proposal["actions"]] == [
        True,
        True,
        True,
        None,
    ]

    selection.toggle_proposal_action_indexes(proposal, 1, [0, 1])
    exact = selection.toggle_proposal_action_indexes(
        proposal,
        0,
        [0, 1],
        include_dependencies=False,
    )

    assert exact == {"changed": [1, 2], "skipped": [1, 2]}
    assert [action.get("skip") for action in proposal["actions"]] == [
        True,
        True,
        None,
        None,
    ]

    restored = selection.toggle_proposal_action_skip(proposal, 0)

    assert restored == {"changed": [1, 2, 3], "skipped": []}
    assert [action.get("skip") for action in proposal["actions"]] == [
        None,
        None,
        None,
        None,
    ]

    grouped = selection.toggle_proposal_action_indexes(proposal, 1, [0, 1])

    assert grouped == {"changed": [1, 2, 3], "skipped": [1, 2, 3]}
    assert [action.get("skip") for action in proposal["actions"]] == [
        True,
        True,
        True,
        None,
    ]


@pytest.mark.unit
def test_validate_proposal_create_note_home_and_page_rules():
    from testing.utility.ai_report_fakes import _permissioned_user, _test_user

    member = _permissioned_user("note-member", {})
    site_editor = _test_user("note-editor")

    home_proposal = {
        "summary": "Save a quick reminder note.",
        "confidence": 0.95,
        "issues": [],
        "actions": [
            {
                "id": "home-note",
                "type": "create_note",
                "data": {"body": "Call the roofer tomorrow"},
            }
        ],
    }
    validated_home = proposal_validation.validate_proposal(
        home_proposal, user=member
    )
    assert validated_home["actions"][0]["data"]["body"] == "Call the roofer tomorrow"

    page_proposal = {
        "summary": "Create a page and add a shared note.",
        "confidence": 0.95,
        "issues": [],
        "actions": [
            {"id": "page", "type": "create_page", "data": {"name": "Roofing"}},
            {
                "id": "page-note",
                "type": "create_note",
                "depends_on": ["page"],
                "data": {
                    "body": "Estimate arrived by email",
                    "page_action": "page",
                    "visibility": "everyone",
                },
            },
        ],
    }
    validated_page = proposal_validation.validate_proposal(
        page_proposal, user=member
    )
    assert validated_page["actions"][1]["data"]["visibility"] == "everyone"

    home_everyone = copy.deepcopy(home_proposal)
    home_everyone["actions"][0]["data"]["visibility"] = "everyone"
    with pytest.raises(exceptions.AIException, match="only site editors"):
        proposal_validation.validate_proposal(home_everyone, user=member)
    assert (
        proposal_validation.validate_proposal(home_everyone, user=site_editor)[
            "actions"
        ][0]["data"]["visibility"]
        == "everyone"
    )

    empty_body = copy.deepcopy(home_proposal)
    empty_body["actions"][0]["data"]["body"] = "   "
    with pytest.raises(exceptions.AIException, match="non-empty data.body"):
        proposal_validation.validate_proposal(empty_body, user=member)

    both_pages = copy.deepcopy(page_proposal)
    both_pages["actions"][1]["data"]["page"] = "page-key"
    with pytest.raises(exceptions.AIException, match="at most one of data.page"):
        proposal_validation.validate_proposal(both_pages, user=member)

    bad_visibility = copy.deepcopy(home_proposal)
    bad_visibility["actions"][0]["data"]["visibility"] = "public"
    with pytest.raises(exceptions.AIException, match="'private' or 'everyone'"):
        proposal_validation.validate_proposal(bad_visibility, user=member)


@pytest.mark.unit
def test_page_image_file_usage_and_action_validation():
    from lagniappe.core.tools.ai.planner import file_usage_schema, validate_file_usage
    from lagniappe.core.tools.ai.reporting.contracts.permissions import (
        allowed_report_actions,
    )
    from testing.utility.ai_report_fakes import _test_user

    assert file_usage_schema()["items"]["properties"]["usage"]["enum"] == [
        "evidence",
        "organize",
        "page_image",
        "document_image",
    ]

    usage = validate_file_usage(
        [{"file": "hash:aaaaaaaaaaaa", "usage": "page_image"}],
        ["hash:aaaaaaaaaaaa"],
    )
    assert usage == [{"file": "hash:aaaaaaaaaaaa", "usage": "page_image"}]

    with pytest.raises(exceptions.AIException, match="without instructions"):
        validate_file_usage(
            [{"file": "hash:aaaaaaaaaaaa", "usage": "page_image"}],
            ["hash:aaaaaaaaaaaa"],
            require_organization=True,
        )
    with pytest.raises(exceptions.AIException, match="evidence files only"):
        validate_file_usage(
            [{"file": "hash:aaaaaaaaaaaa", "usage": "page_image"}],
            ["hash:aaaaaaaaaaaa"],
            read_only=True,
        )

    # Public users never receive page image actions even if can_update_pages is true.
    public_user = _test_user("public-img-user")
    public_user.is_public = True
    public_allowed = allowed_report_actions(public_user)
    assert "set_page_image" not in public_allowed
    assert "remove_page_image" not in public_allowed

    # Valid create_page + set_page_image with page_image upload (no attach_file or summarize_file required).
    valid = {
        "summary": "Create page with cover photo.",
        "confidence": 0.95,
        "actions": [
            {"id": "new_page", "type": "create_page", "data": {"name": "Cabin"}},
            {
                "id": "cover",
                "type": "set_page_image",
                "depends_on": ["new_page"],
                "data": {"page_action": "new_page", "file": "file-1"},
            },
        ],
    }
    validated = proposal_validation.validate_proposal(
        valid,
        page_image_file_refs=["file-1"],
        require_file_summaries=True,
    )
    assert len(validated["actions"]) == 2

    # Missing set_page_image for a page_image upload is rejected.
    with pytest.raises(exceptions.AIException, match="classified as page_image"):
        proposal_validation.validate_proposal(
            {"summary": "No image action.", "confidence": 0.9, "actions": []},
            page_image_file_refs=["file-1"],
        )

    # Attaching or summarizing a page_image upload is rejected.
    attach_conflict = copy.deepcopy(valid)
    attach_conflict["actions"].append(
        {
            "id": "attach",
            "type": "attach_file",
            "depends_on": ["new_page"],
            "data": {"entity_action": "new_page", "file": "file-1"},
        }
    )
    with pytest.raises(exceptions.AIException, match="cannot be targeted by attach_file"):
        proposal_validation.validate_proposal(
            attach_conflict,
            page_image_file_refs=["file-1"],
        )

    summary_conflict = copy.deepcopy(valid)
    summary_conflict["actions"].append(
        {
            "id": "sum",
            "type": "summarize_file",
            "data": {
                "file": "file-1",
                "summary": "A cabin photo.",
                "retrieval_terms": ["cabin", "photo"],
            },
        }
    )
    with pytest.raises(exceptions.AIException, match="classified as organize"):
        proposal_validation.validate_proposal(
            summary_conflict,
            page_image_file_refs=["file-1"],
            require_file_summaries=True,
        )

    # page_action must reference an earlier create_page.
    bad_page_action = {
        "summary": "Bad page_action.",
        "confidence": 0.9,
        "actions": [
            {"id": "proj", "type": "create_project", "data": {"name": "Trips"}},
            {
                "id": "cover",
                "type": "set_page_image",
                "depends_on": ["proj"],
                "data": {"page_action": "proj", "file": "file-1"},
            },
        ],
    }
    with pytest.raises(exceptions.AIException, match="earlier create_page"):
        proposal_validation.validate_proposal(bad_page_action)

    # Reject both page and page_action.
    both_targets = {
        "summary": "Both targets.",
        "confidence": 0.9,
        "actions": [
            {"id": "new_page", "type": "create_page", "data": {"name": "Cabin"}},
            {
                "id": "cover",
                "type": "set_page_image",
                "depends_on": ["new_page"],
                "data": {"page": "page-1", "page_action": "new_page", "file": "file-1"},
            },
        ],
    }
    with pytest.raises(exceptions.AIException, match="exactly one of data.page or data.page_action"):
        proposal_validation.validate_proposal(both_targets)

    # Reject duplicate Page Image mutations targeting the same Page.
    duplicate_existing = {
        "summary": "Duplicate image edits.",
        "confidence": 0.9,
        "actions": [
            {
                "id": "first",
                "type": "set_page_image",
                "data": {"page": "page-1", "file": "file-1"},
            },
            {
                "id": "second",
                "type": "remove_page_image",
                "data": {"page": "page-1"},
            },
        ],
    }
    with pytest.raises(exceptions.AIException, match="duplicates a Page Image change"):
        proposal_validation.validate_proposal(duplicate_existing)

    # Reject remove_page_image targeting an action ref.
    bad_remove = {
        "summary": "Bad remove.",
        "confidence": 0.9,
        "actions": [
            {"id": "new_page", "type": "create_page", "data": {"name": "Cabin"}},
            {
                "id": "rm",
                "type": "remove_page_image",
                "depends_on": ["new_page"],
                "data": {"page": "$new_page"},
            },
        ],
    }
    with pytest.raises(exceptions.AIException, match="exact existing data.page"):
        proposal_validation.validate_proposal(bad_remove)


@pytest.mark.unit
def test_document_image_file_usage_and_proposal_validation():
    from lagniappe.core.tools.ai.planner import validate_file_usage

    usage = validate_file_usage(
        [{"file": "hash:bbbbbbbbbbbb", "usage": "document_image"}],
        ["hash:bbbbbbbbbbbb"],
    )
    assert usage == [{"file": "hash:bbbbbbbbbbbb", "usage": "document_image"}]

    with pytest.raises(exceptions.AIException, match="without instructions"):
        validate_file_usage(
            [{"file": "hash:bbbbbbbbbbbb", "usage": "document_image"}],
            ["hash:bbbbbbbbbbbb"],
            require_organization=True,
        )
    with pytest.raises(exceptions.AIException, match="evidence files only"):
        validate_file_usage(
            [{"file": "hash:bbbbbbbbbbbb", "usage": "document_image"}],
            ["hash:bbbbbbbbbbbb"],
            read_only=True,
        )

    # Valid create_page / append_page_document / replace_page_document embedding document_image uploads.
    for action in (
        {
            "id": "p1",
            "type": "create_page",
            "data": {
                "name": "Panel Guide",
                "document_markdown": '![Panel](doc-image:file-doc-1 "Main panel")',
            },
        },
        {
            "id": "a1",
            "type": "append_page_document",
            "data": {
                "page": "page-1",
                "document_markdown": "![Panel](doc-image:file-doc-1)",
            },
        },
        {
            "id": "r1",
            "type": "replace_page_document",
            "data": {
                "page": "page-1",
                "document_markdown": "![Panel](doc-image:file-doc-1)",
            },
        },
    ):
        validated = proposal_validation.validate_proposal(
            {
                "summary": "Embed inline document image.",
                "confidence": 0.95,
                "actions": [action],
            },
            document_image_file_refs=["file-doc-1"],
            require_file_summaries=True,
            preserve_document_markdown=True,
        )
        assert len(validated["actions"]) == 1

    # Missing document_markdown reference for a document_image upload is rejected.
    with pytest.raises(exceptions.AIException, match="classified as document_image"):
        proposal_validation.validate_proposal(
            {
                "summary": "Create page without embedding.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "p1",
                        "type": "create_page",
                        "data": {"name": "Empty", "document_markdown": "No images here."},
                    }
                ],
            },
            document_image_file_refs=["file-doc-1"],
            preserve_document_markdown=True,
        )

    # Targeting a document_image upload with attach_file is rejected.
    with pytest.raises(exceptions.AIException, match="cannot be targeted by attach_file"):
        proposal_validation.validate_proposal(
            {
                "summary": "Attach document_image.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "p1",
                        "type": "create_page",
                        "data": {
                            "name": "Panel",
                            "document_markdown": "![Panel](doc-image:file-doc-1)",
                        },
                    },
                    {
                        "id": "att",
                        "type": "attach_file",
                        "depends_on": ["p1"],
                        "data": {"entity_action": "p1", "file": "file-doc-1"},
                    },
                ],
            },
            document_image_file_refs=["file-doc-1"],
            preserve_document_markdown=True,
        )

    # Targeting a document_image upload with summarize_file is rejected.
    with pytest.raises(
        exceptions.AIException,
        match="summarize_file actions must target uploads classified as organize",
    ):
        proposal_validation.validate_proposal(
            {
                "summary": "Summarize document_image.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "p1",
                        "type": "create_page",
                        "data": {
                            "name": "Panel",
                            "document_markdown": "![Panel](doc-image:file-doc-1)",
                        },
                    },
                    {
                        "id": "sum",
                        "type": "summarize_file",
                        "data": {
                            "file": "file-doc-1",
                            "summary": "A panel photo.",
                            "retrieval_terms": ["panel", "photo"],
                        },
                    },
                ],
            },
            document_image_file_refs=["file-doc-1"],
            require_file_summaries=True,
            preserve_document_markdown=True,
        )


@pytest.mark.unit
def test_validate_proposal_does_not_prefix_entity_update_errors_with_update_form_schema(
    monkeypatch,
):
    from lagniappe.core.tools.ai.reporting import entity_updates, schema_updates

    monkeypatch.setattr(schema_updates, "prepare_schema_updates", lambda *_a, **_k: None)
    monkeypatch.setattr(
        entity_updates,
        "prepare_entity_updates",
        lambda *_a, **_k: (_ for _ in ()).throw(
            exceptions.ValidationError("Name cannot be blank.")
        ),
    )

    update_proposal = {
        "summary": "Rename page.",
        "confidence": 0.9,
        "actions": [
            {
                "id": "u1",
                "type": "update_page",
                "data": {"entity": "page-1", "changes": {"name": ""}},
            }
        ],
    }
    with pytest.raises(exceptions.AIException) as entity_err:
        proposal_validation.validate_proposal(
            update_proposal,
            user=object(),
            prepare_schema_changes=True,
        )
    assert str(entity_err.value) == "Name cannot be blank."
    assert not str(entity_err.value).startswith("update_form_schema:")

    # Schema-update validation errors still keep their update_form_schema prefix.
    monkeypatch.setattr(
        schema_updates,
        "prepare_schema_updates",
        lambda *_a, **_k: (_ for _ in ()).throw(
            exceptions.ValidationError("Unknown schema field.")
        ),
    )
    with pytest.raises(
        exceptions.AIException,
        match=r"^update_form_schema: Unknown schema field\.$",
    ):
        proposal_validation.validate_proposal(
            update_proposal,
            user=object(),
            prepare_schema_changes=True,
        )


@pytest.mark.unit
def test_validate_existing_reference_kinds_enforces_move_task_move_file_and_update_targets(
    monkeypatch,
):
    cached = {
        "page00000001": {"id": "page-1", "kind": "page", "name": "Alpha Page"},
        "user00000001": {"id": "user-page-1", "kind": "user", "name": "Personal"},
        "task00000001": {"id": "task-1", "kind": "task", "name": "Alpha Task"},
        "cat000000001": {"id": "cat-1", "kind": "category", "name": "Alpha Category"},
        "proj00000001": {"id": "proj-1", "kind": "project", "name": "Alpha Project"},
        "modl00000001": {"id": "model-1", "kind": "model", "name": "Alpha Model"},
        "file00000001": {"id": "file-1", "kind": "file", "name": "Alpha File"},
    }
    monkeypatch.setattr(
        ai_references.cache,
        "get_details_by_hash",
        lambda hashes: {h: cached[h] for h in hashes if h in cached},
    )

    def _validate(action):
        return proposal_validation.validate_proposal(
            {"summary": "Check reference kinds.", "confidence": 0.9, "actions": [action]},
            validate_reference_kinds=True,
        )

    # move_task validates to_page as page (and accepts user personal pages).
    with pytest.raises(
        exceptions.AIException,
        match="as its to_page reference; expected page",
    ):
        _validate(
            {
                "id": "mt-bad",
                "type": "move_task",
                "data": {"task": "hash:task00000001", "to_page": "hash:task00000001"},
            }
        )
    assert _validate(
        {
            "id": "mt-page",
            "type": "move_task",
            "data": {"task": "hash:task00000001", "to_page": "hash:page00000001"},
        }
    )
    assert _validate(
        {
            "id": "mt-user",
            "type": "move_task",
            "data": {"task": "hash:task00000001", "to_page": "hash:user00000001"},
        }
    )

    # move_file validates file, from_page, from_task, to_page, and to_task.
    move_file_cases = [
        ({"file": "hash:page00000001", "from_page": "hash:page00000001", "to_page": "hash:page00000001"}, "file", "file"),
        ({"file": "hash:file00000001", "from_page": "hash:task00000001", "to_page": "hash:page00000001"}, "from_page", "page"),
        ({"file": "hash:file00000001", "from_task": "hash:page00000001", "to_page": "hash:page00000001"}, "from_task", "task"),
        ({"file": "hash:file00000001", "from_page": "hash:page00000001", "to_page": "hash:file00000001"}, "to_page", "page"),
        ({"file": "hash:file00000001", "from_page": "hash:page00000001", "to_task": "hash:cat000000001"}, "to_task", "task"),
    ]
    for data, field, expected_kind in move_file_cases:
        with pytest.raises(
            exceptions.AIException,
            match=f"as its {field} reference; expected {expected_kind}",
        ):
            _validate({"id": f"mf-{field}", "type": "move_file", "data": data})
    assert _validate(
        {
            "id": "mf-ok",
            "type": "move_file",
            "data": {
                "file": "hash:file00000001",
                "from_page": "hash:page00000001",
                "to_task": "hash:task00000001",
            },
        }
    )

    # update_* actions validate their target entity kind.
    update_cases = [
        ("update_task", "hash:task00000001", "hash:page00000001", "task"),
        ("update_page", "hash:page00000001", "hash:task00000001", "page"),
        ("update_project", "hash:proj00000001", "hash:page00000001", "project"),
        ("update_model_task", "hash:modl00000001", "hash:task00000001", "model"),
        ("update_file", "hash:file00000001", "hash:page00000001", "file"),
        ("update_category", "hash:cat000000001", "hash:page00000001", "category"),
    ]
    for action_type, good_ref, bad_ref, expected_kind in update_cases:
        with pytest.raises(
            exceptions.AIException,
            match=f"as its entity reference; expected {expected_kind}",
        ):
            _validate(
                {
                    "id": f"bad-{action_type}",
                    "type": action_type,
                    "data": {"entity": bad_ref, "changes": {"name": "Renamed"}},
                }
            )
        assert _validate(
            {
                "id": f"ok-{action_type}",
                "type": action_type,
                "data": {"entity": good_ref, "changes": {"name": "Renamed"}},
            }
        )
    # update_page also accepts user-owned personal page hashes.
    assert _validate(
        {
            "id": "ok-update-user-page",
            "type": "update_page",
            "data": {"entity": "hash:user00000001", "changes": {"name": "Renamed"}},
        }
    )


@pytest.mark.unit
def test_display_reference_resolver_skips_opaque_content_fields_and_string_depends_on():
    from lagniappe.core.tools.ai.reporting.display import proposal_display_actions
    from lagniappe.core.tools.ai.reporting.display.references import (
        ProposalReferenceResolver,
    )
    from testing.utility.ai_report_fakes import _test_user
    from testing.utility.test_entities import TestEntities

    user = _test_user("display-opaque")
    proposal_payload = {
        "summary": "Keep unrelated action visible.",
        "confidence": 0.95,
        "actions": [
            {
                "id": "a1",
                "type": "create_project",
                "data": {"name": "Independent Project"},
            },
            {
                "id": "u1",
                "type": "update_artifact",
                "data": {
                    "file": "artifact-key",
                    "name": "$a1",
                    "artifact_html": "<p>$a1</p>",
                    "edits": [
                        {"old_text": "$a1", "new_text": "$a1_new"},
                    ],
                },
            },
            {
                "id": "t1",
                "type": "create_task",
                "data": {
                    "name": "$a1",
                    "description": "$a1",
                    "page": "page-key",
                    "submission": {"field_action": "$a1", "note": "action:a1"},
                },
            },
        ],
    }
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Opaque reference display test",
            "hash": "opaqueref001",
            "parent": user,
            "user": user,
            "proposal": proposal_payload,
        },
    )
    resolver = ProposalReferenceResolver(report.properties.proposal)

    assert resolver.referenced_action_ids(proposal_payload["actions"][1]) == set()
    assert resolver.referenced_action_ids(proposal_payload["actions"][2]) == set()
    assert resolver.referenced_action_ids(
        {"id": "d1", "type": "needs_review", "depends_on": "a2", "data": {}}
    ) == {"a2"}

    cards = proposal_display_actions(report.properties.proposal)
    card_ids = {card.get("id") for card in cards}
    assert "a1" in card_ids


@pytest.mark.unit
def test_create_task_rejects_assigned_to_when_completed(monkeypatch):
    from lagniappe.core import exceptions
    from lagniappe.core.tools.ai import references as ai_references
    from lagniappe.core.tools.ai.reporting.proposals.validation import validate_proposal

    monkeypatch.setattr(
        ai_references,
        "normalize_hash_references",
        lambda payload, **_kw: payload,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.proposals.validation.normalize_hash_references",
        lambda payload, **_kw: payload,
    )
    with pytest.raises(
        exceptions.AIException, match="cannot assign a completed occurrence"
    ):
        validate_proposal(
            {
                "summary": "Bad task",
                "actions": [
                    {
                        "type": "create_task",
                        "data": {
                            "page": "page-key-1",
                            "name": "Already done",
                            "completed": True,
                            "assigned_to": "user-page-key-2",
                        },
                    }
                ],
            },
            allowed_actions={"create_task"},
        )


@pytest.mark.unit
def test_validate_proposal_uses_action_aware_reference_allowlist(monkeypatch):
    from lagniappe.core.tools.ai.reporting.display.references import (
        ProposalReferenceResolver,
    )
    from testing.utility.ai_report_fakes import _test_user
    from testing.utility.test_entities import TestEntities

    monkeypatch.setattr(
        ai_references.cache,
        "get_details_by_hash",
        lambda _hashes: {},
    )
    proposal = {
        "summary": "Budget is $1,250.00 (action: confirm).",
        "confidence": 0.9,
        "actions": [
            {
                "id": "a1",
                "type": "create_page",
                "data": {
                    "name": "$500 Retainer",
                    "description": "$a1 and action:a1 are plain text",
                    "document_markdown": "$100 deposit due.\naction: send receipt",
                    "submission_empty_reason": "$0 owed",
                },
            },
            {
                "id": "f1",
                "type": "create_form",
                "data": {
                    "name": "Pricing",
                    "form_type": "page",
                    "schema": [
                        {
                            "id": "select-tier",
                            "type": "select",
                            "title": "Tier ($a1)",
                            "options": [
                                {"label": "$100", "value": "$a1"},
                                {"label": "Action", "value": "action:a1"},
                            ],
                        }
                    ],
                },
            },
            {
                "id": "n1",
                "type": "create_note",
                "data": {"body": "$a1 total due; action:a1 pending"},
            },
            {
                "id": "s1",
                "type": "skip",
                "data": {"note": "$a1"},
            },
            {
                "id": "r1",
                "type": "needs_review",
                "data": {"note": "$a1 needs confirmation", "questions": ["action:a1"]},
            },
            {
                "id": "sum1",
                "type": "summarize_file",
                "data": {
                    "file": "file-1",
                    "summary": "$a1 invoice summary",
                    "retrieval_terms": ["$a1", "action:a1"],
                },
            },
            {
                "id": "u1",
                "type": "update_page",
                "data": {
                    "entity": "page-1",
                    "changes": {
                        "name": "$200 Fee",
                        "description": "$a1 text",
                    },
                },
            },
        ],
    }

    validated = proposal_validation.validate_proposal(
        copy.deepcopy(proposal),
        preserve_document_markdown=True,
    )
    assert len(validated["actions"]) == len(proposal["actions"])

    # Prose matching "$a1" must not couple skip toggling or display grouping.
    skip_proposal = copy.deepcopy(proposal)
    assert selection.toggle_proposal_action_skip(skip_proposal, 0) == {
        "changed": [1],
        "skipped": [1],
    }
    user = _test_user("allowlist-display")
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Allowlist display",
            "hash": "allowlist001",
            "parent": user,
            "user": user,
            "proposal": copy.deepcopy(proposal),
        },
    )
    resolver = ProposalReferenceResolver(report.properties.proposal)
    for action in proposal["actions"][1:]:
        assert resolver.referenced_action_ids(action) == set()
    assert resolver.referenced_action_ids_from_value("$a1", "note", action_type="skip") == set()
    assert resolver.referenced_action_ids_from_value(
        "$a1", "note", action_type="update_note"
    ) == {"a1"}
    assert resolver.referenced_action_ids(
        {"id": "un1", "type": "update_note", "data": {"note": "$a1", "body": "$b1"}}
    ) == {"a1"}
    assert resolver.referenced_action_ids(
        {
            "id": "up1",
            "type": "update_project",
            "data": {
                "entity": "proj-1",
                "changes": {"model_tasks": ["$m1"], "name": "$b1"},
            },
        }
    ) == {"m1"}

    # Real action references in entity_updates relation fields are still validated.
    with pytest.raises(exceptions.AIException, match="unknown or later action missing"):
        proposal_validation.validate_proposal(
            {
                "summary": "Bad relation ref",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "u_bad",
                        "type": "update_project",
                        "data": {
                            "entity": "proj-1",
                            "changes": {"model_tasks": ["$missing"]},
                        },
                    }
                ],
            }
        )

    # update_note/delete_note treat note as a reference field, never opaque prose.
    for note_action_type in ("update_note", "delete_note"):
        with pytest.raises(exceptions.AIException, match="exact existing data.note"):
            proposal_validation.validate_proposal(
                {
                    "summary": "Bad note ref",
                    "confidence": 0.9,
                    "actions": [
                        {
                            "id": "bad_note",
                            "type": note_action_type,
                            "data": {"note": "$a1", **({"body": "hi"} if note_action_type == "update_note" else {})},
                        }
                    ],
                }
            )


@pytest.mark.unit
def test_toggle_proposal_action_indexes_mutates_in_place_with_resolvable_hashes(
    monkeypatch,
):
    page_hash = "abc123def456"

    def fail_if_called(_hashes):
        raise AssertionError("skip toggle must not resolve hash references")

    monkeypatch.setattr(ai_references.cache, "get_details_by_hash", fail_if_called)
    proposal = {
        "summary": "Create task with resolvable hash.",
        "confidence": 0.9,
        "actions": [
            {
                "id": "t1",
                "type": "create_task",
                "data": {"name": "Call vendor", "page": f"hash:{page_hash}"},
            },
            {
                "id": "n1",
                "type": "create_note",
                "data": {"body": "Follow up", "page": f"hash:{page_hash}"},
            },
        ],
    }

    result = selection.toggle_proposal_action_indexes(proposal, 0, [0])

    assert result == {"changed": [1], "skipped": [1]}
    assert proposal["actions"][0]["skip"] is True
    assert proposal["actions"][0]["data"]["page"] == f"hash:{page_hash}"
    assert "skip" not in proposal["actions"][1]

    restored = selection.toggle_proposal_action_skip(proposal, 0)
    assert restored == {"changed": [1], "skipped": []}
    assert "skip" not in proposal["actions"][0]

    with pytest.raises(exceptions.AIException, match="JSON object"):
        selection.toggle_proposal_action_skip("not-a-dict", 0)
    with pytest.raises(exceptions.AIException, match="include actions"):
        selection.toggle_proposal_action_skip({"actions": "bad"}, 0)
