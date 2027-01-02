"""Focused unit tests for FormChangeAdapter cleanup lifecycle."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from lagniappe.core.tools import cache
from lagniappe.core.tools.database import deferred_jobs as database_deferred_jobs
from lagniappe.core.tools.deferred_jobs.adapters import form_change as form_change_adapter
from lagniappe.core.tools.deferred_jobs.context import DeferredJobContext
from lagniappe.core.tools.forms import contracts

pytestmark = pytest.mark.unit


def _patch_cleanup_boundaries(monkeypatch, forms_by_key):
    fetched: list[object] = []
    cached: list[object] = []
    released: list[tuple[object, object]] = []

    def fake_fetch_one(identifier, *, request):
        fetched.append((identifier, request))
        return forms_by_key.get(identifier)

    monkeypatch.setattr(form_change_adapter.Entities, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(cache, "update", lambda entity: cached.append(entity))
    monkeypatch.setattr(
        form_change_adapter,
        "deferred_job_lock_key",
        lambda target, scope="form-change": f"lock:{scope}:{getattr(target, 'urlsafe_key', target)}",
    )
    monkeypatch.setattr(
        database_deferred_jobs,
        "release_deferred_job_lock",
        lambda lock_key, operation: released.append((lock_key, operation)),
    )
    return fetched, cached, released


def test_form_change_cleanup_skips_non_terminal_and_releases_when_pending_cleared(
    monkeypatch,
):
    form = SimpleNamespace(urlsafe_key="form-key", db={})
    fetched, cached, released = _patch_cleanup_boundaries(
        monkeypatch, {"form-key": form}
    )
    job = SimpleNamespace(
        urlsafe_key="job-key",
        inputs={"form": {"id": "form-key", "kind": "form"}},
    )
    context = DeferredJobContext(job, None, None, {"form": form}, {}, {})
    adapter = form_change_adapter.FormChangeAdapter()

    adapter.cleanup(context, terminal=False)
    assert fetched == []
    assert cached == []
    assert released == []

    adapter.cleanup(context, terminal=True)
    assert cached == [form]
    assert released == [("lock:form-change:form-key", "job-key")]


def test_form_change_cleanup_keeps_lock_while_pending_change_remains(monkeypatch):
    form = SimpleNamespace(urlsafe_key="form-key", db={contracts.PENDING: '{"id": "c1"}'})
    _fetched, cached, released = _patch_cleanup_boundaries(
        monkeypatch, {"form-key": form}
    )
    job = SimpleNamespace(
        urlsafe_key="job-key",
        inputs={"form": {"id": "form-key", "kind": "form"}},
    )
    context = DeferredJobContext(job, None, None, {"form": form}, {}, {})
    adapter = form_change_adapter.FormChangeAdapter()

    adapter.cleanup(context, terminal=True)
    assert cached == []
    assert released == []


def test_form_change_cleanup_handles_deleted_form_with_raw_reference_dict(monkeypatch):
    fetched, cached, released = _patch_cleanup_boundaries(monkeypatch, {})
    adapter = form_change_adapter.FormChangeAdapter()

    # When adapter.load() fails on a deleted Form, context.inputs["form"] stays a raw dict.
    raw_ref_job = SimpleNamespace(
        urlsafe_key="deleted-job-1",
        inputs={"form": {"id": "deleted-form-key", "kind": "form"}},
    )
    raw_ref_context = DeferredJobContext(
        raw_ref_job,
        None,
        None,
        {"form": {"id": "deleted-form-key", "kind": "form"}},
        {},
        {},
    )
    adapter.cleanup(raw_ref_context, terminal=True)

    # Also resolves via context.job.inputs when context.input("form") is None.
    job_ref_only = SimpleNamespace(
        urlsafe_key="deleted-job-2",
        inputs={"form": {"id": "deleted-form-key-2", "kind": "form"}},
    )
    missing_input_context = DeferredJobContext(job_ref_only, None, None, {}, {}, {})
    adapter.cleanup(missing_input_context, terminal=True)

    assert [identifier for identifier, _request in fetched] == [
        "deleted-form-key",
        "deleted-form-key-2",
    ]
    assert cached == []
    assert released == [
        ("lock:form-change:deleted-form-key", "deleted-job-1"),
        ("lock:form-change:deleted-form-key-2", "deleted-job-2"),
    ]


def test_form_change_pending_filter_cleanup_is_durable_across_retry(monkeypatch):
    import json

    from google.cloud.datastore import Entity as DatastoreEntity, Key
    from lagniappe.core import mutations as core_mutations
    from lagniappe.core.definitions import DeferredJobInspection, MutationOperation, MutationOutcome
    from lagniappe.core.tools.forms import definitions, filter_impact

    form_key = Key("models", "form-1", project="unit-project")
    job_key = Key("jobs", "job-1", project="unit-project")
    form_row = DatastoreEntity(form_key)
    form_row.update(
        type="form",
        form_type="page",
        name="Form",
        schema=[{"id": "f_new", "type": "input", "input": "text", "title": "New"}],
        generation=1,
        form_draft_receipt=json.dumps({"id": "change-1"}),
        pending_filter_cleanup=json.dumps({"id": "change-1", "source_generation": 0}),
    )
    form = SimpleNamespace(
        key=form_key,
        urlsafe_key="form-1-urlsafe",
        db=form_row,
        schema=list(form_row["schema"]),
        allowed=lambda _action, user=None: True,
    )
    job = SimpleNamespace(
        key=job_key,
        urlsafe_key="job-1-urlsafe",
        lease_token="lease-1",
        inputs={"form": {"id": "form-1-urlsafe", "kind": "form"}},
    )
    context = DeferredJobContext(
        job,
        SimpleNamespace(key=Key("users", "actor", project="unit-project")),
        None,
        {"form": form},
        {"change_id": "change-1"},
        {},
    )
    context.active_check = lambda: True

    monkeypatch.setattr(
        form_change_adapter.Entities,
        "fetch_one",
        lambda key, *, request: form if key == form_key else None,
    )
    adapter = form_change_adapter.FormChangeAdapter()

    # While pending_filter_cleanup is present, inspect() must NOT report APPLIED.
    assert adapter.inspect(context) == DeferredJobInspection.NOT_APPLIED
    adapter.authorize(context)
    assert adapter.prepare(context) == {"validated": True}

    source_schema = [{"id": "f_old", "type": "input", "input": "text", "title": "Old"}]
    monkeypatch.setattr(
        definitions,
        "resolve_form_generation",
        lambda key, generation: (
            SimpleNamespace(schema=source_schema)
            if key == form_key and generation == 0
            else None
        ),
    )

    cleanup_calls: list[tuple[object, object]] = []

    def fail_then_succeed(_form, *, source_schema, target_schema):
        cleanup_calls.append((source_schema, target_schema))
        if len(cleanup_calls) == 1:
            raise RuntimeError("transient datastore error")
        return {"updated": 1, "deleted": 0}

    monkeypatch.setattr(
        filter_impact, "apply_saved_filter_cleanup", fail_then_succeed
    )
    marker_mutations = []

    def fake_execute(plan, *, guards=None):
        marker_mutations.append((plan, list(guards or ())))
        return MutationOutcome(
            MutationOperation.SAVE,
            durable_committed=True,
            post_commit_complete=True,
        )

    monkeypatch.setattr(core_mutations, "execute_mutation", fake_execute)

    # First attempt fails transiently; durable marker must stay set.
    with pytest.raises(RuntimeError, match="transient datastore error"):
        adapter.apply(context)
    assert contracts.PENDING_FILTER_CLEANUP in form.db
    assert adapter.inspect(context) == DeferredJobInspection.NOT_APPLIED
    assert marker_mutations == []

    # Second attempt resolves source_schema from FormHistory, cleans up, clears marker.
    result = adapter.apply(context)
    assert result == {"form": "form-1-urlsafe", "processed": 0}
    assert contracts.PENDING_FILTER_CLEANUP not in form.db
    assert adapter.inspect(context) == DeferredJobInspection.APPLIED
    assert cleanup_calls == [
        (source_schema, form.schema),
        (source_schema, form.schema),
    ]
    assert len(marker_mutations) == 1
    _plan, guards = marker_mutations[0]
    assert (form_key, {contracts.PENDING_FILTER_CLEANUP: json.dumps({"id": "change-1", "source_generation": 0})}) in guards
    assert (job_key, {"lease_token": "lease-1", "status": "running"}) in guards
