"""Server document appends preserve CRDT identity, drafts, and durable state."""

import copy
import hashlib
import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from google.cloud import datastore

from lagniappe.core import exceptions
from lagniappe.core.definitions import MutationIntentType
from lagniappe.core.entities import Entities
from lagniappe.core.mutations import executor, plan_document_checkpoint
from lagniappe.core.mixins.assets import AssetMixin
from lagniappe.core.properties.common_assets import Document
from lagniappe.core.tools import document_crdt as crdt, document_updates
from lagniappe.core.tools.cache import documents, restrictions
from lagniappe.core.tools.ai.reporting.execution.actions import documents as actions
from lagniappe.core.tools.database import utility
from lagniappe.core.tools.files.html import render_markdown
from testing.tests_unit.test_010_sync_cache import _DocumentRedis
from testing.utility.ai_report_fakes import _patch_fake_keys, _test_user
from testing.utility.test_entities import TestEntities

pytestmark = pytest.mark.unit


class _DocumentEntity(AssetMixin):
    def __init__(self, definition=None):
        self.hash = "checkpoint-page"
        self.db = {"assets": definition} if definition else {}
        self.mutation_intents = []

    def add_mutation_intents(self, *intents):
        self.mutation_intents.extend(intents)


@pytest.mark.parametrize("failure", [None, "commit", "cache"])
def test_document_save_retires_only_superseded_blobs_after_commit(monkeypatch, failure):
    from lagniappe.core.tools.database import assets

    row = datastore.Entity(key=datastore.Key("pages", "document", project="test-project"))
    row.update(type="page", hash="document", assets=json.dumps({
        "document": {"type": "html", "path": "old.html", "fingerprint": "old"},
        "snapshot": {"type": "ydoc", "path": "old.ydoc"},
        "image_keep": {"type": "image", "path": "image.png"},
    }), document_history=True)
    from lagniappe.core.tools.database import get as database_get
    monkeypatch.setattr(database_get, "entity", lambda key: row)
    monkeypatch.setattr(database_get, "entities", lambda *keys: [row] if keys else [])
    page = Entities.PAGE(row)
    stored = {"old.html": "old", "old.ydoc": "old", "image.png": "image", "named.html": "pinned"}
    events = []
    monkeypatch.setattr(assets, "save_text", lambda content, path, *args: stored.update({path: content}))

    def commit(*args, **kwargs):
        events.append("commit")
        if failure == "commit":
            raise RuntimeError("commit failed")

    def refresh(*args):
        if failure == "cache":
            raise RuntimeError("cache failed")

    def cleanup(private, public):
        events.append("cleanup")
        for path in private + public:
            stored.pop(path)
        return []

    monkeypatch.setattr(executor.database_utility, "save_mutations", commit)
    monkeypatch.setattr(executor.database_utility, "delete_blobs", cleanup)
    monkeypatch.setattr(executor.cache, "update", refresh)
    monkeypatch.setattr(restrictions, "prepare_changes", lambda entities: [])
    monkeypatch.setattr(executor.cache, "update_owner_projection", lambda *args: None)
    monkeypatch.setattr(executor, "capture", lambda *args, **kwargs: None)
    for text in ("first", "second", "third"):
        page.properties.document.save(html=f"<p>{text}</p>", ydoc=text)
        assert page.db["document_history"] is True  # preserve existing versions
        assert all(intent.intent is MutationIntentType.BLOB_DELETE for intent in page.mutation_intents)
        plan = plan_document_checkpoint(page)
        if failure == "commit":
            with pytest.raises(RuntimeError, match="commit failed"):
                executor.execute_mutation(plan)
            assert events == ["commit"]
            assert stored["old.html"] == "old" and stored["old.ydoc"] == "old"
            assert page.mutation_intents  # retry still owns cleanup
            return
        outcome = executor.execute_mutation(plan)
        assert outcome.durable_committed
        assert stored[page.assets["document"]["path"]] == f"<p>{text}</p>"
        assert stored[page.assets["snapshot"]["path"]] == text
        assert stored["image.png"] == "image" and stored["named.html"] == "pinned"
        if failure == "cache":
            assert not outcome.post_commit_complete
            # Existing post-commit error reporting must not undo the new pair.
            assert stored["old.html"] == "old"
            return
        assert outcome.complete
        assert len(stored) == 4  # current pair, existing image, named version
        assert events[-2:] == ["commit", "cleanup"]


def test_document_checkpoint_blobs_are_isolated_and_empty_snapshots_survive(
    monkeypatch,
):
    from lagniappe.core.tools.database import assets

    stored = {}
    monkeypatch.setattr(
        assets, "save_text", lambda content, path, *args: stored.update({path: content})
    )
    monkeypatch.setattr(
        assets,
        "delete_file",
        lambda *args: pytest.fail("Checkpoint deleted a prior blob"),
    )
    original = _DocumentEntity()
    document = SimpleNamespace(
        entity=original, id="document", _ydoc_id="snapshot"
    )
    Document.save(document, html="<p>Original</p>", ydoc="initial-snapshot")
    old_paths = {name: item["path"] for name, item in original.assets.items()}
    loser = _DocumentEntity(original.db["assets"])
    Document.save(document, html="<p>Winner</p>", ydoc="winner-snapshot")
    winner_paths = {name: item["path"] for name, item in original.assets.items()}
    Document.save(
        SimpleNamespace(
            entity=loser, id="document", _ydoc_id="snapshot"
        ),
        html="<p>Loser</p>",
        ydoc="loser-snapshot",
    )
    assert stored[old_paths["document"]] == "<p>Original</p>"
    assert stored[winner_paths["document"]] == "<p>Winner</p>"
    assert all(intent.intent is MutationIntentType.BLOB_DELETE for intent in original.mutation_intents)
    assert {intent.path for intent in original.mutation_intents}.issuperset(old_paths.values())

    # Equal contents in separate attempts still need distinct paths so delayed
    # cleanup cannot remove a future winner or a restored version.
    same = _DocumentEntity()
    Document.save(
        SimpleNamespace(entity=same, id="document", _ydoc_id="snapshot"),
        html="<p>Winner</p>", ydoc="winner-snapshot",
    )
    assert all(same.assets[name]["path"] != path for name, path in winner_paths.items())
    assert stored[winner_paths["snapshot"]] == "winner-snapshot"
    assert all(
        loser.assets[name]["path"] != path for name, path in winner_paths.items()
    )
    Document.save(document, html="<p>Winner</p>", ydoc="same-html-new-snapshot")
    assert original.assets["document"]["path"] == winner_paths["document"]
    assert stored[original.assets["snapshot"]["path"]] == "same-html-new-snapshot"
    Document.save(document, html="", ydoc="empty-tombstones")
    assert "document" not in original.assets
    assert stored[original.assets["snapshot"]["path"]] == "empty-tombstones"
    assert stored[winner_paths["document"]] == "<p>Winner</p>"


def test_append_preserves_existing_crdt_and_is_idempotent():
    baseline, _ = crdt.append_fragment(None, "<p>Existing</p>", "initial")
    offline = crdt.load_document(baseline)
    text = offline["default"].children[0].children[0]
    text.insert(len(text), " draft 🌿")
    appended, receipt = crdt.append_fragment(
        baseline, "<blockquote><p>Source</p></blockquote><p>Added</p>", "append"
    )
    retry, repeated = crdt.append_fragment(
        appended, "<p>Must not duplicate</p>", "append"
    )
    assert retry == appended
    assert repeated == receipt
    merged = crdt.load_document(
        crdt.merge_documents(appended, crdt.encode_document(offline))
    )
    assert (
        str(merged["default"])
        == "<paragraph>Existing draft 🌿</paragraph><blockquote><paragraph>Source</paragraph></blockquote><paragraph>Added</paragraph>"
    )
    assert len(merged["default"].children) == 3


