"""Focused AI-report characterization coverage."""

import pytest

from lagniappe.core.definitions import Action
from lagniappe.core.entities import Entities
from lagniappe.core.entities.ai_report import AIReport
from lagniappe.core.tools.ai.reporting.contracts.actions import ALLOWED_ACTIONS
from lagniappe.core.tools.ai.reporting.display.registry import ACTION_DISPLAY_REGISTRY
from testing.utility.ai_report_fakes import (
    _patch_fake_keys,
    _permissioned_user,
    _test_file,
    _test_user,
)
from testing.utility.test_entities import TestEntities


@pytest.mark.unit
def test_ai_report_permissions_follow_creator_ownership():
    creator = _permissioned_user("report-creator", {})
    unrelated = _permissioned_user("unrelated-report-user", {})
    owner = _test_user("report-site-owner")
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Creator-owned report",
            "hash": "creator-owned-report",
            "parent": creator,
            "user": creator,
        },
    )

    assert report.allowed(Action.VIEW, user=creator)
    assert report.allowed(Action.DELETE, user=creator)
    assert not report.allowed(Action.PUBLISH, user=creator)
    assert report.allowed(Action.DELETE, user=owner)
    assert not report.allowed(Action.VIEW, user=unrelated)


@pytest.mark.unit
def test_ai_report_create_and_file_cleanup(monkeypatch):
    _patch_fake_keys(monkeypatch)
    user = _test_user("owner")
    file = _test_file()
    upload_manifest = [
        {
            "token": "signed-upload",
            "input_name": "tool-files",
            "filename": "scan.pdf",
        }
    ]

    report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Inbox report",
            "instructions": "Sort the uploaded scan.",
            "input_files": [file],
            "upload_manifest": upload_manifest,
        }
    )

    assert report.kind == "report"
    assert report.parent is user
    assert report.user is user
    assert report.format_version == 2
    assert report.instructions == "Sort the uploaded scan."
    assert report.input_files == [file]
    assert report.upload_manifest == upload_manifest
    assert report.status == "pending"
    assert report.pending is True
    assert report.note == "Thinking..."

    ask_report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Ask report",
            "instructions": "Has Leo been vaccinated for pertussis?",
        }
    )
    assert ask_report.kind == "report"
    assert ask_report.format_version == 2
    assert ask_report.input_files == []
    assert ask_report.note == "Thinking..."
    ask_report.proposal = {
        "summary": "Read the Shfl task.",
        "answer_html": (
            '<p>Read <a href="/tasks/task-1">Dance-Punk</a> and '
            '<a href="https://example.test/guide">Guide</a>.</p>'
            "<script>alert('bad')</script>"
        ),
        "actions": [],
    }
    assert '<a href="/tasks/task-1">Dance-Punk</a>' in (
        ask_report.properties.proposal.answer_html
    )
    assert '<a href="https://example.test/guide" rel="noopener noreferrer" target="_blank">Guide</a>' in (
        ask_report.properties.proposal.answer_html
    )
    assert "<script" not in ask_report.properties.proposal.answer_html

    create_report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Create report",
            "tool": "create",
            "instructions": "Draft a new workspace structure.",
        }
    )
    assert create_report.note == "Thinking..."

    assert [f for f in report.input_files if not f.has_references] == [file]
    file.db["page"] = "existing-page"
    assert [f for f in report.input_files if not f.has_references] == []


@pytest.mark.unit
def test_ai_report_process_state_stores_report_metadata(monkeypatch):
    _patch_fake_keys(monkeypatch)
    user = _test_user("process-state-owner")
    proposal = {"summary": "Ready to review.", "actions": []}
    result = {"status": "complete", "actions": []}

    report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Process report",
            "status": "ready",
            "pending": False,
            "summary": "Ready to review.",
            "proposal": proposal,
            "result": result,
            "deferred_job": {
                "key": "active-job-key",
                "idempotency_key": "active-idempotency-key",
            },
        }
    )

    assert report.status == "ready"
    assert report.pending is False
    assert report.proposal == proposal
    assert report.result == result
    assert report.deferred_job == {
        "key": "active-job-key",
        "idempotency_key": "active-idempotency-key",
    }
    assert report.properties.process.section == {
        "status": "ready",
        "summary": "Ready to review.",
        "proposal": proposal,
        "result": result,
        "deferred-job": {
            "key": "active-job-key",
            "idempotency_key": "active-idempotency-key",
        },
    }
    for key in [
        "status",
        "pending",
        "summary",
        "proposal",
        "result",
        "error",
        "deferred_job",
    ]:
        assert key not in report.db

    report.properties.process.retry(
        "AI quota is busy; retrying shortly...",
        result={"quota_retry": {"attempt": 1}},
    )
    assert report.status == "pending"
    assert report.pending is True
    assert report.error == "AI quota is busy; retrying shortly..."
    assert report.note == "AI quota is busy; retrying shortly..."
    assert report.result == {"quota_retry": {"attempt": 1}}

    report.properties.process.fail("The model is too busy right now. Try again later.")
    assert report.status == "failed"
    assert report.pending is False
    assert report.note == "The model is too busy right now. Try again later."

    report.properties.process.revise()
    assert report.status == "revising"
    assert report.pending is True
    assert report.proposal == proposal

    report.properties.process.revision_failed("Model returned no text content.")
    assert report.status == "complete"
    assert report.pending is False
    assert report.proposal == proposal
    assert report.summary == proposal["summary"]
    assert report.result is None
    assert report.error == "Model returned no text content."
    assert report.note == "Model returned no text content."

    ask_report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Ask process report",
            "tool": "ask",
        }
    )
    ask_report.properties.process.set_proposal(
        {"summary": "Answer only.", "actions": []},
    )
    ask_report.properties.process.revise()
    ask_report.properties.process.revision_failed("Model returned no text content.")
    assert ask_report.status == "complete"
    assert ask_report.pending is False
    assert ask_report.note == "Model returned no text content."


