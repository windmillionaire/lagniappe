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


def test_document_ai_adapter_replace_preserves_owned_image_layout_and_updates_captions(
    monkeypatch,
):
    from bs4 import BeautifulSoup

    actor = TestEntities.get("USER", {"hash": "doc-ai-img", "ai_access": AI.CREATE.value})
    page = TestEntities.get("PAGE", {"name": "Subpanel", "hash": "page-doc-ai-img"})
    panel_url = "/assets/page-doc-ai-img/image_panel1.png"
    wiring_url = "/assets/page-doc-ai-img/image_wiring2.jpg"
    page.test_spec["assets"] = {
        "image_panel1": {"type": "image", "path": "panel.png"},
        "image_wiring2": {"type": "image", "path": "wiring.jpg"},
        "snapshot": {"type": "ydoc", "path": "snap"},
    }
    asset_map = {
        "image_panel1": SimpleNamespace(url=panel_url),
        "image_wiring2": SimpleNamespace(url=wiring_url),
        "snapshot": SimpleNamespace(get=lambda: None),
    }
    monkeypatch.setattr(page, "get_asset", asset_map.get)

    existing_html = (
        "<p>Original notes.</p>"
        f'<img src="{panel_url}" alt="Old panel" class="editor-image" '
        'style="width: 45%; display: block; float: none; margin-left: auto; margin-right: 0">'
        '<figure data-type="image" '
        'style="width: 70%; display: block; float: left; margin: 0 1em 1em 0">'
        f'<img src="{wiring_url}" alt="Old wiring" class="editor-image">'
        "<figcaption>Old caption</figcaption>"
        "</figure>"
    )
    captured_prompt = {}

    def fake_generate_ai_text(prompt):
        captured_prompt["built"] = prompt.build()
        return (
            "## Reorganized Notes\n\n"
            '![Updated wiring](doc-image:image_wiring2 "Updated caption")\n\n'
            f'![{"B" * 540}](doc-image:image_panel1)\n\n'
            '![Unknown](doc-image:image_other "Drop")\n\n'
            "![External](https://evil.test/steal.png)"
        )

    monkeypatch.setattr(doc_ai_adapter.ai_text, "generate_ai_text", fake_generate_ai_text)

    context = SimpleNamespace(
        actor=actor,
        input=lambda name: page if name == "target" else None,
        parameters={
            "kind": "text",
            "mode": "replace",
            "prompt": "Reorganize and update captions",
            "existing_content": existing_html,
        },
        checkpoint={},
        job=SimpleNamespace(idempotency_key="op-replace-img"),
        set_phase=lambda _phase: None,
    )
    checkpoint = doc_ai_adapter.DocumentAIAdapter().prepare(context)

    # Prompt context projected existing HTML into opaque doc-image: tokens.
    assert "doc-image:image_panel1" in captured_prompt["built"]
    assert 'doc-image:image_wiring2 "Old caption"' in captured_prompt["built"]
    assert panel_url not in captured_prompt["built"]

    markup = str(checkpoint["markup"])
    assert "evil.test" not in markup
    assert "image_other" not in markup
    soup = BeautifulSoup(markup, "html.parser")
    fig = soup.find("figure")
    assert fig is not None
    assert "width: 70%" in fig["style"]
    assert "float: left" in fig["style"]
    assert fig.find("img")["src"] == wiring_url
    assert fig.find("img")["alt"] == "Updated wiring"
    assert fig.find("figcaption").get_text() == "Updated caption"

    bare_imgs = [img for img in soup.find_all("img") if img.parent.name != "figure"]
    assert len(bare_imgs) == 1
    assert bare_imgs[0]["src"] == panel_url
    assert bare_imgs[0]["alt"] == "B" * 500
    bare_decls = {
        k.strip(): v.strip()
        for part in bare_imgs[0]["style"].split(";")
        if part.strip()
        for k, v in [part.split(":", 1)]
    }
    assert bare_decls["width"] == "45%"
    assert bare_decls["margin-left"] == "auto"

    # Resulting markup cleanly converts into CRDT block image nodes.
    snapshot, _ = document_crdt.replace_fragment(
        None,
        markup,
        "op-replace-img",
        previous_version="hist-1",
        name="Before AI edit",
    )
    root = document_crdt.load_document(snapshot)["default"]
    images = [child for child in root.children if child.tag == "image"]
    assert len(images) == 2
    assert dict(images[0].attributes)["width"] == "70%"
    assert dict(images[0].attributes)["float"] == "left"
    assert dict(images[0].attributes)["caption"] == "Updated caption"
    assert dict(images[1].attributes)["width"] == "45%"
    assert dict(images[1].attributes)["alignment"] == "right"