def test_append_converts_supported_markdown_blocks():
    html = render_markdown(
        "# Heading\n\nA **bold** and *italic* [link](https://example.com).\n\n- one\n- two\n\n---\n\n- [x] done\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```\ncode\n```\n"
    )
    snapshot, _ = crdt.append_fragment(None, html, "formatting")
    root = crdt.load_document(snapshot)["default"]
    tags = [child.tag for child in root.children]
    assert tags == [
        "heading",
        "paragraph",
        "bulletList",
        "horizontalRule",
        "taskList",
        "table",
        "codeBlock",
    ]
    assert dict(root.children[0].attributes)["level"] == 1
    assert root.children[2].children[0].children[0].tag == "paragraph"
    assert root.children[5].children[0].children[0].tag == "tableHeader"
    assert dict(root.children[4].children[0].attributes)["checked"] is True


def test_append_converts_callouts_and_details_blocks():
    from lagniappe.core.tools.ai.page_document import document_edit_projection

    html = (
        '<aside data-type="callout" data-callout="tip"><p>Helpful tip</p></aside>'
        '<aside data-type="callout" data-callout="warning">Loose warning</aside>'
        '<details open=""><summary>Question</summary><p>Answer body</p></details>'
        "<details><summary>Collapsed</summary>Bare detail</details>"
    )
    snapshot, _ = crdt.append_fragment(None, html, "callouts-and-details")
    root = crdt.load_document(snapshot)["default"]
    assert [child.tag for child in root.children] == [
        "callout",
        "callout",
        "details",
        "details",
    ]
    assert dict(root.children[0].attributes)["kind"] == "tip"
    assert str(root.children[0].children[0]) == "<paragraph>Helpful tip</paragraph>"
    assert dict(root.children[1].attributes)["kind"] == "warning"
    assert str(root.children[1].children[0]) == "<paragraph>Loose warning</paragraph>"

    assert dict(root.children[2].attributes)["open"] is True
    assert [child.tag for child in root.children[2].children] == [
        "detailsSummary",
        "paragraph",
    ]
    assert str(root.children[2].children[0]) == "<detailsSummary>Question</detailsSummary>"
    assert str(root.children[2].children[1]) == "<paragraph>Answer body</paragraph>"

    assert dict(root.children[3].attributes)["open"] is False
    assert str(root.children[3].children[0]) == "<detailsSummary>Collapsed</detailsSummary>"
    assert str(root.children[3].children[1]) == "<paragraph>Bare detail</paragraph>"

    canonical = (
        '<aside data-callout="tip" data-type="callout"><p>Helpful tip</p></aside>'
        '<details open=""><summary>Question</summary><p>Answer body</p></details>'
    )
    projection = document_edit_projection(canonical, has_snapshot=True)
    assert projection["page_document_markdown_complete"] is True
    assert projection["page_document_markdown"] == (
        "> [!TIP]\n> Helpful tip\n\n"
        "<details open>\n<summary>Question</summary>\n\nAnswer body\n</details>"
    )
    assert str(render_markdown(projection["page_document_markdown"])) == canonical


def test_page_document_projection_round_trips_210_blocks_without_raw_html():
    from lagniappe.core.tools.ai.page_document import document_edit_projection

    example_markdown = (
        "> [!TIP]\n"
        "> You can place **formatted** text inside a callout.\n\n"
        "<details>\n"
        "<summary>Checklist</summary>\n"
        "- [ ] Verify backup\n"
        "- [ ] Refresh cache\n"
        "</details>\n\n"
        "```prompt\n"
        "Summarize the attached inspection PDF into three action items.\n"
        "```"
    )
    rendered_html = str(render_markdown(example_markdown))
    projection = document_edit_projection(rendered_html, has_snapshot=True)
    assert projection["page_document_markdown_complete"] is True
    projected = projection["page_document_markdown"]
    assert "<aside" not in projected
    assert 'data-type="taskList"' not in projected
    assert "> [!TIP]\n> You can place **formatted** text inside a callout." in projected
    assert "<details>\n<summary>Checklist</summary>\n\n- [ ] Verify backup\n- [ ] Refresh cache\n</details>" in projected
    assert "```prompt\nSummarize the attached inspection PDF into three action items.\n```" in projected
    assert str(render_markdown(projected)) == rendered_html

    # TipTap-authored HTML (no trailing newline in <code>, <p> inside <li>/<td>)
    # should also project to clean Markdown without raw-HTML fallback.
    tiptap_html = (
        '<aside data-type="callout" data-callout="warning">'
        "<p>Watch out:</p>"
        "<ul><li><p>First <strong>item</strong></p></li>"
        "<li><p>Second</p><ul><li><p>Nested</p></li></ul></li></ul>"
        "</aside>"
        '<details open=""><summary>AI <strong>Prompt</strong></summary>'
        '<pre><code class="language-prompt">List 3 risks.</code></pre>'
        '<details><summary>Inner</summary><p>Collapsed detail.</p></details>'
        "</details>"
        "<blockquote><p>[!NOTE]</p><p>Literal quote stays a quote.</p></blockquote>"
        "<table><thead><tr><th><p>Column</p></th></tr></thead>"
        "<tbody><tr><td><p>Value</p></td></tr></tbody></table>"
    )
    tiptap_projection = document_edit_projection(tiptap_html, has_snapshot=True)
    assert tiptap_projection["page_document_markdown_complete"] is True
    tiptap_md = tiptap_projection["page_document_markdown"]
    assert "<aside" not in tiptap_md
    assert "<ul>" not in tiptap_md
    assert "<table>" not in tiptap_md
    assert "> [!WARNING]" in tiptap_md
    assert "<details open>\n<summary>AI **Prompt**</summary>" in tiptap_md
    assert "```prompt\nList 3 risks.\n```" in tiptap_md
    assert r"> \[!NOTE]" in tiptap_md
    assert "| Column |" in tiptap_md

    # Both the TipTap HTML and re-rendered Markdown produce identical CRDT structures
    # (aside from fenced_code's single trailing newline inside codeBlock).
    rerendered_html = str(render_markdown(tiptap_md))
    snap_after, _ = crdt.append_fragment(None, rerendered_html, "roundtrip-tiptap")
    root = crdt.load_document(snap_after)["default"]
    assert [child.tag for child in root.children] == [
        "callout",
        "details",
        "blockquote",
        "table",
    ]
    assert dict(root.children[0].attributes)["kind"] == "warning"
    assert dict(root.children[1].attributes)["open"] is True

    # Real TipTap editor.getHTML() output for task lists omits `disabled`, uses
    # `checked="checked"`, adds `nofollow` on external links, and appends a
    # trailing empty `<p></p>` cursor anchor after trailing block nodes.
    live_tiptap_html = (
        "<h2>Stage 1 Sandbox </h2>"
        '<aside data-callout="warning" data-type="callout">'
        '<p>Read <s>old</s> <a target="_blank" rel="noopener noreferrer nofollow" '
        'href="https://example.test">docs</a>: </p>'
        "<ul><li><p>First item </p></li><li><p>Second item</p></li></ul></aside>"
        '<details open=""><summary>Checklist </summary><ul data-type="taskList">'
        '<li data-checked="false" data-type="taskItem">'
        '<label><input type="checkbox"><span></span></label>'
        "<div><p>Verify backup </p></div></li>"
        '<li data-checked="true" data-type="taskItem">'
        '<label><input type="checkbox" checked="checked"><span></span></label>'
        "<div><p>Refresh cache</p></div></li>"
        "</ul></details>"
        '<div class="tableWrapper"><table class="editor-table" style="min-width: 160px">'
        '<colgroup><col style="min-width: 80px"><col style="min-width: 80px"></colgroup>'
        "<tbody><tr><th><p>Item </p></th><th><p>Status</p></th></tr>"
        "<tr><td><p>Backup</p></td><td><p>Open</p></td></tr></tbody></table></div>"
        '<pre><code class="language-prompt">Summarize this.</code></pre>'
        "<p></p>"
        "<blockquote><p>2026-12-09 21:53:12 UTC · Remote MCP</p></blockquote>"
        "<p>Appended section.</p>"
    )
    live_projection = document_edit_projection(live_tiptap_html, has_snapshot=True)
    assert live_projection["page_document_markdown_complete"] is True
    live_md = live_projection["page_document_markdown"]
    assert "<aside" not in live_md
    assert 'data-type="taskList"' not in live_md
    assert "<table" not in live_md
    assert "<p></p>" not in live_md
    assert "## Stage 1 Sandbox" in live_md
    assert (
        "> [!WARNING]\n"
        "> Read ~~old~~ [docs](https://example.test):\n"
        ">\n"
        "> - First item\n"
        "> - Second item"
    ) in live_md
    assert "<details open>\n<summary>Checklist</summary>\n\n- [ ] Verify backup\n- [x] Refresh cache\n</details>" in live_md
    assert "| Item | Status |" in live_md
    assert "```prompt\nSummarize this.\n```" in live_md
    assert "> 2026-12-09 21:53:12 UTC · Remote MCP\n\nAppended section." in live_md