@pytest.mark.unit
def test_ai_report_display_registry_covers_action_contracts():
    assert set(ACTION_DISPLAY_REGISTRY) == ALLOWED_ACTIONS
    assert ACTION_DISPLAY_REGISTRY["complete_task"].prefix == "Complete Task"


@pytest.mark.unit
def test_ai_report_proposal_display_actions_show_decision_details(monkeypatch):
    _patch_fake_keys(monkeypatch)
    user = _test_user("proposal-detail-owner")
    file = _test_file("rhythm.pdf", "application/pdf")
    existing_form = TestEntities.get(
        "FORM",
        {
            "name": "Existing Contact",
            "hash": "existing-contact-form",
        },
    )
    existing_form.schema = [
        {
            "id": "select-status",
            "type": "select",
            "title": "Status",
            "options": [{"value": "active", "label": "Active"}],
        },
        {
            "id": "link-vehicle",
            "type": "link",
            "title": "Vehicle",
            "location": "in",
        },
    ]
    linked_page = TestEntities.get(
        "PAGE",
        {
            "name": "Civic",
            "hash": "ahZkZW1vLWV4YW1wbGUtcHJvamVjdHILEgRwYWdlGICAgICAgICAAQ",
        },
    )
    existing_entities = {
        existing_form.urlsafe_key: existing_form,
        linked_page.urlsafe_key: linked_page,
    }
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *identifiers, **_kwargs: [
            existing_entities[identifier]
            for identifier in identifiers
            if identifier in existing_entities
        ],
    )
    report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Proposal detail report",
            "input_files": [file],
            "proposal": {
                "summary": "Use Reading with the Articles form.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "article_form",
                        "type": "create_form",
                        "data": {
                            "name": "Articles",
                            "form_type": "page",
                            "schema": [
                                {
                                    "id": "input-title",
                                    "type": "input",
                                    "title": "Title",
                                }
                            ],
                        },
                    },
                    {
                        "id": "reading",
                        "type": "create_category",
                        "data": {"name": "Reading", "form_action": "article_form"},
                    },
                    {
                        "id": "page",
                        "type": "create_page",
                        "display_label": "Rhythm in Language",
                        "data": {
                            "name": "Rhythm in Language",
                            "category_action": "reading",
                            "form_action": "article_form",
                        },
                    },
                    {
                        "id": "attachment",
                        "type": "attach_file",
                        "data": {'entity_action': "page", "file": "rhythm.pdf"},
                    },
                    {
                        "id": "summary",
                        "type": "summarize_file",
                        "display_label": "Summarize for search",
                        "data": {
                            "file": "rhythm.pdf",
                            "summary": "Psycholinguistic article about rhythm and language processing.",
                            "search": True,
                        },
                    },
                    {
                        "id": "task_form",
                        "type": "create_form",
                        "data": {
                            "name": "Reading Task",
                            "form_type": "task",
                            "schema": [
                                {
                                    "id": "textarea-notes",
                                    "type": "textarea",
                                    "title": "Notes",
                                },
                                {
                                    "id": "table-actions",
                                    "type": "table",
                                    "title": "Action Items",
                                    "columns": [
                                        {
                                            "id": "row-action",
                                            "type": "input",
                                            "title": "Action",
                                        },
                                        {
                                            "id": "row-complete",
                                            "type": "checkbox",
                                            "title": "Complete",
                                        },
                                    ],
                                },
                                {
                                    "id": "todo-checklist",
                                    "type": "todo",
                                    "title": "Checklist",
                                },
                                {
                                    "id": "signature-approval",
                                    "type": "signature",
                                    "title": "Approval",
                                },
                                {
                                    "id": "html-document",
                                    "type": "html",
                                    "title": "Document",
                                    "content_markdown": "## Required reading",
                                },
                                {
                                    "id": "link-source",
                                    "type": "link",
                                    "location": "out",
                                    "title": "Source",
                                },
                            ],
                        },
                    },
                    {
                        "id": "read_task",
                        "type": "create_task",
                        "display_label": "Read Rhythm",
                        "data": {
                            "page_action": "page",
                            "form_action": "task_form",
                            "submission": {
                                "textarea-notes": "Ready to read",
                                "table-actions": {
                                    "rows": [
                                        {
                                            "row-action": "Call Avery",
                                            "row-complete": False,
                                        }
                                    ]
                                },
                                "todo-checklist": {
                                    "items": [
                                        {"text": "Call Avery", "checked": True},
                                        {"text": "Send notes", "checked": False},
                                    ]
                                },
                                "signature-approval": "signature-approval",
                                "html-document": "<p>Prepared document</p>",
                                "link-source": {
                                    "title": "Official page",
                                    "url": "https://example.test/source",
                                },
                            },
                        },
                    },
                    {
                        "id": "existing",
                        "type": "create_page",
                        "data": {
                            "name": "Existing category page",
                            "category": "ahBSYWduaWFwcGUtNDU5MTAwchMLEgZtb2RlbBgYgICA2M",
                            "category_name": "Reading",
                            "form": existing_form.urlsafe_key,
                            "form_name": "Existing Contact",
                            "submission": {
                                "select-status": "active",
                                "link-vehicle": linked_page.urlsafe_key,
                            },
                        },
                    },
                    {
                        "id": "raw_only",
                        "type": "create_task",
                        "data": {
                            "name": "Raw reference task",
                            "page": "ahBSYWduaWFwcGUtNDU5MTAwchILEgRwYWdlGICAgM",
                            "project": "ahBSYWduaWFwcGUtNDU5MTAwchILEgdwcm9qZWN0GICAgN",
                            "completed": True,
                        },
                    },
                    {
                        "id": "cleanup",
                        "type": "suggest_page_deletion",
                        "data": {
                            "page": "ahBSYWduaWFwcGUtNDU5MTAwchILEgRwYWdlGICAgM",
                            "page_name": "Raw source page",
                        },
                    },
                ],
            },
        }
    )

    actions = report.properties.proposal.display_actions

    assert [action["display_label"] for action in actions] == [
        "Page: Rhythm in Language (new)",
        "Page: Existing category page (new)",
        "Task: Raw reference task (new)",
    ]
    assert actions[0]["action_index"] == 3
    assert actions[0]["group_action_indexes"] == [1, 2, 3, 4, 5, 6, 7]
    assert actions[0]["details"] == [
        {"label": "Category", "value": "Reading (new)", "kind": "category"},
        {"label": "Form", "value": "Articles (new)", "kind": "form"},
        {"label": "Submission", "value": "missing", "kind": "default"},
    ]
    assert actions[0]["support"] == [
        {
            "label": "Attached File",
            "value": "rhythm",
            "kind": "file",
            "details": [],
            "support": [
                {
                    "label": "Summary",
                    "value": "Psycholinguistic article about rhythm and language processing.",
                    "kind": "file",
                    "details": [],
                    "support": [],
                    "skip": None,
                    "action_index": 5,
                    "group_action_indexes": [5],
                }
            ],
            "skip": None,
            "action_index": 4,
            "group_action_indexes": [4],
        },
        {
            "label": "Task",
            "value": "Read Rhythm (new)",
            "kind": "task",
            "details": [
                {"label": "Form", "value": "Reading Task (new)", "kind": "form"},
                {
                    "label": "Submission",
                    "value": "created",
                    "kind": "default",
                    "items": [
                        {
                            "label": "Notes",
                            "value": "Ready to read",
                            "kind": "default",
                        },
                        {
                            "label": "Action Items",
                            "value": "1 row",
                            "kind": "default",
                        },
                        {
                            "label": "Checklist",
                            "value": "2 items (1 complete)",
                            "kind": "default",
                        },
                        {
                            "label": "Approval",
                            "value": "Provided",
                            "kind": "default",
                        },
                        {
                            "label": "Document",
                            "value": "Content provided",
                            "kind": "default",
                        },
                        {
                            "label": "Source",
                            "value": "Official page",
                            "kind": "default",
                        },
                    ],
                },
            ],
            "support": [],
            "skip": None,
            "action_index": 7,
            "group_action_indexes": [7],
        },
    ]
    assert actions[1]["details"] == [
        {"label": "Category", "value": "Reading", "kind": "category"},
        {"label": "Form", "value": "Existing Contact", "kind": "form"},
        {
            "label": "Submission",
            "value": "created",
            "kind": "default",
            "items": [
                {"label": "Status", "value": "Active", "kind": "default"},
                {"label": "Vehicle", "value": "Civic", "kind": "default"},
            ],
        },
    ]
    assert actions[2]["details"] == [
        {
            "label": "Page",
            "value": "ahBSYWduaWFwcGUtNDU5MTAwchILEgRwYWdlGICAgM",
            "kind": "page",
        },
        {
            "label": "Project",
            "value": "ahBSYWduaWFwcGUtNDU5MTAwchILEgdwcm9qZWN0GICAgN",
            "kind": "project",
        },
        {"label": "Status", "value": "Completed", "kind": "default"},
    ]


