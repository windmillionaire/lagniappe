"""Focused unit tests for editor document-AI deferred jobs and CRDT image support."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    AI,
    DeferredJobInspection,
    DeferredJobType,
)
from lagniappe.core.tools import document_crdt
from lagniappe.core.tools.ai import text as ai_text
from lagniappe.core.tools.ai.core import GeneratedImage
from lagniappe.core.tools.deferred_jobs.adapters import document_ai as doc_ai_adapter
from testing.utility.test_entities import TestEntities

pytestmark = pytest.mark.unit


def test_document_crdt_append_fragment_supports_image_nodes():
    initial, _ = document_crdt.append_fragment(None, "<p>Intro</p>", "op-init")
    img_html = (
        '<img src="/assets/page-1/image_abc" alt="Diagram" '
        'style="width: 100%; display: block; float: none; margin-left: auto; margin-right: auto">'
    )
    updated, receipt = document_crdt.append_fragment(
        initial, img_html, "op-img", html_after=f"<p>Intro</p>{img_html}"
    )
    assert updated is not None
    assert receipt["state"] == "applied"
    structure = document_crdt.document_structure(updated)
    assert '"image"' in structure
    assert "/assets/page-1/image_abc" in structure

    # Idempotent retry does not duplicate the image node.
    again, _ = document_crdt.append_fragment(updated, img_html, "op-img")
    assert document_crdt.document_structure(again) == structure


def test_text_generation_context_supports_unsaved_form_html_field_and_modes():
    user = TestEntities.get("USER", {"hash": "editor-user", "ai_access": AI.CREATE.value})
    form = TestEntities.get(
        "FORM",
        {
            "name": "Inspection Form",
            "description": "Quarterly safety checklist",
            "form_type": "task",
            "schema": [
                {"id": "inspector", "title": "Inspector Name", "type": "text"},
                {"id": "notes", "title": "Notes", "type": "textarea"},
            ],
        },
    )

    context = ai_text.document_generation_context(
        form,
        user=user,
        field="unsaved_html_1",
        existing_content="<p>Draft instructions</p>",
    )
    assert context["form_info"]["name"] == "Inspection Form"
    assert context["existing_document"] == "<p>Draft instructions</p>"

    replace_prompt = ai_text.text_generation_prompt(
        "Write clear instructions for this form",
        context,
        mode="replace",
    )
    assert "Edit Document In Place" in replace_prompt.build()

    append_prompt = ai_text.text_generation_prompt(
        "Add a troubleshooting tip",
        context,
        mode="append",
    )
    assert "Output Mode: Append" in append_prompt.build()

    context["selected_text"] = "Draft instructions"
    selection_prompt = ai_text.text_generation_prompt(
        "Make this friendlier",
        context,
        mode="replace",
    )
    assert "Edit Selected Passage In Place" in selection_prompt.build()


@pytest.mark.parametrize("permission", ["VIEW", "EDIT"])
def test_document_ai_adapter_requires_edit_permission(permission):
    actor = TestEntities.get(
        "USER",
        {
            "hash": "doc-worker",
            "ai_access": AI.CREATE.value,
            "permissions": {"page-1": permission},
        },
    )
    page = TestEntities.get("PAGE", {"hash": "page-1"})
    context = SimpleNamespace(actor=actor, input=lambda name: page if name == "target" else None)
    adapter = doc_ai_adapter.DocumentAIAdapter()

    if permission == "VIEW":
        with pytest.raises(exceptions.ValidationError, match="no longer editable"):
            adapter.authorize(context)
    else:
        adapter.authorize(context)


def test_document_ai_adapter_apply_form_text_returns_sanitized_draft_result():
    form = TestEntities.get("FORM", {"name": "Checklist"})
    adapter = doc_ai_adapter.DocumentAIAdapter()
    context = SimpleNamespace(
        input=lambda name: form if name == "target" else None,
        checkpoint={"kind": "text", "mode": "replace", "field": "html_1", "markup": "<p>Step 1</p>"},
        parameters={"kind": "text", "field": "html_1"},
        job=SimpleNamespace(idempotency_key="op-form-1"),
    )

    result = adapter.apply(context)
    assert result == {
        "kind": "text",
        "mode": "replace",
        "field": "html_1",
        "markup": "<p>Step 1</p>",
        "applied": False,
    }


def test_document_ai_adapter_prepare_and_cleanup_image(monkeypatch):
    actor = TestEntities.get("USER", {"hash": "img-user", "ai_access": AI.CREATE.value})
    page = TestEntities.get("PAGE", {"hash": "page-img"})
    saved: list[tuple[str, str, str]] = []
    deleted: list[tuple[str, str]] = []

    def fake_generate_image(_prompt):
        img = GeneratedImage(b"\x89PNG\r\n\x1a\nfake")
        img.content_type = "image/png"
        return img

    monkeypatch.setattr(doc_ai_adapter.ai_images, "generate_ai_image", fake_generate_image)
    monkeypatch.setattr(
        doc_ai_adapter.storage_assets,
        "save_file",
        lambda _file, path, content_type, visibility: saved.append((path, content_type, visibility)),
    )
    monkeypatch.setattr(
        doc_ai_adapter.storage_assets,
        "delete_file",
        lambda path, visibility: deleted.append((path, visibility)),
    )
    released = []
    monkeypatch.setattr(
        doc_ai_adapter,
        "deferred_job_lock_key",
        lambda target_key, scope=None: f"lock:{scope}:{target_key}",
    )
    monkeypatch.setattr(
        doc_ai_adapter.database_deferred_jobs,
        "release_deferred_job_lock",
        lambda lock_key, operation: released.append((lock_key, operation)),
    )

    phases = []
    context = SimpleNamespace(
        actor=actor,
        input=lambda name: page if name == "target" else None,
        parameters={"kind": "image", "prompt": "A sunny garden"},
        checkpoint={},
        job=SimpleNamespace(
            urlsafe_key="job-img-1",
            inputs={"target": {"id": page.urlsafe_key}},
        ),
        set_phase=lambda phase: phases.append(phase),
    )
    adapter = doc_ai_adapter.DocumentAIAdapter()
    assert adapter.job_type is DeferredJobType.DOCUMENT_AI

    checkpoint = adapter.prepare(context)
    assert checkpoint["kind"] == "image"
    assert checkpoint["image_path"] == "tmp/document_ai/job-img-1"
    assert saved == [("tmp/document_ai/job-img-1", "image/png", "private")]

    context.checkpoint = checkpoint
    assert adapter.checkpoint_ready(context) is True

    adapter.cleanup(context, terminal=True)
    assert deleted == [("tmp/document_ai/job-img-1", "private")]
    assert len(released) == 1
    assert released[0][1] == "job-img-1"


def test_document_ai_adapter_inspect_detects_existing_receipt():
    snapshot, _ = document_crdt.append_fragment(None, "<p>Done</p>", "op-applied")
    page = TestEntities.get("PAGE", {"hash": "page-inspect"})
    page.properties.document._ydoc = snapshot
    adapter = doc_ai_adapter.DocumentAIAdapter()

    applied_ctx = SimpleNamespace(
        input=lambda name: page if name == "target" else None,
        parameters={"kind": "text"},
        job=SimpleNamespace(idempotency_key="op-applied"),
    )
    assert adapter.inspect(applied_ctx) is DeferredJobInspection.APPLIED

    pending_ctx = SimpleNamespace(
        input=lambda name: page if name == "target" else None,
        parameters={"kind": "text"},
        job=SimpleNamespace(idempotency_key="op-new"),
    )
    assert adapter.inspect(pending_ctx) is DeferredJobInspection.NOT_APPLIED