def test_append_preserves_code_block_language_and_markdown_roundtrip():
    from lagniappe.core.tools.ai.page_document import document_edit_projection

    md_html = render_markdown("```python\ndef hi():\n    return 1\n```")
    snapshot, _ = crdt.append_fragment(None, str(md_html), "fenced-python")
    root = crdt.load_document(snapshot)["default"]
    assert len(root.children) == 1
    assert root.children[0].tag == "codeBlock"
    assert dict(root.children[0].attributes)["language"] == "python"

    projection = document_edit_projection(str(md_html), has_snapshot=True)
    assert projection["page_document_markdown_complete"] is True
    assert projection["page_document_markdown"].startswith("```python\n")


def test_append_preserves_captioned_image_figure_attributes():
    from lagniappe.core.tools.ai.page_document import document_edit_projection

    figure_html = (
        '<figure data-type="image" '
        'style="width: 60%; display: block; float: right; margin: 0 0 1em 1em">'
        '<img src="/assets/page-1/image_1" alt="Architecture diagram">'
        "<figcaption>Figure 1: System layout</figcaption>"
        "</figure>"
    )
    snapshot, _ = crdt.append_fragment(None, figure_html, "captioned-figure")
    root = crdt.load_document(snapshot)["default"]
    assert len(root.children) == 1
    image_node = root.children[0]
    assert image_node.tag == "image"
    attrs = dict(image_node.attributes)
    assert attrs["src"] == "/assets/page-1/image_1"
    assert attrs["alt"] == "Architecture diagram"
    assert attrs["caption"] == "Figure 1: System layout"
    assert attrs["width"] == "60%"
    assert attrs["float"] == "right"
    assert attrs["alignment"] == "center"

    projection = document_edit_projection(figure_html, has_snapshot=True)
    assert projection["page_document_markdown_complete"] is False


@pytest.mark.parametrize("list_tag", ["ol", "ul"])
@pytest.mark.parametrize("source", ["markdown", "saved_html"])
def test_append_list_paragraphs_do_not_gain_empty_spacer_paragraphs(list_tag, source):
    if source == "markdown":
        marker = "1." if list_tag == "ol" else "-"
        html = render_markdown(
            f"{marker} **First** *item*\n\n"
            "    Second paragraph.\n\n    - Nested\n\n"
            f"{marker} Next item"
        )
    else:
        # Older plans can contain formatting whitespace outside real paragraphs.
        html = (
            f"<{list_tag}><li> \n<p><strong>First</strong> <em>item</em></p>\n"
            "<p>Second paragraph.</p>\n<ul><li>Nested</li></ul> \n</li>"
            f"<li>Next item</li></{list_tag}>"
        )
    snapshot, _ = crdt.append_fragment(None, html, "list-formatting")
    document = crdt.load_document(snapshot)
    items = document["default"].children[0].children

    assert len(items) == 2
    assert [child.tag for child in items[0].children] == [
        "paragraph", "paragraph", "bulletList"
    ]
    assert "First" in str(items[0].children[0])
    assert "item" in str(items[0].children[0])
    assert str(items[0].children[1]) == "<paragraph>Second paragraph.</paragraph>"
    assert str(items[0].children[2]) == (
        "<bulletList><listItem><paragraph>Nested</paragraph></listItem></bulletList>"
    )
    assert str(items[1]) == "<listItem><paragraph>Next item</paragraph></listItem>"


def test_document_write_lock_is_scoped_and_bounded(monkeypatch):
    calls = []
    monkeypatch.setattr(
        documents.cache,
        "_redis",
        SimpleNamespace(
            lock=lambda key, **options: calls.append((key, options)) or nullcontext()
        ),
    )
    with documents.document_write_lock("one:document") as uncontended:
        assert uncontended is False
    assert calls == [
        (
            f"{documents.Sync.DOCUMENTS.key('one:document')}:write",
            {"timeout": 60, "blocking_timeout": 5},
        )
    ]


def test_document_write_lock_reports_uncontended_vs_contended(monkeypatch):
    events = []

    class FakeLock:
        def __init__(self, acquire_results):
            self._results = list(acquire_results)

        def acquire(self, *, blocking=True):
            events.append(("acquire", blocking))
            return self._results.pop(0)

        def release(self):
            events.append(("release", None))

    monkeypatch.setattr(
        documents.cache,
        "_redis",
        SimpleNamespace(lock=lambda *_a, **_kw: FakeLock([True])),
    )
    with documents.document_write_lock("doc:document") as uncontended:
        assert uncontended is True
    assert events == [("acquire", False), ("release", None)]

    events.clear()
    monkeypatch.setattr(
        documents.cache,
        "_redis",
        SimpleNamespace(lock=lambda *_a, **_kw: FakeLock([False, True])),
    )
    with documents.document_write_lock("doc:document") as uncontended:
        assert uncontended is False
    assert events == [("acquire", False), ("acquire", True), ("release", None)]

    events.clear()
    monkeypatch.setattr(
        documents.cache,
        "_redis",
        SimpleNamespace(lock=lambda *_a, **_kw: FakeLock([False, False])),
    )
    with pytest.raises(documents.LockError), documents.document_write_lock("doc:document"):
        pass
    assert events == [("acquire", False), ("acquire", True)]