@pytest.mark.unit
def test_ai_report_proposal_display_actions_show_empty_submission_reason():
    user = _test_user("proposal-empty-submission-owner")
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Empty submission display report",
            "hash": "proposal-empty-submission-report",
            "parent": user,
            "user": user,
            "proposal": {
                "summary": "Create provider page.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "page",
                        "type": "create_page",
                        "data": {
                            "name": "Provider",
                            "form_name": "Doctor",
                            "submission": {},
                            "submission_needed": False,
                            "submission_empty_reason": (
                                "No submission fields were filled from the available evidence."
                            ),
                        },
                    },
                ],
            },
        },
    )

    actions = report.properties.proposal.display_actions

    assert actions[0]["details"] == [
        {"label": "Form", "value": "Doctor", "kind": "form"},
        {
            "label": "Submission",
            "value": "No submission fields were filled from the available evidence.",
            "kind": "default",
        },
    ]


@pytest.mark.unit
def test_ai_report_proposal_display_actions_group_move_files_under_target_page(
    monkeypatch,
):
    _patch_fake_keys(monkeypatch)
    user = _test_user("proposal-move-file-owner")
    report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Move file proposal",
            "proposal": {
                "summary": "Move existing family record files to one page.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "family_records",
                        "type": "create_page",
                        "data": {"name": "Family Records"},
                    },
                    {
                        "id": "move_richardson",
                        "type": "move_file",
                        "data": {
                            "file": "existing-file-1",
                            "display_name": "Richardson Family Records.pdf",
                            "from_page": "old-page-1",
                            "from_page_name": "Old Family Records",
                            "to_page_action": "family_records",
                        },
                    },
                    {
                        "id": "move_strathdee",
                        "type": "move_file",
                        "data": {
                            "file": "existing-file-2",
                            "file_name": "Strathdee Family Records.pdf",
                            "source_page": "old-page-2",
                            "source_page_name": "Archived Records",
                            "to_page": "$family_records",
                        },
                    },
                ],
            },
        }
    )

    actions = report.properties.proposal.display_actions

    assert [action["display_label"] for action in actions] == [
        "Page: Family Records (new)"
    ]
    assert actions[0]["group_action_indexes"] == [1, 2, 3]
    assert actions[0]["support"] == [
        {
            "label": "Move File",
            "value": "Richardson Family Records.pdf",
            "kind": "file",
            "details": [
                {"label": "From Page", "value": "Old Family Records", "kind": "page"}
            ],
            "support": [],
            "skip": None,
            "action_index": 2,
            "group_action_indexes": [2],
        },
        {
            "label": "Move File",
            "value": "Strathdee Family Records.pdf",
            "kind": "file",
            "details": [
                {"label": "From Page", "value": "Archived Records", "kind": "page"}
            ],
            "support": [],
            "skip": None,
            "action_index": 3,
            "group_action_indexes": [3],
        },
    ]


