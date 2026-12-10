"""Focused AI-report characterization coverage."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from lagniappe.core import exceptions
from lagniappe.core.tools.ai.reporting.execution import runner as report_runner
from lagniappe.core.tools.ai.reporting.execution.actions import (
    files as file_actions,
    references as report_references,
)
from testing.utility.ai_report_fakes import (
    FakeKey,
    _fetch_one_from,
    _patch_fake_keys,
    _test_file,
    _test_user,
)
from testing.utility.test_entities import TestEntities


@pytest.mark.unit
@pytest.mark.parametrize("source_kind", ["page", "task"])
@pytest.mark.parametrize("target_kind", ["page", "task", "task_history"])
def test_attach_file_preserves_single_owner(monkeypatch, source_kind, target_kind):
    _patch_fake_keys(monkeypatch)
    user = _test_user("attachment-owner")
    page = TestEntities.get("PAGE", {"hash": "owner-page", "name": "Owner"})
    source = page if source_kind == "page" else TestEntities.get(
        "TASK", {"hash": "owner-task", "name": "Owner task"}, page=page,
    )
    target_page = TestEntities.get("PAGE", {"hash": "target-page", "name": "Target"})
    target_task = TestEntities.get("TASK", {"hash": "target-task", "name": "Target task"}, page=target_page)
    if target_kind == "task_history":
        target = report_runner.Entities.TASK_HISTORY(testing=True)
        target._key = FakeKey("target-history")
        target.task, target.page = target_task, target_page
    else:
        target = target_page if target_kind == "page" else target_task
    file = _test_file("owned-evidence.pdf")
    file.move_to(source)
    records = (file, source, target_page, target_task, target)
    before = [(deepcopy(item.db), list(item.mutation_intents)) for item in records]

    with pytest.raises(exceptions.ValidationError, match="one owner.*move_file"):
        file_actions._attach_file(
            {"data": {"file": file.urlsafe_key, "entity": "destination"}},
            SimpleNamespace(input_files=[file]), user, {"destination": target},
        )

    assert file.owner is source
    assert [(item.db, item.mutation_intents) for item in records] == before


@pytest.mark.unit
@pytest.mark.parametrize("target_kind", ["page", "task", "task_history"])
def test_attach_file_repeated_destination_is_noop(monkeypatch, target_kind):
    _patch_fake_keys(monkeypatch)
    user = _test_user("repeat-attachment-owner")
    page = TestEntities.get("PAGE", {"hash": "repeat-page", "name": "Page"})
    task = TestEntities.get("TASK", {"hash": "repeat-task", "name": "Task"}, page=page)
    if target_kind == "task_history":
        target = report_runner.Entities.TASK_HISTORY(testing=True)
        target._key = FakeKey("repeat-history")
        target.task, target.page = task, page
    else:
        target = page if target_kind == "page" else task
    file = _test_file("repeat-evidence.pdf")
    report = SimpleNamespace(input_files=[file])
    action = {"data": {"file": file.urlsafe_key, "entity": "destination"}}
    references = {"destination": target}

    _, writes, _ = file_actions._attach_file(action, report, user, references)
    assert file.owner is (page if target_kind == "page" else task)
    assert writes == ([file, target] if target_kind == "task_history" else [file])
    if target_kind == "task_history":
        assert target.files == [file]
        assert task.files == []
    elif target_kind == "task":
        assert task.files == [file]
    records = (file, page, task, target)
    before = [(deepcopy(item.db), list(item.mutation_intents)) for item in records]

    entity, writes, metadata = file_actions._attach_file(action, report, user, references)

    assert entity is file and writes == []
    assert metadata["target"]["id"] == target.urlsafe_key
    assert [(item.db, item.mutation_intents) for item in records] == before
    # Idempotence does not bypass the destination's current permissions.
    target.allowed = lambda *_args, **_kwargs: False
    with pytest.raises(exceptions.ValidationError, match="permission"):
        file_actions._attach_file(action, report, user, references)


@pytest.mark.unit
def test_run_report_rejects_second_file_owner(monkeypatch):
    _patch_fake_keys(monkeypatch)
    user = _test_user("multiple-attachment-owner")
    pages = [TestEntities.get("PAGE", {"hash": f"attach-page-{i}", "name": f"Page {i}"}) for i in range(2)]
    file = _test_file("shared-evidence.pdf")
    report = TestEntities.get("REPORT", {
        "hash": "multiple-attachment-report", "parent": user, "user": user,
        "status": "ready", "input_files": [file],
        "proposal": {"summary": "File one upload twice.", "confidence": 1, "actions": [
            {"id": f"attach-{i}", "type": "attach_file", "data": {
                "entity": page.urlsafe_key, "file": file.urlsafe_key,
            }} for i, page in enumerate(pages)
        ]},
    })
    monkeypatch.setattr(report_runner.Entities, "save", lambda *_entities: None)
    monkeypatch.setattr(report_runner.Entities, "fetch_one", _fetch_one_from({p.urlsafe_key: p for p in pages}))

    result = report_runner.run_report(report, user)
    file = report.input_files[0]

    assert result["status"] == "failed"
    assert result["actions"][0]["status"] == "complete"
    assert result["actions"][1]["status"] == "failed"
    assert "move_file" in result["actions"][1]["error"]
    assert file.owner.key == pages[0].key


@pytest.mark.unit
@pytest.mark.parametrize("attached,skip", [(False, False), (True, False), (True, True)])
def test_run_report_loads_attached_inputs_only_for_pending_file_work(monkeypatch, attached, skip):
    from lagniappe.core.definitions import FetchDepth

    _patch_fake_keys(monkeypatch)
    user = _test_user("execution-input-owner")
    page = TestEntities.get("PAGE", {"hash": "input-page", "restricted_to": ["page-group"]})
    task = TestEntities.get("TASK", {"hash": "input-task"}, page=page)
    task.page = page
    task.form = TestEntities.get("FORM", {"hash": "input-task-form", "restricted_to": ["task-group"]})
    file = _test_file("execution-input.pdf")
    if attached:
        file.db.update({"task": task.key, "task_page": page.key})
        file.properties.task.unset()
        file.properties.task_page.unset()
    report = TestEntities.get("REPORT", {
        "hash": "execution-input-report", "parent": user, "user": user,
        "status": "ready", "input_files": [file],
        "proposal": {
            "summary": "Save the reviewed file summary.", "confidence": 0.9,
            "actions": [{"id": "summary", "type": "summarize_file", "skip": skip,
                         "data": {"file": file.urlsafe_key, "summary": "Reviewed summary."}}],
        },
    })
    loaded = []

    def fetch(*files, request):
        assert attached and not skip
        assert files == (file,) and request.depth is FetchDepth.NESTED
        file.properties.task.attach({task.key: task})
        file.properties.task_page.attach({page.key: page})
        loaded.extend(files)
        return list(files)

    monkeypatch.setattr(report_runner.Entities, "fetch", fetch)
    monkeypatch.setattr(report_runner.Entities, "save", lambda *_entities: None)

    result = report_runner.run_report(report, user)

    assert result["status"] == "complete", report.error
    assert loaded == ([file] if attached and not skip else [])
    if not skip:
        file = report.input_files[0]
        assert file.summary == "Reviewed summary."
        assert file.restricted_to == ({"page": ["page-group"], "task_form": ["task-group"]} if attached else {})


@pytest.mark.unit
def test_run_report_resolves_report_file_by_exact_url_and_file_prefix(monkeypatch):
    _patch_fake_keys(monkeypatch)
    user = _test_user("runner-file-ref-owner")
    page = TestEntities.get(
        "PAGE",
        {"name": "Pettis Remodeling & Garage Project", "hash": "pettis-page"},
    )
    file = _test_file("Pettis Proposal.pdf", "application/pdf")
    report = TestEntities.get(
        "REPORT",
        {
            "name": "File label run report",
            "hash": "runner-file-ref-report",
            "parent": user,
            "user": user,
            "status": "ready",
            "pending": False,
            "input_files": [file],
            "proposal": {
                "summary": "Attach and summarize a proposal document.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "attachment",
                        "type": "attach_file",
                        "data": {
                            'entity': "pettis-page",
                            "file": f"/files/{file.urlsafe_key}",
                        },
                    },
                    {
                        "id": "summary",
                        "type": "summarize_file",
                        "data": {
                            "file": f"file:{file.urlsafe_key}",
                            "summary": "Proposal for the Pettis remodeling work.",
                            "retrieval_terms": ["Pettis", "remodeling"],
                        },
                    },
                ],
            },
        },
    )

    monkeypatch.setattr(report_runner.Entities, "save", lambda *entities: None)
    monkeypatch.setattr(
        report_runner.Entities,
        "fetch_one",
        _fetch_one_from({"pettis-page": page}),
    )

    result = report_runner.run_report(report, user)
    file = report.input_files[0]

    assert result["status"] == "complete", result
    assert [action["status"] for action in result["actions"]] == [
        "complete",
        "complete",
    ]
    assert result["actions"][0]["entity"]["name"] == "Pettis Proposal"
    assert result["actions"][0]["target"]["name"] == (
        "Pettis Remodeling & Garage Project"
    )
    assert file.db["page"] == page.key
    assert file.summary == "Proposal for the Pettis remodeling work."
    assert file.properties.summarize.retrieval_terms == ["Pettis", "remodeling"]




@pytest.mark.unit
def test_run_report_moves_file_and_records_manual_page_cleanup(monkeypatch):
    user = _test_user("runner-file-move-owner")
    source_page = TestEntities.get(
        "PAGE",
        {"name": "Old Family Records", "hash": "old-family-records"},
    )
    target_page = TestEntities.get(
        "PAGE",
        {"name": "Family Records", "hash": "family-records"},
    )
    file = _test_file("richardson-family.pdf", "application/pdf")
    file.page = source_page
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Family records cleanup",
            "hash": "runner-file-move-report",
            "parent": user,
            "user": user,
            "status": "ready",
            "pending": False,
            "proposal": {
                "summary": "Move family records to one page.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "move_file",
                        "type": "move_file",
                        "data": {
                            "file": file.urlsafe_key,
                            "from_page": source_page.urlsafe_key,
                            "to_page": target_page.urlsafe_key,
                        },
                    },
                    {
                        "id": "delete_old_page",
                        "type": "suggest_page_deletion",
                        "depends_on": ["move_file"],
                        "data": {"page": source_page.urlsafe_key},
                    },
                ],
            },
        },
    )
    entities = {
        entity.urlsafe_key: entity
        for entity in (source_page, target_page, file)
    }
    saved = []

    monkeypatch.setattr(
        report_runner.Entities,
        "fetch_one",
        _fetch_one_from(entities),
    )
    monkeypatch.setattr(
        report_runner.Entities,
        "save",
        lambda *entities: saved.append(entities),
    )

    result = report_runner.run_report(report, user)

    assert result["status"] == "complete", result
    assert [action["type"] for action in result["actions"]] == [
        "move_file",
        "suggest_page_deletion",
    ]
    assert file.db["page"] == target_page.key
    assert result["actions"][0]["moved"]["from"]["id"] == source_page.urlsafe_key
    assert result["actions"][0]["moved"]["to"]["id"] == target_page.urlsafe_key
    cleanup = result["actions"][1]
    assert cleanup["entity"]["id"] == source_page.urlsafe_key
    assert cleanup["entity"]["fingerprint"] == source_page.fingerprint
    assert cleanup["manual"]["type"] == "suggest_page_deletion"
    assert cleanup["manual"]["action"] == "delete"
    assert cleanup["note"] == "Manual cleanup suggested."
    assert report.properties.result.grouped_actions[-1]["type"] == "suggest_page_deletion"





@pytest.mark.unit
def test_run_report_moves_file_by_exact_source_attachment_name(monkeypatch):
    user = _test_user("runner-file-move-name-owner")
    source_page = TestEntities.get(
        "PAGE",
        {"name": "Old Family Records", "hash": "old-family-records-by-name"},
    )
    target_page = TestEntities.get(
        "PAGE",
        {"name": "Family Records", "hash": "family-records-by-name"},
    )
    file = _test_file("richardson-family.pdf", "application/pdf")
    file.page = source_page
    source_page.properties.files._value = [file]
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Family records cleanup",
            "hash": "runner-file-move-by-name-report",
            "parent": user,
            "user": user,
            "status": "ready",
            "pending": False,
            "proposal": {
                "summary": "Move family records to one page.",
                "confidence": 0.9,
                "actions": [
                    {
                        "type": "move_file",
                        "data": {
                            "file": "richardson-family",
                            "display_name": "richardson-family",
                            "from_page": source_page.urlsafe_key,
                            "to_page": target_page.urlsafe_key,
                        },
                    },
                ],
            },
        },
    )
    entities = {
        entity.urlsafe_key: entity
        for entity in (source_page, target_page)
    }
    saved = []

    monkeypatch.setattr(
        report_runner.Entities,
        "fetch_one",
        _fetch_one_from(entities),
    )
    monkeypatch.setattr(
        report_runner.Entities,
        "save",
        lambda *entities: saved.append(entities),
    )

    result = report_runner.run_report(report, user)

    assert result["status"] == "complete", result
    assert result["actions"][0]["type"] == "move_file"
    assert file.db["page"] == target_page.key
    assert result["actions"][0]["moved"]["from"]["id"] == source_page.urlsafe_key
    assert result["actions"][0]["moved"]["to"]["id"] == target_page.urlsafe_key
    assert saved




@pytest.mark.unit
def test_run_report_rejects_attachment_target_guessing_from_page_name(
    monkeypatch,
):
    _patch_fake_keys(monkeypatch)
    user = _test_user("attachment-page-name-repair-owner")
    page = TestEntities.get(
        "PAGE",
        {"name": "Fixtures & Materials", "hash": "fixtures-materials-page"},
    )
    file = _test_file("368 Pettis - Grading & Drainage.pdf", "application/pdf")
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Attachment page name repair report",
            "hash": "attachment-page-name-repair-report",
            "parent": user,
            "user": user,
            "status": "ready",
            "pending": False,
            "input_files": [file],
            "proposal": {
                "summary": "Attach a plan set to an existing page.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "attach_grading_drainage_plan",
                        "type": "attach_file",
                        "display_label": "Attach Grading & Drainage Plan",
                        "data": {
                            'entity': "almost-the-right-page-key",
                            'entity_name': "Fixtures & Materials",
                            "file": file.urlsafe_key,
                        },
                    },
                ],
            },
        },
    )
    saved = []

    monkeypatch.setattr(
        report_runner.Entities,
        "save",
        lambda *entities: saved.append(entities),
    )
    monkeypatch.setattr(
        report_runner.Entities,
        "fetch_one",
        _fetch_one_from({page.urlsafe_key: page}),
    )
    monkeypatch.setattr(
        report_references.cache,
        "search",
        lambda *args, **kwargs: (
            [
                {
                    "id": page.urlsafe_key,
                    "kind": "page",
                    "name": "Fixtures & Materials",
                }
            ],
            1,
        ),
    )

    result = report_runner.run_report(report, user)

    assert result["status"] == "failed"
    assert result["actions"][0]["status"] == "failed"
    assert "almost-the-right-page-key" in result["actions"][0]["error"]
    assert file.db.get("page") is None




@pytest.mark.unit
def test_run_report_marks_missing_file_placements_failed_and_continues(monkeypatch):
    _patch_fake_keys(monkeypatch)
    user = _test_user("missing-file-reference-owner")
    file = _test_file("landscape-card.pdf", "application/pdf")
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Missing file reference report",
            "hash": "missing-file-reference-report",
            "parent": user,
            "user": user,
            "status": "ready",
            "pending": False,
            "input_files": [file],
            "proposal": {
                "summary": "Create a page and attach available files.",
                "confidence": 0.9,
                "actions": [
                    {
                        "id": "page",
                        "type": "create_page",
                        "data": {"name": "Landscape Nirvana"},
                    },
                    {
                        "id": "attach_card",
                        "type": "attach_file",
                        "display_label": "Attach Landscape Nirvana Business Card",
                        "data": {
                            'entity_action': "page",
                            "file": "landscape-card.pdf",
                        },
                    },
                    {
                        "id": "attach_missing",
                        "type": "attach_file",
                        "display_label": "Attach Pettis Landscape Plan Set",
                        "data": {
                            'entity_action': "page",
                            "file": "almost-the-right-file-key",
                        },
                    },
                    {
                        "id": "attach_missing_target",
                        "type": "attach_file",
                        "display_label": "Attach Grading & Drainage Plan",
                        "data": {
                            'entity': "almost-the-right-page-key",
                            "file": "landscape-card.pdf",
                        },
                    },
                    {
                        "id": "record_downpayment_task",
                        "type": "create_task",
                        "display_label": "Record Initial Project Down Payment",
                        "data": {
                            "name": "Down Payment: Landscape Renovation",
                            "page_action": "page",
                            "completed_on": "2021-10-27",
                            "description": (
                                "Initial project deposit of $5,000 paid to "
                                "commence landscape construction."
                            ),
                        },
                    },
                    {
                        "id": "summary",
                        "type": "summarize_file",
                        "data": {
                            "file": "landscape-card.pdf",
                            "summary": "Landscape contractor business card.",
                        },
                    },
                ],
            },
        },
    )
    saved = []
    captured = []

    monkeypatch.setattr(
        report_runner.Entities,
        "save",
        lambda *entities: saved.append(entities),
    )
    monkeypatch.setattr(
        report_runner.Entities, "fetch_one", lambda key, request: None
    )
    monkeypatch.setattr(
        report_runner.Entities.CATEGORY,
        "get_uncategorized_pages",
        lambda: TestEntities.get(
            "CATEGORY", {"name": "Uncategorized Pages", "hash": "uncategorized"}
        ),
    )
    monkeypatch.setattr(
        exceptions,
        "capture",
        lambda error, context=None, level="error": captured.append(
            {"error": error, "context": context, "level": level}
        ),
    )

    result = report_runner.run_report(report, user)
    file = report.input_files[0]

    assert result["status"] == "failed"
    assert result["failed_at"] == 3
    assert report.status == "failed"
    assert report.error.startswith("One or more files could not be attached")
    assert [action["status"] for action in result["actions"]] == [
        "complete",
        "complete",
        "failed",
        "failed",
        "complete",
        "complete",
    ]
    missing_reference = result["actions"][2]
    assert missing_reference["error"] == "Referenced report file was not found."
    assert missing_reference["note"] == "This required file placement was not completed."
    missing_target = result["actions"][3]
    assert missing_target["error"] == (
        "Referenced entity not found: almost-the-right-page-key"
    )
    assert missing_target["note"] == "This required file placement was not completed."
    completed_without_file = result["actions"][4]
    assert completed_without_file["type"] == "create_task"
    assert completed_without_file["entity"]["kind"] == "task"
    assert "attachments" not in completed_without_file
    assert completed_without_file["note"] == "Recorded as the task's current completion."
    pages = [
        entity
        for batch in saved
        for entity in batch
        if getattr(entity, "entity_kind", None) == "page"
    ]
    completed_tasks = [
        entity
        for batch in saved
        for entity in batch
        if getattr(entity, "entity_kind", None) == "task"
    ]
    assert file.db["page"] == pages[0].key
    assert len(completed_tasks) == 1
    assert completed_tasks[0].completed is True
    assert completed_tasks[0].files == []
    assert file.summary == "Landscape contractor business card."
    assert len(captured) == 2
    assert all(
        event["context"]["ai_report_runner"]["operation"]
        == "required_file_placement_failed"
        for event in captured
    )




@pytest.mark.unit
def test_run_report_rejects_category_used_as_attachment_page(monkeypatch):
    _patch_fake_keys(monkeypatch)
    user = _test_user("category-as-page-owner")
    category = TestEntities.get(
        "CATEGORY", {"name": "Homeschool", "hash": "homeschool-category"}
    )
    file = _test_file("attendanceform.pdf", "application/pdf")
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Category used as page report",
            "hash": "category-used-as-page-report",
            "parent": user,
            "user": user,
            "status": "ready",
            "pending": False,
            "input_files": [file],
            "proposal": {
                "summary": "File the attendance form.",
                "confidence": 0.8,
                "actions": [
                    {
                        "id": "attach_attendance",
                        "type": "attach_file",
                        "display_label": "Attach attendanceform",
                        "data": {
                            'entity': category.urlsafe_key,
                            'entity_name': category.name,
                            "file": file.urlsafe_key,
                        },
                    }
                ],
            },
        },
    )
    captured = []

    monkeypatch.setattr(report_runner.Entities, "save", lambda *entities: None)
    monkeypatch.setattr(
        report_runner.Entities,
        "fetch_one",
        _fetch_one_from({category.urlsafe_key: category}),
    )
    monkeypatch.setattr(
        report_references.cache,
        "search",
        lambda *args, **kwargs: ([], 0),
    )
    monkeypatch.setattr(
        exceptions,
        "capture",
        lambda error, context=None, level="error": captured.append(str(error)),
    )

    result = report_runner.run_report(report, user)

    assert result["status"] == "failed"
    assert report.status == "failed"
    assert result["actions"][0]["status"] == "failed"
    assert result["actions"][0]["error"] == (
        "Attachment target must be a Page, Task or task history."
    )
    assert captured == ["Attachment target must be a Page, Task or task history."]
    assert file.db.get("page") is None


def _tiny_png_bytes() -> bytes:
    from io import BytesIO
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (4, 4), color=(20, 120, 220)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.unit
def test_run_report_set_and_remove_page_image_from_upload_and_workspace_file(monkeypatch):
    import json
    from types import SimpleNamespace
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import assets as storage_assets
    from testing.utility.ai_report_fakes import FakeKey

    _patch_fake_keys(monkeypatch)
    user = _test_user("page-image-runner-owner")
    png_bytes = _tiny_png_bytes()

    def _real_file(key_name, file_hash, filename, mimetype, size):
        f = Entities.FILE(FakeKey(key_name))
        f.kind = "file"
        f.db["hash"] = file_hash
        f.name = filename.rsplit(".", 1)[0]
        f.filename = filename
        f.mimetype = mimetype
        f.db["assets"] = json.dumps(
            {
                "file": {
                    "type": "file",
                    "path": filename,
                    "visibility": "private",
                    "size": size,
                }
            }
        )
        return f

    staged_file = _real_file(
        "staged-cover-key", "stagedcover1", "cover.png", "image/png", len(png_bytes)
    )
    workspace_file = _real_file(
        "workspace-img-key",
        "wsphoto00001",
        "library-photo.png",
        "image/png",
        len(png_bytes),
    )
    workspace_file.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    page = Entities.PAGE(FakeKey("trail-guide-page"))
    page.kind = "page"
    page.db["hash"] = "trailguide01"
    page.name = "Trail Guide"
    page.db["assets"] = json.dumps(
        {
            "image": {
                "type": "image",
                "path": "trailguide01_image-old.jpg",
                "visibility": "private",
                "generation": 11,
                "content_type": "image/jpeg",
            }
        }
    )
    page.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    uploads = []
    deleted_generations = []
    blob_counter = {"generation": 500}

    def fake_save_file(content, path, content_type, visibility):
        blob_counter["generation"] += 1
        uploads.append((path, content_type, visibility, blob_counter["generation"]))
        return SimpleNamespace(
            size=len(png_bytes),
            generation=blob_counter["generation"],
            md5_hash=None,
        )

    monkeypatch.setattr(storage_assets, "download_file", lambda path, visibility: png_bytes)
    monkeypatch.setattr(storage_assets, "save_file", fake_save_file)
    monkeypatch.setattr(
        storage_assets,
        "delete_file_generation",
        lambda path, visibility, generation: deleted_generations.append(
            (path, visibility, generation)
        )
        or True,
    )

    entities = {
        page.urlsafe_key: page,
        workspace_file.urlsafe_key: workspace_file,
    }
    saved = []
    monkeypatch.setattr(report_runner.Entities, "fetch_one", _fetch_one_from(entities))
    monkeypatch.setattr(report_runner.Entities, "save", lambda *items: saved.append(items))

    # 1. Replace existing page image using a staged Plan upload + create a new page with workspace File image.
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Set page images",
            "hash": "set-page-images-report",
            "parent": user,
            "user": user,
            "status": "ready",
            "pending": False,
            "input_files": [staged_file],
            "proposal": {
                "summary": "Set page images.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "replace_existing",
                        "type": "set_page_image",
                        "data": {"page": page.urlsafe_key, "file": staged_file.urlsafe_key},
                    },
                    {
                        "id": "new_page",
                        "type": "create_page",
                        "data": {"name": "New Trail"},
                    },
                    {
                        "id": "set_new",
                        "type": "set_page_image",
                        "depends_on": ["new_page"],
                        "data": {"page_action": "new_page", "file": workspace_file.urlsafe_key},
                    },
                ],
            },
        },
    )

    result = report_runner.run_report(report, user)
    assert result["status"] == "complete", result
    assert len(uploads) == 2
    assert uploads[0][1] == "image/png"
    assert uploads[0][0].endswith(".png")
    assert uploads[0][0] != "trailguide01_image-old.jpg"
    assert page.get_asset("image") is not None
    assert page.get_asset("image").path == uploads[0][0]
    assert page.get_asset("image").content_type == "image/png"
    # Old image blob was retired only AFTER commit!
    assert deleted_generations == [("trailguide01_image-old.jpg", "private", "11")]
    # Staged upload stayed unattached.
    assert staged_file.has_references is False

    # 2. Remove the image from the existing page.
    deleted_generations.clear()
    new_path = page.get_asset("image").path
    new_gen = page.get_asset("image").generation
    remove_report = TestEntities.get(
        "REPORT",
        {
            "name": "Remove page image",
            "hash": "remove-page-image-report",
            "parent": user,
            "user": user,
            "status": "ready",
            "pending": False,
            "proposal": {
                "summary": "Remove page image.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "remove_img",
                        "type": "remove_page_image",
                        "data": {"page": page.urlsafe_key},
                    }
                ],
            },
        },
    )
    remove_result = report_runner.run_report(remove_report, user)
    assert remove_result["status"] == "complete", remove_result
    assert page.get_asset("image") is None
    assert deleted_generations == [(new_path, "private", new_gen)]

    # 3. Removing again when no image exists is a clean no-op.
    deleted_generations.clear()
    noop_report = TestEntities.get(
        "REPORT",
        {
            "name": "Remove absent page image",
            "hash": "remove-absent-page-image",
            "parent": user,
            "user": user,
            "status": "ready",
            "pending": False,
            "proposal": {
                "summary": "Remove absent page image.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "remove_img",
                        "type": "remove_page_image",
                        "data": {"page": page.urlsafe_key},
                    }
                ],
            },
        },
    )
    noop_result = report_runner.run_report(noop_report, user)
    assert noop_result["status"] == "complete"
    assert deleted_generations == []


@pytest.mark.unit
def test_set_page_image_permission_denial_on_report_input_filename_ref_is_fatal(monkeypatch):
    _patch_fake_keys(monkeypatch)
    user = _test_user("page-image-denied-viewer")
    target_page = TestEntities.get("PAGE", {"hash": "target-img-page", "name": "Target Page"})
    restricted_page = TestEntities.get("PAGE", {"hash": "restricted-page", "name": "Restricted"})
    secret_file = _test_file("secret-photo.png")
    secret_file.move_to(restricted_page)
    monkeypatch.setattr(secret_file, "allowed", lambda action, user=None: False)

    report = TestEntities.get(
        "REPORT",
        {
            "name": "Denied image source",
            "hash": "denied-image-report",
            "parent": user,
            "user": user,
            "status": "ready",
            "pending": False,
            "input_files": [secret_file],
            "proposal": {
                "summary": "Attempt to reuse restricted report input file by filename.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "set_img",
                        "type": "set_page_image",
                        "data": {
                            "page": target_page.urlsafe_key,
                            "file": secret_file.filename,
                        },
                    }
                ],
            },
        },
    )

    entities = {target_page.urlsafe_key: target_page}
    monkeypatch.setattr(report_runner.Entities, "fetch_one", _fetch_one_from(entities))
    monkeypatch.setattr(report_runner.Entities, "fetch", lambda *items, **_k: list(items))
    monkeypatch.setattr(report_runner.Entities, "save", lambda *_items: None)
    monkeypatch.setattr(report_references.Entities, "fetch_one", _fetch_one_from(entities))

    with pytest.raises(
        exceptions.ValidationError,
        match=r"^You do not have permission to view this File\.$",
    ):
        file_actions._resolve_page_image_source_file(
            secret_file.filename, report, user, {}
        )

    result = report_runner.run_report(report, user)
    assert result["status"] == "failed", result
    assert result["actions"][0]["status"] == "failed"
    assert result["actions"][0]["error"] == "You do not have permission to view this File."