def test_publish_checkpoint_preserves_live_updates(monkeypatch):
    redis = _DocumentRedis()
    monkeypatch.setattr(documents.cache, "_redis", redis)
    baseline, _ = crdt.append_fragment(None, "<p>Base</p>", "initial")
    live = crdt.load_document(baseline)
    live["default"].children[0].children[0].insert(4, " draft")
    appended, _ = crdt.append_fragment(baseline, "<p>Added</p>", "append")
    state, _ = documents._mutate(
        "page:document",
        {"ydoc": baseline, "fingerprint": "old"},
        lambda current: current.update(
            updates=[{"revision": 1, "update": crdt.encode_document(live)}]
        ),
    )
    # A previously loaded execution baseline must not publish over live work.
    observed = documents.current_document_state(
        "page:document", seed={"ydoc": appended, "fingerprint": "new"}, reconcile=False
    )
    assert observed == state
    fresh = documents.current_document_state(
        "page:document", seed={"ydoc": appended, "fingerprint": "new"}
    )
    assert fresh["generation"] != state["generation"]
    assert fresh["fingerprint"] == "new"
    assert (
        str(crdt.load_document(fresh["ydoc"])["default"])
        == "<paragraph>Base draft</paragraph><paragraph>Added</paragraph>"
    )


def test_append_requires_a_checkpointed_collaborative_baseline(monkeypatch):
    baseline, _ = crdt.append_fragment(None, "<p>Base</p>", "initial")
    doc = SimpleNamespace(
        ydoc=baseline, html="<p>Base</p>", fingerprint="base", sync_id="page:document"
    )
    page = SimpleNamespace(properties=SimpleNamespace(document=doc))
    state = {"ydoc": baseline, "updates": []}
    monkeypatch.setattr(
        documents, "current_document_state", lambda *_args, **_kwargs: state
    )
    assert document_updates.checkpointed_document(page)["ydoc"] == baseline
    state["updates"] = [{"update": "pending"}]
    with pytest.raises(exceptions.ValidationError, match="unsaved collaborative"):
        document_updates.checkpointed_document(page)
    state["updates"] = []
    doc.ydoc = None
    with pytest.raises(exceptions.ValidationError, match="Open and save"):
        document_updates.checkpointed_document(page)


def test_fresh_document_rechecks_current_permissions(monkeypatch):
    actor = object()
    stale = SimpleNamespace(key="page", allowed=lambda *args, **kwargs: True)
    permissions = []
    fresh = SimpleNamespace(
        allowed=lambda action, *, user: permissions.append((action, user)) or True
    )
    reads = []
    monkeypatch.setattr(
        document_updates.Entities,
        "fetch_one",
        lambda key, **kwargs: reads.append(key) or fresh,
    )
    assert document_updates.fresh_document(stale, actor) is fresh
    assert reads == ["page"]
    assert permissions == [(document_updates.Action.EDIT, actor)]
    fresh.allowed = lambda *args, **kwargs: False
    with pytest.raises(exceptions.ValidationError, match="no longer editable"):
        document_updates.fresh_document(stale, actor)
    fresh = None
    with pytest.raises(exceptions.ValidationError, match="unavailable"):
        document_updates.fresh_document(stale, actor)


def test_checkpoint_persists_before_publishing_and_guards_assets(monkeypatch):
    events = []
    page = SimpleNamespace(
        db={"assets": "old"},
        properties=SimpleNamespace(
            document=SimpleNamespace(
                sync_id="page:document",
                ydoc="new",
                fingerprint="new",
                html="new",
                save=lambda **kwargs: events.append(("assets", kwargs)),
            )
        ),
    )
    monkeypatch.setattr(
        document_updates.Entities,
        "save_document_checkpoint",
        lambda entity, **kwargs: events.append(("commit", kwargs)),
    )
    monkeypatch.setattr(
        documents,
        "publish_document_checkpoint",
        lambda *args, **kwargs: events.append(("publish", kwargs)),
    )
    document_updates.save_checkpoint(page, html="new", ydoc="new")
    assert [event[0] for event in events] == ["assets", "commit", "publish"]
    assert events[1][1] == {"advance_parent": True, "expected_state": {"assets": "old"}}

    events.clear()

    def reject_checkpoint(*args, **kwargs):
        raise exceptions.MutationConflict("concurrent checkpoint")

    monkeypatch.setattr(document_updates.Entities, "save_document_checkpoint", reject_checkpoint)
    with pytest.raises(exceptions.MutationConflict, match="concurrent checkpoint"):
        document_updates.save_checkpoint(page, html="loser", ydoc="loser")
    assert events == [("assets", {"html": "loser", "ydoc": "loser"})]


def test_guarded_checkpoint_rejects_a_concurrent_asset_change(monkeypatch):
    writes = []
    transaction = SimpleNamespace(put=lambda row: writes.append(row))
    key = datastore.Key("instances", "page", project="test-project")
    row = datastore.Entity(key)
    row["assets"] = "winner"
    store = SimpleNamespace(
        transaction=lambda: nullcontext(transaction),
        get_multi=lambda keys, **kwargs: [row],
    )
    monkeypatch.setattr(utility, "DATA", SimpleNamespace(datastore=store))
    monkeypatch.setattr(
        utility, "_put_mutation", lambda writer, row, mask: writes.append(row)
    )
    entity = SimpleNamespace(db={"assets": "loser"})
    with pytest.raises(exceptions.MutationConflict, match="Saved state changed"):
        utility._save_guarded_mutations(
            [(entity, ("assets",))], [], [(key, {"assets": "old"})]
        )
    assert writes == []
    utility._save_guarded_mutations(
        [(entity, ("assets",))], [], [(key, {"assets": "winner"})]
    )
    assert writes == [{"assets": "loser"}]