@pytest.mark.unit
def test_ai_report_proposal_display_actions_humanize_generated_action_ids(
    monkeypatch,
):
    _patch_fake_keys(monkeypatch)
    user = _test_user("proposal-humanized-action-owner")
    report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Rough move proposal",
            "proposal": {
                "summary": "Move family records.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "create_family_records_page",
                        "type": "create_page",
                        "data": {},
                    },
                    {
                        "id": "move_file_richardson",
                        "type": "move_file",
                        "data": {
                            "file": "richardson-file-id",
                            "from_page": "old-page-id",
                            "from_page_name": "Old Family Records",
                            "to_page_action": "create_family_records_page",
                        },
                    },
                ],
            },
        }
    )

    actions = report.properties.proposal.display_actions

    assert [action["display_label"] for action in actions] == [
        "Page: Family Records (new)"
    ]
    assert actions[0]["support"][0]["value"] == "Richardson"


@pytest.mark.unit
def test_ai_report_proposal_display_actions_show_existing_page_category_for_attachments(
    monkeypatch,
):
    _patch_fake_keys(monkeypatch)
    user = _test_user("proposal-existing-page-category-owner")
    category = TestEntities.get(
        "CATEGORY", {"name": "School Records", "hash": "school-records-category"}
    )
    page = TestEntities.get("PAGE", {"name": "Lucy Olive Wright", "hash": "lucy-page"})
    page.model = category
    file = _test_file("Lucy SS.pdf", "application/pdf")
    entity_map = {entity.urlsafe_key: entity for entity in (category, page)}
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *refs, request: [entity_map[ref] for ref in refs if ref in entity_map],
    )
    report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Existing page category proposal",
            "input_files": [file],
            "proposal": {
                "summary": "Attach the scan to an existing school page.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "attach_lucy_ss",
                        "type": "attach_file",
                        "data": {
                            'entity': page.urlsafe_key,
                            "file": file.urlsafe_key,
                        },
                    },
                ],
            },
        }
    )

    actions = report.properties.proposal.display_actions

    assert [action["display_label"] for action in actions] == [
        "Page: Lucy Olive Wright"
    ]
    assert actions[0]["details"] == [
        {"label": "Category", "value": "School Records", "kind": "category"},
    ]
    assert actions[0]["support"] == [
        {
            "label": "Attached File",
            "value": "Lucy SS",
            "kind": "file",
            "details": [],
            "support": [],
            "skip": None,
            "action_index": 1,
            "group_action_indexes": [1],
        }
    ]


