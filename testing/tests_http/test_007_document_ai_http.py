"""HTTP-layer contract tests for deferred editor document-AI job submission."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from lagniappe.core.definitions import AI, DeferredJobType
from lagniappe.core.entities import Entities
from lagniappe.core.tools.deferred_jobs import service as deferred_service
from lagniappe.web import app, deferred_document_ai
from testing.utility.test_entities import TestEntities

pytestmark = pytest.mark.http


@pytest.mark.parametrize(
    "entity_kind,field,expected_destination_prefix",
    [
        ("PAGE", None, "document:CollaborativeDocument"),
        ("FORM", "html_1", "form:"),
    ],
)
def test_start_document_ai_job_populates_both_source_and_destination(
    monkeypatch, entity_kind, field, expected_destination_prefix
):
    TestEntities.initialize(Entities)
    user = TestEntities.get(
        "USER",
        {"hash": "doc-ai-user", "ai_access": AI.CREATE.value},
    )
    entity = TestEntities.get(entity_kind, {"hash": f"target-{entity_kind.lower()}"})
    captured_specs = []

    def fake_start(spec):
        # Enforce the exact routing invariant from DeferredJobService.start.
        assert bool(spec.client.get("source_widget")) == bool(
            spec.client.get("destination")
        )
        assert spec.job_type is DeferredJobType.DOCUMENT_AI
        captured_specs.append(spec)
        fake_job = SimpleNamespace(urlsafe_key="job-doc-ai-1", status_revision=0)
        return fake_job, None

    monkeypatch.setattr(deferred_service.DeferredJobs, "start", fake_start)
    monkeypatch.setattr(
        deferred_service.DeferredJobs,
        "statuses",
        lambda keys, _actor: [
            {
                "key": keys[0],
                "type": "document-ai",
                "status": "queued",
                "phase": "queued",
                "phase_label": "Waiting to start",
                "revision": 0,
                "terminal": False,
                "elapsed_seconds": 0,
                "can_cancel": True,
                "operation_id": "op-1",
                "source_widget": captured_specs[-1].client["source_widget"],
            }
        ],
    )

    with app.test_request_context("/"):
        response, status_code = deferred_document_ai.start_document_ai_job(
            entity,
            user,
            kind="text",
            prompt="Tell me how this business started",
            mode="replace",
            field=field,
        )

    assert status_code == 200
    payload = response.get_json()
    assert payload["deferred"] is True
    assert payload["operation"] == "job-doc-ai-1"
    assert len(captured_specs) == 1
    client_meta = captured_specs[0].client
    assert client_meta["source_widget"].startswith("document-ai:text")
    assert client_meta["destination"].startswith(expected_destination_prefix)


def test_sync_document_skips_eager_seed_on_warm_edit_and_touch_parent_only(monkeypatch):
    from lagniappe.web.routes.home import sync as sync_route

    apply_calls = []
    advanced = []
    user = SimpleNamespace(details={"hash": "user-1", "name": "Alice"})
    entity = SimpleNamespace(
        properties=SimpleNamespace(document=SimpleNamespace(fingerprint="fp-1"))
    )

    def forbid_seed(_entity):
        raise AssertionError("Warm sync and touch-parent-only sync must not eagerly seed GCS")

    def forbid_current_state(*_args, **_kwargs):
        raise AssertionError("_sync_document must not run a separate current_document_state pre-read")

    def fake_apply(sync_id, **kwargs):
        apply_calls.append((sync_id, kwargs))
        assert callable(kwargs["seed"])
        return {
            "generation": kwargs["generation"],
            "revision": 1,
            "fingerprint": kwargs["durable_fingerprint"],
            "checkpoint_accepted": False,
        }

    monkeypatch.setattr(sync_route, "_document_seed", forbid_seed)
    monkeypatch.setattr(sync_route.documents, "current_document_state", forbid_current_state)
    monkeypatch.setattr(sync_route.cache, "apply_document_update", fake_apply)
    monkeypatch.setattr(sync_route, "current_user", user)
    monkeypatch.setattr(sync_route.Entities, "advance_document_parent", lambda target: advanced.append(target))

    with app.test_request_context("/l/sync", method="POST"):
        warm = sync_route._sync_document(
            {"sync_id": "p:document", "generation": "gen-1", "revision": 0, "update": "delta-1"},
            entity,
        )
        touch_only = sync_route._sync_document(
            {"sync_id": "p:document", "generation": "gen-1", "revision": 1, "touch_parent": True},
            entity,
        )

    assert len(apply_calls) == 1
    assert apply_calls[0][1]["reconcile"] is True
    assert apply_calls[0][1]["durable_fingerprint"] == "fp-1"
    assert warm == {
        "sync_id": "p:document",
        "generation": "gen-1",
        "revision": 1,
        "fingerprint": "fp-1",
        "checkpoint_accepted": False,
        "checkpoint_persisted": False,
        "entity_touched": False,
    }
    assert touch_only == {
        "sync_id": "p:document",
        "generation": "gen-1",
        "revision": 1,
        "fingerprint": "fp-1",
        "checkpoint_accepted": False,
        "cursor_accepted": False,
        "checkpoint_persisted": False,
        "entity_touched": True,
    }
    assert advanced == [entity]


@pytest.mark.http
def test_document_ai_lock_is_memoized_per_request_and_auto_execute_checks_user_first(
    monkeypatch,
):
    from lagniappe.core.tools.ai import auto_execute
    from lagniappe.web import app, deferred_document_ai

    lock_calls = []

    def fake_active_lock(entity, *, scope):
        lock_calls.append((entity.urlsafe_key, scope))
        return None

    monkeypatch.setattr(
        deferred_document_ai, "active_deferred_job_lock", fake_active_lock
    )
    entity = SimpleNamespace(urlsafe_key="page-memo-1", allowed=lambda _a, user=None: True)
    user = SimpleNamespace(
        is_authenticated=True,
        is_active=True,
        is_public=False,
        allow_auto_execute=False,
        access=lambda _required: False,
    )

    with app.test_request_context("/pages/page-memo-1", method="GET"):
        assert deferred_document_ai.document_ai_fingerprint(entity) == ""
        assert deferred_document_ai.active_operation(entity, user) is None

    assert lock_calls == [("page-memo-1", deferred_document_ai.DOCUMENT_AI_LOCK_SCOPE)]

    monkeypatch.setattr(
        auto_execute,
        "site_auto_execute_enabled",
        lambda **_kwargs: pytest.fail("Should not read site/ai when user flag is False"),
    )
    assert auto_execute.user_auto_execute_enabled(user) is False
    assert auto_execute.can_auto_execute_onsite_plan(user) is False


@pytest.mark.http
def test_sync_batches_auth_context_and_skips_fresh_document_on_uncontended_delta(
    monkeypatch,
):
    from contextlib import contextmanager
    from flask import g
    from lagniappe.web import app
    from lagniappe.web.routes.home import sync as sync_route

    actor = SimpleNamespace(
        is_authenticated=True,
        is_active=True,
        is_public=False,
        details={"hash": "u1", "name": "Owner"},
    )
    entity = SimpleNamespace(
        urlsafe_key="page-sync-1",
        sync_ids={"document": {"id": "page-sync-1:document"}},
        allowed=lambda _action, user=None: True,
        properties=SimpleNamespace(
            document=SimpleNamespace(fingerprint="fp-1", ydoc="ydoc-1", html="<p>1</p>")
        ),
    )

    fresh_calls = []
    apply_calls = []
    lock_state = {"uncontended": True}

    @contextmanager
    def fake_lock(_sync_id):
        yield lock_state["uncontended"]

    def fake_fresh(target, user):
        fresh_calls.append((target.urlsafe_key, user))
        return target

    def fake_apply(sync_id, **kwargs):
        apply_calls.append((sync_id, kwargs))
        return {
            "generation": kwargs["generation"],
            "revision": 2,
            "fingerprint": kwargs["durable_fingerprint"],
            "checkpoint_accepted": False,
            "cursor_accepted": True,
        }

    def forbid_fetch(*_args, **_kwargs):
        raise AssertionError("sync() should reuse g.request_context_entities when present")

    monkeypatch.setattr(sync_route.documents, "document_write_lock", fake_lock)
    monkeypatch.setattr(sync_route, "fresh_document", fake_fresh)
    monkeypatch.setattr(sync_route.cache, "apply_document_update", fake_apply)
    monkeypatch.setattr(sync_route.Entities, "fetch", forbid_fetch)
    monkeypatch.setattr(sync_route, "current_user", actor)
    monkeypatch.setattr(sync_route, "authenticated_user", lambda: actor)
    monkeypatch.setattr(sync_route, "_document_seed", lambda target: {"ydoc": target.properties.document.ydoc, "fingerprint": target.properties.document.fingerprint, "markup": None})

    delta_payload = {
        "client_id": "client-1",
        "updates": [
            {
                "key": "page-sync-1",
                "sync_id": "page-sync-1:document",
                "generation": "gen-1",
                "revision": 1,
                "save": False,
                "update": "delta-1",
            }
        ],
    }

    # 1. _sync_context preloads entity keys for valid payloads and skips invalid ones
    with app.test_request_context("/l/sync", method="POST", json=delta_payload):
        ctx = sync_route._sync_context()
        assert ctx == {"context_entity_keys": ("page-sync-1",)}
        assert g.sync_payload == delta_payload

    with app.test_request_context("/l/sync", method="POST", json={"updates": "bad"}):
        assert sync_route._sync_context() == {}

    # 2. Uncontended delta-only sync skips fresh_document and passes reconcile=False
    with app.test_request_context("/l/sync", method="POST", json=delta_payload):
        g.sync_payload = delta_payload
        g.request_context_entities = {"page-sync-1": entity}
        response = app.make_response(sync_route.sync.__wrapped__())
        assert response.status_code == 200

    assert fresh_calls == []
    assert len(apply_calls) == 1
    assert apply_calls[0][1]["reconcile"] is False
    # Cold-miss lazy seed still runs fresh_document inside the lock
    seed_result = apply_calls[0][1]["seed"]()
    assert seed_result["fingerprint"] == "fp-1"
    assert len(fresh_calls) == 1

    # 3. Contended lock forces fresh_document + reconcile=True even for save=False
    fresh_calls.clear()
    apply_calls.clear()
    lock_state["uncontended"] = False
    with app.test_request_context("/l/sync", method="POST", json=delta_payload):
        g.sync_payload = delta_payload
        g.request_context_entities = {"page-sync-1": entity}
        response = app.make_response(sync_route.sync.__wrapped__())
        assert response.status_code == 200

    assert len(fresh_calls) == 1
    assert apply_calls[0][1]["reconcile"] is True

    # 4. save=True checkpoint forces fresh_document + reconcile=True even when uncontended
    fresh_calls.clear()
    apply_calls.clear()
    lock_state["uncontended"] = True
    save_payload = {
        "client_id": "client-1",
        "updates": [
            {
                "key": "page-sync-1",
                "sync_id": "page-sync-1:document",
                "generation": "gen-1",
                "revision": 2,
                "save": True,
                "ydoc": "ydoc-2",
                "html": "<p>2</p>",
            }
        ],
    }
    with app.test_request_context("/l/sync", method="POST", json=save_payload):
        g.sync_payload = save_payload
        g.request_context_entities = {"page-sync-1": entity}
        response = app.make_response(sync_route.sync.__wrapped__())
        assert response.status_code == 200

    assert len(fresh_calls) == 1
    assert apply_calls[0][1]["reconcile"] is True

    # 5. Revoked EDIT permission fails immediately without touching lock/Redis
    fresh_calls.clear()
    apply_calls.clear()
    revoked_entity = SimpleNamespace(
        urlsafe_key="page-sync-1",
        sync_ids={"document": {"id": "page-sync-1:document"}},
        allowed=lambda _action, user=None: False,
    )
    with app.test_request_context("/l/sync", method="POST", json=delta_payload):
        g.sync_payload = delta_payload
        g.request_context_entities = {"page-sync-1": revoked_entity}
        response = app.make_response(sync_route.sync.__wrapped__())
        assert response.status_code == 422
    assert fresh_calls == []
    assert apply_calls == []


@pytest.mark.http
def test_preloaded_page_and_project_context_keys_skip_extra_datastore_reads(
    monkeypatch,
):
    from flask import g
    from google.cloud import datastore
    from lagniappe.core.tools.database import site as site_database
    from lagniappe.core.tools.deferred_jobs import locks as job_locks
    from lagniappe.core.tools.site import public_pages
    from lagniappe.web import ai_display, app, deferred_autofill, deferred_document_ai

    monkeypatch.setattr(
        site_database,
        "key",
        lambda name: datastore.Key("Site", name, project="test-project"),
    )
    monkeypatch.setattr(
        job_locks.database_utility,
        "create_named_key",
        lambda kind, name: datastore.Key(kind, name, project="test-project"),
    )

    form_key = datastore.Key("Form", 123, project="test-project")
    loaded_form = SimpleNamespace(key=form_key, db={})
    page = SimpleNamespace(
        urlsafe_key="page-batch-1",
        entity_kind="page",
        db={"form": form_key},
        properties=SimpleNamespace(form=SimpleNamespace(is_set=True, value=loaded_form)),
    )
    doc_lock_key = job_locks.deferred_job_lock_key(page, job_locks.DOCUMENT_AI_LOCK_SCOPE)
    af_lock_key = job_locks.deferred_job_lock_key(page, job_locks.AUTOFILL_FORM_LOCK_SCOPE)
    ai_key = site_database.key("ai")
    pub_key = site_database.key("public_pages")

    fetch_calls = []

    def tracking_fetch(*identifiers, request):
        fetch_calls.append(identifiers)
        return []

    monkeypatch.setattr(job_locks.Entities, "fetch", tracking_fetch)
    monkeypatch.setattr(
        site_database,
        "public_pages",
        lambda: pytest.fail("public_pages() should use preloaded request_context_records"),
    )
    monkeypatch.setattr(
        ai_display,
        "site_auto_execute_enabled",
        lambda: pytest.fail("site_auto_execute_enabled() should use preloaded request_context_records"),
    )

    with app.test_request_context("/pages/page-batch-1", method="GET"):
        g.request_context_keys = frozenset({doc_lock_key, af_lock_key, ai_key, pub_key})
        g.request_context_records = {
            ai_key: {"AI_AUTO_EXECUTE": True},
            pub_key: {"PUBLIC_PAGE_INDEXING": True},
        }
        assert deferred_document_ai.document_ai_fingerprint(page) == ""
        assert deferred_autofill.active_lock(page) is None
        assert ai_display.auto_execute_site_enabled() is True
        assert public_pages.runtime_settings(
            records=g.request_context_records, context_keys=g.request_context_keys
        )["PUBLIC_PAGE_INDEXING"] is True

    assert fetch_calls == []

    # When request_context_keys is cleared (e.g. POST or stale-session fallback), live lookup runs
    with app.test_request_context("/pages/page-batch-1", method="POST"):
        g.request_context_keys = frozenset({doc_lock_key, af_lock_key})
        g.request_context_records = {}
        assert deferred_autofill.active_lock(page) is None

    assert len(fetch_calls) == 1
    assert af_lock_key in fetch_calls[0]
    assert form_key in fetch_calls[0]


@pytest.mark.http
def test_page_template_gates_document_modulepreload_on_has_document():
    from jinja2 import Template
    from lagniappe.web import app

    source = app.jinja_loader.get_source(app.jinja_env, "pages/page.html")[0]
    assert "{% if has_document %}\n    <link rel=\"modulepreload\"\n          href=\"/chunks/document.js?v={{ CONFIG.BUILD_ID }}\">" in source
    block_start = source.index("{% block extras %}")
    block_end = source.index("{% endblock extras %}") + len("{% endblock extras %}")
    snippet = Template(
        "{% set render_document = has_document or can_edit_page %}"
        + source[block_start:block_end]
    )
    without_doc = snippet.render(
        has_document=None,
        can_edit_page=True,
        CONFIG=SimpleNamespace(BUILD_ID="btest"),
    )
    assert "/chunks/document.js" not in without_doc
    assert "/chunks/page-tools.js?v=btest" in without_doc
    assert "/chunks/forms.js?v=btest" in without_doc

    with_doc = snippet.render(
        has_document=SimpleNamespace(path="doc.html"),
        can_edit_page=False,
        CONFIG=SimpleNamespace(BUILD_ID="btest"),
    )
    assert "/chunks/document.js?v=btest" in with_doc


@pytest.mark.http
def test_markdown_paste_endpoint_renders_210_blocks(
    authenticated_http_client, monkeypatch
):
    """POST /l/markdown should convert GFM callouts, toggles, and prompt fences safely."""
    from flask import session
    from flask_wtf.csrf import generate_csrf
    from google.cloud.datastore import Entity, Key
    from lagniappe.web import auth

    user_row = Entity(key=Key("users", "paste-user", project="offline"))
    user_row.update(email="paste@example.test", hash="usrpaste0001")
    user = Entities.USER(user_row)
    user._is_authenticated = True
    monkeypatch.setattr(auth, "_load_request_context", lambda *_a, **_kw: (user, None))
    monkeypatch.setattr(auth, "authenticated_user", lambda: user)
    monkeypatch.setattr(
        "lagniappe.core.tools.email.notifications.presence.record_site_activity",
        lambda *_args, **_kwargs: False,
    )
    with app.test_request_context():
        csrf_token = generate_csrf()
        raw_csrf = session["csrf_token"]
    client = authenticated_http_client(user, session_values={"csrf_token": raw_csrf})

    source = (
        "> [!TIP]\n"
        "> Paste **formatted** callouts.\n\n"
        "<details open>\n"
        "<summary>Checklist</summary>\n"
        "- [ ] Verify backup\n"
        "- [x] Refresh cache\n"
        "</details>\n\n"
        "```prompt\n"
        "Summarize this inspection.\n"
        "```\n\n"
        "<script>alert(1)</script>"
    )
    response = client.post(
        "/l/markdown",
        json={"markdown": source},
        headers={"X-CSRFToken": csrf_token},
    )

    assert response.status_code == 200
    markup = response.get_json()["markup"]
    assert '<aside data-callout="tip" data-type="callout">' in markup
    assert "<strong>formatted</strong>" in markup
    assert '<details open=""><summary>Checklist</summary>' in markup
    assert 'data-type="taskList"' in markup
    assert '<pre><code class="language-prompt">Summarize this inspection.\n</code></pre>' in markup
    assert "<script" not in markup