def test_commit_added_assets_merges_under_lock_and_retries_on_conflict(monkeypatch):
    from contextlib import contextmanager
    import json
    from lagniappe.core.mixins.assets import AssetMixin

    key = datastore.Key("instances", "page-img-race", project="test-project")
    locks = []

    @contextmanager
    def fake_lock(sync_id):
        locks.append(sync_id)
        yield True

    class FakePage(AssetMixin):
        def __init__(self, raw_assets: str):
            self.key = key
            self.db = {"assets": raw_assets}
            self._assets = None

        def allowed(self, _action, user=None):
            return True

    fetches = [
        FakePage(json.dumps({"document": {"path": "doc-v1", "type": "html"}})),
        FakePage(
            json.dumps(
                {
                    "document": {"path": "doc-v2", "type": "html"},
                    "image_existing": {"path": "img-1", "type": "image"},
                }
            )
        ),
    ]
    saved_calls = []

    def fake_fetch_one(requested_key, request=None):
        assert requested_key == key
        return fetches.pop(0)

    def fake_save_root(fresh, *, property_mask=None, guards=None):
        saved_calls.append(
            (property_mask, guards, json.loads(fresh.db["assets"]))
        )
        if len(saved_calls) == 1:
            raise exceptions.MutationConflict("Saved state changed while saving; reload and retry.")
        return SimpleNamespace(durable_committed=True)

    monkeypatch.setattr(documents, "document_write_lock", fake_lock)
    monkeypatch.setattr(document_updates.Entities, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(document_updates.Entities, "save_root", fake_save_root)

    target = FakePage(json.dumps({}))
    outcome = document_updates.commit_added_assets(
        target,
        {"image_new": {"path": "img-new", "type": "image"}},
        user=SimpleNamespace(),
        lock_sync_id="page-img-race:document",
    )

    assert outcome.durable_committed is True
    assert locks == ["page-img-race:document"]
    assert len(saved_calls) == 2
    assert saved_calls[0][0] == ("assets",)
    assert saved_calls[1][0] == ("assets",)
    assert saved_calls[1][1] == [
        (
            key,
            {
                "assets": json.dumps(
                    {
                        "document": {"path": "doc-v2", "type": "html"},
                        "image_existing": {"path": "img-1", "type": "image"},
                    }
                )
            },
        )
    ]
    assert set(saved_calls[1][2]) == {"document", "image_existing", "image_new"}


@pytest.mark.parametrize(
    "origin,manifest,label",
    [
        ("web", {}, "Application"),
        ("email", {}, "Email"),
        ("api", {}, "External API / skill"),
        ("api", {"source": "remote_mcp"}, "Remote MCP"),
        ("email", {"source": "remote_mcp"}, "Email"),
    ],
)
def test_source_quote_uses_trusted_origin(origin, manifest, label):
    report = SimpleNamespace(origin=origin, agent_manifest=manifest)
    assert (
        actions.document_source_quote(report, "2026-09-06 18:00:00 UTC")
        == f"<blockquote><p>2026-09-06 18:00:00 UTC · {label}</p></blockquote>"
    )


def test_skipped_document_append_needs_no_receipt_on_retry(monkeypatch):
    from lagniappe.core.tools.ai.reporting.execution.actions import recovery

    monkeypatch.setattr(
        actions, "inspect_document_append", lambda *args: pytest.fail("Skipped append was inspected")
    )
    assert recovery._inspect_action_applied(
        {"type": "append_page_document"}, None, None, {"status": "skipped"}
    ) == recovery.ACTION_APPLIED


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("action_type", ["append_page_document", "replace_page_document"])
def test_report_append_retry_preserves_content(monkeypatch, existing, action_type):
    _patch_fake_keys(monkeypatch)
    user = _test_user("append-owner")
    page = TestEntities.get("PAGE", {"name": "MCP", "hash": "append-page"})
    page.test_spec["assets"] = {}
    baseline, _ = crdt.append_fragment(None, "<p>Keep</p>", "initial")
    stored_html = {}
    histories = {}

    def save(entity, *, html, ydoc, **kwargs):
        document = entity.properties.document
        document._html, document._ydoc = html, ydoc
        digest = hashlib.md5(html.strip().encode()).hexdigest()
        entity.assets["document"] = {
            "type": "html",
            "path": digest,
            "fingerprint": digest,
        }
        stored_html[digest] = html
        entity.db["assets"] = json.dumps(entity.assets)

    save(
        page,
        html="<p>Keep</p>" if existing else "",
        ydoc=baseline if existing else None,
    )
    if not existing:
        page.assets.pop("document")
    monkeypatch.setattr(actions, "document_write_lock", lambda *_: nullcontext())
    monkeypatch.setattr(actions, "fresh_document", lambda *_: page)
    monkeypatch.setattr(
        actions,
        "checkpointed_document",
        lambda entity: document_updates.document_seed(entity),
    )
    monkeypatch.setattr(Document, "save", lambda document, **kwargs: save(document.entity, **kwargs))
    monkeypatch.setattr(actions, "_resolve_entity", lambda *args, **kwargs: page)
    monkeypatch.setattr(actions, "_load_result_entity", lambda *_: page)
    def make_version(entity, *, key=None, html=None, **kwargs):
        history = actions.Entities.DOCUMENT_HISTORY(testing=True)
        class HistoryKey:
            parent = page.key
        history._key = HistoryKey()
        history._assets = {"document": copy.deepcopy(entity.assets.get("document") or {"type": "html", "path": "empty"})}
        stored_html["empty"] = "<p></p>"
        return history

    monkeypatch.setattr(actions.Entities.DOCUMENT_HISTORY, "create", make_version)
    monkeypatch.setattr(actions.Entities, "fetch_one", lambda key, **kwargs: histories.get(key))
    from lagniappe.core.tools.database import assets

    monkeypatch.setattr(assets, "get_text", lambda path, *args: stored_html[path])
    action = {
        "type": action_type,
        "data": {"page": page.urlsafe_key, "document": "<p>Added</p>"},
    }
    from lagniappe.core.tools.ai.reporting.execution.batch import ExecutionBatch, WorkingEntities
    report = TestEntities.get("REPORT", {"name": "Append", "hash": "append-report", "parent": user, "user": user})
    report.origin, report.agent_manifest = "api", {"source": "remote_mcp"}
    record = {"idempotency_key": "append-one"}
    result = {"actions": [record]}
    workspace = WorkingEntities()
    workspace.remember(page)
    batch = ExecutionBatch(report, result, workspace, lambda: None)
    context = {"action_record": record, "batch": batch}
    def commit(*items):
        for intent in report.mutation_intents:
            if intent.intent is MutationIntentType.STANDARD:
                histories["saved-version"] = intent.entity
    monkeypatch.setattr(Entities, "save", commit)
    actions.prepare_document_append(action, report, user, {}, record)
    prepared = copy.deepcopy(record)
    assert "assets" not in prepared["before"]
    entity, pending, metadata = actions._append_page_document(
        action, report, user, {}, context
    )
    assert entity is page and pending == []  # batch stages a masked Page write
    assert not histories
    batch.stage(0, entity, pending)
    batch.commit()
    assert "Remote MCP" in page.properties.document.html
    assert page.properties.document.html.startswith(
        "<p>Keep</p><blockquote>" if existing and action_type == "append_page_document" else "<blockquote>"
    )
    assert actions.inspect_document_append(prepared, user) == "applied"
    assert prepared["document_after"] == metadata["document_after"]
    snapshot = page.properties.document.ydoc
    assert len(histories) == int(existing or action_type == "replace_page_document")
    if existing:
        assert histories["saved-version"].name == ("Before report append" if action_type == "append_page_document" else "Before document replacement")
        assert histories["saved-version"].get_asset("document").html() == "<p>Keep</p>"
    actions._append_page_document(action, report, user, {}, {"action_record": prepared, "batch": batch})
    assert page.properties.document.ydoc == snapshot

    # A receipt records the applied operation, not an immutable document version.
    appended_html = page.properties.document.html
    monkeypatch.setattr(Document, "save", lambda *_args, **_kwargs: pytest.fail("Retry must not write"))
    for edit in ("edit-appended-text", "clear-document"):
        edited = crdt.load_document(snapshot)
        if edit == "edit-appended-text":
            children = edited["default"].children
            text = children[len(children) - 1].children[0]
            text.insert(len(text), " (edited)")
            edited_html = appended_html.replace("<p>Added</p>", "<p>Added (edited)</p>")
        else:
            del edited["default"].children[:]
            edited_html = ""
        edited_snapshot = crdt.encode_document(edited)
        assert crdt.document_structure(edited_snapshot) != crdt.document_structure(snapshot)
        save(page, html=edited_html, ydoc=edited_snapshot)
        saved_assets = copy.deepcopy(page.assets)
        recovering = copy.deepcopy(prepared)
        recovering.pop("document_after")  # Report checkpoint was lost after append.

        assert actions.inspect_document_append(recovering, user) == "applied"
        assert recovering["document_after"] == metadata["document_after"]
        _, pending, recovered_metadata = actions._append_page_document(
            action, report, user, {}, {"action_record": recovering, "batch": batch}
        )
        assert pending == []
        assert recovered_metadata == metadata
        assert page.properties.document.ydoc == edited_snapshot
        assert page.properties.document.html == edited_html
        assert page.assets == saved_assets
        assert len(histories) == int(existing or action_type == "replace_page_document")


@pytest.mark.parametrize("offline_edit", ["existing-paragraph", "new-paragraph"])
def test_replacement_preserves_crdt_lineage_and_retry_receipts(offline_edit):
    from pycrdt import XmlElement, XmlText

    baseline, _ = crdt.append_fragment(None, "<p>Original</p>", "initial")
    offline = crdt.load_document(baseline)
    if offline_edit == "existing-paragraph":
        offline["default"].children[0].children[0].insert(8, " unsent edit")
    else:
        paragraph = XmlElement("paragraph")
        offline["default"].children.append(paragraph)
        paragraph.children.append(XmlText("Unsent paragraph"))
    snapshot, receipt = crdt.replace_fragment(baseline, "<p>Replacement</p>", "replacement", previous_version="saved-pin", name="Before replacement")
    doc = crdt.load_document(snapshot)
    assert str(doc["default"]) == "<paragraph>Replacement</paragraph>"
    assert doc["lagniappeReplacements"]["replacement"]["key"] == "saved-pin"
    assert "initial" in doc["lagniappeReports"]
    assert crdt.replace_fragment(snapshot, "<p>Wrong retry</p>", "replacement", previous_version="another", name="Retry") == (snapshot, receipt)
    assert crdt.document_structure(crdt.merge_documents(snapshot, baseline)) == crdt.document_structure(snapshot)
    branch = crdt.encode_document(offline)
    left = crdt.merge_documents(snapshot, branch)
    right = crdt.merge_documents(branch, snapshot)
    assert crdt.document_structure(left) == crdt.document_structure(right)
    visible = str(crdt.load_document(left)["default"])
    assert "Original" not in visible
    assert ("Unsent paragraph" in visible) == (offline_edit == "new-paragraph")
    cleared, _ = crdt.replace_fragment(snapshot, "", "clear", previous_version="clear-pin", name="Before clear")
    assert str(crdt.load_document(crdt.merge_documents(cleared, snapshot))["default"]) == ""
    assert "replacement" in crdt.load_document(cleared)["lagniappeReports"]


def test_page_document_projection_projects_owned_images_as_doc_image_tokens(monkeypatch):
    from lagniappe.core.tools.ai.function_definitions.get_entity import execute_get_entity
    from lagniappe.core.tools.ai.page_document import (
        document_edit_projection,
        owned_document_images,
    )

    panel_url = "/assets/page-img-1/image_a1b2c3d4.png"
    chart_url = "/assets/page-img-1/image_e5f6a7b8.webp"
    tiptap_html = (
        "<h2>Inspection Photos</h2>"
        f'<img src="{panel_url}?sig=old" alt="Breaker [main]" class="editor-image" '
        'style="width: 60%; display: block; float: left; margin: 0 1em 1em 0">'
        '<figure data-type="image" '
        'style="width: 75%; display: block; float: right; margin: 0 0 1em 1em">'
        f'<img src="{chart_url}" alt="Load chart" class="editor-image">'
        '<figcaption>Main "subpanel" load</figcaption>'
        "</figure>"
        "<p></p>"
    )
    owned = {
        "image_a1b2c3d4": panel_url,
        "image_e5f6a7b8": chart_url,
    }
    projection = document_edit_projection(
        tiptap_html, has_snapshot=True, owned_images=owned
    )
    assert projection["page_document_markdown_complete"] is True
    md = projection["page_document_markdown"]
    assert "<img" not in md
    assert "<figure" not in md
    assert panel_url not in md
    assert chart_url not in md
    assert "float:" not in md
    assert r"![Breaker \[main\]](doc-image:image_a1b2c3d4)" in md
    assert """![Load chart](doc-image:image_e5f6a7b8 'Main "subpanel" load')""" in md

    # Unowned/external images still cause complete=False even when owned images exist.
    mixed = document_edit_projection(
        tiptap_html + '<img src="https://external.test/unowned.png" alt="Bad">',
        has_snapshot=True,
        owned_images=owned,
    )
    assert mixed["page_document_markdown_complete"] is False

    # execute_get_entity(view="edit") wires owned_document_images(page) automatically
    # and excludes the Page Photo asset named "image" (no underscore).
    actor = _test_user("img-edit-owner")
    page = TestEntities.get("PAGE", {"name": "Panel", "hash": "panel-page"})
    page.test_spec["assets"] = {
        "image": {"type": "image", "path": "hero.png"},
        "image_a1b2c3d4": {"type": "image", "path": "panel.png"},
        "image_e5f6a7b8": {"type": "image", "path": "chart.webp"},
        "snapshot": {"type": "ydoc", "path": "snap"},
    }
    asset_map = {
        "image": SimpleNamespace(url="/assets/page-img-1/image.png"),
        "image_a1b2c3d4": SimpleNamespace(url=panel_url),
        "image_e5f6a7b8": SimpleNamespace(url=chart_url),
        "snapshot": SimpleNamespace(get=lambda: None),
    }
    monkeypatch.setattr(page, "get_asset", asset_map.get)
    monkeypatch.setattr(page.properties.document, "_source_html", tiptap_html)
    monkeypatch.setattr(page, "allowed", lambda *_a, **_kw: True)
    monkeypatch.setattr(Entities, "fetch_one", lambda *_a, **_kw: page)
    monkeypatch.setattr(
        "lagniappe.core.entities.page.url_for", lambda endpoint, **kwargs: "/pages/panel"
    )

    assert owned_document_images(page) == owned
    edit_result = execute_get_entity({"id": page.urlsafe_key, "view": "edit"}, actor)
    assert edit_result["page_document_markdown_complete"] is True
    assert "doc-image:image_a1b2c3d4" in edit_result["page_document_markdown"]
    assert "doc-image:image_e5f6a7b8" in edit_result["page_document_markdown"]


def test_replace_page_document_preserves_owned_image_layout_and_crdt_and_public_rendering(
    monkeypatch,
):
    from lagniappe.core.tools.ai.reporting.execution.batch import (
        ExecutionBatch,
        WorkingEntities,
    )
    from lagniappe.core.tools.site import public_documents

    _patch_fake_keys(monkeypatch)
    user = _test_user("replace-img-owner")
    page = TestEntities.get("PAGE", {"name": "Panel", "hash": "replace-img-page"})
    panel_url = "/assets/replace-img-page/image_a1b2c3d4.png"
    original_html = (
        "<p>Before edit.</p>"
        '<figure data-type="image" '
        'style="width: 55%; display: block; float: left; margin: 0 1em 1em 0">'
        f'<img src="{panel_url}" alt="Old panel" class="editor-image">'
        "<figcaption>Before labeling</figcaption>"
        "</figure>"
    )
    baseline, _ = crdt.append_fragment(None, original_html, "initial")
    stored_html = {}

    def save(entity, *, html, ydoc, **kwargs):
        document = entity.properties.document
        document._html, document._ydoc, document._source_html = html, ydoc, html
        digest = hashlib.md5(html.strip().encode()).hexdigest()
        entity.assets["document"] = {
            "type": "html",
            "path": digest,
            "fingerprint": digest,
        }
        stored_html[digest] = html
        entity.db["assets"] = json.dumps(entity.assets)

    page.test_spec["assets"] = {
        "image_a1b2c3d4": {"type": "image", "path": "panel.png"},
    }
    panel_asset = SimpleNamespace(
        url=panel_url,
        content_type="image/png",
        fingerprint="fp-panel",
        extension="png",
    )
    save(page, html=original_html, ydoc=baseline)

    real_get_asset = page.get_asset

    def get_asset(name):
        if name == "image_a1b2c3d4":
            return panel_asset
        return real_get_asset(name)

    monkeypatch.setattr(page, "get_asset", get_asset)
    monkeypatch.setattr(actions, "document_write_lock", lambda *_: nullcontext())
    monkeypatch.setattr(actions, "fresh_document", lambda *_: page)
    monkeypatch.setattr(
        actions,
        "checkpointed_document",
        lambda entity: document_updates.document_seed(entity),
    )
    monkeypatch.setattr(
        Document, "save", lambda document, **kwargs: save(document.entity, **kwargs)
    )
    monkeypatch.setattr(actions, "_resolve_entity", lambda *args, **kwargs: page)
    monkeypatch.setattr(actions, "_load_result_entity", lambda *_: page)

    def make_version(entity, *, key=None, html=None, **kwargs):
        history = actions.Entities.DOCUMENT_HISTORY(testing=True)

        class HistoryKey:
            parent = page.key

        history._key = HistoryKey()
        history._assets = {
            "document": copy.deepcopy(
                entity.assets.get("document") or {"type": "html", "path": "empty"}
            )
        }
        return history

    monkeypatch.setattr(actions.Entities.DOCUMENT_HISTORY, "create", make_version)
    monkeypatch.setattr(Entities, "save", lambda *args, **kwargs: None)

    action = {
        "type": "replace_page_document",
        "data": {
            "page": page.urlsafe_key,
            "document": "<p>Fallback text only</p>",
            "document_markdown": (
                "## Updated Notes\n\n"
                '![Labeled panel](doc-image:image_a1b2c3d4 "After labeling")\n\n'
                '![Unknown](doc-image:image_unknown "Drop me")\n\n'
                "![External](https://evil.test/x.png)"
            ),
        },
    }
    report = TestEntities.get(
        "REPORT",
        {"name": "Replace", "hash": "replace-img-report", "parent": user, "user": user},
    )
    report.origin, report.agent_manifest = "api", {"source": "remote_mcp"}
    record = {"idempotency_key": "replace-img-1"}
    workspace = WorkingEntities()
    workspace.remember(page)
    batch = ExecutionBatch(report, {"actions": [record]}, workspace, lambda: None)
    context = {"action_record": record, "batch": batch}

    actions.prepare_document_append(action, report, user, {}, record)
    entity, pending, _metadata = actions._append_page_document(
        action, report, user, {}, context
    )
    assert entity is page and pending == []

    final_html = page.properties.document.html
    assert "evil.test" not in final_html
    assert "Drop me" not in final_html
    assert "After labeling" in final_html
    assert "width: 55%" in final_html
    assert "float: left" in final_html

    # CRDT image node preserves layout and updated alt/caption as a block node.
    root = crdt.load_document(page.properties.document.ydoc)["default"]
    image_nodes = [child for child in root.children if child.tag == "image"]
    assert len(image_nodes) == 1
    attrs = dict(image_nodes[0].attributes)
    assert attrs["src"] == panel_url
    assert attrs["alt"] == "Labeled panel"
    assert attrs["caption"] == "After labeling"
    assert attrs["width"] == "55%"
    assert attrs["float"] == "left"

    # Public page image discovery still detects the preserved owned image.
    discovered = public_documents.document_images(page)
    assert [img.name for img in discovered] == ["image_a1b2c3d4"]
    assert discovered[0].alt == "Labeled panel"


@pytest.mark.unit
def test_document_actions_insert_isolated_images_rollback_and_cleanup_on_report_delete(
    monkeypatch,
):
    from io import BytesIO
    from types import SimpleNamespace
    from PIL import Image
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.ai import report_history
    from lagniappe.core.tools.ai.page_document import (
        document_edit_projection,
        owned_document_images,
    )
    from lagniappe.core.tools.ai.reporting.execution.actions import (
        entities as entity_actions,
    )
    from lagniappe.core.tools.ai.reporting.execution.batch import (
        ExecutionBatch,
        WorkingEntities,
    )
    from lagniappe.core.tools.database import agent_api as agent_api_store
    from lagniappe.core.tools.database import assets as storage_assets
    from lagniappe.core.tools.site import public_documents
    from testing.utility.ai_report_fakes import _test_user
    from testing.utility.test_entities import TestEntities

    user = _test_user("doc-insert-img-user")
    buf = BytesIO()
    Image.new("RGB", (8, 8), color=(30, 140, 210)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    def _make_image_file(name: str, file_hash: str):
        file = TestEntities.get(
            "FILE",
            {
                "name": name,
                "filename": f"{name}.png",
                "hash": file_hash,
                "mimetype": "image/png",
                "size": len(png_bytes),
                "assets": {
                    "file": {
                        "type": "file",
                        "path": f"{file_hash}_file.png",
                        "visibility": "private",
                        "size": len(png_bytes),
                    }
                },
            },
        )
        file.allowed = lambda action, user=None: True
        asset = SimpleNamespace(
            size=len(png_bytes),
            get=lambda data=png_bytes: data,
            url=f"/assets/{file.urlsafe_key}/file.png",
        )
        file.get_asset = lambda asset_name, _asset=asset: _asset if asset_name == "file" else None
        return file

    staged_upload = _make_image_file("panel-upload", "stageddoc009")
    workspace_file = _make_image_file("wiring-file", "wsdocimg0009")
    category = TestEntities.get(
        "CATEGORY", {"name": "Guides", "hash": "guidescat009"}
    )
    category.allowed = lambda action, user=None: True

    saved_blobs: dict[str, bytes] = {}
    saved_texts: dict[str, str] = {}
    uploaded_generations: list[tuple[str, str, str]] = []
    deleted_generations: list[tuple[str, str, str]] = []
    next_gen = 100

    def fake_save_file(content, path, content_type, visibility="private"):
        nonlocal next_gen
        next_gen += 1
        content.seek(0)
        data = content.read()
        saved_blobs[path] = data
        uploaded_generations.append((path, visibility, str(next_gen)))
        return SimpleNamespace(size=len(data), generation=next_gen)

    def fake_save_text(content, path, content_type, visibility="private"):
        saved_texts[path] = content
        return SimpleNamespace(size=len(content.encode()), generation=999)

    monkeypatch.setattr(storage_assets, "save_file", fake_save_file)
    monkeypatch.setattr(storage_assets, "save_text", fake_save_text)
    monkeypatch.setattr(
        storage_assets,
        "get_text",
        lambda path, visibility="private", **_k: saved_texts[path],
    )
    monkeypatch.setattr(
        storage_assets,
        "delete_file_generation",
        lambda path, visibility, generation: deleted_generations.append(
            (path, visibility, str(generation))
        )
        or True,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.execution.actions.references._fetch_report_entity",
        lambda ref, **_k: {
            category.urlsafe_key: category,
            workspace_file.urlsafe_key: workspace_file,
        }.get(ref),
    )

    # 1. create_page inserts staged document_image upload (deduplicated across 2 refs)
    # and existing viewable workspace File into isolated page-owned image_* assets.
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Insert doc images",
            "hash": "insert-doc-img-rep",
            "parent": user,
            "user": user,
            "input_files": [staged_upload],
            "status": "complete",
            "pending": False,
        },
    )
    report.origin, report.agent_manifest = "api", {"source": "remote_mcp"}
    workspace = WorkingEntities()
    batch = ExecutionBatch(report, {"actions": [{"idempotency_key": "cp-1"}]}, workspace, lambda: None)
    create_action = {
        "id": "new-page",
        "type": "create_page",
        "data": {
            "name": "Subpanel Guide",
            "category": category.urlsafe_key,
            "document_markdown": (
                "# Subpanel Guide\n\n"
                f'![Main panel](doc-image:{staged_upload.urlsafe_key} "Labeled breakers")\n\n'
                f'![Close-up](doc-image:{staged_upload.urlsafe_key} "Same image, new caption")\n\n'
                f"![Wiring diagram](doc-image:{workspace_file.urlsafe_key})"
            ),
        },
    }
    from lagniappe.core.definitions.asset import ImageAsset
    from testing.utility.ai_report_fakes import FakeKey, _patch_fake_keys

    _patch_fake_keys(monkeypatch)
    created_page = Entities.PAGE(FakeKey("subpanel0001"))
    created_page.kind = "page"
    created_page.name = "Subpanel Guide"
    created_page.db["hash"] = "subpanel0001"
    monkeypatch.setattr(
        entity_actions.Entities.PAGE,
        "create",
        lambda *_a, **_k: created_page,
    )
    context = {"action_record": {"idempotency_key": "cp-1"}, "batch": batch}
    page, writes, _metadata = entity_actions._create_page(
        create_action, report, user, workspace, context
    )
    assert page is created_page and writes == [created_page]
    # 2 unique Files -> exactly 2 isolated image_* assets created (repeated File deduplicated!).
    owned = owned_document_images(created_page)
    assert len(owned) == 2
    assert all(isinstance(created_page.get_asset(name), ImageAsset) for name in owned)
    assert len(uploaded_generations) == 2
    assert len(batch.staged_assets) == 2

    # HTML, CRDT, public-page discovery, and edit projection all round-trip cleanly.
    created_html = created_page.properties.document.source_html
    assert "Labeled breakers" in created_html
    assert "Same image, new caption" in created_html
    assert "Wiring diagram" in created_html
    root = crdt.load_document(created_page.properties.document.ydoc)["default"]
    image_nodes = [child for child in root.children if child.tag == "image"]
    assert len(image_nodes) == 3
    assert [dict(n.attributes).get("caption") for n in image_nodes] == [
        "Labeled breakers",
        "Same image, new caption",
        None,
    ]
    discovered = public_documents.document_images(created_page)
    assert len(discovered) == 2
    assert {img.name for img in discovered} == set(owned)
    projection = document_edit_projection(
        created_html, has_snapshot=True, owned_images=owned
    )
    assert projection["page_document_markdown_complete"] is True
    for asset_name in owned:
        assert f"doc-image:{asset_name}" in projection["page_document_markdown"]

    # 2. ExecutionBatch.discard() deletes every newly staged image_* blob by exact generation!
    batch.discard()
    assert deleted_generations == uploaded_generations

    # 3. append_page_document and replace_page_document preserve existing image layout
    # while copying a new File-backed image into isolated page-owned storage.
    deleted_generations.clear()
    uploaded_generations.clear()
    import json
    existing_page = Entities.PAGE(FakeKey("existpanel01"))
    existing_page.kind = "page"
    existing_page.name = "Existing Panel"
    existing_page.db["hash"] = "existpanel01"
    existing_page.allowed = lambda action, user=None: True
    existing_page.db["assets"] = json.dumps(
        {
            "image_orig1234": {
                "type": "image",
                "path": "existpanel01_image_orig1234.png",
                "visibility": "private",
            }
        }
    )
    existing_url = existing_page.get_asset("image_orig1234").url
    initial_html = (
        f'<figure data-type="image-figure" style="width: 50%; float: right; margin: 0 0 1em 1em">'
        f'<img alt="Original" src="{existing_url}" />'
        f"<figcaption>Original caption</figcaption></figure>"
    )
    initial_ydoc, _ = crdt.append_fragment(None, initial_html, "seed-doc")
    existing_page.properties.document.save(html=initial_html, ydoc=initial_ydoc)

    monkeypatch.setattr(actions, "document_write_lock", lambda _sync_id: nullcontext())
    monkeypatch.setattr(actions, "checkpointed_document", lambda _page: None)
    def make_history(owner, **_k):
        history = actions.Entities.DOCUMENT_HISTORY(FakeKey("hist-doc-img"))
        history._assets = {"document": {"type": "html", "path": "hist.html"}}
        return history

    monkeypatch.setattr(actions.Entities.DOCUMENT_HISTORY, "create", make_history)

    replace_workspace = WorkingEntities()
    replace_workspace.remember(existing_page)
    replace_record = {"idempotency_key": "rep-doc-img-1"}
    replace_batch = ExecutionBatch(
        report, {"actions": [replace_record]}, replace_workspace, lambda: None
    )
    replace_action = {
        "type": "replace_page_document",
        "data": {
            "page": existing_page.urlsafe_key,
            "document_markdown": (
                '![Original](doc-image:image_orig1234 "Kept caption")\n\n'
                f'![Added wiring](doc-image:{staged_upload.urlsafe_key} "New wiring")'
            ),
        },
    }
    actions.prepare_document_append(
        replace_action, report, user, replace_workspace, replace_record
    )
    actions._append_page_document(
        replace_action,
        report,
        user,
        replace_workspace,
        {"action_record": replace_record, "batch": replace_batch},
    )
    final_owned = owned_document_images(existing_page)
    assert len(final_owned) == 2
    assert "image_orig1234" in final_owned
    replaced_html = existing_page.properties.document.source_html
    assert "width: 50%" in replaced_html
    assert "float: right" in replaced_html
    assert "New wiring" in replaced_html
    assert len(replace_batch.staged_assets) == 1

    # 4. Staged document_image upload stayed unattached and is deleted on Report delete,
    # while the Page keeps its isolated document image asset.
    assert staged_upload.has_references is False
    deleted_entities: list[object] = []
    monkeypatch.setattr(
        report_history.external_operations,
        "report_snapshot",
        lambda _rep: {},
    )
    monkeypatch.setattr(
        report_history.external_operations,
        "delete_plan_if_idle",
        lambda _rep, _snap, *items: deleted_entities.extend(items)
        or agent_api_store.PLAN_OPERATION_COMMITTED,
    )
    monkeypatch.setattr(
        report_history.DeferredJobs, "cancel", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        report_history.report_uploads,
        "cleanup_report_upload_manifest",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.schema_updates.migration_pending",
        lambda _rep: False,
    )
    monkeypatch.setattr(Entities, "fetch_one", lambda *_a, **_k: None)

    outcome = report_history.delete_report_record(report)
    assert outcome == agent_api_store.PLAN_OPERATION_COMMITTED
    assert staged_upload in deleted_entities
    # The page's isolated document image asset remains completely independent.
    new_asset_name = next(name for name in final_owned if name != "image_orig1234")
    assert existing_page.get_asset(new_asset_name) is not None
    assert existing_page.get_asset(new_asset_name).path in saved_blobs


def test_document_state_reuses_loaded_doc_once(monkeypatch):
    from lagniappe.core.tools import document_crdt

    snapshot, _receipt = document_crdt.append_fragment(
        None, "<p>Hello world</p>", "rep-1"
    )
    expected_structure = document_crdt.document_structure(snapshot)

    load_calls = 0
    real_load = document_crdt.load_document

    def tracked_load(*args, **kwargs):
        nonlocal load_calls
        load_calls += 1
        return real_load(*args, **kwargs)

    monkeypatch.setattr(document_crdt, "load_document", tracked_load)

    vector, structure, receipts, replacements = document_crdt.document_state(snapshot)
    assert load_calls == 1
    assert vector
    assert structure == expected_structure
    assert "rep-1" in receipts
    assert replacements == {}