@pytest.mark.unit
def test_ai_report_proposal_display_actions_resolve_normalized_entity_refs(
    monkeypatch,
):
    _patch_fake_keys(monkeypatch)
    user = _test_user("proposal-normalized-ref-owner")
    category = TestEntities.get(
        "CATEGORY", {"name": "Pettis", "hash": "pettis-category"}
    )
    form = TestEntities.get("FORM", {"name": "Contractor", "hash": "contractor-form"})
    project = TestEntities.get(
        "PROJECT", {"name": "Home Remodeling", "hash": "home-remodeling-project"}
    )
    model = TestEntities.get(
        "MODEL_TASK",
        {"name": "Invoices", "hash": "invoice-model"},
        project=project,
    )
    page = TestEntities.get("PAGE", {"name": "Landscape Pros", "hash": "pros-page"})
    page.model = category
    entity_map = {
        entity.urlsafe_key: entity for entity in (category, form, project, model, page)
    }
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *refs, request: [entity_map[ref] for ref in refs if ref in entity_map],
    )
    report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Normalized refs",
            "proposal": {
                "summary": "Use existing structure.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "page",
                        "type": "create_page",
                        "data": {
                            "name": "Landscape Nirvana",
                            "category": category.urlsafe_key,
                            "form": form.urlsafe_key,
                        },
                    },
                    {
                        "id": "task",
                        "type": "create_task",
                        "data": {
                            "name": "Invoice 1420",
                            "page": page.urlsafe_key,
                            "project": project.urlsafe_key,
                            "model": model.urlsafe_key,
                        },
                    },
                ],
            },
        }
    )

    actions = report.properties.proposal.display_actions

    assert actions[0]["details"] == [
        {"label": "Category", "value": "Pettis", "kind": "category"},
        {"label": "Form", "value": "Contractor", "kind": "form"},
        {"label": "Submission", "value": "missing", "kind": "default"},
    ]
    assert actions[1]["display_label"] == "Page: Landscape Pros"
    assert actions[1]["details"] == [
        {"label": "Category", "value": "Pettis", "kind": "category"},
    ]
    assert actions[1]["support"] == [
        {
            "label": "Task",
            "value": "Invoice 1420 (new)",
            "kind": "task",
            "details": [
                {"label": "Project", "value": "Home Remodeling", "kind": "project"},
                {"label": "Model Task", "value": "Invoices", "kind": "model"},
            ],
            "support": [],
            "skip": None,
            "action_index": 2,
            "group_action_indexes": [2],
        }
    ]


@pytest.mark.unit
def test_ai_report_proposal_display_actions_group_completed_task_events(monkeypatch):
    _patch_fake_keys(monkeypatch)
    user = _test_user("proposal-history-owner")
    file = _test_file("2023-06-24 jeep registration.pdf", "application/pdf")
    report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "Task history proposal",
            "input_files": [file],
            "proposal": {
                "summary": "Track the Jeep registration as a completed task.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "jeep",
                        "type": "create_page",
                        "data": {"name": "Jeep"},
                    },
                    {
                        "id": "registration_event",
                        "type": "create_task",
                        "display_label": "Record completed registration",
                        "data": {
                            "name": "Registration",
                            "page_action": "jeep",
                            "completed_on": "2023-06-24",
                        },
                    },
                    {
                        "id": "attach_registration_scan",
                        "type": "attach_file",
                        "data": {
                            'entity_action': "registration_event",
                            "file": "2023-06-24 jeep registration.pdf",
                        },
                    },
                    {
                        "id": "existing_history",
                        "type": "create_task",
                        "display_label": "Existing oil change history",
                        "data": {
                            "name": "Oil Change",
                            "page": "page-existing",
                            "page_name": "Jeep",
                            "task": "oil-change-task",
                            "task_name": "Oil Change",
                            "completed_on": "2023-01-12",
                        },
                    },
                    {
                        "id": "attach_oil_change_scan",
                        "type": "attach_file",
                        "data": {
                            'entity_action': "existing_history",
                            "file": "2023-06-24 jeep registration.pdf",
                        },
                    },
                ],
            },
        }
    )

    actions = report.properties.proposal.display_actions

    assert [action["display_label"] for action in actions] == [
        "Page: Jeep (new)",
        "Page: Jeep",
    ]
    task_support = actions[0]["support"][0]
    assert task_support["label"] == "Task"
    assert task_support["value"] == "Registration (new)"
    assert {"label": "Completed On", "value": "2023-06-24", "kind": "default"} in (
        task_support["details"]
    )
    assert task_support["support"][0]["label"] == "Attached File"
    assert task_support["support"][0]["value"] == "2023-06-24 jeep registration"
    assert {1, 2}.issubset(set(actions[0]["group_action_indexes"]))
    existing_task_support = actions[1]["support"][0]
    assert existing_task_support["label"] == "Task"
    assert existing_task_support["value"] == "Oil Change (existing task)"
    assert {"label": "Task", "value": "Oil Change", "kind": "task"} in (
        existing_task_support["details"]
    )
    assert {"label": "Completed On", "value": "2023-01-12", "kind": "default"} in (
        existing_task_support["details"]
    )
    assert existing_task_support["support"][0]["label"] == "Attached File"
    assert existing_task_support["support"][0]["value"] == (
        "2023-06-24 jeep registration"
    )


