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
    assert projection["page_document_markdown"] == canonical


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