@pytest.mark.unit
@pytest.mark.parametrize("origin", ["api", "email", "web"])
def test_proposal_action_summary_counts_actions_without_predicting_records(origin):
    user = _test_user("action-count-owner")
    report = TestEntities.get("REPORT", {"name": "Count actions", "hash": "count-actions", "parent": user, "user": user})
    report.origin = origin
    report.proposal = {"actions": [
        {"id": "current", "type": "create_task", "data": {"completed": True}},
        {"type": "create_task", "skip": True, "data": {"task_action": "current", "completed": True}},
        {"type": "needs_review", "data": {"note": "Check identity"}},
    ]}
    expected = {"total": 3, "by_type": {"create_task": 2, "needs_review": 1}}
    if origin == "api":
        expected["maximum"] = 100
    assert report.properties.proposal.action_summary == expected
    report.proposal = None
    expected.update(total=0, by_type={})
    assert report.properties.proposal.action_summary == expected


@pytest.mark.unit
def test_ai_report_proposal_display_renders_page_image_preview_and_remove(monkeypatch):
    import json
    from lagniappe.core.entities import Entities
    from testing.utility.ai_report_fakes import FakeKey

    _patch_fake_keys(monkeypatch)
    user = _test_user("page-image-display-owner")
    page = TestEntities.get("PAGE", {"name": "Sunset Beach", "hash": "sunsetpage01"})

    def _real_file(key_name, name, filename, mimetype):
        f = Entities.FILE(FakeKey(key_name))
        f.kind = "file"
        f.name = name
        f.filename = filename
        f.mimetype = mimetype
        f.db["assets"] = json.dumps(
            {"file": {"type": "file", "path": filename, "visibility": "private"}}
        )
        return f

    staged_file = _real_file("staged-file-key", "cover", "cover.png", "image/png")
    workspace_file = _real_file(
        "workspace-file-key", "existing-photo", "existing-photo.webp", "image/webp"
    )
    existing_entities = {
        page.urlsafe_key: page,
        workspace_file.urlsafe_key: workspace_file,
    }
    monkeypatch.setattr(
        "lagniappe.core.entities.Entities.fetch",
        lambda *keys, request=None: [
            existing_entities[key] for key in keys if key in existing_entities
        ],
    )
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Page image preview",
            "hash": "page-image-preview",
            "parent": user,
            "user": user,
            "input_files": [staged_file],
            "proposal": {
                "summary": "Update page images.",
                "actions": [
                    {
                        "id": "set-staged",
                        "type": "set_page_image",
                        "data": {
                            "page": page.urlsafe_key,
                            "file": staged_file.urlsafe_key,
                        },
                        "_page_image": {
                            "replaces_existing": True,
                            "content_type": "image/png",
                        },
                    },
                    {
                        "id": "set-workspace",
                        "type": "set_page_image",
                        "data": {
                            "page": page.urlsafe_key,
                            "file": workspace_file.urlsafe_key,
                        },
                    },
                    {
                        "id": "remove-img",
                        "type": "remove_page_image",
                        "data": {"page": page.urlsafe_key},
                    },
                ],
            },
        },
    )

    actions = report.properties.proposal.display_actions
    assert [action["display_label"] for action in actions] == [
        "Set Page Image: set-staged",
        "Set Page Image: set-workspace",
        "Remove Page Image: remove-img",
    ]
    staged_details = actions[0]["details"]
    assert {"label": "Page", "value": "Sunset Beach", "kind": "page"} in staged_details
    assert {"label": "File", "value": "cover", "kind": "file"} in staged_details
    assert {
        "label": "Action",
        "value": "Replaces existing page image",
        "kind": "default",
    } in staged_details
    staged_preview = next(d for d in staged_details if d.get("preview") == "image")
    assert staged_preview["value"].startswith("/assets/")
    assert staged_file.urlsafe_key in staged_preview["value"]
    assert staged_preview["alt"] == "cover"

    workspace_preview = next(
        d for d in actions[1]["details"] if d.get("preview") == "image"
    )
    assert workspace_preview["value"].startswith("/assets/")
    assert workspace_file.urlsafe_key in workspace_preview["value"]

    assert actions[2]["details"] == [
        {"label": "Page", "value": "Sunset Beach", "kind": "page"}
    ]


@pytest.mark.unit
def test_document_image_browser_preview_thumbnails_are_same_origin(monkeypatch):
    import json
    from lagniappe.core.entities import Entities
    from testing.utility.ai_report_fakes import FakeKey

    _patch_fake_keys(monkeypatch)
    user = _test_user("doc-preview-user")
    page = Entities.PAGE(FakeKey("guideprev001"))
    page.kind = "page"
    page.name = "Guide Page"
    page.db["hash"] = "guideprev001"
    page.db["assets"] = json.dumps(
        {
            "image_existing9": {
                "type": "image",
                "path": "guideprev001_image_existing9.png",
                "visibility": "private",
            }
        }
    )

    def _real_file(key_name, name, filename):
        f = Entities.FILE(FakeKey(key_name))
        f.kind = "file"
        f.name = name
        f.filename = filename
        f.mimetype = "image/png"
        f.db["assets"] = json.dumps(
            {"file": {"type": "file", "path": filename, "visibility": "private"}}
        )
        return f

    staged_file = _real_file("staged-doc-key", "staged-panel", "staged-panel.png")
    workspace_file = _real_file(
        "workspace-doc-key", "workspace-diagram", "workspace-diagram.png"
    )

    lookup = {
        page.urlsafe_key: page,
        workspace_file.urlsafe_key: workspace_file,
    }
    monkeypatch.setattr(
        "lagniappe.core.entities.Entities.fetch",
        lambda *ids, **_k: [lookup[i] for i in ids if i in lookup],
    )

    report = TestEntities.get(
        "REPORT",
        {
            "name": "Doc image previews",
            "hash": "doc-img-preview",
            "parent": user,
            "user": user,
            "input_files": [staged_file],
            "proposal": {
                "summary": "Create and update pages with inline images.",
                "actions": [
                    {
                        "id": "new-page",
                        "type": "create_page",
                        "data": {
                            "name": "Panel Notes",
                            "document_markdown": (
                                f'![Breaker panel](doc-image:{staged_file.urlsafe_key} "Main panel")\n\n'
                                f"![Wiring](doc-image:{workspace_file.urlsafe_key})\n\n"
                                "![Untrusted](https://evil.example/hotlink.png)"
                            ),
                        },
                    },
                    {
                        "id": "replace-page",
                        "type": "replace_page_document",
                        "data": {
                            "page": page.urlsafe_key,
                            "document_markdown": (
                                '![Kept photo](doc-image:image_existing9 "Existing")\n\n'
                                f"![New photo](doc-image:{staged_file.urlsafe_key})"
                            ),
                        },
                    },
                ],
            },
        },
    )

    actions = report.properties.proposal.display_actions
    create_previews = [d for d in actions[0]["details"] if d.get("preview") == "image"]
    assert len(create_previews) == 2
    assert create_previews[0]["label"] == "Image 1"
    assert create_previews[0]["value"].startswith("/assets/")
    assert staged_file.urlsafe_key in create_previews[0]["value"]
    assert create_previews[0]["alt"] == "Breaker panel"
    assert create_previews[1]["label"] == "Image 2"
    assert create_previews[1]["value"].startswith("/assets/")
    assert workspace_file.urlsafe_key in create_previews[1]["value"]
    assert create_previews[1]["alt"] == "Wiring"
    assert all("evil.example" not in str(d.get("value")) for d in create_previews)

    replace_previews = [d for d in actions[1]["details"] if d.get("preview") == "image"]
    assert len(replace_previews) == 2
    assert replace_previews[0]["value"].startswith("/assets/")
    assert "image_existing9" in replace_previews[0]["value"]
    assert replace_previews[1]["value"].startswith("/assets/")
    assert staged_file.urlsafe_key in replace_previews[1]["value"]


def test_ai_report_proposal_display_actions_format_entity_update_submission_diffs(
    monkeypatch,
):
    from lagniappe.core.entities import Entities

    task_form = TestEntities.get(
        "FORM",
        {
            "name": "Scene Form",
            "form_type": "task",
        },
    )
    task_form.schema = [
        {"id": "link-campaign", "type": "link", "location": "in", "title": "Campaign"},
        {
            "id": "select-type",
            "type": "select",
            "title": "Scene Type",
            "options": [
                {"value": "combat", "label": "Combat Encounter"},
                {"value": "social", "label": "Social Intrigue"},
            ],
        },
        {
            "id": "table-lore",
            "type": "table",
            "title": "Lore",
            "columns": [
                {"id": "col-ref", "type": "link", "location": "in", "title": "Lore"},
                {"id": "col-note", "type": "input", "input": "text", "title": "Note"},
            ],
        },
        {"id": "check-visited", "type": "checkbox", "title": "Visited"},
        {"id": "textarea-notes", "type": "textarea", "title": "Notes"},
    ]
    task = TestEntities.get("TASK", {"name": "Ambush Scene"})
    task.form = task_form
    loaded = {task.urlsafe_key: task, task_form.urlsafe_key: task_form}
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *ids, **kwargs: [loaded[key] for key in ids if key in loaded],
    )

    unchanged_notes = "Long narrative paragraph " * 20
    before_sub = {
        "select-type": "combat",
        "table-lore": {
            "rows": [
                {"col-ref": {"name": "Faction A", "id": "ah123", "requires": ["a"]}, "col-note": "Old"},
                {"col-ref": {"name": "Faction B", "id": "ah456", "requires": ["b"]}, "col-note": "Same"},
            ]
        },
        "check-visited": False,
        "textarea-notes": unchanged_notes,
    }
    after_sub = {
        "link-campaign": {
            "name": "Campaign Alpha",
            "kind": "page",
            "hash": "abc123",
            "id": "ah999",
            "requires": ["models", "abc123"],
        },
        "select-type": "combat",
        "table-lore": {
            "rows": [
                {"col-ref": {"name": "Faction A", "id": "ah123", "requires": ["a"]}, "col-note": "Revised"},
                {"col-ref": {"name": "Faction B", "id": "ah456", "requires": ["b"]}, "col-note": "Same"},
            ]
        },
        "check-visited": True,
        "textarea-notes": unchanged_notes,
    }

    user = TestEntities.get("USER", {"name": "Reviewer"})
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Update scene review",
            "parent": user,
            "user": user,
            "proposal": {
                "summary": "Link campaign and update scene fields",
                "confidence": 0.95,
                "actions": [
                    {
                        "id": "upd_scene",
                        "type": "update_task",
                        "display_label": "Link Campaign on Ambush Scene",
                        "data": {
                            "entity": task.urlsafe_key,
                            "changes": {
                                "submission": {
                                    "link-campaign": "hash:abc123",
                                    "table-lore": after_sub["table-lore"],
                                    "check-visited": True,
                                }
                            },
                        },
                        "_entity_update": {
                            "before": {"submission": before_sub},
                            "display_after": {"submission": after_sub},
                            "removed_values": {},
                        },
                    }
                ],
            },
        },
    )

    actions = report.properties.proposal.display_actions
    assert len(actions) == 1
    submission_detail = next(
        detail for detail in actions[0]["details"] if detail["label"] == "Submission"
    )
    assert submission_detail["value"] == "updated"
    assert submission_detail["items"] == [
        {"label": "Campaign", "value": "(blank) → Campaign Alpha", "kind": "default"},
        {"label": "Lore", "value": "2 rows (updated)", "kind": "default"},
        {"label": "Visited", "value": "No → Yes", "kind": "default"},
    ]
    assert "requires" not in str(submission_detail)
    assert "select-type" not in str(submission_detail)
    assert "textarea-notes" not in str(submission_detail)


def test_ai_report_proposal_display_actions_format_reassigned_form_and_removed_answers(
    monkeypatch,
):
    from lagniappe.core.entities import Entities

    old_form = TestEntities.get(
        "FORM",
        {
            "name": "Old Form",
            "form_type": "task",
        },
    )
    old_form.schema = [
        {"id": "old-notes", "type": "textarea", "title": "Legacy Notes"},
    ]
    task = TestEntities.get("TASK", {"name": "Follow-up"})
    task.form = old_form
    loaded = {task.urlsafe_key: task, old_form.urlsafe_key: old_form}
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *ids, **kwargs: [loaded[key] for key in ids if key in loaded],
    )

    user = TestEntities.get("USER", {"name": "Reviewer"})
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Reassign form review",
            "parent": user,
            "user": user,
            "proposal": {
                "summary": "Move task to new form",
                "confidence": 0.95,
                "actions": [
                    {
                        "id": "new_form",
                        "type": "create_form",
                        "data": {
                            "name": "New Form",
                            "form_type": "task",
                            "schema": [
                                {"id": "summary", "type": "textarea", "title": "Summary"},
                                {"id": "steps", "type": "todo", "title": "Steps"},
                            ],
                        },
                    },
                    {
                        "id": "upd_task",
                        "type": "update_task",
                        "data": {
                            "entity": task.urlsafe_key,
                            "changes": {
                                "form": "$new_form",
                                "submission": {
                                    "summary": "Migrated summary",
                                    "steps": {"items": [{"text": "Verify", "checked": False}]},
                                },
                            },
                        },
                        "_entity_update": {
                            "before": {
                                "form": {"id": old_form.urlsafe_key, "name": "Old Form"},
                                "submission": {"old-notes": "Archived note"},
                            },
                            "display_after": {
                                "form": {"id": "$new_form", "name": "New Form"},
                                "submission": {
                                    "summary": "Migrated summary",
                                    "steps": {"items": [{"text": "Verify", "checked": False}]},
                                },
                            },
                            "removed_values": {"old-notes": "Archived note"},
                        },
                    },
                ],
            },
        },
    )

    actions = report.properties.proposal.display_actions
    update_action = next(a for a in actions if a["type"] == "update_task")
    submission_detail = next(
        detail for detail in update_action["details"] if detail["label"] == "Submission"
    )
    removed_detail = next(
        detail for detail in update_action["details"] if detail["label"] == "Removed answers"
    )
    assert submission_detail["value"] == "updated"
    assert submission_detail["items"] == [
        {"label": "Summary", "value": "Migrated summary", "kind": "default"},
        {"label": "Steps", "value": "1 item (0 complete)", "kind": "default"},
    ]
    assert removed_detail["value"] == "1 field"
    assert removed_detail["items"] == [
        {"label": "Legacy Notes", "value": "Archived note", "kind": "default"},
    ]
